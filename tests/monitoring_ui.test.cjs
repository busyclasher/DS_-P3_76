// Ingestion monitoring page (monitoring.js): rendering, failures, access changes and background refresh.
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
function environment(){
  const html=fs.readFileSync('app/static/monitoring.html','utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{hidden:id==='monitor-workspace',textContent:'',innerHTML:'',events:{},addEventListener(name,fn){this.events[name]=fn;}}]));
  const state={role:'admin',userId:'admin-a',failure:0,calls:[],interval:null};
  const data={status:'attention required',checked_at:'2026-10-24T00:00:00Z',reference:{status:'ready',carparks:2000},history:{status:'build required',readings_estimate:60000000,summaries_estimate:0},collector:{status:'failed',last_result:'<script>unsafe</script>',consecutive_failures:2}};
  const documentEvents={},windowEvents={};
  const document={hidden:false,addEventListener:(name,fn)=>{documentEvents[name]=fn;},getElementById:id=>{assert.ok(elements[id],id);return elements[id];}};
  vm.runInNewContext(fs.readFileSync('app/static/monitoring.js','utf8'),{document,window:{addEventListener:(name,fn)=>{windowEvents[name]=fn;}},Date,Number,String,Error,setInterval:(fn,ms)=>{assert.equal(ms,60000);state.interval=fn;},fetch:async(url,options)=>{
    state.calls.push({url,...options});
    const override=state.handler?.(url,options);if(override!==undefined)return override;
    const status=url.endsWith('/me')?200:state.failure||200;
    return {ok:status===200,status,json:async()=>url.endsWith('/me')?{id:state.userId,role:state.role}:data};
  }});
  return {elements,state,document,data,documentEvents,windowEvents};
}
const settle=()=>new Promise(resolve=>setImmediate(resolve));
test('renders estimates, failures, unknown timestamps and escapes values',async()=>{
  const {elements,state}=environment();await settle();
  assert.equal(elements['monitor-workspace'].hidden,false);
  assert.match(elements['monitor-results'].innerHTML,/60,000,000/);
  assert.match(elements['monitor-results'].innerHTML,/Not recorded/);
  assert.match(elements['monitor-results'].innerHTML,/&lt;script&gt;/);
  assert.match(elements['monitor-status'].textContent,/Attention required/);
  assert.ok(state.calls.every(call=>call.cache==='no-store'&&call.credentials==='same-origin'));
});
test('refresh failure labels prior results and later access denial clears them',async()=>{
  const {elements,state}=environment();await settle();
  const previous=elements['monitor-results'].innerHTML;
  state.failure=503;await elements['monitor-refresh'].events.click();
  assert.equal(elements['monitor-results'].innerHTML,previous);
  assert.match(elements['monitor-status'].textContent,/previous check/);
  state.failure=401;await elements['monitor-refresh'].events.click();
  assert.equal(elements['monitor-workspace'].hidden,true);
  assert.equal(elements['monitor-results'].innerHTML,'');
  assert.equal(elements['monitor-attempts'].innerHTML,'');
  assert.match(elements['monitor-status'].textContent,/Sign in/);
});
test('nonadmins cannot see results and background refresh pauses when hidden',async()=>{
  const {elements,state,document}=environment();await settle();
  state.role='user';await elements['monitor-refresh'].events.click();
  assert.equal(elements['monitor-workspace'].hidden,true);
  assert.equal(elements['monitor-results'].innerHTML,'');
  const requests=state.calls.length;document.hidden=true;state.interval();await settle();
  assert.equal(state.calls.length,requests);
  state.role='admin';document.hidden=false;state.interval();await settle();
  assert.equal(elements['monitor-workspace'].hidden,false);
});

test('attempt history renders times, counts, stages and escaped results without exposing IDs',async()=>{
  const {elements,data}=environment();
  data.attempts={status:'ready',limit:25,items:[{id:'private-id',started_at:'2026-10-28T00:00:00Z',
    finished_at:'2026-10-28T00:00:02Z',result:'<script>unsafe</script>',duration_ms:2000,
    validated_rows:5,accepted_rows:null,rejected_rows:0,failure_stage:'write'}]};
  await settle();
  const html=elements['monitor-attempts'].innerHTML;
  assert.match(html,/Most recent 25/);assert.match(html,/2,000 ms/);
  assert.match(html,/Write readings \/ summaries/);assert.match(html,/Unavailable/);
  assert.match(html,/&lt;script&gt;unsafe/);assert.doesNotMatch(html,/<script>|private-id/);
  assert.match(html,/<th scope="col">Validated rows/);assert.match(html,/SGT/);
});
test('empty and unavailable history are independent of the other monitoring panels',async()=>{
  const {elements,data}=environment();data.attempts={status:'ready',limit:25,items:[]};await settle();
  assert.match(elements['monitor-attempts'].innerHTML,/No attempts recorded/);
  assert.match(elements['monitor-results'].innerHTML,/Reference data/);
  data.attempts.status='unavailable';await elements['monitor-refresh'].events.click();
  assert.match(elements['monitor-attempts'].innerHTML,/Attempt history unavailable/);
  assert.match(elements['monitor-results'].innerHTML,/Reference data/);
});
test('attempt table survives transient refresh failures and clears after access loss',async()=>{
  const {elements,state,data}=environment();data.attempts={status:'ready',limit:25,items:[{result:'running'}]};await settle();
  const previous=elements['monitor-attempts'].innerHTML;assert.match(previous,/running/);
  state.failure=503;await elements['monitor-refresh'].events.click();
  assert.equal(elements['monitor-attempts'].innerHTML,previous);
  assert.match(elements['monitor-status'].textContent,/previous check/);
  state.role='user';state.failure=0;await elements['monitor-refresh'].events.click();
  assert.equal(elements['monitor-attempts'].innerHTML,'');
});

test('administrative jobs use readable results, expandable progress and escaped fallback text',async()=>{
  const {elements,data}=environment();
  data.jobs={status:'ready',limit:25,items:[{kind:'backfill',result:'completed_with_gaps',stage:'load_files',
    inserted:12000,unreadable_files:2,files_processed:500,files_total:600,counts_complete:false,summaries_skipped:true},
    {kind:'<img>',result:'<script>unsafe</script>',stage:'unknown',counts_complete:true}]};
  await settle();const html=elements['monitor-jobs'].innerHTML;
  for(const value of ['Historical backfill','Completed with skipped files','Load snapshot files','12,000','Skipped files','Counts and options','Last recorded checkpoint','Summary rebuild skipped: Yes','Final recorded counts','&lt;img&gt;','&lt;script&gt;'])assert.ok(html.includes(value),value);
  assert.match(html,/<th scope="row">Historical backfill/);assert.match(html,/<details><summary>/);
  assert.doesNotMatch(html,/<img>|<script>/);
});
test('job history has empty and unavailable states without hiding collector diagnostics',async()=>{
  const {elements,data}=environment();data.jobs={status:'ready',limit:25,items:[]};await settle();
  assert.match(elements['monitor-jobs'].innerHTML,/No administrative jobs recorded/);
  data.jobs.status='unavailable';await elements['monitor-refresh'].events.click();
  assert.match(elements['monitor-jobs'].innerHTML,/Job history unavailable/);
  assert.match(elements['monitor-results'].innerHTML,/Live collector/);
});
test('job history survives transient failure and is cleared on permission loss',async()=>{
  const {elements,state,data}=environment();data.jobs={status:'ready',limit:25,items:[{kind:'reference',result:'running'}]};await settle();
  const previous=elements['monitor-jobs'].innerHTML;assert.match(previous,/Reference import/);
  state.failure=503;await elements['monitor-refresh'].events.click();
  assert.equal(elements['monitor-jobs'].innerHTML,previous);
  assert.match(elements['monitor-status'].textContent,/previous check/);
  state.failure=403;await elements['monitor-refresh'].events.click();
  assert.equal(elements['monitor-jobs'].innerHTML,'');assert.equal(elements['monitor-workspace'].hidden,true);
});

const response=(status,data)=>({ok:status===200,status,json:async()=>structuredClone(data)});
function deferred(){let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no;});return{promise,resolve,reject};}
function assertCleared(env){
  assert.equal(env.elements['monitor-workspace'].hidden,true);
  for(const id of ['monitor-results','monitor-attempts','monitor-jobs'])assert.equal(env.elements[id].innerHTML,'');
  assert.equal(env.elements['monitor-checked'].textContent,'');
}

