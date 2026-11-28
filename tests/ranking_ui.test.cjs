// Result badges and ranking explanations in app.js.
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const app=fs.readFileSync('app/static/app.js','utf8');
function environment(){
  const context={Object,Math,esc:value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),money:value=>'$'+Number(value).toFixed(2)};
  vm.createContext(context);
  vm.runInContext(app.slice(app.indexOf('function renderRanking('),app.indexOf('function updateAvailabilityDisplays(')),context);
  return context;
}
function park(){
  return {score:55.5,ranking_evidence:{preference:'balanced',weights:{availability:.45,cost:.3,distance:.25},
    points:{availability:22.5,cost:18,distance:15},cost_scale:5,distance_scale_m:1000,availability_missing:false}};
}

function badgeContext(){
  const context={};vm.createContext(context);
  vm.runInContext(app.slice(app.indexOf('function resultBadge('),app.indexOf('function renderRanking(')),context);
  return context;
}
test('first-result badge follows ordering rather than implying the highest score',()=>{
  const context=badgeContext();
  for(const [primary,label] of Object.entries({score:'Top match',cost:'Lowest known cost',
    distance:'Nearest option',availability:'Highest estimated availability'})){
    const p={ranking_evidence:{primary_sort:primary},cost:{amount:0},prediction:{fraction:0}};
    assert.equal(context.resultBadge(p,0),label);
    assert.equal(context.resultBadge(p,1),'Option 2');
  }
  assert.equal(context.resultBadge({},0),'Top match');
});
test('unknown prices or arrival estimates do not receive a priority winner badge',()=>{
  const context=badgeContext();
  const p={ranking_evidence:{primary_sort:'cost'},cost:{amount:null},prediction:{fraction:null}};
  assert.equal(context.resultBadge(p,0),'Price unknown');
  p.ranking_evidence.primary_sort='availability';
  assert.equal(context.resultBadge(p,0),'Estimate unavailable');
});
test('ranking explains weights, contributions, relative scales, ties and refresh semantics',()=>{
  const html=environment().renderRanking(park());
  for(const text of ['Why this rank?','Best balance','55.5/100','45%','30%','25%','22.50','18.00','15.00','$5.00','1000 m','shorter distance, then car park ID','not probabilities','run a new search'])assert.ok(html.includes(text),text);
  assert.match(html,/<caption>Weighted score contributions<\/caption>/);
  assert.match(html,/<th scope="row">Arrival availability/);
  assert.doesNotMatch(html,/Availability is unknown/);
});
test('unknown availability is distinguished from observed full capacity',()=>{
  const p=park(),context=environment();p.ranking_evidence.points.availability=0;
  assert.doesNotMatch(context.renderRanking(p),/Availability is unknown/);
  p.ranking_evidence.availability_missing=true;
  assert.match(context.renderRanking(p),/Availability is unknown and contributes zero points/);
  assert.match(context.renderRanking(p),/does not mean the car park is full/);
});
test('all priorities are labeled, dynamic text is escaped and legacy responses are supported',()=>{
  const context=environment(),p=park();
  for(const [value,label] of Object.entries({availability:'Availability',cost:'Lowest cost',distance:'Shortest distance'})){
    p.ranking_evidence.preference=value;assert.ok(context.renderRanking(p).includes(label+' priority'));
  }
  p.ranking_evidence.preference='<img onerror="unsafe">';p.ranking_evidence.distance_scale_m='<script>';
  const html=context.renderRanking(p);assert.doesNotMatch(html,/<img|<script>/);assert.match(html,/&lt;img/);
  assert.equal(context.renderRanking({score:1}),'');
});

test('priority-first explanations describe the actual ordering and unknowns',()=>{
  const p=park(),context=environment();
  for(const [primary,description] of Object.entries({cost:'lowest known cost first; unknown prices last',
    availability:'highest estimated available-capacity fraction at arrival; unknown estimates last',
    distance:'shortest straight-line distance first'})){
    p.ranking_evidence.primary_sort=primary;
    const html=context.renderRanking(p);
    assert.ok(html.includes(description),primary);
    assert.doesNotMatch(html,/Equal scores use shorter distance/);
    assert.match(html,/Equal (costs|fractions|distances) use weighted score/);
  }
});

