const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const app=fs.readFileSync('app/static/app.js','utf8');
function environment(){
  const html=fs.readFileSync('app/static/index.html','utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{value:'',innerHTML:'',textContent:'',hidden:false,disabled:false,replaceChildren(){this.innerHTML='';},insertAdjacentHTML(_,html){this.innerHTML+=html;},reportValidity(){return true;}}]));
  const timers=[];
  const context={suggestId:0,searchId:0,currentReadings:new Map(),Map,Array,Number,String,URLSearchParams,encodeURIComponent,window:{},timers,
    setTimeout:(fn)=>{timers.push(fn);return timers.length;},clearTimeout:()=>{},
    $:id=>elements[id],showMode:()=>{},
    esc:value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))};
  vm.createContext(context);
  vm.runInContext(app.slice(app.indexOf('const placeSelections = new Map();'),app.indexOf("$('destination').addEventListener('input', suggestions)")),context);
  return {context,e:elements};
}
test('suggestions display escaped ID labels and preserve legacy preset responses',async()=>{
  const {context,e}=environment();e.destination.value='Shared & park';let url;
  context.request=async value=>{url=value;return [{name:'Shared',value:'A"<',label:'Shared <img> (A)'},{name:'Chinatown'}];};
  await context.suggestions();
  assert.ok(url.endsWith('Shared%20%26%20park'));
  assert.match(e.places.innerHTML,/value="A&quot;&lt;" label="Shared &lt;img&gt; \(A\)"/);
  assert.match(e.places.innerHTML,/value="Chinatown" label="Chinatown"/);
  assert.doesNotMatch(e.places.innerHTML,/<img>/);
  assert.match(e['destination-status'].textContent,/car park ID/);
});
test('new input clears old suggestions and ignores outdated successes or failures',async()=>{
  const {context,e}=environment(),pending=[];
  context.request=()=>new Promise((resolve,reject)=>pending.push({resolve,reject}));
  e.places.innerHTML='old';e.destination.value='old';const old=context.suggestions();
  assert.equal(e.places.innerHTML,'');
  e.destination.value='new';const current=context.suggestions();
  pending[1].resolve([{name:'New match'}]);await current;
  pending[0].reject(new Error('old failure'));await old;
  assert.match(e.places.innerHTML,/New match/);assert.doesNotMatch(e['destination-status'].textContent,/unavailable/);
  e.destination.value='third';const third=context.suggestions();
  e.destination.value='fourth';const fourth=context.suggestions();
  pending[3].resolve([{name:'Fourth'}]);await fourth;
  pending[2].resolve([{name:'Third'}]);await third;
  assert.match(e.places.innerHTML,/Fourth/);assert.doesNotMatch(e.places.innerHTML,/Third/);
});
test('programmatic edits invalidate late results and empty or failed requests stay actionable',async()=>{
  const {context,e}=environment();let resolve;
  context.request=()=>new Promise(done=>resolve=done);
  e.destination.value='A';const request=context.suggestions();e.destination.value='B';
  resolve([{name:'Wrong place'}]);await request;assert.equal(e.places.innerHTML,'');
  assert.equal(e['destination-status'].textContent,'');
  context.request=async()=>[];await context.suggestions();
  assert.match(e['destination-status'].textContent,/No known match/);
  e.places.innerHTML='stale';context.request=async()=>{throw new Error('outage');};await context.suggestions();
  assert.equal(e.places.innerHTML,'');assert.match(e['destination-status'].textContent,/Suggestions unavailable/);
  assert.equal(e.destination.value,'B');
});
test('search result heading uses the selected car park label while saved name is preserved',async()=>{
  const {context,e}=environment();
  context.request=async()=>({mode:'demo',destination:{name:'Shared',label:'Shared (A2)',lat:1.3,lon:103.8},results:[],duration:120,history_days:30,arrival:'2026-10-28T12:00:00+08:00'});
  e.arrival.value='2026-10-28T12:00';e.duration.value='120';e.radius.value='1500';e.preference.value='balanced';e['history-days'].value='30';
  vm.runInContext(app.slice(app.indexOf('async function search(event)'),app.indexOf("$('search-form').addEventListener('submit', search)")),context);
  await context.search();
  assert.equal(e['results-title'].textContent,'Parking near Shared (A2)');
  assert.equal(context.latestDestination.name,'Shared');assert.equal(context.latestDestination.lat,1.3);
});