for(const code of [401,403])test(`non-JSON return-time monitoring denial ${code} clears all diagnostics`,async()=>{
  const env=environment();await settle();
  env.state.handler=()=>({ok:false,status:code,json:async()=>{throw new Error('Not JSON');}});
  await env.documentEvents.visibilitychange();assertCleared(env);
  assert.match(env.elements['monitor-status'].textContent,code===401?/Sign in/:/Administrator access required/);
  env.state.handler=null;await env.elements['monitor-refresh'].events.click();
  assert.equal(env.elements['monitor-workspace'].hidden,false);
});

test('monitoring return checks coalesce, pause while hidden and run on cache restoration',async()=>{
  const env=environment();await settle();const before=env.state.calls.length;
  env.document.hidden=true;env.state.interval();env.documentEvents.visibilitychange();await settle();
  assert.equal(env.state.calls.length,before);
  const pending=deferred();let checks=0;
  env.state.handler=url=>url.endsWith('/me')?(checks++,pending.promise):undefined;
  env.document.hidden=false;const returning=env.documentEvents.visibilitychange();
  env.windowEvents.pageshow({persisted:true});env.state.interval();assert.equal(checks,1);
  pending.resolve(response(200,{id:'admin-a',role:'admin'}));await returning;
  env.state.handler=null;const after=env.state.calls.length;
  env.windowEvents.pageshow({persisted:false});await settle();assert.equal(env.state.calls.length,after);
  env.windowEvents.pageshow({persisted:true});await settle();assert.equal(env.state.calls.length,after+2);
});

