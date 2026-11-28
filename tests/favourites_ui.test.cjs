// Favourites (favourites.js): saving from results, the list, filters, paging and account changes.
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.resolve(__dirname,'..');
const row=(id='A1',active=true)=>({carpark_id:id,address:'Shared <address>',lat:1.3,lon:103.8,active,created_at:'2026-11-09T00:00:00Z'});

function environment(){
  const html=fs.readFileSync(path.join(root,'app/static/index.html'),'utf8');
  const element=()=>({value:'',innerHTML:'',textContent:'',hidden:false,disabled:false,open:false,events:{},attributes:{},
    addEventListener(name,handler){this.events[name]=handler;},setAttribute(name,value){this.attributes[name]=value;},
    replaceChildren(){this.innerHTML='';},showModal(){this.open=true;},close(){if(this.open){this.open=false;this.events.close?.();}}});
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,element()]));
  const card=Object.assign(element(),{dataset:{favourite:'A1'}});
  const calls=[],searches=[],context={console,Map,String,Number,Promise,encodeURIComponent,
    accountUser:null,window:{},$:id=>{assert.ok(elements[id],id);return elements[id];},
    esc:value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
    document:{querySelectorAll:selector=>selector==='[data-favourite]'?[card]:[]},
    search:()=>searches.push(context.window.savedLocations.selected),
    renderAccount:()=>context.window.favourites.accountChanged(context.accountUser)};
  let rows=[],failure=null,pending=null;
  context.window.savedLocations={useDestination:target=>{context.window.savedLocations.selected=target;elements.destination.value=target.name;}};
  context.accountRequest=async(url,method='GET',body)=>{
    calls.push({url,method,body});
    if(failure){const error=failure;failure=null;throw error;}
    if(pending){const promise=pending;pending=null;return promise;}
    if(method==='GET')return structuredClone(rows);
    if(method==='POST')return {carpark_id:body.carpark_id,created_at:'2026-11-09T00:00:00Z'};
    return null;
  };
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(root,'app/static/favourites.js'),'utf8'),context);
  const settle=async()=>{for(let i=0;i<5;i++)await new Promise(resolve=>setImmediate(resolve));};
  const fire=async(id,event,dataset)=>{await elements[id].events[event]({target:{closest:()=>dataset?{dataset}:null}});await settle();};
  return {context,e:elements,card,calls,searches,settle,fire,
    seed:data=>{rows=structuredClone(data);},fail:error=>{failure=error;},
    defer:()=>{let resolve;pending=new Promise(done=>{resolve=done;});return resolve;},
    login:async(id='alice')=>{context.accountUser={id};context.window.favourites.accountChanged(context.accountUser);await settle();},
    results:()=>context.window.favourites.resultsChanged([{id:'A1',address:'Shared <address>',lat:1.3,lon:103.8}])};
}

test('signed-in users save and remove favourites from result cards with visible feedback',async()=>{
  const env=environment();assert.equal(env.e['favourites-open'].hidden,true);assert.equal(env.card.hidden,true);
  await env.login();env.results();
  assert.equal(env.card.textContent,'Save favourite');assert.equal(env.card.disabled,false);
  await env.fire('results','click',{favourite:'A1'});
  assert.equal(env.calls.at(-1).method,'POST');assert.deepEqual(env.calls.at(-1).body.carpark_id,'A1');
  assert.equal(env.card.textContent,'Remove favourite');assert.equal(env.card.attributes['aria-pressed'],'true');
  assert.match(env.e['favourites-feedback'].textContent,/saved/);
  assert.match(env.e['favourites-list'].innerHTML,/Shared &lt;address&gt;/);
  await env.fire('results','click',{favourite:'A1'});
  assert.equal(env.calls.at(-1).method,'DELETE');assert.equal(env.calls.at(-1).url,'/api/favourites/A1');
  assert.match(env.e['favourites-list'].innerHTML,/No favourites yet/);assert.equal(env.card.attributes['aria-pressed'],'false');
});

test('loading and failed initial lookup cannot imply an unsaved membership',async()=>{
  const env=environment(),resolve=env.defer();
  env.context.window.favourites.accountChanged({id:'alice'});env.results();assert.equal(env.card.disabled,true);
  await env.fire('results','click',{favourite:'A1'});assert.equal(env.calls.length,1);
  resolve([row()]);await env.settle();assert.equal(env.card.textContent,'Remove favourite');
  env.context.window.favourites.accountChanged(null);env.fail(new Error('Offline'));await env.login('bob');
  assert.equal(env.card.disabled,true);assert.match(env.e['favourites-feedback'].textContent,/Reload favourites/);
  env.seed([]);await env.fire('favourites-reload','click');assert.equal(env.card.disabled,false);
});

