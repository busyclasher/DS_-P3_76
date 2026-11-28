/*
 * Administrator workspace: signs in, confirms the administrator role and lists the management
 * pages that are set up. Access is rechecked every minute and whenever the page is shown again.
 */
/** Shorthand for document.getElementById. */
const $=id=>document.getElementById(id);
/** Escape text for safe insertion into HTML. */
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ROUTES={carparks:'/admin/carparks',tariffs:'/admin/tariffs',monitoring:'/admin/monitoring',history:'/admin/history'};
let busy=false;
/** Disable the controls while a request is running. */
function controls(){
  $('workspace-login-fields').disabled=busy;$('workspace-refresh').disabled=busy;$('workspace-logout').disabled=busy;
}
/** Hide the private workspace, keeping only the signed-in identity if given. */
function clearWorkspace(user=null){
  $('workspace-private').hidden=true;$('workspace-modules').replaceChildren();$('workspace-checked').textContent='';
  $('workspace-identity').textContent=user?`Signed in as ${user.display_name} (${user.username})` : '';
  $('workspace-logout').hidden=!user;$('workspace-login').hidden=false;
}
/** Call the API with the CSRF header on writes, throwing the server's message on an error. */
async function api(url,method='GET',body){
  const headers={Accept:'application/json'};
  if(body!==undefined)headers['Content-Type']='application/json';
  if(method!=='GET')headers['X-CSRF-Token']=decodeURIComponent(document.cookie.split('; ').find(part=>part.startsWith('parksmart_csrf='))?.slice(15)??'');
  const response=await fetch(url,{method,headers,credentials:'same-origin',cache:'no-store',body:body===undefined?undefined:JSON.stringify(body)});
  if(response.status===204)return null;
  const data=await response.json();
  if(!response.ok){const error=new Error(typeof data.detail==='string'?data.detail:'Access could not be verified. Try again.');error.status=response.status;throw error;}
  return data;
}
/** Confirm the administrator role and draw the workspace modules. */
async function load(){
  const user=await api('/api/account/me');
  if(user.role!=='admin'){
    clearWorkspace(user);$('workspace-status').textContent='This account does not have administrator access. Use parking search or sign in with an administrator account.';return;
  }
  const data=await api('/api/admin/overview');
  $('workspace-modules').innerHTML=data.modules.filter(module=>Object.hasOwn(ROUTES,module.id)).map(module=>
    `<article class="admin-panel workspace-module"><h2>${esc(module.title)}</h2><p>${esc(module.description)}</p><p class="fine">${esc(module.note)}</p>${module.available?`<a href="${ROUTES[module.id]}">Open ${esc(module.title)} ↗</a>`:'<span class="fine">Unavailable until setup is complete</span>'}</article>`).join('');
  $('workspace-identity').textContent=`Signed in as ${data.user.display_name} (${data.user.username}) · Administrator`;
  $('workspace-checked').textContent='Checked '+new Date(data.checked_at).toLocaleString('en-SG',{timeZone:'Asia/Singapore',dateStyle:'medium',timeStyle:'medium'});
  $('workspace-login').hidden=true;$('workspace-private').hidden=false;$('workspace-logout').hidden=false;
  $('workspace-status').textContent='Administrator access confirmed. Choose a feature below.';
}
/** Run one request at a time, clearing the workspace if it fails. */
async function action(callback){
  if(busy)return;busy=true;controls();
  try{await callback();}
  catch(error){clearWorkspace();$('workspace-status').textContent=error.message;}
  finally{busy=false;controls();}
}
/** Reload the workspace. */
function refresh(){return action(load);}
$('workspace-refresh').addEventListener('click',refresh);
$('workspace-login-form').addEventListener('submit',event=>{
  event.preventDefault();if(busy||!$('workspace-login-form').reportValidity())return;
  const payload={username:$('workspace-username').value,password:$('workspace-password').value};$('workspace-password').value='';
  action(async()=>{await api('/api/account/login','POST',payload);await load();});
});
$('workspace-logout').addEventListener('click',()=>action(async()=>{
  await api('/api/account/logout','POST');clearWorkspace();$('workspace-login-form').reset();$('workspace-status').textContent='Signed out.';
}));
setInterval(()=>{if(!document.hidden)refresh();},60000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
window.addEventListener('pageshow',event=>{if(event.persisted)refresh();});
refresh();