test('return-time demotion overrides an in-flight monitoring response',async()=>{
  const env=environment();await settle();const pending=deferred();
  env.state.handler=url=>url==='/api/admin/monitoring'?pending.promise:undefined;
  const old=env.elements['monitor-refresh'].events.click();await settle();
  env.state.handler=null;env.state.role='user';await env.documentEvents.visibilitychange();assertCleared(env);
  pending.resolve(response(200,env.data));await old;assertCleared(env);
  assert.match(env.elements['monitor-status'].textContent,/Administrator access required/);
});

for(const kind of ['denial','network failure'])test(`late monitoring ${kind} cannot erase current diagnostics`,async()=>{
  const env=environment();await settle();const pending=deferred();
  env.state.handler=url=>url==='/api/admin/monitoring'?pending.promise:undefined;
  const old=env.elements['monitor-refresh'].events.click();await settle();
  env.state.handler=null;await env.documentEvents.visibilitychange();
  const html=env.elements['monitor-results'].innerHTML,status=env.elements['monitor-status'].textContent;
  if(kind==='denial')pending.resolve(response(401,{}));else pending.reject(new Error('Old network failure'));
  await old;assert.equal(env.elements['monitor-workspace'].hidden,false);
  assert.equal(env.elements['monitor-results'].innerHTML,html);assert.equal(env.elements['monitor-status'].textContent,status);
});

test('account changes clear old diagnostics before a failed new-account request',async()=>{
  const env=environment();await settle();env.state.userId='admin-b';env.state.failure=503;
  await env.documentEvents.visibilitychange();assertCleared(env);
  assert.doesNotMatch(env.elements['monitor-status'].textContent,/previous check/);
  env.state.failure=0;await env.elements['monitor-refresh'].events.click();
  assert.equal(env.elements['monitor-workspace'].hidden,false);
});

test('same-account transient identity failure preserves all diagnostics with retained-data wording',async()=>{
  const env=environment();env.data.jobs={status:'ready',limit:25,items:[{kind:'reference',result:'running'}]};
  env.data.attempts={status:'ready',limit:25,items:[{result:'running'}]};await settle();
  const previous=Object.fromEntries(['monitor-results','monitor-attempts','monitor-jobs'].map(id=>[id,env.elements[id].innerHTML]));
  env.state.handler=url=>url.endsWith('/me')?response(503,{}):undefined;
  await env.documentEvents.visibilitychange();
  for(const [id,html] of Object.entries(previous))assert.equal(env.elements[id].innerHTML,html);
  assert.equal(env.elements['monitor-workspace'].hidden,false);assert.match(env.elements['monitor-status'].textContent,/previous check/);
});

test('superseded identity checks and delayed JSON cannot restore stale monitoring panels',async()=>{
  const env=environment();await settle();const identity=deferred();
  env.state.handler=url=>url.endsWith('/me')?identity.promise:undefined;
  const old=env.elements['monitor-refresh'].events.click();await settle();
  env.state.handler=null;await env.documentEvents.visibilitychange();
  identity.resolve(response(200,{id:'admin-a',role:'user'}));await old;
  assert.equal(env.elements['monitor-workspace'].hidden,false);
  const body=deferred();env.state.handler=url=>url==='/api/admin/monitoring'?{ok:true,status:200,json:()=>body.promise}:undefined;
  const reading=env.elements['monitor-refresh'].events.click();await settle();
  env.state.handler=()=>response(401,{});await env.documentEvents.visibilitychange();
  body.resolve(env.data);await reading;assertCleared(env);
});
