const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const stamp = value => value ? new Date(value).toLocaleString('en-SG',{timeZone:'Asia/Singapore',dateStyle:'medium',timeStyle:'medium'}) : 'Not recorded';
const count = value => value == null ? 'Unavailable' : Number(value).toLocaleString('en-SG');
let busy=false;
async function api(url){
  const response=await fetch(url,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});
  if(!response.ok){
    const error=new Error(response.status===401?'Sign in from parking search, then return here.':response.status===403?'Administrator access required.':'Monitoring is unavailable. Try refreshing.');
    error.denied=response.status===401||response.status===403;throw error;
  }
  return response.json();
}
function render(data){
  const reference=data.reference,history=data.history,collector=data.collector;
  const panel=(title,rows)=>`<section class="admin-panel"><h2>${esc(title)}</h2><dl>${rows.map(([label,value])=>`<dt>${esc(label)}</dt><dd>${esc(value)}</dd>`).join('')}</dl></section>`;
  $('monitor-results').innerHTML=panel('Reference data',[
    ['Status',reference.status],['Car parks',count(reference.carparks)]])+panel('Stored history',[
    ['Status',history.status],['Readings (estimated)',count(history.readings_estimate)],['Hourly summaries (estimated)',count(history.summaries_estimate)]])+panel('Live collector',[
    ['Status',collector.status],['Last attempt',stamp(collector.last_attempt)],['Last attempt result',collector.last_result],
    ['Last finished',stamp(collector.last_finished)],['Last successful update',stamp(collector.last_success)],
    ['Newest observation in last successful batch',stamp(collector.latest_observation)],
    ['Accepted rows in last successful batch',count(collector.accepted_rows)],['Rejected rows in last successful batch',count(collector.rejected_rows)],
    ['Consecutive failures',count(collector.consecutive_failures)]]);
  $('monitor-checked').textContent=`Checked ${stamp(data.checked_at)}`;
  $('monitor-status').textContent=data.status==='healthy'?'All monitored services are healthy.':'Attention required. Review the service statuses below.';
}
async function refresh(){
  if(busy)return;busy=true;$('monitor-refresh').disabled=true;
  try{
    // Revalidate access every refresh and clear private results when access ends.
    const user=await api('/api/account/me');
    if(user.role!=='admin'){const error=new Error('Administrator access required.');error.denied=true;throw error;}
    const data=await api('/api/admin/monitoring');render(data);$('monitor-workspace').hidden=false;
  }catch(error){
    if(error.denied){$('monitor-workspace').hidden=true;$('monitor-results').innerHTML='';$('monitor-checked').textContent='';}
    $('monitor-status').textContent=error.message+(!$('monitor-workspace').hidden?' Displayed values are from the previous check.':'');
  }finally{busy=false;$('monitor-refresh').disabled=false;}
}
$('monitor-refresh').addEventListener('click',refresh);
setInterval(()=>{if(!document.hidden)refresh();},60000);
refresh();
