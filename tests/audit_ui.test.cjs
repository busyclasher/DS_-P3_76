// Change history page (audit.js): escaped events, filters, paging, retries and access changes.
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const settle=()=>new Promise(resolve=>setImmediate(resolve));
function environment(){
  const html=fs.readFileSync('app/static/audit.html','utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{value:'',hidden:['audit-workspace','audit-retry'].includes(id),textContent:'',innerHTML:'',events:{},addEventListener(name,fn){this.events[name]=fn;}}]));
  const state={role:'admin',userId:'admin-a',failure:0,requests:[],interval:null};
  const documentEvents={},windowEvents={};
  const document={hidden:false,addEventListener:(name,fn)=>{documentEvents[name]=fn;},getElementById:id=>{assert.ok(elements[id],id);return elements[id];}};
  vm.runInNewContext(fs.readFileSync('app/static/audit.js','utf8'),{document,window:{addEventListener:(name,fn)=>{windowEvents[name]=fn;}},setInterval:(fn,ms)=>{assert.equal(ms,60000);state.interval=fn;},Date,String,JSON,Error,URLSearchParams,fetch:async(url,options)=>{
    state.requests.push({url,...options});
    const override=state.handler?.(url,options);if(override!==undefined)return override;
    const status=url.endsWith('/me')?200:state.failure||200;
    const cursor=new URL('http://local'+url).searchParams.get('before');
    const data=url.endsWith('/me')?{id:state.userId,role:state.role}:{items:cursor?[]:[{id:5,occurred_at:'2026-10-24T00:00:00Z',actor_username:'<script>user</script>',entity_type:'carpark',entity_id:'A',action:'edit',before:{address:'Old'},after:{address:'<script>address</script>'}}],next_cursor:cursor?null:5};
    return {ok:status===200,status,json:async()=>status===503?{detail:'Setup required'}:data};
  }});
  return {elements,state,document,documentEvents,windowEvents};
}
test('renders escaped administrator and snapshot values, filters, and navigates pages',async()=>{
  const {elements,state}=environment();await settle();
  assert.match(elements['audit-list'].innerHTML,/&lt;script&gt;user/);
  assert.match(elements['audit-list'].innerHTML,/&lt;script&gt;address/);
  assert.match(elements['audit-list'].innerHTML,/Changed fields: address/);
  assert.equal(elements['audit-workspace'].hidden,false);
  await elements['audit-next'].events.click();await settle();
  assert.match(state.requests.at(-1).url,/before=5/);
  assert.match(elements['audit-list'].innerHTML,/No change events/);
  assert.equal(elements['audit-next'].disabled,true);
  await elements['audit-previous'].events.click();await settle();
  assert.doesNotMatch(state.requests.at(-1).url,/before=/);
  elements['audit-id'].value='A';elements['audit-actor'].value='operator';
  elements['audit-filter'].events.submit({preventDefault(){}});await settle();
  assert.match(state.requests.at(-1).url,/entity_id=A&actor=operator/);
  assert.ok(state.requests.every(call=>call.cache==='no-store'));
});
test('failed page request retains successful cursor and permits retry',async()=>{
  const {elements,state}=environment();await settle();const original=elements['audit-list'].innerHTML;
  state.failure=503;elements['audit-next'].events.click();await settle();
  assert.equal(elements['audit-list'].innerHTML,original);
  assert.match(elements['audit-status'].textContent,/previous successful request/);
  assert.equal(elements['audit-previous'].disabled,true);
  state.failure=0;elements['audit-next'].events.click();await settle();
  assert.equal(elements['audit-next'].disabled,true);
});
test('expired session and ordinary role clear private history',async()=>{
  const {elements,state}=environment();await settle();
  state.failure=401;elements['audit-retry'].events.click();await settle();
  assert.equal(elements['audit-workspace'].hidden,true);assert.equal(elements['audit-list'].innerHTML,'');
  state.failure=0;state.role='user';elements['audit-retry'].events.click();await settle();
  assert.match(elements['audit-status'].textContent,/Administrator access required/);
  assert.equal(elements['audit-list'].innerHTML,'');
  state.role='admin';elements['audit-retry'].events.click();await settle();
  assert.equal(elements['audit-workspace'].hidden,false);
});

const response=(status,data)=>({ok:status===200,status,json:async()=>structuredClone(data)});
function deferred(){let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no;});return{promise,resolve,reject};}
async function filteredPage(env){
  await settle();env.elements['audit-id'].value='PRIVATE-ID';env.elements['audit-actor'].value='old-admin';
  env.elements['audit-filter'].events.submit({preventDefault(){}});await settle();
  await env.elements['audit-next'].events.click();await settle();
}
function assertCleared(env){
  assert.equal(env.elements['audit-workspace'].hidden,true);
  assert.equal(env.elements['audit-list'].innerHTML,'');assert.equal(env.elements['audit-page'].textContent,'');
  for(const id of ['audit-entity','audit-id','audit-actor','audit-action'])assert.equal(env.elements[id].value,'');
  assert.equal(env.elements['audit-next'].disabled,true);assert.equal(env.elements['audit-previous'].disabled,true);
}

