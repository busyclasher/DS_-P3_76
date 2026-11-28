/*
 * Change history page: the administrator audit trail with filters and keyset paging. Access is
 * rechecked every minute and when the page is shown again; replies to outdated requests are
 * ignored.
 */
/** Shorthand for document.getElementById. */
const $=id=>document.getElementById(id);
/** Escape text for safe insertion into HTML. */
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
/** Format a time as date and time in Singapore time. */
const stamp=value=>new Date(value).toLocaleString('en-SG',{timeZone:'Asia/Singapore',dateStyle:'medium',timeStyle:'medium'});
let busy=false,checking=false,filters={},cursor=null,previous=[],next=null,generation=0,accessUser=null,resuming=null;
/** An error marking a reply to a request that a newer one has replaced. */
const staleRequest=()=>Object.assign(new Error('Previous history request.'),{stale:true});
/** Hide the events and forget the filters and paging. */
function clearPrivate(){
  $('audit-workspace').hidden=true;$('audit-list').innerHTML='';$('audit-page').textContent='';
  ['audit-entity','audit-id','audit-actor','audit-action'].forEach(id=>{$(id).value='';});
  filters={};cursor=null;previous=[];next=null;accessUser=null;
}
/** GET JSON for the current request generation, turning 401 and 403 into access errors. */
async function api(url,id){
  let response,data;
  try{
    response=await fetch(url,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});
    if(id!==generation)throw staleRequest();
    if(response.status===401||response.status===403){
      const error=new Error(response.status===401?'Sign in from parking search, then return here.':'Administrator access required.');error.denied=true;throw error;
    }
    data=await response.json();
  }catch(error){if(id!==generation)throw staleRequest();throw error;}
  if(id!==generation)throw staleRequest();
  if(!response.ok){const error=new Error(response.status===401?'Sign in from parking search, then return here.':response.status===403?'Administrator access required.':typeof data.detail==='string'?data.detail:'History is unavailable. Try again.');error.denied=response.status===401||response.status===403;throw error;}
  return data;
}
/** Enable the filters and paging buttons that apply. */
function controls(){
  $('audit-fields').disabled=busy;$('audit-previous').disabled=busy||!previous.length;
  $('audit-next').disabled=busy||next===null;$('audit-retry').disabled=busy;
}
/** Draw the events, listing which fields each change touched. */
function render(items){
  $('audit-list').innerHTML=items.length?items.map(event=>{
    const before=event.before,after=event.after;
    const changed=Object.keys({...before,...after}).filter(key=>JSON.stringify(before?.[key])!==JSON.stringify(after?.[key]));
    return `<article class="admin-panel audit-event"><h2>${esc(event.action.replaceAll('_',' '))} · ${esc(event.entity_type)} ${esc(event.entity_id)}</h2><p>${esc(event.actor_username)} · ${esc(stamp(event.occurred_at))} · Event ${esc(event.id)}</p><p>Changed fields: ${esc(changed.join(', ')||'No value changes')}</p><details><summary>View previous and saved values</summary><div class="admin-grid"><div><h3>Before</h3><pre>${esc(before===null?'New record':JSON.stringify(before,null,2))}</pre></div><div><h3>After</h3><pre>${esc(JSON.stringify(after,null,2))}</pre></div></div></details></article>`;
  }).join(''):'<p>No change events match these filters.</p>';
  $('audit-page').textContent=`Page ${previous.length+1}`;
}
/** Check access, then load one page of events for the filters; accessOnly only rechecks access. */
async function load(target=null,trail=[],query=filters,force=false,accessOnly=false){
  if(busy&&!force)return;
  const id=++generation;
  busy=!accessOnly||$('audit-workspace').hidden;checking=!busy;
  controls();if(!accessOnly)$('audit-retry').hidden=true;
  try{
    const user=await api('/api/account/me',id);
    if(id!==generation)return;
    if(user.role!=='admin'){const error=new Error('Administrator access required.');error.denied=true;throw error;}
    const identity=user.id??user.username;
    if(accessUser!==null&&identity!==accessUser){clearPrivate();target=null;trail=[];query={};}
    accessUser=identity;
    if(accessOnly&&!$('audit-workspace').hidden)return;
    busy=true;checking=false;controls();
    const params=new URLSearchParams({...query,limit:'25'});if(target!==null)params.set('before',target);
    const data=await api('/api/admin/events?'+params,id);
    if(id!==generation)return;
    filters={...query};cursor=target;previous=[...trail];next=data.next_cursor;
    render(data.items);$('audit-workspace').hidden=false;
    $('audit-status').textContent=`Loaded ${data.items.length} change event(s).`;
  }catch(error){
    if(id!==generation||error.stale)return;
    if(error.denied)clearPrivate();
    $('audit-status').textContent=error.message+(!$('audit-workspace').hidden?' Displayed events are from the previous successful request.':'');
    $('audit-retry').hidden=false;
  }finally{if(id===generation){busy=false;checking=false;controls();}}
}
$('audit-filter').addEventListener('submit',event=>{
  event.preventDefault();const query={};
  for(const [key,id] of [['entity','audit-entity'],['entity_id','audit-id'],['actor','audit-actor'],['action','audit-action']]){
    const value=$(id).value.trim();if(value)query[key]=value;
  }
  load(null,[],query);
});
$('audit-next').addEventListener('click',()=>{if(next!==null)load(next,[...previous,cursor]);});
$('audit-previous').addEventListener('click',()=>{if(previous.length)load(previous.at(-1),previous.slice(0,-1));});
$('audit-retry').addEventListener('click',()=>load(cursor,previous));
/** Recheck access and reload when the page becomes visible again, sharing one check between events. */
function resume(){
  if(document.hidden)return;
  if(!resuming||resuming.generation!==generation){
    const request={};
    request.promise=load(cursor,previous,filters,true,!busy).finally(()=>{if(resuming===request)resuming=null;});
    request.generation=generation;resuming=request;
  }
  return resuming.promise;
}
setInterval(()=>{if(!document.hidden&&!checking)load(cursor,previous,filters,false,true);},60000);
document.addEventListener('visibilitychange',resume);
window.addEventListener('pageshow',event=>{if(event.persisted)resume();});
load();
