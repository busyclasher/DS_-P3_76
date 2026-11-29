// Car park management page (carparks.js): editing, paging, version conflicts and access changes.
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.resolve(__dirname,'..');
function environment(role='admin'){
  const html=fs.readFileSync(path.join(root,'app/static/carparks.html'),'utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{
    value:'',checked:false,hidden:id==='park-workspace',disabled:false,innerHTML:'',textContent:'',events:{},
    addEventListener(name,callback){this.events[name]=callback;},reset(){},reportValidity(){return true;}
  }]));
  const records=Array.from({length:32},(_,i)=>({id:'P'+i,address:'Imported park '+i,lat:1.3,lon:103.8,type:'SURFACE CAR PARK',
    short_term:'WHOLE DAY',night_parking:'YES',tariff_id:'standard',active:i<30,reference_locked:false,revision:0,version:'0'.repeat(64)}));
  const requests=[];let confirm=true,conflict=false;
  const rates=[{id:'standard',archived:false,rules:{label:'Standard'}},{id:'old',archived:true,rules:{label:'Old'}}];
  const windowEvents={},documentEvents={},timers=[];
  const context={console,Number,String,JSON,Promise,encodeURIComponent,decodeURIComponent,
    setInterval:(fn,ms)=>{timers.push({fn,ms});},
    document:{hidden:false,addEventListener:(name,fn)=>{documentEvents[name]=fn;},cookie:'parksmart_csrf=csrf',getElementById:id=>{assert.ok(elements[id],`HTML must contain ${id}`);return elements[id];},querySelectorAll:()=>[]},
    window:{confirm:()=>confirm,addEventListener:(name,fn)=>{windowEvents[name]=fn;}},fetch:async(url,options)=>{
      requests.push({url,...options});const body=options.body?JSON.parse(options.body):null;let data,status=200;
      if(url==='/api/account/me')data={username:'operator',role};
      else if(url==='/api/admin/tariffs')data=rates;
      else if(url==='/api/admin/carparks?full=true')data=records;
      else if(options.method==='POST'){
        data={...body,active:true,reference_locked:true,revision:1,version:'1'.repeat(64)};records.push(data);
      }else{
        const record=records.find(r=>url==='/api/admin/carparks/'+r.id||url==='/api/admin/carparks/'+r.id+'/status'||url==='/api/admin/carparks/'+r.id+'/import-protection');
        assert.ok(record,'Expected an existing car park');
        if(options.method==='GET')data=record;
        else if(conflict){status=409;data={detail:'Car park changed since it was loaded. Reload before saving.'};}
        else{
          assert.equal(body.version,record.version);
          if(options.method==='PUT')Object.assign(record,body,{reference_locked:true});
          else if(url.endsWith('/import-protection'))record.reference_locked=body.protected;
          else record.active=body.active;
          record.revision++;record.version=String(record.revision).repeat(64);data=record;
        }
      }
      return{ok:status<400,status,json:async()=>structuredClone(data)};
    }};
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(root,'app/static/carparks.js'),'utf8'),context);
  async function settled(){for(let i=0;i<5;i++)await new Promise(resolve=>setImmediate(resolve));}
  return{elements,requests,records,settled,context,windowEvents,documentEvents,timers,failEdits:()=>{conflict=true;},cancel:()=>{confirm=false;},
    fire:async(id,event,dataset)=>{await elements[id].events[event]({preventDefault(){},target:{closest:()=>dataset?{dataset}:null}});await settled();}};
}

test('admin creates, edits, deactivates and reactivates a car park',async()=>{
  const env=environment(),e=env.elements;await env.settled();
  assert.equal(e['park-workspace'].hidden,false);
  assert.ok(!e['park-tariff'].innerHTML.includes('>old'));
  e['park-id'].value='MANUAL-1';e['park-address'].value='New park';e['park-lat'].value='1.28';e['park-lon'].value='103.83';
  await env.fire('park-form','submit');
  const created=env.requests.find(r=>r.method==='POST');
  assert.equal(created.headers['X-CSRF-Token'],'csrf');assert.equal(created.credentials,'same-origin');
  assert.equal(e['park-id'].readOnly,true);
  e['park-address'].value='<script>Edited</script>';await env.fire('park-form','submit');
  e['park-filter'].value='MANUAL';await env.fire('park-filter','input');
  assert.ok(e['park-list'].innerHTML.includes('&lt;script&gt;Edited&lt;/script&gt;'));
  assert.ok(!e['park-list'].innerHTML.includes('<script>Edited</script>'));
  await env.fire('park-toggle','click');
  assert.equal(env.records.at(-1).active,false);
  assert.equal(e['park-toggle'].textContent,'Reactivate car park');
  assert.ok(e['park-list'].innerHTML.includes('No car parks match'));
  e['park-show-inactive'].checked=true;await env.fire('park-show-inactive','change');
  assert.ok(e['park-list'].innerHTML.includes('Inactive'));
  await env.fire('park-toggle','click');assert.equal(env.records.at(-1).active,true);
  env.cancel();const before=env.requests.filter(r=>r.method==='PATCH').length;
  await env.fire('park-toggle','click');assert.equal(env.requests.filter(r=>r.method==='PATCH').length,before);
});