for(const code of [401,403])test(`non-JSON history denial ${code} clears filters and pagination before recovery`,async()=>{
  const env=environment();await filteredPage(env);
  env.state.handler=()=>({ok:false,status:code,json:async()=>{throw new Error('Not JSON');}});
  await env.documentEvents.visibilitychange();assertCleared(env);
  assert.match(env.elements['audit-status'].textContent,code===401?/Sign in/:/Administrator access required/);
  env.state.handler=null;await env.elements['audit-retry'].events.click();
  const url=env.state.requests.at(-1).url;
  assert.doesNotMatch(url,/before=|entity_id=|actor=/);assert.equal(env.elements['audit-page'].textContent,'Page 1');
});

test('same-account periodic refresh preserves applied filters, cursor and unsubmitted field edits',async()=>{
  const env=environment();await filteredPage(env);
  const before=env.state.requests.length,html=env.elements['audit-list'].innerHTML;
  env.elements['audit-id'].value='Unsubmitted edit';env.state.interval();await settle();
  assert.equal(env.state.requests.length,before+1);assert.equal(env.state.requests.at(-1).url,'/api/account/me');
  assert.equal(env.elements['audit-list'].innerHTML,html);
  await env.elements['audit-retry'].events.click();
  const url=env.state.requests.at(-1).url;
  assert.match(url,/entity_id=PRIVATE-ID/);assert.match(url,/actor=old-admin/);assert.match(url,/before=5/);
  assert.equal(env.elements['audit-id'].value,'Unsubmitted edit');assert.equal(env.elements['audit-page'].textContent,'Page 2');
  env.state.handler=url=>url.endsWith('/me')?response(503,{detail:'Temporarily offline'}):undefined;
  const previous=env.elements['audit-list'].innerHTML;
  await env.documentEvents.visibilitychange();
  assert.equal(env.elements['audit-list'].innerHTML,previous);assert.equal(env.elements['audit-page'].textContent,'Page 2');
  assert.equal(env.elements['audit-id'].value,'Unsubmitted edit');assert.match(env.elements['audit-status'].textContent,/previous successful request/);
});

test('return checks coalesce, hidden-page polling pauses and cache restoration revalidates',async()=>{
  const env=environment();await settle();const before=env.state.requests.length;
  env.document.hidden=true;env.state.interval();env.documentEvents.visibilitychange();await settle();
  assert.equal(env.state.requests.length,before);
  const pending=deferred();let checks=0;
  env.state.handler=url=>url.endsWith('/me')?(checks++,pending.promise):undefined;
  env.document.hidden=false;const returning=env.documentEvents.visibilitychange();
  env.windowEvents.pageshow({persisted:true});env.state.interval();
  assert.equal(checks,1);pending.resolve(response(200,{id:'admin-a',role:'admin'}));await returning;
  env.state.handler=null;const after=env.state.requests.length;
  env.windowEvents.pageshow({persisted:false});await settle();assert.equal(env.state.requests.length,after);
  env.windowEvents.pageshow({persisted:true});await settle();assert.equal(env.state.requests.length,after+1);
});

