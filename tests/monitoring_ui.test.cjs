const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
function environment(){
  const html=fs.readFileSync('app/static/monitoring.html','utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{hidden:id==='monitor-workspace',textContent:'',innerHTML:'',events:{},addEventListener(name,fn){this.events[name]=fn;}}]));
  const state={role:'admin',failure:0,calls:[],interval:null};
  const data={status:'attention required',checked_at:'2026-10-24T00:00:00Z',reference:{status:'ready',carparks:2000},history:{status:'build required',readings_estimate:60000000,summaries_estimate:0},collector:{status:'failed',last_result:'<script>unsafe</script>',consecutive_failures:2}};
  const document={hidden:false,getElementById:id=>{assert.ok(elements[id],id);return elements[id];}};
  vm.runInNewContext(fs.readFileSync('app/static/monitoring.js','utf8'),{document,Date,Number,String,Error,setInterval:(fn,ms)=>{assert.equal(ms,60000);state.interval=fn;},fetch:async(url,options)=>{
    state.calls.push({url,...options});
    const status=url.endsWith('/me')?200:state.failure||200;
    return {ok:status===200,status,json:async()=>url.endsWith('/me')?{role:state.role}:data};
  }});
  return {elements,state,document,data};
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
