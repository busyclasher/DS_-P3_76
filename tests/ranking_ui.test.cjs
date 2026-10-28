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
