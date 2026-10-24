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
  return {elements,state,document};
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
