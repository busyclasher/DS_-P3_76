// Parking plans (plans.js): saving, editing, running, expired arrivals and failures.
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const root=path.resolve(__dirname,'..'),ID='11111111-1111-4111-8111-111111111111';
function environment(){
  const html=fs.readFileSync(path.join(root,'app/static/index.html'),'utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{
    value:'',innerHTML:'',textContent:'',hidden:false,disabled:false,open:false,options:[],events:{},
    addEventListener(name,callback){(this.events[name]??=[]).push(callback);},reset(){},reportValidity(){return true;},
    replaceChildren(){this.innerHTML='';},showModal(){this.open=true;},close(){this.open=false;},focus(){this.focused=true;},append(option){this.options.push(option);}
  }]));
  for(const[id,value]of[['duration','120'],['radius','1500'],['preference','balanced'],['history-days','30']]){elements[id].value=value;elements[id].options=[{value}];}
  const calls=[],searches=[];let rows=[],confirm=true,failure=null,deferred=null;
  const context={console,Date,Number,String,Array,Intl,Promise,URLSearchParams,encodeURIComponent,
    accountUser:{id:'alice'},latestDestination:null,latestParkingSearch:null,searchId:0,currentReadings:new Map(),
    $:id=>{assert.ok(elements[id],`HTML must contain ${id}`);return elements[id];},
    sgInput:date=>new Date(date.getTime()+8*3600000).toISOString().slice(0,16),historyTime:value=>String(value),
    esc:value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
    window:{confirm:()=>confirm},document:{querySelectorAll:()=>[],createElement:()=>({value:'',textContent:''})},showMode:()=>{},
    accountRequest:async(url,method='GET',body)=>{
      calls.push({url,method,body});if(failure){const error=failure;failure=null;throw new Error(error);}
      if(method==='GET'){if(deferred){const pending=deferred;deferred=null;return pending;}return structuredClone(rows);}
      if(method==='POST'){const saved={id:rows.some(row=>row.id===ID)?'new-id-'+rows.length:ID,...body,revision:1};rows.push(saved);return structuredClone(saved);}
      const record=rows.find(row=>url.startsWith('/api/plans/'+row.id));assert.ok(record);
      if(method==='PUT'){assert.equal(body.revision,record.revision);Object.assign(record,body,{revision:record.revision+1});return structuredClone(record);}
      if(method==='DELETE'){assert.ok(url.endsWith('?revision='+record.revision));rows=rows.filter(row=>row.id!==record.id);return null;}
      throw new Error('Unexpected call');
    },request:async url=>{
      searches.push(url);const p=new URL(url,'http://localhost').searchParams;
      return{mode:'live',destination:{name:p.get('destination'),lat:Number(p.get('lat')),lon:Number(p.get('lon'))},arrival:p.get('arrival'),duration:Number(p.get('duration')),history_days:Number(p.get('history_days')),results:[]};
    }};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(root,'app/static/locations.js'),'utf8'),context);
  vm.runInContext(fs.readFileSync(path.join(root,'app/static/plans.js'),'utf8'),context);
  const app=fs.readFileSync(path.join(root,'app/static/app.js'),'utf8');
  vm.runInContext(app.slice(app.indexOf('async function search(event)'),app.indexOf("$('search-form').addEventListener('submit', search)")),context);
  async function settled(){for(let i=0;i<5;i++)await new Promise(resolve=>setImmediate(resolve));}
  return{elements,calls,searches,context,settled,
    fire:async(id,event,dataset)=>{for(const callback of elements[id].events[event]??[])await callback({preventDefault(){},target:{closest:()=>dataset?{dataset}:null}});await settled();},
    seed:record=>{rows=structuredClone(Array.isArray(record)?record:[record]);},cancel:()=>{confirm=false;},allow:()=>{confirm=true;},fail:error=>{failure=error;},
    defer:()=>{let resolve;deferred=new Promise(done=>{resolve=done;});return resolve;}};
}
function plan(){return{id:ID,name:'Office visit',destination:'Office',lat:1.28,lon:103.83,arrival:new Date(Date.now()+3600000).toISOString(),duration:90,radius:2000,preference:'cost',history_days:90,revision:1};}

