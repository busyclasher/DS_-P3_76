const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root=path.resolve(__dirname,'..');
const ID='11111111-1111-4111-8111-111111111111';

function environment() {
  const html=fs.readFileSync(path.join(root,'app/static/index.html'),'utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{
    value:'',innerHTML:'',textContent:'',disabled:false,hidden:false,open:false,events:{},
    addEventListener(name,callback){this.events[name]=callback;},reset(){},reportValidity(){return true;},
    replaceChildren(){this.innerHTML='';},showModal(){this.open=true;},close(){this.open=false;}
  }]));
  const calls=[], searches=[];
  let rows=[], allowDelete=true, failure=null, deferredGet=null;
  const context={console,Date,Number,String,Promise,URLSearchParams,encodeURIComponent,
    accountUser:{id:'alice'},latestDestination:null,searchId:0,currentReadings:new Map(),
    $:id=>{assert.ok(elements[id],`HTML must contain ${id}`);return elements[id];},
    esc:value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
    window:{confirm:()=>allowDelete},document:{querySelectorAll:()=>[]},
    search:()=>{searches.push(context.window.savedLocations.coordinates(elements.destination.value));},
    accountRequest:async(url,method='GET',body)=>{
      calls.push({url,method,body});
      if(failure) {const error=failure;failure=null;throw new Error(error);}
      if(method==='GET') {
        if(deferredGet) {const value=deferredGet;deferredGet=null;return value;}
        return structuredClone(rows);
      }
      if(method==='POST') {
        const saved={id:ID,...body,revision:1};rows.push(saved);return structuredClone(saved);
      }
      const row=rows.find(r=>url.startsWith('/api/locations/'+r.id));
      assert.ok(row);
      if(method==='PUT') {assert.equal(body.revision,row.revision);Object.assign(row,body,{revision:row.revision+1});return structuredClone(row);}
      if(method==='DELETE') {assert.ok(url.endsWith('?revision='+row.revision));rows=rows.filter(r=>r.id!==row.id);return null;}
      throw new Error('Unexpected API call');
    }};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(root,'app/static/locations.js'),'utf8'),context);
  async function settled(){for(let i=0;i<5;i++) await new Promise(resolve=>setImmediate(resolve));}
  return {elements,context,calls,searches,settled,
    fire:async(id,event,dataset)=>{await elements[id].events[event]({preventDefault(){},target:{closest:()=>dataset?{dataset}:null}});await settled();},
    cancelDelete:()=>{allowDelete=false;},failNext:error=>{failure=error;},
    deferGet:()=>{let resolve;deferredGet=new Promise(done=>{resolve=done;});return resolve;}};
}

test('save a searched destination, edit it, reuse coordinates and delete after confirmation',async()=>{
  const env=environment(),e=env.elements;
  assert.equal(e['locations-open'].hidden,false);
  env.context.window.savedLocations.searchCompleted({name:'Office',lat:1.28,lon:103.83});
  await env.fire('location-save-current','click');
  assert.equal(e['locations-dialog'].open,true);
  assert.equal(e['location-name'].value,'Office');
  assert.equal(e['location-lat'].value,1.28);
  await env.fire('location-form','submit');
  assert.equal(env.calls.find(r=>r.method==='POST').body.name,'Office');
  await env.fire('locations-list','click',{locationAction:'edit',locationId:ID});
  e['location-name'].value='<script>Home</script>';e['location-lat'].value='1.29';
  await env.fire('location-form','submit');
  assert.equal(env.calls.find(r=>r.method==='PUT').body.revision,1);
  assert.ok(e['locations-list'].innerHTML.includes('&lt;script&gt;Home&lt;/script&gt;'));
  assert.ok(!e['locations-list'].innerHTML.includes('<script>Home</script>'));
  await env.fire('locations-list','click',{locationAction:'use',locationId:ID});
  assert.equal(e.destination.value,'<script>Home</script>');
  assert.equal(env.searches[0].lat,1.29);
  assert.equal(env.searches[0].lon,103.83);
  await env.fire('locations-list','click',{locationAction:'delete',locationId:ID});
  assert.ok(env.calls.some(r=>r.method==='DELETE'&&r.url.endsWith('?revision=2')));
  assert.ok(e['locations-list'].innerHTML.includes('No saved locations yet'));
  assert.equal(e.destination.value,'1.29, 103.83');
});