test('search and pagination keep the reference catalogue manageable',async()=>{
  const env=environment(),e=env.elements;await env.settled();
  assert.equal(e['park-count'].textContent,'30 matching car park(s)');
  assert.equal((e['park-list'].innerHTML.match(/data-park-id/g)||[]).length,25);
  await env.fire('park-next','click');assert.equal(e['park-page'].textContent,'Page 2 of 2');
  assert.equal((e['park-list'].innerHTML.match(/data-park-id/g)||[]).length,5);
  e['park-filter'].value='P31';e['park-show-inactive'].checked=true;await env.fire('park-filter','input');
  assert.equal(e['park-count'].textContent,'1 matching car park(s)');
  assert.ok(e['park-list'].innerHTML.includes('Inactive'));
});

test('an outdated save preserves entered edits and exposes the conflict',async()=>{
  const env=environment(),e=env.elements;await env.settled();
  await env.fire('park-list','click',{parkId:'P0'});e['park-address'].value='Unsaved edits';env.failEdits();
  await env.fire('park-form','submit');
  assert.equal(e['park-address'].value,'Unsaved edits');assert.equal(e['park-fields'].disabled,false);
  assert.ok(e['park-status'].textContent.includes('Reload before saving'));
});

test('ordinary users cannot load management data',async()=>{
  const env=environment('user');await env.settled();
  assert.equal(env.elements['park-workspace'].hidden,true);
  assert.equal(env.requests.length,1);assert.equal(env.elements['park-status'].textContent,'Administrator access required.');
});


test('admin can protect details and resume reference updates without changing other fields',async()=>{
  const env=environment(),e=env.elements;await env.settled();await env.fire('park-list','click',{parkId:'P0'});
  const original={...env.records[0]};assert.equal(e['park-protection'].textContent,'Protect reference details');
  await env.fire('park-protection','click');assert.equal(env.records[0].reference_locked,true);
  const call=env.requests.find(r=>r.url.endsWith('/import-protection'));
  assert.equal(call.method,'PATCH');assert.equal(JSON.parse(call.body).version,original.version);
  assert.equal(call.headers['X-CSRF-Token'],'csrf');assert.equal(e['park-protection'].textContent,'Allow reference updates');
  await env.fire('park-protection','click');assert.equal(env.records[0].reference_locked,false);
  for(const key of ['active','tariff_id','address','lat','lon','type','night_parking','short_term'])assert.equal(env.records[0][key],original[key]);
  assert.match(e['park-status'].textContent,/only when a matching reference import runs/);
});

test('unsaved fields block protection and activation changes until explicitly discarded',async()=>{
  const env=environment(),e=env.elements;await env.settled();await env.fire('park-list','click',{parkId:'P0'});
  e['park-address'].value='Unsaved address';
  await env.fire('park-protection','click');await env.fire('park-toggle','click');
  assert.ok(!env.requests.some(call=>call.method==='PATCH'));assert.equal(e['park-address'].value,'Unsaved address');
  assert.match(e['park-status'].textContent,/discard/);
  await env.fire('park-discard','click');assert.equal(e['park-address'].value,'Imported park 0');
  await env.fire('park-protection','click');assert.equal(env.records[0].reference_locked,true);
});

test('cancelled or conflicted protection changes leave the record intact',async()=>{
  const cancelled=environment();await cancelled.settled();await cancelled.fire('park-list','click',{parkId:'P0'});
  cancelled.cancel();await cancelled.fire('park-protection','click');assert.equal(cancelled.records[0].reference_locked,false);
  assert.ok(!cancelled.requests.some(call=>call.method==='PATCH'));
  const env=environment(),e=env.elements;await env.settled();await env.fire('park-list','click',{parkId:'P0'});
  env.failEdits();await env.fire('park-protection','click');
  assert.equal(env.records[0].reference_locked,false);assert.equal(e['park-address'].value,'Imported park 0');
  assert.equal(e['park-protection'].disabled,false);assert.match(e['park-status'].textContent,/Reload before saving/);
});