test('save displayed inputs, edit, confirm deletion and preserve failed edits',async()=>{
  const env=environment(),e=env.elements;
  const {id,revision,...snapshot}=plan();env.context.window.savedPlans.searchCompleted(snapshot);
  e.duration.value='240';e.radius.value='500';
  await env.fire('plan-save-current','click');
  assert.equal(e['plan-duration'].value,90);assert.equal(e['plan-radius'].value,2000);
  await env.fire('plan-form','submit');
  const body=env.calls.find(c=>c.method==='POST').body;
  assert.ok(!('amount'in body)&&!('availability'in body)&&!('results'in body));
  await env.fire('plans-list','click',{planAction:'edit',planId:ID});
  e['plan-name'].value='<script>Private visit</script>';
  env.fail('Plan changed. Reload before trying again.');await env.fire('plan-form','submit');
  assert.equal(e['plan-name'].value,'<script>Private visit</script>');assert.equal(e['plan-fields'].disabled,false);
  await env.fire('plan-form','submit');
  assert.ok(e['plans-list'].innerHTML.includes('&lt;script&gt;Private visit&lt;/script&gt;'));
  env.cancel();await env.fire('plans-list','click',{planAction:'delete',planId:ID});assert.ok(!env.calls.some(c=>c.method==='DELETE'));
  env.allow();await env.fire('plans-list','click',{planAction:'delete',planId:ID});
  assert.ok(env.calls.some(c=>c.method==='DELETE'&&c.url.endsWith('?revision=2')));
  assert.ok(e['plans-list'].innerHTML.includes('No parking plans yet'));
});

test('running a reviewed plan restores custom settings and issues a fresh search every time',async()=>{
  const env=environment(),e=env.elements;env.seed(plan());await env.fire('plans-open','click');
  await env.fire('plans-list','click',{planAction:'open',planId:ID});
  await env.fire('plan-run','click');await env.fire('plan-run','click');
  assert.equal(env.searches.length,2);
  const query=new URL(env.searches[0],'http://localhost').searchParams;
  for(const[key,value]of[['destination','Office'],['lat','1.28'],['lon','103.83'],['duration','90'],['radius','2000'],['preference','cost'],['history_days','90']])assert.equal(query.get(key),value);
  assert.equal(e.duration.options.filter(o=>o.value==='90').length,1);
  assert.ok(!env.calls.some(c=>c.method==='PUT')); // Running is not an implicit save.
});

test('expired plans require arrival review and are not silently rescheduled',async()=>{
  const env=environment(),e=env.elements;env.seed({...plan(),arrival:'2020-01-01T12:00:00+08:00'});
  await env.fire('plans-open','click');await env.fire('plans-list','click',{planAction:'open',planId:ID});
  await env.fire('plan-run','click');assert.equal(env.searches.length,0);
  assert.ok(e['plan-arrival'].value.startsWith('2020-01-01'));assert.ok(e['plans-status'].textContent.includes('future arrival'));
  await env.fire('plan-arrival-now','click');await env.fire('plan-run','click');assert.equal(env.searches.length,1);
});

test('sign-out clears private plans and ignores late list responses',async()=>{
  const env=environment(),e=env.elements,resolve=env.defer();
  await env.fire('plans-open','click');env.context.window.savedPlans.accountChanged(null);resolve([plan()]);await env.settled();
  assert.equal(e['plans-list'].innerHTML,'');assert.equal(e['plans-open'].hidden,true);assert.equal(e['plans-dialog'].open,false);
});

test('saved-location privacy cleanup also invalidates a plan search on sign-out',async()=>{
  const env=environment(),e=env.elements;env.seed(plan());await env.fire('plans-open','click');
  await env.fire('plans-list','click',{planAction:'open',planId:ID});await env.fire('plan-run','click');
  env.context.window.savedLocations.accountChanged(null);env.context.window.savedPlans.accountChanged(null);
  assert.equal(e.destination.value,'');assert.equal(e['results'].innerHTML,'');assert.equal(e['plan-name'].value,'');
});


test('duplicate creates an unsaved independent draft with unchanged settings and arrival',async()=>{
  const env=environment(),e=env.elements,original={...plan(),arrival:'2020-01-01T12:00:00+08:00'};
  env.seed(original);await env.fire('plans-open','click');
  await env.fire('plans-list','click',{planAction:'duplicate',planId:ID});
  assert.equal(e['plan-name'].value,'Office visit (copy)');assert.equal(e['plan-editor-title'].textContent,'Add a parking plan');
  assert.equal(e['plan-submit'].textContent,'Save plan');assert.equal(e['plan-lat'].value,original.lat);
  assert.equal(e['plan-lon'].value,original.lon);assert.equal(e['plan-duration'].value,90);
  assert.equal(e['plan-radius'].value,2000);assert.equal(e['plan-preference'].value,'cost');assert.equal(e['plan-history'].value,90);
  assert.ok(e['plan-arrival'].value.startsWith('2020-01-01'));assert.ok(!env.calls.some(call=>call.method!=='GET'));
  await env.fire('plan-run','click');assert.equal(env.searches.length,0); // No silent arrival change.
  await env.fire('plan-form','submit');const call=env.calls.find(call=>call.method==='POST');
  assert.ok(call);assert.ok(!('id' in call.body)&&!('revision' in call.body));
  assert.ok(!env.calls.some(call=>call.method==='PUT'));
  assert.match(e['plans-count'].textContent,/2 of 2/);
  await env.fire('plans-list','click',{planAction:'edit',planId:ID});
  assert.equal(e['plan-name'].value,original.name);assert.ok(e['plan-arrival'].value.startsWith('2020-01-01'));
});

