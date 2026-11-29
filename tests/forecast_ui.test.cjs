// Arrival estimate explanations in app.js: historical, fallback and unavailable estimates.
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const app=fs.readFileSync('app/static/app.js','utf8');
function environment(){
  const html=fs.readFileSync('app/static/index.html','utf8');
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id])=>[id,{value:'',innerHTML:'',textContent:'',disabled:false,hidden:false,reportValidity(){return true;},replaceChildren(){this.innerHTML='';}}]));
  const context={Date,Intl,String,Number,Map,URLSearchParams,encodeURIComponent,console,window:{},currentReadings:new Map(),searchId:0,
    $:id=>elements[id],esc:value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
    showMode:()=>{},renderCost:()=>'<p>Cost</p>',renderAvailability:()=>'<p>Current reading</p>',money:value=>'$'+value};
  vm.createContext(context);
  vm.runInContext(app.slice(app.indexOf('function costTime('),app.indexOf('function renderCost(')),context);
  vm.runInContext(app.slice(app.indexOf('function forecastLabel('),app.indexOf('function updateAvailabilityDisplays(')),context);
  return {context,elements};
}
function prediction(source='historical'){
  return {available:source==='unavailable'?null:source==='latest'?0:50,method:source==='historical'?'weekday-hour average':source==='latest'?'latest-reading fallback':'insufficient history',sample_days:source==='historical'?3:0,
    evidence:{source,sample_days:source==='historical'?3:0,minimum_sample_days:2,matching_weekday:1,matching_hour:1,history_days:30,window_basis:'hour_start',synthetic:false,
      arrival:'2026-10-27T01:15:00+08:00',generated_at:'2026-10-26T23:30:00+08:00',window_start:'2026-09-26T23:30:00+08:00',window_end:'2026-10-26T23:30:00+08:00',lead_minutes:105,
      capacity_total:source==='unavailable'?null:100,capacity_stale:false,capacity_updated_at:source==='unavailable'?null:'2026-10-26T23:29:00+08:00',explanation:'Equal-day baseline <script>unsafe</script>',warnings:['Support is not accuracy. <img onerror="unsafe">']}};
}
test('historical explanation shows support, Singapore hour, provenance and uncertainty with escaped text',()=>{
  const {context}=environment();const p=prediction();p.evidence.capacity_stale=true;p.evidence.synthetic=true;
  const html=context.renderForecast(p);
  for(const text of ['Historical baseline','3 matching dates','30-day window','Tuesday 01:00','01:15','100 car lots','stale reading','Synthetic demo','No calibrated confidence interval','&lt;script&gt;unsafe'])assert.ok(html.includes(text),text);
  assert.doesNotMatch(html,/<script>|<img/);
  assert.match(html,/Selects hourly summaries by hour start/);assert.match(html,/refresh separately/);
});
test('fallback and missing estimates have distinct labels and do not turn unknown into full',()=>{
  const {context}=environment(),fallback=prediction('latest'),unknown=prediction('unavailable');
  assert.match(context.renderForecast(fallback),/Recent-reading fallback/);assert.equal(context.forecastLabel(fallback),'recent lots · fallback');
  assert.match(context.renderForecast(unknown),/Estimate unavailable/);assert.match(context.renderForecast(unknown),/No valid capacity timestamp/);
  assert.equal(context.forecastLabel(unknown),'arrival estimate unavailable');assert.equal(fallback.available,0);assert.equal(unknown.available,null);
});
test('search cards integrate the explanation and label fallback lots accurately',async()=>{
  const {context,elements:e}=environment();e.arrival.value='2026-10-27T01:15';e.duration.value='120';e.radius.value='1500';e.preference.value='balanced';e['history-days'].value='30';
  context.request=async()=>({mode:'live',destination:{name:'Market',lat:1.3,lon:103.8},arrival:'2026-10-27T01:15:00+08:00',duration:120,history_days:30,results:[
    {id:'A',address:'Test address',lat:1.3,lon:103.8,type:'SURFACE',operator:'HDB',distance_m:100,prediction:prediction('latest'),availability:{available:0},cost:{amount:2,verified:false},score:0,
      ranking_evidence:{preference:'balanced',weights:{availability:.45,cost:.3,distance:.25},points:{availability:0,cost:0,distance:0},cost_scale:2,distance_scale_m:100,availability_missing:false}}]});
  vm.runInContext(app.slice(app.indexOf('async function search(event)'),app.indexOf("$('search-form').addEventListener('submit', search)")),context);
  await context.search();assert.match(e.results.innerHTML,/<strong>0<\/strong><small>recent lots · fallback/);
  assert.match(e.results.innerHTML,/Why this estimate/);assert.match(e.results.innerHTML,/Current reading/);
  assert.match(e.results.innerHTML,/Why this rank/);assert.match(e.results.innerHTML,/45%/);
  assert.doesNotMatch(e.results.innerHTML,/estimated at arrival/);
});