test('list escapes labels, filters and paginates, and retains inactive memberships',async()=>{
  const env=environment();env.seed(Array.from({length:12},(_,i)=>row('P'+i,i!==0)));await env.login();
  assert.match(env.e['favourites-list'].innerHTML,/Unavailable in search/);
  assert.match(env.e['favourites-page'].textContent,/Page 1 of 2/);
  assert.equal((env.e['favourites-list'].innerHTML.match(/<article/g)||[]).length,10);
  const calls=env.calls.length;await env.fire('favourites-list','click',{favouriteAction:'use',favouriteId:'P0'});
  assert.equal(env.searches.length,0);assert.equal(env.calls.length,calls);
  await env.fire('favourites-next','click');assert.match(env.e['favourites-page'].textContent,/Page 2 of 2/);
  env.e['favourites-filter'].value='P11';await env.fire('favourites-filter','input');
  assert.match(env.e['favourites-count'].textContent,/1 of 12/);assert.match(env.e['favourites-list'].innerHTML,/P11/);
  assert.doesNotMatch(env.e['favourites-list'].innerHTML,/Shared <address>/);
});

test('shared-address favourites reuse the selected ID and exact coordinates',async()=>{
  const env=environment();env.seed([row('A1'),{...row('A2'),lat:1.31,lon:103.81}]);await env.login();
  await env.fire('favourites-list','click',{favouriteAction:'use',favouriteId:'A2'});
  assert.equal(env.searches.length,1);assert.equal(env.searches[0].name,'A2');
  assert.equal(env.searches[0].lat,1.31);assert.equal(env.searches[0].lon,103.81);
});

test('duplicate clicks cannot overlap writes and failed removal retains the saved record',async()=>{
  const env=environment();env.seed([row()]);await env.login();env.results();const resolve=env.defer();
  await env.fire('results','click',{favourite:'A1'});await env.fire('results','click',{favourite:'A1'});
  assert.equal(env.calls.filter(call=>call.method==='DELETE').length,1);assert.equal(env.card.disabled,true);
  resolve(null);await env.settle();assert.equal(env.card.disabled,false);
  env.seed([row()]);await env.fire('favourites-reload','click');env.fail(new Error('Offline'));
  await env.fire('results','click',{favourite:'A1'});
  assert.match(env.e['favourites-list'].innerHTML,/A1/);assert.equal(env.card.attributes['aria-pressed'],'true');
  assert.match(env.e['favourites-feedback'].textContent,/Showing your last loaded favourites/);
});

test('late reads and writes cannot restore a previous account favourites',async()=>{
  const env=environment(),read=env.defer();env.context.window.favourites.accountChanged({id:'alice'});
  await env.login('bob');read([row('ALICE')]);await env.settle();
  assert.doesNotMatch(env.e['favourites-list'].innerHTML,/ALICE/);
  env.results();const write=env.defer();await env.fire('results','click',{favourite:'A1'});
  env.context.window.favourites.accountChanged(null);write({carpark_id:'A1',created_at:'now'});await env.settle();
  assert.equal(env.e['favourites-open'].hidden,true);assert.equal(env.card.hidden,true);
  assert.doesNotMatch(env.e['favourites-list'].innerHTML,/A1/);assert.equal(env.e['favourites-feedback'].textContent,'');
});

test('expired sessions clear private UI and transient reload failures retain labelled results',async()=>{
  const env=environment();env.seed([row()]);await env.login();
  env.fail(new Error('Service unavailable'));await env.fire('favourites-reload','click');
  assert.match(env.e['favourites-list'].innerHTML,/A1/);assert.match(env.e['favourites-status'].textContent,/last loaded/);
  env.fail(Object.assign(new Error('Sign in'),{status:401}));await env.fire('favourites-reload','click');
  assert.equal(env.context.accountUser,null);assert.equal(env.e['favourites-open'].hidden,true);
  assert.doesNotMatch(env.e['favourites-list'].innerHTML,/A1/);
});

test('closing the dialog ignores its pending read and reopening can retry',async()=>{
  const env=environment();await env.login();const resolve=env.defer();await env.fire('favourites-open','click');
  await env.fire('favourites-close','click');resolve([row('OLD')]);await env.settle();
  assert.doesNotMatch(env.e['favourites-list'].innerHTML,/OLD/);
  env.seed([row('NEW')]);await env.fire('favourites-open','click');
  assert.match(env.e['favourites-list'].innerHTML,/NEW/);
});