async function runPlaces(context){const pending=context.timers.splice(0);for(const fn of pending) await fn();}
test('OneMap places are appended after local matches, escaped, and their coordinates are sent with the search',async()=>{
  const {context,e}=environment();e.destination.value='vivocity';const urls=[];
  context.request=async url=>{urls.push(url);
    if(url.startsWith('/api/destinations')) return [{name:'Chinatown'}];
    return {status:'ok',results:[{value:'VIVOCITY, Singapore 098585',label:'1 HARBOURFRONT <b>WALK</b> · OneMap',lat:1.264293,lon:103.822305,kind:'place'}]};};
  await context.suggestions();
  assert.match(e['destination-status'].textContent,/Searching OneMap/);
  await runPlaces(context);
  assert.ok(urls[1].startsWith('/api/places?q=vivocity'));
  assert.match(e.places.innerHTML,/value="Chinatown"[\s\S]*value="VIVOCITY, Singapore 098585"/);
  assert.match(e.places.innerHTML,/&lt;b&gt;WALK/);assert.doesNotMatch(e.places.innerHTML,/<b>/);
  assert.match(e['destination-status'].textContent,/OneMap/);
  assert.deepEqual({...context.placeCoordinates('VIVOCITY, Singapore 098585')},{lat:1.264293,lon:103.822305});
  assert.equal(context.placeCoordinates('VIVOCITY, Singapore 098585 edited'),null);
  context.window.placeLookup={coordinates:context.placeCoordinates};let searched;
  context.request=async url=>{searched=url;return {mode:'demo',destination:{name:'VIVOCITY, Singapore 098585',lat:1.264293,lon:103.822305},results:[],duration:120,history_days:30,arrival:'2026-10-28T12:00:00+08:00'};};
  e.destination.value='VIVOCITY, Singapore 098585';e.arrival.value='2026-10-28T12:00';e.duration.value='120';e.radius.value='1500';e.preference.value='balanced';e['history-days'].value='30';
  vm.runInContext(app.slice(app.indexOf('async function search(event)'),app.indexOf("$('search-form').addEventListener('submit', search)")),context);
  await context.search();
  const params=new URLSearchParams(searched.split('?')[1]);
  assert.equal(params.get('lat'),'1.264293');assert.equal(params.get('lon'),'103.822305');
});
test('place lookup is skipped for short text, coordinates and exact local matches',async()=>{
  const {context,e}=environment();
  context.request=async()=>[{name:'Chinatown',value:'Chinatown'}];
  for(const value of ['ab','1.3, 103.8','chinatown']){e.destination.value=value;await context.suggestions();}
  assert.equal(context.timers.length,0);assert.doesNotMatch(e['destination-status'].textContent,/OneMap/);
});
test('place lookup failures follow the agreed messages and never add guessed options',async()=>{
  for(const [status,pattern] of [['unavailable',/External place lookup is unavailable/],['busy',/temporarily busy/],['error',/Place lookup failed/],['no_matches',/No places found/]]){
    const {context,e}=environment();e.destination.value='somewhere';
    context.request=async url=>url.startsWith('/api/destinations')?[]:{status,results:[{value:'Guess',lat:1.3,lon:103.8}]};
    await context.suggestions();await runPlaces(context);
    assert.match(e['destination-status'].textContent,pattern);assert.match(e['destination-status'].textContent,/coordinates/);
    assert.doesNotMatch(e.places.innerHTML,/Guess/);assert.equal(context.placeCoordinates('Guess'),null);
  }
  const {context,e}=environment();e.destination.value='somewhere';
  context.request=async url=>{if(url.startsWith('/api/destinations')) return [];throw new Error('offline');};
  await context.suggestions();await runPlaces(context);
  assert.match(e['destination-status'].textContent,/Place lookup failed/);assert.equal(e.destination.value,'somewhere');
});
test('late place responses are ignored after the destination changes',async()=>{
  const {context,e}=environment();let resolve;e.destination.value='old place';
  context.request=url=>url.startsWith('/api/destinations')?Promise.resolve([]):new Promise(done=>resolve=done);
  await context.suggestions();const late=runPlaces(context);
  e.destination.value='new place';
  resolve({status:'ok',results:[{value:'OLD PLACE',label:'Old',lat:1.3,lon:103.8}]});await late;
  assert.doesNotMatch(e.places.innerHTML,/OLD PLACE/);assert.equal(context.placeCoordinates('OLD PLACE'),null);
});
