const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const root = path.resolve(__dirname, '..');

function environment(role='admin') {
  const html = fs.readFileSync(path.join(root, 'app/static/tariffs.html'), 'utf8');
  const elements = Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([, id])=>[id, {
    value:'', checked:false, hidden:id === 'tariff-workspace', disabled:false, innerHTML:'', textContent:'',
    events:{}, addEventListener(name, callback){ this.events[name] = callback; },
    reset(){}, reportValidity(){ return true; },
  }]));
  const rates = [
    {id:'standard', archived:false, revision:0, assigned_carparks:1, rules:{label:'Default', cents_per_minute:2}},
    {id:'old', archived:true, revision:1, assigned_carparks:0, rules:{label:'Old schedule', cents_per_minute:3, archived:true}},
  ];
  const parks = [{id:'A', address:'Test car park', tariff_id:'standard'}];
  const requests=[];
  let rejectSave=false;
  const context = {console, Intl, Date, String, Number, JSON, Promise, encodeURIComponent, decodeURIComponent,
    window:{confirm:()=>true}, document:{getElementById:id=>{
      assert.ok(elements[id], `HTML must contain ${id}`); return elements[id];
    }, querySelectorAll:()=>[], cookie:'parksmart_csrf=csrf-token; parksmart_session=session-token'},
    fetch:async(url, options)=>{
      requests.push({url, ...options});
      const body=options.body ? JSON.parse(options.body) : null;
      let data, status=200;
      if (url === '/api/account/me') data={username:'operator', role};
      else if (url === '/api/admin/tariffs' && options.method==='GET') data=rates;
      else if (url === '/api/admin/carparks') data=parks;
      else if (options.method==='GET' && url.startsWith('/api/admin/tariffs/')) data=rates.find(r=>url==='/api/admin/tariffs/'+r.id);
      else if (url === '/api/admin/tariffs' && options.method==='POST') {
        if(rejectSave) {status=409; data={detail:'Tariff ID is already in use'};}
        else {data={id:body.id, rules:body, archived:false, revision:1, assigned_carparks:0};rates.push(data);}
      } else if(url === '/api/admin/carparks/A/tariff') {
        assert.equal(body.expected_tariff_id, parks[0].tariff_id);
        const old=rates.find(r=>r.id===parks[0].tariff_id), next=rates.find(r=>r.id===body.tariff_id);
        old.assigned_carparks--; next.assigned_carparks++;
        parks[0].tariff_id=body.tariff_id; data=parks[0];
      } else if(url.endsWith('/archive')) {
        const rate=rates.find(r=>url===`/api/admin/tariffs/${r.id}/archive`);
        assert.equal(body.revision,rate.revision);
        rate.archived=body.archived; rate.rules.archived=body.archived; rate.revision++; data=rate;
      } else throw new Error(`Unexpected request: ${options.method} ${url}`);
      return {ok:status < 400,status,json:async()=>structuredClone(data)};
    }};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(root, 'app/static/tariffs.js'),'utf8'),context);
  async function settled() {
    for(let i=0;i<5;i++) await new Promise(resolve=>setImmediate(resolve));
  }
  return {elements,requests,context,rates,settled,rejectSave:()=>{rejectSave=true;},
    fire:async(id,event)=>{await elements[id].events[event]({preventDefault(){}});await settled();}};
}

test('admin creates, archives, restores and assigns a tariff with CSRF protection', async()=>{
  const env=environment(), e=env.elements;
  await env.settled();
  assert.equal(e['tariff-workspace'].hidden,false);
  assert.equal(e['tariff-list'].innerHTML.includes('Old schedule'),false);
  e['tariff-id'].value='custom'; e['tariff-label'].value='<script>custom</script>';
  e['tariff-standard'].value='3'; e['tariff-cap'].value='500';
  e['tariff-verified'].checked=true; e['tariff-source'].value='Operator document';
  await env.fire('tariff-form','submit');
  assert.equal(e['tariff-id'].readOnly,true);
  assert.ok(e['tariff-list'].innerHTML.includes('&lt;script&gt;custom&lt;/script&gt;'));
  assert.ok(!e['tariff-list'].innerHTML.includes('<script>custom</script>'));
  const created=env.requests.find(r=>r.method==='POST');
  assert.equal(created.headers['X-CSRF-Token'],'csrf-token');
  assert.equal(created.credentials,'same-origin');
  assert.equal(JSON.parse(created.body).verified,true);
  assert.equal('verified_by' in JSON.parse(created.body),false);
  await env.fire('tariff-archive','click');
  assert.equal(e['tariff-fields'].disabled,true);
  assert.equal(e['tariff-archive'].textContent,'Restore tariff');
  await env.fire('tariff-archive','click');
  assert.equal(e['tariff-fields'].disabled,false);
  e['assignment-park'].value='A'; await env.fire('assignment-park','input');
  e['assignment-tariff'].value='custom'; await env.fire('assignment-form','submit');
  assert.equal(env.rates.find(r=>r.id==='custom').assigned_carparks,1);
  assert.equal(e['tariff-archive'].disabled,true);
  assert.ok(e['tariff-impact'].textContent.includes('1 car park(s)'));
});

test('a save conflict preserves entered values and exposes the server message', async()=>{
  const env=environment(),e=env.elements;
  await env.settled();env.rejectSave();
  e['tariff-id'].value='duplicate'; e['tariff-label'].value='Unsaved label';e['tariff-standard'].value='2';
  await env.fire('tariff-form','submit');
  assert.equal(e['tariff-label'].value,'Unsaved label');
  assert.equal(e['admin-status'].textContent,'Tariff ID is already in use');
  assert.equal(e['tariff-fields'].disabled,false);
});

test('ordinary users cannot open the management workspace', async()=>{
  const env=environment('user');await env.settled();
  assert.equal(env.elements['tariff-workspace'].hidden,true);
  assert.ok(env.elements['admin-status'].textContent.includes('Administrator access required'));
  assert.equal(env.requests.length,1);
});