test('duplicate names avoid case-insensitive collisions and preserve whole Unicode characters',async()=>{
  const env=environment(),e=env.elements;
  env.seed([plan(),{...plan(),id:'copy-1',name:'OFFICE VISIT (COPY)'},{...plan(),id:'copy-2',name:'Office visit (copy 2)'}]);
  await env.fire('plans-open','click');await env.fire('plans-list','click',{planAction:'duplicate',planId:ID});
  assert.equal(e['plan-name'].value,'Office visit (copy 3)');
  const name='🚗'.repeat(30);env.seed({...plan(),name});await env.fire('plans-reload','click');
  await env.fire('plans-list','click',{planAction:'duplicate',planId:ID});
  assert.ok(e['plan-name'].value.length<=60);assert.equal(e['plan-name'].value,'🚗'.repeat(26)+' (copy)');
});

test('plan lists filter names or destinations, sort and paginate locally',async()=>{
  const env=environment(),e=env.elements;
  env.seed(Array.from({length:22},(_,n)=>({...plan(),id:'id-'+n,name:'Visit '+String(n).padStart(2,'0'),destination:n<2?'Market':'Office',arrival:new Date(Date.now()+(22-n)*3600000).toISOString()})));
  await env.fire('plans-open','click');const requests=env.calls.length;
  assert.match(e['plans-page'].textContent,/Page 1 of 3/);assert.doesNotMatch(e['plans-list'].innerHTML,/Visit 10/);
  await env.fire('plans-next','click');assert.match(e['plans-list'].innerHTML,/Visit 10/);
  e['plans-sort'].value='name_desc';await env.fire('plans-sort','change');assert.match(e['plans-list'].innerHTML,/Visit 21/);
  e['plans-sort'].value='arrival_desc';await env.fire('plans-sort','change');assert.match(e['plans-list'].innerHTML,/Visit 00/);
  e['plans-sort'].value='arrival_asc';await env.fire('plans-sort','change');assert.match(e['plans-list'].innerHTML,/Visit 21/);
  e['plans-filter'].value=' MARKET ';await env.fire('plans-filter','input');
  assert.match(e['plans-count'].textContent,/2 of 22/);assert.equal(e['plans-next'].disabled,true);
  e['plans-filter'].value='Visit 01';await env.fire('plans-filter','input');assert.match(e['plans-count'].textContent,/1 of 22/);
  assert.equal(env.calls.length,requests);
});

test('arrival status filters separate search-ready plans from past and distant arrivals',async()=>{
  const env=environment(),e=env.elements;
  env.seed([plan(),{...plan(),id:'past',name:'Past',arrival:'2020-01-01T10:00:00+08:00'},
    {...plan(),id:'future',name:'Distant',arrival:new Date(Date.now()+8*86400000).toISOString()}]);
  await env.fire('plans-open','click');e['plans-arrival-filter'].value='ready';await env.fire('plans-arrival-filter','change');
  assert.match(e['plans-count'].textContent,/1 of 3/);assert.doesNotMatch(e['plans-list'].innerHTML,/Arrival needs review/);
  e['plans-arrival-filter'].value='review';await env.fire('plans-arrival-filter','change');assert.match(e['plans-count'].textContent,/2 of 3/);
  e['plans-filter'].value='missing';await env.fire('plans-filter','input');
  assert.match(e['plans-list'].innerHTML,/No plans match/);assert.equal(e['plans-next'].disabled,true);
  env.context.window.savedPlans.accountChanged(null);
  for(const id of ['plans-filter','plans-count','plans-page'])assert.equal(e[id].value||e[id].textContent,'');
  assert.equal(e['plans-arrival-filter'].value,'all');assert.equal(e['plans-sort'].value,'name_asc');
});

test('deleting the last plan on a page clamps pagination while keeping other records',async()=>{
  const env=environment(),e=env.elements;
  env.seed(Array.from({length:11},(_,n)=>({...plan(),id:'id-'+n,name:'Visit '+String(n).padStart(2,'0')})));
  await env.fire('plans-open','click');await env.fire('plans-next','click');assert.match(e['plans-page'].textContent,/Page 2/);
  await env.fire('plans-list','click',{planAction:'delete',planId:'id-10'});
  assert.match(e['plans-count'].textContent,/10 of 10/);assert.match(e['plans-page'].textContent,/Page 1 of 1/);
  assert.equal(e['plans-previous'].disabled,true);assert.equal(e['plans-next'].disabled,true);
});