test('protection filters combine with active status and search and reset pagination',async()=>{
  const env=environment(),e=env.elements;await env.settled();await env.fire('park-next','click');
  await env.fire('park-list','click',{parkId:'P0'});await env.fire('park-protection','click');
  e['park-protection-filter'].value='protected';await env.fire('park-protection-filter','change');
  assert.equal(e['park-count'].textContent,'1 matching car park(s)');assert.equal(e['park-page'].textContent,'Page 1 of 1');
  e['park-filter'].value='P31';await env.fire('park-filter','input');assert.match(e['park-list'].innerHTML,/No car parks match/);
  e['park-protection-filter'].value='imported';e['park-show-inactive'].checked=true;await env.fire('park-protection-filter','change');
  assert.equal(e['park-count'].textContent,'1 matching car park(s)');assert.match(e['park-list'].innerHTML,/Inactive/);
});


test('metadata-only protection change preserves a legacy unavailable tariff assignment',async()=>{
  const env=environment(),e=env.elements;await env.settled();env.records[0].tariff_id='old';
  await env.fire('park-list','click',{parkId:'P0'});assert.equal(e['park-tariff'].value,'old');
  await env.fire('park-protection','click');assert.equal(env.records[0].reference_locked,true);
  assert.equal(env.records[0].tariff_id,'old');assert.equal(env.records[0].active,true);
});

for(const tariff of ['standard','ura-imported-band','old',null])test(`metadata save preserves the actual ${tariff??'absent'} car assignment`,async()=>{
  const env=environment(),e=env.elements;await env.settled();env.records[0].tariff_id=tariff;
  await env.fire('park-list','click',{parkId:'P0'});
  assert.equal(e['park-tariff'].value,tariff??'');
  assert.equal(e['park-tariff'].required,tariff!==null);
  if(tariff===null)assert.match(e['park-tariff'].innerHTML,/No car tariff \(unchanged\)/);
  if(tariff==='old'||tariff==='ura-imported-band')assert.match(e['park-tariff'].innerHTML,/Current assignment \(unchanged\)/);
  e['park-address'].value='Metadata edit only';await env.fire('park-form','submit');
  const payload=JSON.parse(env.requests.find(call=>call.method==='PUT').body);
  assert.equal(Object.hasOwn(payload,'tariff_id'),false);
  assert.equal(env.records[0].tariff_id,tariff);
  assert.equal(env.records[0].address,'Metadata edit only');
});

test('an explicit tariff change is sent while clearing an existing assignment is blocked',async()=>{
  const env=environment(),e=env.elements;await env.settled();env.records[0].tariff_id='ura-imported-band';
  await env.fire('park-list','click',{parkId:'P0'});
  e['park-tariff'].value='';await env.fire('park-form','submit');
  assert.ok(!env.requests.some(call=>call.method==='PUT'));
  assert.match(e['park-status'].textContent,/Removing a car tariff is not supported/);
  e['park-tariff'].value='standard';await env.fire('park-form','submit');
  assert.equal(JSON.parse(env.requests.find(call=>call.method==='PUT').body).tariff_id,'standard');
  assert.equal(env.records[0].tariff_id,'standard');
  await env.fire('park-new','click');assert.equal(e['park-tariff'].required,true);
});

const response=(status,data)=>({ok:status<400,status,json:async()=>structuredClone(data)});
const returnToPage=async env=>{env.documentEvents.visibilitychange();await env.settled();};
async function privateDraft(env){
  await env.settled();await env.fire('park-list','click',{parkId:'P0'});
  env.elements['park-address'].value='Private draft address';
  env.elements['park-lat'].value='1.32';
  await env.fire('park-form','input');
}
function assertCleared(env){
  const e=env.elements;
  assert.equal(e['park-workspace'].hidden,true);
  for(const id of ['park-identity','park-list','park-tariff','park-provenance','park-count','park-page']){
    assert.equal(e[id].textContent,'');assert.equal(e[id].innerHTML,'');
  }
  for(const id of ['park-id','park-address','park-lat','park-lon','park-type','park-short-term','park-night','park-tariff','park-filter'])assert.equal(e[id].value,'');
  for(const id of ['park-fields','park-new','park-reload','park-toggle','park-protection','park-discard','park-previous','park-next'])assert.equal(e[id].disabled,true);
  for(const id of ['park-toggle','park-protection','park-discard'])assert.equal(e[id].hidden,true);
}

