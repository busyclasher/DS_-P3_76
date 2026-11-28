// Cost display in app.js when part of a stay has no published rate.
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const app=fs.readFileSync('app/static/app.js','utf8');
function environment(){
  const context={Object,Math,Date,Intl,String,
    esc:value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
    money:value=>'$'+Number(value).toFixed(2)};
  vm.createContext(context);
  vm.runInContext(app.slice(app.indexOf('function costTime('),app.indexOf('function forecastLabel(')),context);
  vm.runInContext(app.slice(app.indexOf('function renderRanking('),app.indexOf('function updateAvailabilityDisplays(')),context);
  return context;
}
function cost(amount, unpublished){
  return {amount,basis:'URA car · coupon parking',verified:true,arrival:'2026-11-02T02:36:00+08:00',departure:'2026-11-02T04:36:00+08:00',
    duration_minutes:120,caveat:'Caveat.',tariff:{kind:'bands',summary:['07:00–22:30: Mon–Fri $0.60 per 30 min']},
    breakdown:[{period:'overnight',start:'2026-11-02T02:36:00+08:00',end:'2026-11-02T04:36:00+08:00',minutes:120,
      standard_minutes:120-unpublished,peak_minutes:0,free_minutes:0,unpublished_minutes:unpublished,amount,cap_applied:false}]};
}
test('a stay without a published rate shows an unknown price, never $0.00',()=>{
  const html=environment().renderCost(cost(null,120));
  assert.match(html,/Cost breakdown · price not published/);
  assert.match(html,/120 no published rate/);
  assert.match(html,/<td>Not published<\/td>/);
  assert.match(html,/Estimated total<\/th><td>Unknown<\/td>/);
  assert.doesNotMatch(html,/\$0\.00/);
});
test('a fully published stay is unchanged',()=>{
  const html=environment().renderCost(cost(2.4,0));
  assert.match(html,/Cost breakdown · \$2\.40/);assert.doesNotMatch(html,/no published rate|Not published|Unknown/);
});
test('ranking explains that an unknown price earns no cost points',()=>{
  const park={score:40,ranking_evidence:{preference:'cost',weights:{availability:.2,cost:.65,distance:.15},
    points:{availability:10,cost:0,distance:10},cost_scale:2.4,distance_scale_m:500,availability_missing:false,cost_missing:true}};
  const context=environment();
  assert.match(context.renderRanking(park),/publishes no price for part of this stay, so cost contributes zero points/);
  park.ranking_evidence.cost_missing=false;
  assert.doesNotMatch(context.renderRanking(park),/publishes no price/);
});
