// Administrator workspace page (admin.js): sign-in, role checks, escaped module links and sign-out.
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const settle=()=>new Promise(resolve=>setImmediate(resolve));
function environment(role=null){
  const html=fs.readFileSync('app/static/admin.html','utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{value:'',innerHTML:'',textContent:'',hidden:['workspace-login','workspace-private','workspace-logout'].includes(id),disabled:false,events:{},addEventListener(name,fn){this.events[name]=fn;},replaceChildren(){this.innerHTML='';},reportValidity(){return true;},reset(){elements['workspace-username'].value='';elements['workspace-password'].value='';}}]));
  const state={role,requests:[],interval:null,events:{},windowEvents:{},failure:false,wait:null};
  const document={hidden:false,cookie:'parksmart_csrf=csrf',getElementById:id=>{assert.ok(elements[id],id);return elements[id];},addEventListener(name,fn){state.events[name]=fn;}};
  const modules=[{id:'carparks',title:'Car parks',description:'<script>unsafe</script>',note:'View only until audit setup.',available:true},
    {id:'tariffs',title:'Tariffs',description:'Rates',note:'Setup required.',available:false},
    {id:'monitoring',title:'Data monitoring',description:'Status',note:'Ready',available:true},
    {id:'history',title:'Change history',description:'Changes',note:'Ready',available:true},
    {id:'https://malicious.example',title:'Unsafe URL',available:true}];
  vm.runInNewContext(fs.readFileSync('app/static/admin.js','utf8'),{document,Date,String,JSON,Error,decodeURIComponent,
    window:{addEventListener(name,fn){state.windowEvents[name]=fn;}},setInterval:(fn,ms)=>{assert.equal(ms,60000);state.interval=fn;},
    fetch:async(url,options)=>{
      state.requests.push({url,...options});let status=200,data;
      if(state.wait)await state.wait;
      if(url==='/api/account/login'){
        const body=JSON.parse(options.body);
        if(body.password==='wrong'){status=401;data={detail:'Invalid username or password'};}
        else{state.role=body.username==='operator'?'admin':'user';data={role:state.role};}
      }else if(url==='/api/account/logout'){
        assert.equal(options.headers['X-CSRF-Token'],'csrf');state.role=null;status=204;
      }else if(url==='/api/account/me'){
        if(state.role)data={id:'a',username:'<operator>',display_name:'Operator',role:state.role};
        else{status=401;data={detail:'Sign in to continue'};}
      }else if(url==='/api/admin/overview'){
        if(state.failure){status=503;data={detail:'Service unavailable'};}
        else data={checked_at:'2026-10-26T00:00:00Z',user:{username:'<operator>',display_name:'Operator',role:state.role},modules};
      }else throw new Error(url);
      return {ok:status<400,status,json:async()=>data};
    }});
  return {elements,state,document};
}
test('signed-out users can sign in directly and see escaped setup-aware feature links',async()=>{
  const {elements:e,state}=environment();await settle();assert.equal(e['workspace-login'].hidden,false);
  e['workspace-username'].value='operator';e['workspace-password'].value='correct-password';
  e['workspace-login-form'].events.submit({preventDefault(){}});await settle();
  assert.equal(e['workspace-private'].hidden,false);assert.equal(e['workspace-login'].hidden,true);
  assert.equal(e['workspace-password'].value,'');assert.match(e['workspace-modules'].innerHTML,/&lt;script&gt;unsafe/);
  assert.match(e['workspace-modules'].innerHTML,/href="\/admin\/carparks"/);
  assert.doesNotMatch(e['workspace-modules'].innerHTML,/href="\/admin\/tariffs"/);
  assert.doesNotMatch(e['workspace-modules'].innerHTML,/malicious/);
  assert.match(e['workspace-identity'].textContent,/<operator>/); // Identity is text, not HTML.
  assert.ok(state.requests.every(call=>call.cache==='no-store'&&call.credentials==='same-origin'));
});
test('ordinary accounts and incorrect passwords cannot expose the workspace',async()=>{
  const {elements:e,state}=environment('user');await settle();
  assert.equal(e['workspace-private'].hidden,true);assert.match(e['workspace-status'].textContent,/does not have/);
  assert.ok(!state.requests.some(call=>call.url==='/api/admin/overview'));
  e['workspace-username'].value='operator';e['workspace-password'].value='wrong';
  e['workspace-login-form'].events.submit({preventDefault(){}});await settle();
  assert.equal(e['workspace-password'].value,'');assert.equal(e['workspace-modules'].innerHTML,'');
  assert.match(e['workspace-status'].textContent,/Invalid username or password/);
});
test('sign-out revokes the session and clears private workspace content',async()=>{
  const {elements:e,state}=environment('admin');await settle();await e['workspace-logout'].events.click();
  assert.equal(state.role,null);assert.equal(e['workspace-private'].hidden,true);
  assert.equal(e['workspace-modules'].innerHTML,'');assert.equal(e['workspace-identity'].textContent,'');
  assert.equal(e['workspace-login'].hidden,false);
});
test('expiry, demotion and transient verification failures clear prior private content',async()=>{
  const {elements:e,state}=environment('admin');await settle();
  state.failure=true;await e['workspace-refresh'].events.click();assert.equal(e['workspace-modules'].innerHTML,'');
  assert.match(e['workspace-status'].textContent,/unavailable/);
  state.failure=false;await e['workspace-refresh'].events.click();assert.equal(e['workspace-private'].hidden,false);
  state.role='user';await e['workspace-refresh'].events.click();assert.equal(e['workspace-private'].hidden,true);
  state.role=null;await e['workspace-refresh'].events.click();assert.equal(e['workspace-identity'].textContent,'');
});
test('access checks pause in hidden pages, resume on return and serialize requests',async()=>{
  const {elements:e,state,document}=environment('admin');await settle();
  const before=state.requests.length;document.hidden=true;state.interval();await settle();assert.equal(state.requests.length,before);
  document.hidden=false;state.events.visibilitychange();await settle();assert.ok(state.requests.length>before);
  let resolve;state.wait=new Promise(done=>resolve=done);
  const pending=e['workspace-refresh'].events.click();const count=state.requests.length;
  state.interval();e['workspace-refresh'].events.click();assert.equal(state.requests.length,count);
  state.wait=null;resolve();await pending;assert.equal(e['workspace-refresh'].disabled,false);
  state.role=null;state.windowEvents.pageshow({persisted:true});await settle();assert.equal(e['workspace-private'].hidden,true);
});