test('late history success cannot undo return-time access denial',async()=>{
  const env=environment();await settle();const pending=deferred();
  env.state.handler=url=>url.startsWith('/api/admin/events')?pending.promise:undefined;
  const old=env.elements['audit-next'].events.click();await settle();
  env.state.handler=()=>response(401,{detail:'Expired'});
  await env.documentEvents.visibilitychange();assertCleared(env);
  const status=env.elements['audit-status'].textContent;
  pending.resolve(response(200,{items:[],next_cursor:99}));await old;
  assertCleared(env);assert.equal(env.elements['audit-status'].textContent,status);
});

for(const kind of ['denial','network failure'])test(`late history ${kind} cannot overwrite a successful return-time refresh`,async()=>{
  const env=environment();await settle();const pending=deferred();
  env.state.handler=url=>url.startsWith('/api/admin/events')?pending.promise:undefined;
  const old=env.elements['audit-next'].events.click();await settle();
  env.state.handler=null;await env.documentEvents.visibilitychange();
  const html=env.elements['audit-list'].innerHTML,status=env.elements['audit-status'].textContent;
  if(kind==='denial')pending.resolve(response(403,{detail:'Old denial'}));else pending.reject(new Error('Old network failure'));
  await old;assert.equal(env.elements['audit-workspace'].hidden,false);
  assert.equal(env.elements['audit-list'].innerHTML,html);assert.equal(env.elements['audit-status'].textContent,status);
});

test('administrator changes clear old filters and cursor even if the new history request fails',async()=>{
  const env=environment();await filteredPage(env);env.state.userId='admin-b';env.state.failure=503;
  await env.documentEvents.visibilitychange();assertCleared(env);
  assert.doesNotMatch(env.state.requests.at(-1).url,/before=|entity_id=|actor=/);
  assert.doesNotMatch(env.elements['audit-status'].textContent,/previous successful request/);
  env.state.failure=0;await env.elements['audit-retry'].events.click();
  assert.equal(env.elements['audit-page'].textContent,'Page 1');
});

test('superseded identity checks and delayed JSON bodies cannot restore old history',async()=>{
  const env=environment();await settle();const identity=deferred();
  env.state.handler=url=>url.endsWith('/me')?identity.promise:undefined;
  const old=env.elements['audit-next'].events.click();await settle();
  env.state.handler=null;await env.documentEvents.visibilitychange();
  identity.resolve(response(200,{id:'admin-a',role:'user'}));await old;
  assert.equal(env.elements['audit-workspace'].hidden,false);
  const body=deferred();env.state.handler=url=>url.startsWith('/api/admin/events')?{ok:true,status:200,json:()=>body.promise}:undefined;
  const reading=env.elements['audit-next'].events.click();await settle();
  env.state.handler=()=>response(401,{});await env.documentEvents.visibilitychange();
  body.resolve({items:[],next_cursor:99});await reading;assertCleared(env);
});

test('background access checks leave filters enabled and yield to an explicit filter request',async()=>{
  const env=environment();await settle();const pending=deferred();let checks=0;
  env.state.handler=url=>url.endsWith('/me')?(checks++,pending.promise):undefined;
  env.documentEvents.visibilitychange();env.state.interval();assert.equal(checks,1);
  assert.equal(env.elements['audit-fields'].disabled,false);
  env.state.handler=null;env.elements['audit-id'].value='NEW-FILTER';
  env.elements['audit-filter'].events.submit({preventDefault(){}});await settle();
  const html=env.elements['audit-list'].innerHTML,status=env.elements['audit-status'].textContent;
  assert.match(env.state.requests.at(-1).url,/entity_id=NEW-FILTER/);
  const before=env.state.requests.length;
  await env.documentEvents.visibilitychange();assert.equal(env.state.requests.length,before+1);
  pending.resolve(response(401,{}));await settle();
  assert.equal(env.elements['audit-workspace'].hidden,false);
  assert.equal(env.elements['audit-list'].innerHTML,html);assert.equal(env.elements['audit-status'].textContent,status);
});
