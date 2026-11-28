// Destination suggestions in app.js: escaped labels and out-of-date replies.
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const app=fs.readFileSync('app/static/app.js','utf8');
function environment(){
  const html=fs.readFileSync('app/static/index.html','utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{value:'',innerHTML:'',textContent:'',hidden:false,disabled:false,replaceChildren(){this.innerHTML='';},reportValidity(){return true;}}]));
  const context={suggestId:0,searchId:0,currentReadings:new Map(),Map,URLSearchParams,encodeURIComponent,window:{},
    $:id=>elements[id],showMode:()=>{},
    esc:value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))};
  vm.createContext(context);
  vm.runInContext(app.slice(app.indexOf('async function suggestions()'),app.indexOf("$('destination').addEventListener('input', suggestions)")),context);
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