test('cancelled deletion sends no delete request; manual destination input clears saved coordinates',async()=>{
  const env=environment(),e=env.elements;
  e['location-name'].value='Office';e['location-lat'].value='1.28';e['location-lon'].value='103.83';
  await env.fire('location-form','submit');
  env.cancelDelete();
  await env.fire('locations-list','click',{locationAction:'delete',locationId:ID});
  assert.ok(!env.calls.some(r=>r.method==='DELETE'));
  await env.fire('locations-list','click',{locationAction:'use',locationId:ID});
  e.destination.value='Chinatown';await env.fire('destination','input');
  assert.equal(env.context.window.savedLocations.coordinates('Chinatown'),null);
});

test('failed saves preserve form values and allow retry',async()=>{
  const env=environment(),e=env.elements;
  e['location-name'].value='Office';e['location-lat'].value='1.28';e['location-lon'].value='103.83';
  env.failNext('You already have a saved location with that name');
  await env.fire('location-form','submit');
  assert.equal(e['location-name'].value,'Office');
  assert.equal(e['location-fields'].disabled,false);
  assert.ok(e['locations-status'].textContent.includes('already have'));
});

test('sign-out clears private state and ignores an outstanding list response',async()=>{
  const env=environment(),e=env.elements;
  const resolve=env.deferGet();
  await env.fire('locations-open','click');
  env.context.window.savedLocations.accountChanged(null);
  resolve([{id:ID,name:'Private home',lat:1.28,lon:103.83,revision:1}]);
  await env.settled();
  assert.equal(e['locations-list'].innerHTML,'');
  assert.equal(e['locations-open'].hidden,true);
  assert.equal(e['locations-dialog'].open,false);
});

test('parking search sends saved coordinates with the friendly destination name',async()=>{
  const env=environment(),e=env.elements;
  e['location-name'].value='Office';e['location-lat'].value='1.28';e['location-lon'].value='103.83';
  await env.fire('location-form','submit');
  const appSource=fs.readFileSync(path.join(root,'app/static/app.js'),'utf8');
  const searchSource=appSource.slice(appSource.indexOf('async function search(event)'),appSource.indexOf("$('search-form').addEventListener('submit', search)"));
  env.context.showMode=()=>{};
  let called;
  env.context.request=async(url)=>{called=url;return{mode:'live',destination:{name:'Office',lat:1.28,lon:103.83},results:[],duration:120,history_days:30};};
  e.arrival.value='2026-10-24T12:00';e.duration.value='120';e.radius.value='1500';
  e.preference.value='balanced';e['history-days'].value='30';
  vm.runInContext(searchSource,env.context);
  await env.fire('locations-list','click',{locationAction:'use',locationId:ID});
  const query=new URL(called,'http://localhost').searchParams;
  assert.equal(query.get('destination'),'Office');
  assert.equal(query.get('lat'),'1.28');assert.equal(query.get('lon'),'103.83');
  env.context.window.savedLocations.accountChanged(null);
  assert.equal(e.destination.value,'');assert.equal(e['results'].innerHTML,'');
});

test('a public search can be saved immediately after signing in',async()=>{
  const env=environment(),e=env.elements;
  env.context.window.savedLocations.accountChanged(null);
  env.context.latestDestination={name:'Chinatown',lat:1.2838,lon:103.8436};
  env.context.window.savedLocations.accountChanged({id:'bob'});
  assert.equal(e['location-save-current'].disabled,false);
  await env.fire('location-save-current','click');
  assert.equal(e['location-name'].value,'Chinatown');
});

test('sign-out invalidates an outstanding private search even after input is edited',async()=>{
  const env=environment(),e=env.elements;
  e['location-name'].value='Office';e['location-lat'].value='1.28';e['location-lon'].value='103.83';
  await env.fire('location-form','submit');
  await env.fire('locations-list','click',{locationAction:'use',locationId:ID});
  env.context.window.savedLocations.searchStarted();
  e.destination.value='Something else';await env.fire('destination','input');
  const before=env.context.searchId;
  env.context.window.savedLocations.accountChanged(null);
  assert.equal(env.context.searchId,before+1);
  assert.equal(e.destination.value,'');
});
