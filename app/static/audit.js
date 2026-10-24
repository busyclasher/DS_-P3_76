const $=id=>document.getElementById(id);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const stamp=value=>new Date(value).toLocaleString('en-SG',{timeZone:'Asia/Singapore',dateStyle:'medium',timeStyle:'medium'});
let busy=false,filters={},cursor=null,previous=[],next=null;
async function api(url){
  const response=await fetch(url,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});
  const data=await response.json();
  if(!response.ok){const error=new Error(response.status===401?'Sign in from parking search, then return here.':response.status===403?'Administrator access required.':typeof data.detail==='string'?data.detail:'History is unavailable. Try again.');error.denied=response.status===401||response.status===403;throw error;}
  return data;
}
function controls(){
  $('audit-fields').disabled=busy;$('audit-previous').disabled=busy||!previous.length;
  $('audit-next').disabled=busy||next===null;$('audit-retry').disabled=busy;
}
function render(items){
  $('audit-list').innerHTML=items.length?items.map(event=>{
    const before=event.before,after=event.after;
    const changed=Object.keys({...before,...after}).filter(key=>JSON.stringify(before?.[key])!==JSON.stringify(after?.[key]));
    return `<article class="admin-panel audit-event"><h2>${esc(event.action.replaceAll('_',' '))} · ${esc(event.entity_type)} ${esc(event.entity_id)}</h2><p>${esc(event.actor_username)} · ${esc(stamp(event.occurred_at))} · Event ${esc(event.id)}</p><p>Changed fields: ${esc(changed.join(', ')||'No value changes')}</p><details><summary>View previous and saved values</summary><div class="admin-grid"><div><h3>Before</h3><pre>${esc(before===null?'New record':JSON.stringify(before,null,2))}</pre></div><div><h3>After</h3><pre>${esc(JSON.stringify(after,null,2))}</pre></div></div></details></article>`;
  }).join(''):'<p>No change events match these filters.</p>';
  $('audit-page').textContent=`Page ${previous.length+1}`;
}
async function load(target=null,trail=[],query=filters){
  if(busy)return;busy=true;controls();$('audit-retry').hidden=true;
  try{
    const user=await api('/api/account/me');
    if(user.role!=='admin'){const error=new Error('Administrator access required.');error.denied=true;throw error;}
    const params=new URLSearchParams({...query,limit:'25'});if(target!==null)params.set('before',target);
    const data=await api('/api/admin/events?'+params);
    filters={...query};cursor=target;previous=[...trail];next=data.next_cursor;
    render(data.items);$('audit-workspace').hidden=false;
    $('audit-status').textContent=`Loaded ${data.items.length} change event(s).`;
  }catch(error){
    if(error.denied){$('audit-workspace').hidden=true;$('audit-list').innerHTML='';$('audit-page').textContent='';previous=[];next=null;}
    $('audit-status').textContent=error.message+(!$('audit-workspace').hidden?' Displayed events are from the previous successful request.':'');
    $('audit-retry').hidden=false;
  }finally{busy=false;controls();}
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
load();
