const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const settle=()=>new Promise(resolve=>setImmediate(resolve));
function environment(){
  const html=fs.readFileSync('app/static/audit.html','utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{value:'',hidden:['audit-workspace','audit-retry'].includes(id),textContent:'',innerHTML:'',events:{},addEventListener(name,fn){this.events[name]=fn;}}]));
  const state={role:'admin',failure:0,requests:[]};
  vm.runInNewContext(fs.readFileSync('app/static/audit.js','utf8'),{document:{getElementById:id=>{assert.ok(elements[id],id);return elements[id];}},Date,String,JSON,Error,URLSearchParams,fetch:async(url,options)=>{
    state.requests.push({url,...options});const status=url.endsWith('/me')?200:state.failure||200;
    const cursor=new URL('http://local'+url).searchParams.get('before');
    const data=url.endsWith('/me')?{role:state.role}:{items:cursor?[]:[{id:5,occurred_at:'2026-10-24T00:00:00Z',actor_username:'<script>user</script>',entity_type:'carpark',entity_id:'A',action:'edit',before:{address:'Old'},after:{address:'<script>address</script>'}}],next_cursor:cursor?null:5};
    return {ok:status===200,status,json:async()=>status===503?{detail:'Setup required'}:data};
  }});
  return {elements,state};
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
