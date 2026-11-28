/*
 * Ingestion monitoring page: database checks, the collector checkpoint, recent collection attempts
 * and import jobs. Refreshes every minute while visible and rechecks administrator access each
 * time.
 */
/** Shorthand for document.getElementById. */
const $ = id => document.getElementById(id);
/** Escape text for safe insertion into HTML. */
const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
/** Format a time in Singapore time, or 'Not recorded'. */
const stamp = value => value ? new Date(value).toLocaleString('en-SG',{timeZone:'Asia/Singapore',dateStyle:'medium',timeStyle:'medium'}) : 'Not recorded';
/** Format a count, or 'Unavailable'. */
const count = value => value == null ? 'Unavailable' : Number(value).toLocaleString('en-SG');
let busy=false,generation=0,accessUser=null,resuming=null;
/** An error marking a reply to a request that a newer one has replaced. */
const staleRequest=()=>Object.assign(new Error('Previous monitoring request.'),{stale:true});
/** Hide the monitoring results and forget who was signed in. */
function clearPrivate(){
  $('monitor-workspace').hidden=true;
  ['monitor-results','monitor-attempts','monitor-jobs'].forEach(id=>{$(id).innerHTML='';});
  $('monitor-checked').textContent='';accessUser=null;
}
/** GET JSON for the current request generation, turning 401 and 403 into access errors. */
async function api(url,id){
  let response,data;
  try{
    response=await fetch(url,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});
    if(id!==generation)throw staleRequest();
    if(!response.ok){
      const error=new Error(response.status===401?'Sign in from parking search, then return here.':response.status===403?'Administrator access required.':'Monitoring is unavailable. Try refreshing.');
      error.denied=response.status===401||response.status===403;throw error;
    }
    data=await response.json();
  }catch(error){if(id!==generation)throw staleRequest();throw error;}
  if(id!==generation)throw staleRequest();
  return data;
}
/** Draw the reference, history and collector panels and the two history tables. */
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
  renderAttempts(data.attempts);
  renderJobs(data.jobs);
}
/** Table of recent import and rebuild jobs. */
function renderJobs(history){
  if(history?.status!=='ready'){
    $('monitor-jobs').innerHTML='<p>Job history unavailable. Refresh to retry.</p>';return;
  }
  if(!history.items.length){
    $('monitor-jobs').innerHTML='<p>No administrative jobs recorded. Existing CLI backfill, reference-import and summary commands record jobs after this update.</p>';return;
  }
  const kinds={backfill:'Historical backfill',reference:'Reference import',reference_auto:'Downloaded reference import',summaries:'Summary rebuild',ura:'URA car parks and rates',planning_areas:'Planning areas',tariffs:'HDB tariffs'};
  const stages={load_files:'Load snapshot files',read_reference:'Read / validate reference',write_reference:'Write reference data',summaries:'Rebuild summaries'};
  const results={running:'Running',success:'Succeeded',completed_with_gaps:'Completed with skipped files',failed:'Failed'};
  const counters={files_processed:'Files processed',files_total:'Files found',inserted:'Inserted readings',duplicates:'Existing readings',rejected:'Rejected readings',unreadable_files:'Skipped files',reference_rows:'Reference rows',carparks_processed:'Car parks summarized',carparks_total:'Car parks in rebuild'};
  $('monitor-jobs').innerHTML=`<div class="history-table-wrap"><table class="history-table"><caption>Most recent ${esc(history.limit)} administrative jobs · newest job IDs first</caption>
    <thead><tr><th scope="col">Job</th><th scope="col">Result</th><th scope="col">Stage</th><th scope="col">Started · SGT</th><th scope="col">Finished · SGT</th><th scope="col">Duration</th><th scope="col">Recorded progress</th></tr></thead>
    <tbody>${history.items.map(item=>`<tr><th scope="row">${esc(kinds[item.kind]??item.kind??'Unknown job')}</th><td>${esc(results[item.result]??item.result??'Unknown')}</td><td>${esc(stages[item.stage]??'Not recorded')}</td><td>${esc(stamp(item.started_at))}</td><td>${esc(stamp(item.finished_at))}</td><td>${esc(item.duration_ms==null?'Not recorded':count(item.duration_ms)+' ms')}</td><td><details><summary>Counts and options</summary><p>${item.counts_complete?'Final recorded counts.':'Last recorded checkpoint counts; partial writes or interrupted jobs may have additional work.'}</p><dl>${Object.entries(counters).filter(([key])=>item[key]!=null).map(([key,label])=>`<dt>${label}</dt><dd>${esc(count(item[key]))}</dd>`).join('')}</dl><p>Summary rebuild skipped: ${item.summaries_skipped===true?'Yes':item.summaries_skipped===false?'No':'Not applicable'}</p></details></td></tr>`).join('')}</tbody></table></div>`;
}
/** Table of recent collector polls. */
function renderAttempts(history){
  if(history?.status!=='ready'){
    $('monitor-attempts').innerHTML='<p>Attempt history unavailable. Refresh to retry.</p>';return;
  }
  if(!history.items.length){
    $('monitor-attempts').innerHTML='<p>No attempts recorded. Deploy the updated collector and allow a live polling cycle.</p>';return;
  }
  const stages={fetch:'Fetch upstream data',normalize:'Validate upstream data',write:'Write readings / summaries'};
  $('monitor-attempts').innerHTML=`<div class="history-table-wrap"><table class="history-table"><caption>Most recent ${esc(history.limit)} live collection attempts · newest attempt IDs first</caption>
    <thead><tr><th scope="col">Started · SGT</th><th scope="col">Result</th><th scope="col">Finished · SGT</th><th scope="col">Duration</th><th scope="col">Validated rows</th><th scope="col">Accepted rows</th><th scope="col">Rejected rows</th><th scope="col">Failure stage</th><th scope="col">Latest observation · SGT</th></tr></thead>
    <tbody>${history.items.map(item=>`<tr><td>${esc(stamp(item.started_at))}</td><td>${esc(item.result??'unknown')}</td><td>${esc(stamp(item.finished_at))}</td><td>${esc(item.duration_ms==null?'Not recorded':count(item.duration_ms)+' ms')}</td><td>${esc(count(item.validated_rows))}</td><td>${esc(count(item.accepted_rows))}</td><td>${esc(count(item.rejected_rows))}</td><td>${esc(stages[item.failure_stage]??'Not recorded')}</td><td>${esc(stamp(item.latest_observation))}</td></tr>`).join('')}</tbody></table></div>`;
}
/** Check access, then load and draw the monitoring snapshot. */
async function refresh(force=false){
  if(busy&&!force)return;
  const id=++generation;busy=true;$('monitor-refresh').disabled=true;
  try{
    // Revalidate access every refresh and clear private results when access ends.
    const user=await api('/api/account/me',id);
    if(id!==generation)return;
    if(user.role!=='admin'){const error=new Error('Administrator access required.');error.denied=true;throw error;}
    const identity=user.id??user.username;
    if(accessUser!==null&&identity!==accessUser)clearPrivate();
    accessUser=identity;
    const data=await api('/api/admin/monitoring',id);
    if(id!==generation)return;
    render(data);$('monitor-workspace').hidden=false;
  }catch(error){
    if(id!==generation||error.stale)return;
    if(error.denied)clearPrivate();
    $('monitor-status').textContent=error.message+(!$('monitor-workspace').hidden?' Displayed values are from the previous check.':'');
  }finally{if(id===generation){busy=false;$('monitor-refresh').disabled=false;}}
}
$('monitor-refresh').addEventListener('click',()=>refresh());
setInterval(()=>{if(!document.hidden)refresh();},60000);
/** Recheck access and reload when the page becomes visible again, sharing one check between events. */
function resume(){
  if(document.hidden)return;
  if(!resuming||resuming.generation!==generation){
    const request={};
    request.promise=refresh(true).finally(()=>{if(resuming===request)resuming=null;});
    request.generation=generation;resuming=request;
  }
  return resuming.promise;
}
document.addEventListener('visibilitychange',resume);
window.addEventListener('pageshow',event=>{if(event.persisted)resume();});
refresh();
