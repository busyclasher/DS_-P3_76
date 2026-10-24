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
  const context={console,Number,String,JSON,Promise,encodeURIComponent,decodeURIComponent,
    document:{cookie:'parksmart_csrf=csrf',getElementById:id=>{assert.ok(elements[id],`HTML must contain ${id}`);return elements[id];},querySelectorAll:()=>[]},
    window:{confirm:()=>confirm},fetch:async(url,options)=>{
      requests.push({url,...options});const body=options.body?JSON.parse(options.body):null;let data,status=200;
      if(url==='/api/account/me')data={username:'operator',role};
      else if(url==='/api/admin/tariffs')data=rates;
      else if(url==='/api/admin/carparks?full=true')data=records;
      else if(options.method==='POST'){
        data={...body,active:true,reference_locked:true,revision:1,version:'1'.repeat(64)};records.push(data);
      }else{
        const record=records.find(r=>url==='/api/admin/carparks/'+r.id||url==='/api/admin/carparks/'+r.id+'/status');
        assert.ok(record,'Expected an existing car park');
        if(options.method==='GET')data=record;
        else if(conflict){status=409;data={detail:'Car park changed since it was loaded. Reload before saving.'};}
        else{
          assert.equal(body.version,record.version);
          if(options.method==='PUT')Object.assign(record,body,{reference_locked:true});
          else record.active=body.active;
          record.revision++;record.version=String(record.revision).repeat(64);data=record;
        }
      }
      return{ok:status<400,status,json:async()=>structuredClone(data)};
    }};
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(root,'app/static/carparks.js'),'utf8'),context);
  async function settled(){for(let i=0;i<5;i++)await new Promise(resolve=>setImmediate(resolve));}
  return{elements,requests,records,settled,failEdits:()=>{conflict=true;},cancel:()=>{confirm=false;},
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
