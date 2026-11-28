// Account deletion dialog (account-delete.js): confirmation, failed passwords and late responses.
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const settle=()=>new Promise(resolve=>setImmediate(resolve));
function environment(){
  const html=fs.readFileSync('app/static/index.html','utf8');
  const ids=['account-delete-details','account-delete-form','account-delete-fields','account-delete-username','account-delete-password','account-dialog','account-status'];
  const elements=Object.fromEntries(ids.map(id=>{assert.ok(html.includes(`id="${id}"`));return [id,{value:'',open:false,disabled:false,textContent:'',events:{},addEventListener(name,fn){this.events[name]=fn;},reportValidity(){return true;},reset(){elements['account-delete-password'].value='';elements['account-delete-username'].value='';}}];}));
  const state={requests:[],fail:false,wait:null,cleanups:[]};
  const context={window:{},accountWrites:0,accountUser:{id:'a',username:'alice'},registering:false,latestParkingSearch:{destination:'Saved location'},$:id=>elements[id],
    renderAccount(){state.cleanups.push(context.accountUser);context.window.accountDeletion.accountChanged(context.accountUser);},
    accountRequest:async(url,method,payload)=>{state.requests.push({url,method,payload});if(state.wait)await state.wait;if(state.fail)throw new Error('Password could not be confirmed');return null;}};
  vm.runInNewContext(fs.readFileSync('app/static/account-delete.js','utf8'),context);
  function submit(){elements['account-delete-username'].value='alice';elements['account-delete-password'].value='correct password';return elements['account-delete-form'].events.submit({preventDefault(){}});}
  return {elements,state,context,submit};
}
test('confirmed deletion uses authenticated endpoint and shared account cleanup',async()=>{
  const {elements,state,context,submit}=environment();await submit();
  assert.equal(state.requests.length,1);assert.equal(state.requests[0].url,'/api/account/me');assert.equal(state.requests[0].method,'DELETE');
  assert.equal(state.requests[0].payload.confirmation,'alice');assert.equal(context.accountUser,null);
  assert.equal(context.latestParkingSearch,null);assert.equal(state.cleanups.length,1);
  assert.equal(elements['account-delete-password'].value,'');assert.equal(elements['account-delete-username'].value,'');
  assert.equal(elements['account-delete-fields'].disabled,true);
  assert.match(elements['account-status'].textContent,/Account deleted/);
});
test('username confirmation blocks submission and failed password preserves account',async()=>{
  const {elements,state,context,submit}=environment();
  elements['account-delete-username'].value='someone';elements['account-delete-form'].events.submit({preventDefault(){}});await settle();
  assert.equal(state.requests.length,0);state.fail=true;await submit();
  assert.equal(context.accountUser.id,'a');assert.equal(elements['account-delete-password'].value,'');
  assert.equal(elements['account-delete-fields'].disabled,false);assert.match(elements['account-status'].textContent,/Password/);
});
test('duplicate submit is ignored and late response cannot clear a different account',async()=>{
  const {elements,state,context,submit}=environment();let resolve;state.wait=new Promise(done=>resolve=done);
  const pending=submit();await submit();assert.equal(state.requests.length,1);
  context.accountUser={id:'b',username:'bob'};context.window.accountDeletion.accountChanged(context.accountUser);
  resolve();await pending;
  assert.equal(context.accountUser.id,'b');assert.equal(state.cleanups.length,0);
  elements['account-delete-password'].value='secret';elements['account-dialog'].events.close();
  assert.equal(elements['account-delete-password'].value,'');
});

test('deletion waits for existing account writes to finish',async()=>{
  const {state,context,submit,elements}=environment();context.accountWrites=1;await submit();
  assert.equal(state.requests.length,0);assert.match(elements['account-status'].textContent,/Wait/);
  context.accountWrites=0;await submit();assert.equal(state.requests.length,1);
});
