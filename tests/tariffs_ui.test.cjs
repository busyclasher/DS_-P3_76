// Tariff management page (tariffs.js): creation, archiving, assignment, conflicts and access.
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
  const documentEvents={}, timers=[];
  let rejectSave=false;
  const context = {console, Intl, Date, String, Number, JSON, Promise, encodeURIComponent, decodeURIComponent,
    setInterval:(fn,ms)=>{timers.push({fn,ms});},
    window:{confirm:()=>true,addEventListener:(name,fn)=>{windowEvents[name]=fn;}}, document:{hidden:false,addEventListener:(name,fn)=>{documentEvents[name]=fn;},getElementById:id=>{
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
  return {elements,requests,context,rates,settled,windowEvents,documentEvents,timers,rejectSave:()=>{rejectSave=true;},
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
  assert.match(e['admin-status'].textContent,/Tariff ID is already in use/);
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

const response=(status,data)=>({ok:status<400,status,json:async()=>structuredClone(data)});
const returnToPage=async env=>{env.documentEvents.visibilitychange();await env.settled();};
async function privateDraft(env) {
  await env.settled();await choose(env,'standard');
  env.elements['tariff-label'].value='Private draft';
  env.elements['tariff-notes'].value='Private notes';
  env.elements['assignment-park'].value='A';await env.fire('assignment-park','input');
  await env.fire('tariff-form','input');
}
function assertCleared(env) {
  const e=env.elements;
  assert.equal(e['tariff-workspace'].hidden,true);
  for(const id of ['admin-identity','tariff-list','admin-carparks','assignment-tariff','tariff-verification','tariff-impact','assignment-current']) {
    assert.equal(e[id].textContent,'');
    if(['tariff-list','admin-carparks','assignment-tariff'].includes(id))assert.equal(e[id].innerHTML,'');
  }
  for(const id of ['tariff-id','tariff-label','tariff-standard','tariff-peak','tariff-cap','tariff-source','tariff-notes','assignment-park','assignment-tariff'])assert.equal(e[id].value,'');
  assert.equal(e['tariff-fields'].disabled,true);assert.equal(e['assignment-fields'].disabled,true);
  assert.equal(e['tariff-discard'].hidden,true);
  env.windowEvents.beforeunload({preventDefault(){assert.fail('Cleared drafts must not warn on leaving');}});
}

for(const code of [401,403])test(`tariff read ${code} clears identity, records, draft and assignment choices`,async()=>{
  const env=environment();await privateDraft(env);
  env.context.window.confirm=()=>true;
  env.context.fetch=async()=>({ok:false,status:code,json:async()=>{throw new Error('Not JSON');}});
  await env.fire('tariff-reload','click');assertCleared(env);
  assert.match(env.elements['admin-status'].textContent,code===401?/Session expired/:/Administrator access required/);
  const before=env.requests.length;
  await env.fire('tariff-new','click');await env.fire('tariff-form','submit');await env.fire('assignment-form','submit');
  assert.equal(env.requests.length,before);assertCleared(env);
});

test('return-time demotion clears private data and a subsequent admin session loads a clean editor',async()=>{
  const env=environment();await privateDraft(env);const original=env.context.fetch;
  env.context.fetch=async(url,options)=>url==='/api/account/me'?response(200,{id:'different',username:'ordinary',role:'user'}):original(url,options);
  await returnToPage(env);assertCleared(env);
  env.context.fetch=original;await returnToPage(env);
  assert.equal(env.elements['tariff-workspace'].hidden,false);
  assert.equal(env.elements['tariff-label'].value,'');assert.equal(env.elements['assignment-park'].value,'');
  assert.match(env.elements['admin-identity'].textContent,/operator/);
});

test('transient access-check and reload failures preserve drafts and identify retained data',async()=>{
  const env=environment();await privateDraft(env);const original=env.context.fetch;
  env.context.fetch=async()=>{throw new Error('Temporarily offline');};
  await returnToPage(env);
  assert.equal(env.elements['tariff-workspace'].hidden,false);
  assert.equal(env.elements['tariff-label'].value,'Private draft');
  assert.equal(env.elements['assignment-park'].value,'A');
  assert.match(env.elements['admin-status'].textContent,/retained/);
  await env.fire('tariff-reload','click');
  assert.equal(env.elements['tariff-notes'].value,'Private notes');
  assert.equal(env.elements['tariff-discard'].hidden,false);
  env.context.fetch=original;await returnToPage(env);
  assert.equal(env.elements['tariff-label'].value,'Private draft');
});

test('write CSRF denial rechecks access and retains an authorised administrator draft',async()=>{
  const env=environment();await privateDraft(env);const original=env.context.fetch;
  env.context.fetch=async(url,options)=>options.method==='PUT'?response(403,{detail:'Invalid CSRF token'}):original(url,options);
  const before=env.requests.filter(r=>r.url==='/api/account/me').length;
  await env.fire('tariff-form','submit');
  assert.equal(env.requests.filter(r=>r.url==='/api/account/me').length,before+1);
  assert.equal(env.elements['tariff-label'].value,'Private draft');
  assert.equal(env.elements['tariff-workspace'].hidden,false);
  assert.match(env.elements['admin-status'].textContent,/Invalid CSRF token/);
});

test('write permission denial clears the workspace after a confirmed role change',async()=>{
  const env=environment();await privateDraft(env);
  env.context.fetch=async(url,options)=>url==='/api/account/me'?response(200,{username:'operator',role:'user'}):response(403,{detail:'Administrator access required'});
  await env.fire('tariff-form','submit');assertCleared(env);
  assert.match(env.elements['admin-status'].textContent,/Administrator access required/);
});

test('a non-JSON rejected write still checks for administrator access loss',async()=>{
  const env=environment();await privateDraft(env);
  env.context.fetch=async(url)=>url==='/api/account/me'?response(200,{username:'operator',role:'user'}):
    {ok:false,status:403,json:async()=>{throw new Error('Not JSON');}};
  await env.fire('tariff-form','submit');assertCleared(env);
  assert.match(env.elements['admin-status'].textContent,/Administrator access required/);
});

for(const outcome of ['success','failure'])test(`late write ${outcome} cannot restore a prior administrator workspace`,async()=>{
  const env=environment();await privateDraft(env);const original=env.context.fetch;let release;
  env.context.fetch=(url,options)=>options.method==='PUT'?new Promise((resolve,reject)=>{release=()=>outcome==='success'?resolve(response(200,env.rates[0])):reject(new Error('Old request failed'));}):original(url,options);
  const pending=env.fire('tariff-form','submit');await env.settled();
  env.context.fetch=async(url,options)=>url==='/api/account/me'?response(401,{detail:'Expired'}):original(url,options);
  await returnToPage(env);assertCleared(env);
  env.context.fetch=original;await returnToPage(env);
  const status=env.elements['admin-status'].textContent;
  release();await pending;
  assert.equal(env.elements['tariff-label'].value,'');
  assert.equal(env.elements['admin-status'].textContent,status);
  assert.equal(env.elements['tariff-fields'].disabled,false);
});

test('late detail and parallel list reads cannot repopulate the workspace after denial',async()=>{
  const env=environment();await env.settled();const original=env.context.fetch;let release;
  env.context.fetch=(url,options)=>url==='/api/admin/tariffs/standard'?new Promise(resolve=>{release=()=>resolve(response(200,env.rates[0]));}):original(url,options);
  const detail=choose(env,'standard');await env.settled();
  env.context.fetch=async(url,options)=>url==='/api/admin/carparks'?response(403,{detail:'Denied'}):original(url,options);
  await env.fire('tariff-reload','click');assertCleared(env);
  release();await detail;assertCleared(env);
});

test('denial in post-save refresh is not overwritten by a saved-but-refresh-failed message',async()=>{
  const env=environment();await privateDraft(env);const original=env.context.fetch;
  env.context.fetch=async(url,options)=>url==='/api/admin/tariffs'&&options.method==='GET'?response(401,{detail:'Expired'}):original(url,options);
  await env.fire('tariff-form','submit');assertCleared(env);
  assert.match(env.elements['admin-status'].textContent,/Session expired/);
});

test('account switches discard previous drafts and pending writes before loading the new administrator',async()=>{
  const env=environment();await privateDraft(env);const original=env.context.fetch;let release;
  env.context.fetch=(url,options)=>options.method==='PUT'?new Promise(resolve=>{release=()=>resolve(response(200,env.rates[0]));}):url==='/api/account/me'?Promise.resolve(response(200,{username:'new-admin',role:'admin'})):original(url,options);
  const write=env.fire('tariff-form','submit');await env.settled();await returnToPage(env);
  assert.match(env.elements['admin-identity'].textContent,/new-admin/);
  assert.equal(env.elements['tariff-label'].value,'');
  release();await write;
  assert.equal(env.elements['tariff-label'].value,'');assert.match(env.elements['admin-identity'].textContent,/new-admin/);
});

test('access checks pause when hidden, serialize events and revalidate restored pages',async()=>{
  const env=environment();await env.settled();const original=env.context.fetch;
  assert.equal(env.timers[0].ms,60000);const before=env.requests.length;
  env.context.document.hidden=true;env.timers[0].fn();env.documentEvents.visibilitychange();await env.settled();
  assert.equal(env.requests.length,before);
  let release, checks=0;
  env.context.fetch=(url,options)=>url==='/api/account/me'?new Promise(resolve=>{checks++;release=()=>resolve(response(200,{username:'operator',role:'admin'}));}):original(url,options);
  env.context.document.hidden=false;
  env.documentEvents.visibilitychange();env.timers[0].fn();env.windowEvents.pageshow({persisted:true});
  assert.equal(checks,1);release();await env.settled();
  env.windowEvents.pageshow({persisted:true});assert.equal(checks,2);release();await env.settled();
});