for(const code of [401,403])test(`car-park read ${code} clears records, identity, editor and tariff choices`,async()=>{
  const env=environment();await privateDraft(env);
  env.context.fetch=async()=>({ok:false,status:code,json:async()=>{throw new Error('Not JSON');}});
  await env.fire('park-reload','click');assertCleared(env);
  assert.match(env.elements['park-status'].textContent,code===401?/Session expired/:/Administrator access required/);
  env.context.fetch=async()=>{assert.fail('Locked workspace must not make management requests');};
  for(const [id,event,dataset] of [['park-new','click'],['park-form','submit'],['park-discard','click'],['park-protection','click'],['park-toggle','click'],['park-list','click',{parkId:'P0'}]])await env.fire(id,event,dataset);
  assertCleared(env);
});

test('return-time demotion clears drafts and signing in again opens a clean editor',async()=>{
  const env=environment();await privateDraft(env);const original=env.context.fetch;
  env.context.fetch=async(url,options)=>url==='/api/account/me'?response(200,{username:'operator',role:'user'}):original(url,options);
  await returnToPage(env);assertCleared(env);
  env.context.fetch=original;await returnToPage(env);
  assert.equal(env.elements['park-workspace'].hidden,false);
  assert.equal(env.elements['park-address'].value,'');assert.equal(env.elements['park-id'].value,'');
  assert.equal(env.elements['park-protection'].hidden,true);
});

test('temporary access-check and reload failures retain editor fields, version and catalogue',async()=>{
  const env=environment();await privateDraft(env);const original=env.context.fetch;
  const list=env.elements['park-list'].innerHTML;
  env.context.fetch=async()=>{throw new Error('Temporarily offline');};
  await returnToPage(env);await env.fire('park-reload','click');
  assert.equal(env.elements['park-address'].value,'Private draft address');
  assert.equal(env.elements['park-lat'].value,'1.32');
  assert.equal(env.elements['park-list'].innerHTML,list);
  assert.equal(env.elements['park-workspace'].hidden,false);assert.equal(env.elements['park-fields'].disabled,false);
  assert.match(env.elements['park-status'].textContent,/retained/);
  env.context.fetch=original;await returnToPage(env);
  assert.equal(env.elements['park-address'].value,'Private draft address');
  await env.fire('park-form','submit');
  assert.equal(env.records[0].address,'Private draft address');
  assert.equal(JSON.parse(env.requests.find(r=>r.method==='PUT').body).version,'0'.repeat(64));
});

test('write CSRF rejection preserves an authorised administrator draft after rechecking access',async()=>{
  const env=environment();await privateDraft(env);const original=env.context.fetch;
  env.context.fetch=async(url,options)=>options.method==='PUT'?response(403,{detail:'Invalid CSRF token'}):original(url,options);
  const before=env.requests.filter(r=>r.url==='/api/account/me').length;
  await env.fire('park-form','submit');
  assert.equal(env.requests.filter(r=>r.url==='/api/account/me').length,before+1);
  assert.equal(env.elements['park-address'].value,'Private draft address');
  assert.equal(env.elements['park-workspace'].hidden,false);assert.match(env.elements['park-status'].textContent,/Invalid CSRF token/);
});

test('non-JSON write denial checks identity and clears data after confirmed role loss',async()=>{
  const env=environment();await privateDraft(env);
  env.context.fetch=async(url)=>url==='/api/account/me'?response(200,{username:'operator',role:'user'}):{ok:false,status:403,json:async()=>{throw new Error('Not JSON');}};
  await env.fire('park-form','submit');assertCleared(env);
  assert.match(env.elements['park-status'].textContent,/Administrator access required/);
});

for(const outcome of ['success','failure'])test(`late car-park write ${outcome} cannot restore previous-session data`,async()=>{
  const env=environment();await privateDraft(env);const original=env.context.fetch;let release;
  env.context.fetch=(url,options)=>options.method==='PUT'?new Promise((resolve,reject)=>{release=()=>outcome==='success'?resolve(response(200,env.records[0])):reject(new Error('Old write failed'));}):original(url,options);
  const pending=env.fire('park-form','submit');await env.settled();
  env.context.fetch=async(url,options)=>url==='/api/account/me'?response(401,{detail:'Expired'}):original(url,options);
  await returnToPage(env);assertCleared(env);
  env.context.fetch=original;await returnToPage(env);
  const status=env.elements['park-status'].textContent;
  release();await pending;
  assert.equal(env.elements['park-address'].value,'');assert.equal(env.elements['park-status'].textContent,status);
  assert.equal(env.elements['park-fields'].disabled,false);
});

