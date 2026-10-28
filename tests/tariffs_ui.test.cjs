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
  const windowEvents={};
  let rejectSave=false;
  const context = {console, Intl, Date, String, Number, JSON, Promise, encodeURIComponent, decodeURIComponent,
    window:{confirm:()=>true,addEventListener:(name,fn)=>{windowEvents[name]=fn;}}, document:{getElementById:id=>{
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
      } else if(options.method==='PUT' && url.startsWith('/api/admin/tariffs/')) {
        const rate=rates.find(r=>url==='/api/admin/tariffs/'+r.id);
        assert.equal(body.revision,rate.revision);
        if(rejectSave){status=409;data={detail:'Tariff changed. Reload before retrying.'};}
        else {rate.rules={...body};rate.revision++;data=rate;}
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
  return {elements,requests,context,rates,settled,windowEvents,rejectSave:()=>{rejectSave=true;},
    fire:async(id,event,data={})=>{await elements[id].events[event]({preventDefault(){},...data});await settled();}};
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

const choose=async(env,id)=>env.fire('tariff-list','click',{target:{closest:()=>({dataset:{tariff:id}})}});
test('dirty detection covers text and checkboxes, and reverting clears the warning',async()=>{
  const env=environment(),e=env.elements;await env.settled();
  assert.equal(e['tariff-discard'].hidden,true);
  e['tariff-standard'].value='2';await env.fire('tariff-form','input');
  assert.equal(e['tariff-discard'].hidden,true);
  e['tariff-notes'].value='Draft notes';await env.fire('tariff-form','input');
  assert.equal(e['tariff-discard'].hidden,false);assert.match(e['tariff-draft-status'].textContent,/Unsaved/);
  e['tariff-notes'].value='';await env.fire('tariff-form','input');
  assert.equal(e['tariff-discard'].hidden,true);
  e['tariff-sunday'].checked=true;await env.fire('tariff-form','change');
  assert.equal(e['tariff-discard'].hidden,false);
  e['tariff-sunday'].checked=false;await env.fire('tariff-form','change');
  assert.equal(e['tariff-draft-status'].textContent,'');
});
test('cancelling new, reload or record selection preserves the draft and sends no requests',async()=>{
  const env=environment(),e=env.elements;await env.settled();
  e['tariff-label'].value='Keep my draft';await env.fire('tariff-form','input');
  env.context.window.confirm=()=>false;const before=env.requests.length;
  await env.fire('tariff-new','click');await env.fire('tariff-reload','click');await choose(env,'standard');
  assert.equal(e['tariff-label'].value,'Keep my draft');assert.equal(env.requests.length,before);
  assert.equal(e['tariff-discard'].hidden,false);
});
test('confirmed replacement and explicit discard restore loaded values without writing',async()=>{
  const env=environment(),e=env.elements;await env.settled();await choose(env,'standard');
  e['tariff-label'].value='Edited';await env.fire('tariff-form','input');
  env.context.window.confirm=()=>false;await env.fire('tariff-discard','click');
  assert.equal(e['tariff-label'].value,'Edited');
  env.context.window.confirm=()=>true;await env.fire('tariff-discard','click');
  assert.equal(e['tariff-label'].value,'Default');assert.equal(e['tariff-discard'].hidden,true);
  e['tariff-label'].value='Edited again';await env.fire('tariff-form','input');
  await env.fire('tariff-new','click');assert.equal(e['tariff-id'].value,'');assert.equal(e['tariff-label'].value,'');
  assert.ok(env.requests.every(r=>r.method==='GET'));
});
test('unsaved edits block archive and assignment until saved or discarded',async()=>{
  const env=environment(),e=env.elements;await env.settled();await choose(env,'standard');
  e['tariff-label'].value='Draft';e['assignment-park'].value='A';await env.fire('assignment-park','input');
  const before=env.requests.length;await env.fire('tariff-archive','click');await env.fire('assignment-form','submit');
  assert.equal(env.requests.length,before);assert.equal(e['tariff-label'].value,'Draft');
  assert.match(e['admin-status'].textContent,/Save or discard/);
});
test('failed saves retain dirty state, successful saves reset it',async()=>{
  const env=environment(),e=env.elements;await env.settled();await choose(env,'standard');
  e['tariff-label'].value='Updated default';await env.fire('tariff-form','input');
  await env.fire('tariff-form','submit');
  assert.equal(e['tariff-label'].value,'Updated default');assert.equal(e['tariff-discard'].hidden,true);
  e['tariff-label'].value='Retry this draft';await env.fire('tariff-form','input');env.rejectSave();
  await env.fire('tariff-form','submit');
  assert.equal(e['tariff-label'].value,'Retry this draft');assert.equal(e['tariff-discard'].hidden,false);
  assert.match(e['admin-status'].textContent,/Reload before retrying/);
});
test('late tariff details cannot overwrite edits made after a selection request',async()=>{
  const env=environment(),e=env.elements;await env.settled();
  const original=env.context.fetch;let release;
  env.context.fetch=(url,options)=>url==='/api/admin/tariffs/standard'?new Promise(resolve=>release=()=>resolve(original(url,options))):original(url,options);
  const pending=choose(env,'standard');
  e['tariff-label'].value='Typed while loading';await env.fire('tariff-form','input');
  release();await pending;
  assert.equal(e['tariff-label'].value,'Typed while loading');assert.equal(e['tariff-id'].value,'');
  assert.match(e['admin-status'].textContent,/Unsaved tariff changes/);
});
test('browser leave guard only warns for unsaved drafts, and failed reload preserves them',async()=>{
  const env=environment(),e=env.elements;await env.settled();let prevented=0;
  const event=()=>({preventDefault(){prevented++;}});
  env.windowEvents.beforeunload(event());assert.equal(prevented,0);
  e['tariff-label'].value='Draft';await env.fire('tariff-form','input');
  const leave=event();env.windowEvents.beforeunload(leave);assert.equal(prevented,1);assert.equal(leave.returnValue,'');
  env.context.fetch=async()=>({ok:false,status:503,json:async()=>({detail:'Try later'})});
  await env.fire('tariff-reload','click');
  assert.equal(e['tariff-label'].value,'Draft');assert.equal(e['tariff-discard'].hidden,false);
  assert.match(e['admin-status'].textContent,/Try later/);
});