function searchEnvironment(){
  const html=fs.readFileSync('app/static/index.html','utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{
    value:'',innerHTML:'',textContent:'',hidden:false,disabled:false,events:{},
    replaceChildren(){this.innerHTML='';},reportValidity(){return true;},
    addEventListener(name,handler){this.events[name]=handler;}}]));
  Object.assign(elements.arrival,{value:'2026-11-09T12:00'});
  for(const [id,value] of Object.entries({destination:'Tiong Bahru Market',duration:'120',radius:'1500',
    preference:'cost',ordering:'priority','history-days':'30',vehicle:'C'}))elements[id].value=value;
  const calls=[],context={searchId:0,currentReadings:new Map(),Map,URLSearchParams,window:{},
    $:id=>elements[id],showMode:()=>{},request:url=>{calls.push(url);return Promise.resolve(data('priority'));}};
  vm.createContext(context);
  vm.runInContext(app.slice(app.indexOf('async function search(event)'),app.indexOf("$('arrival').addEventListener('change', search)")),context);
  return {context,e:elements,calls};
}
function data(ordering){return {mode:'demo',destination:{name:'Tiong Bahru Market',lat:1.3,lon:103.8},
  results:[],duration:120,history_days:30,vehicle:'C',arrival:'2026-11-09T12:00+08:00',ordering};}

test('changing priority or ordering sends a fresh request and announces the applied order',async()=>{
  const {context,e,calls}=searchEnvironment();
  await e.preference.events.change({preventDefault(){}});
  assert.equal(new URL('https://example.test'+calls[0]).searchParams.get('ordering'),'priority');
  assert.match(e['priority-status'].textContent,/Lowest known cost first/);
  assert.match(e['priority-status'].textContent,/All eligible options remain included/);
  e.ordering.value='recommended';context.request=async url=>{calls.push(url);return data('recommended');};
  await e.ordering.events.change({preventDefault(){}});
  assert.equal(new URL('https://example.test'+calls[1]).searchParams.get('ordering'),'recommended');
  assert.match(e['priority-status'].textContent,/Weighted score first/);
});

test('rapid priority changes ignore old success and failure responses',async()=>{
  const {context,e}=searchEnvironment(),pending=[];
  context.request=()=>new Promise((resolve,reject)=>pending.push({resolve,reject}));
  const old=context.search();e.preference.value='distance';const current=context.search();
  assert.match(e['priority-status'].textContent,/Applying/);
  pending[1].resolve(data('priority'));await current;
  pending[0].reject(new Error('old error'));await old;
  assert.match(e['priority-status'].textContent,/Shortest straight-line distance first/);
  assert.equal(e.submit.disabled,false);
  const stale=context.search();e.preference.value='availability';const newer=context.search();
  pending[3].resolve(data('priority'));await newer;pending[2].resolve(data('recommended'));await stale;
  assert.match(e['priority-status'].textContent,/Highest estimated available-capacity fraction/);
});

test('failed priority request reports that ordering was not applied and allows retry',async()=>{
  const {context,e}=searchEnvironment();context.request=async()=>{throw new Error('Service unavailable');};
  await context.search();
  assert.match(e['priority-status'].textContent,/could not be applied/);
  assert.equal(e.submit.disabled,false);assert.equal(e.results.innerHTML,'');
});

test('invalid edited search details invalidate a pending priority response',async()=>{
  const {context,e}=searchEnvironment();let resolve;
  context.request=()=>new Promise(done=>resolve=done);
  const old=context.search();e.preference.value='distance';e['search-form'].reportValidity=()=>false;
  await context.search();resolve(data('priority'));await old;
  assert.match(e['priority-status'].textContent,/have not been applied/);
  assert.equal(e.submit.disabled,false);assert.equal(e.results.innerHTML,'');
});