test('delayed detail responses cannot restore records after access loss',async()=>{
  const env=environment();await env.settled();const original=env.context.fetch;let release;
  env.context.fetch=(url,options)=>url==='/api/admin/carparks/P0'?new Promise(resolve=>{release=()=>resolve(response(200,env.records[0]));}):original(url,options);
  const pending=env.fire('park-list','click',{parkId:'P0'});await env.settled();
  env.context.fetch=async(url,options)=>url==='/api/account/me'?response(403,{detail:'Denied'}):original(url,options);
  await returnToPage(env);assertCleared(env);
  release();await pending;assertCleared(env);
});

test('parallel catalogue loads cannot repopulate a denied workspace',async()=>{
  const env=environment();await privateDraft(env);let release;
  env.context.fetch=(url)=>url==='/api/admin/carparks?full=true'?new Promise(resolve=>{release=()=>resolve(response(200,env.records));}):Promise.resolve(response(401,{detail:'Expired'}));
  await env.fire('park-reload','click');assertCleared(env);
  release();await env.settled();assertCleared(env);
});

for(const action of ['park-form','park-protection','park-toggle'])test(`denial during ${action} post-save refresh retains the access-loss message`,async()=>{
  const env=environment();await env.settled();await env.fire('park-list','click',{parkId:'P0'});
  const original=env.context.fetch;
  env.context.fetch=async(url,options)=>url==='/api/admin/carparks?full=true'?response(401,{detail:'Expired'}):original(url,options);
  await env.fire(action,action==='park-form'?'submit':'click');assertCleared(env);
  assert.match(env.elements['park-status'].textContent,/Session expired/);
});

test('administrator ID changes discard drafts and pending writes even with the same username',async()=>{
  const env=environment();await privateDraft(env);const original=env.context.fetch;let release;
  // Establish an ID for the original session before switching to a different ID.
  env.context.fetch=async(url,options)=>url==='/api/account/me'?response(200,{id:'first-admin',username:'operator',role:'admin'}):original(url,options);
  await returnToPage(env);await env.fire('park-list','click',{parkId:'P0'});
  env.elements['park-address'].value='Old administrator draft';
  env.context.fetch=(url,options)=>options.method==='PUT'?new Promise(resolve=>{release=()=>resolve(response(200,env.records[0]));}):url==='/api/account/me'?Promise.resolve(response(200,{id:'second-admin',username:'operator',role:'admin'})):original(url,options);
  const pending=env.fire('park-form','submit');await env.settled();await returnToPage(env);
  assert.equal(env.elements['park-address'].value,'');
  release();await pending;assert.equal(env.elements['park-address'].value,'');
  assert.equal(env.elements['park-fields'].disabled,false);
});

test('visibility and cached-page checks serialize while hidden-page polling pauses',async()=>{
  const env=environment();await env.settled();const original=env.context.fetch;const before=env.requests.length;
  assert.equal(env.timers[0].ms,60000);env.context.document.hidden=true;
  env.timers[0].fn();env.documentEvents.visibilitychange();await env.settled();assert.equal(env.requests.length,before);
  let checks=0,release;
  env.context.fetch=(url,options)=>url==='/api/account/me'?new Promise(resolve=>{checks++;release=()=>resolve(response(200,{username:'operator',role:'admin'}));}):original(url,options);
  env.context.document.hidden=false;env.documentEvents.visibilitychange();env.timers[0].fn();env.windowEvents.pageshow({persisted:true});
  assert.equal(checks,1);release();await env.settled();
  env.windowEvents.pageshow({persisted:true});assert.equal(checks,2);release();await env.settled();
});

test('editing or discarding the current editor invalidates pending car-park details',async()=>{
  const env=environment();await env.settled();await env.fire('park-list','click',{parkId:'P0'});
  const original=env.context.fetch;let release;
  env.context.fetch=(url,options)=>url==='/api/admin/carparks/P1'?new Promise(resolve=>{release=()=>resolve(response(200,env.records[1]));}):original(url,options);
  const pending=env.fire('park-list','click',{parkId:'P1'});await env.settled();
  env.elements['park-address'].value='Edited while loading';await env.fire('park-form','input');
  release();await pending;assert.equal(env.elements['park-address'].value,'Edited while loading');
  const another=env.fire('park-list','click',{parkId:'P1'});await env.settled();
  await env.fire('park-discard','click');release();await another;
  assert.equal(env.elements['park-id'].value,'P0');assert.equal(env.elements['park-address'].value,'Imported park 0');
});
