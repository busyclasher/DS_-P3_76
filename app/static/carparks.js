/*
 * Car park management page: list, filter and page through car parks, then create, edit, deactivate
 * or protect one from reference imports. Every write carries the record's version, so an edit made
 * elsewhere is refused rather than overwritten. Access is rechecked every minute and when the page
 * is shown again.
 */
/** Shorthand for document.getElementById. */
const $ = id => document.getElementById(id);
/** Escape text for safe insertion into HTML. */
const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let parks=[],rates=[],selected=null,busy=false,page=0,selectionId=0,formBaseline=null;
let accessGranted=false,accessGeneration=0,accessUser=null,accessCheck=null;
/** An error marking a reply received after access changed. */
const staleAccess=()=>Object.assign(new Error('Previous administrator access state.'),{stale:true});
const PAGE_SIZE=25;
/** Show a status message. */
const status=message=>{$('park-status').textContent=message;};
/** Forget all loaded data and hide the workspace, showing the message. */
function clearAccess(message){
  ++accessGeneration;++selectionId;
  accessGranted=false;accessUser=null;busy=false;
  parks=[];rates=[];selected=null;formBaseline=null;page=0;
  $('park-workspace').hidden=true;
  ['park-identity','park-list','park-tariff','park-provenance','park-count','park-page'].forEach(id=>{
    $(id).textContent='';$(id).innerHTML='';
  });
  ['park-id','park-address','park-lat','park-lon','park-type','park-short-term','park-night','park-tariff','park-filter'].forEach(id=>{$(id).value='';});
  $('park-show-inactive').checked=false;$('park-protection-filter').value='all';
  $('park-editor-title').textContent='Add car park';
  ['park-toggle','park-protection','park-discard'].forEach(id=>{$(id).hidden=true;});
  controls();status(message);
}
/** Report a failed list refresh after a save, keeping the data already shown. */
function refreshFailure(error,message){
  if(error.stale)throw error;
  status(message+' Showing previously loaded data; unsaved edits are retained.');
}
/** The CSRF token from its cookie. */
function csrfToken(){return decodeURIComponent(document.cookie.split('; ').find(part=>part.startsWith('parksmart_csrf='))?.slice(15)??'');}
/** Call the API with the CSRF header on writes; clears access on 401, and on 403 for reads. */
async function api(path,method='GET',body){
  const generation=accessGeneration;
  const headers={'Accept':'application/json'};
  if(body!==undefined) headers['Content-Type']='application/json';
  if(method!=='GET') headers['X-CSRF-Token']=csrfToken();
  let response,data;
  try{
    response=await fetch(path,{method,headers,credentials:'same-origin',cache:'no-store',body:body===undefined?undefined:JSON.stringify(body)});
    if(generation!==accessGeneration)throw staleAccess();
    if(response.status===401||(response.status===403&&method==='GET')){
      clearAccess(response.status===401?'Session expired. Sign in from the administrator workspace, then return here.':'Administrator access required.');
      throw staleAccess();
    }
    // Recheck identity: write denial can also mean an invalid CSRF token.
    if(response.status===403&&method!=='GET'){
      await verifyAccess();
      if(generation!==accessGeneration)throw staleAccess();
    }
    data=await response.json();
  }catch(error){if(generation!==accessGeneration)throw staleAccess();throw error;}
  if(generation!==accessGeneration)throw staleAccess();
  if(!response.ok) throw new Error(response.status===401?'Sign in from parking search, then return here.':typeof data.detail==='string'?data.detail:'Check the address, Singapore coordinates, parking hours and tariff.');
  return data;
}
/** Car parks matching the text, status and protection filters. */
function filtered(){
  const query=$('park-filter').value.trim().toLowerCase(),protection=$('park-protection-filter').value;
  return parks.filter(p=>(p.active||$('park-show-inactive').checked)&&`${p.id} ${p.address}`.toLowerCase().includes(query)&&
    (protection==='protected'?p.reference_locked:protection==='imported'?!p.reference_locked:true));
}
/** The editor's current field values. */
function draft(){return{address:$('park-address').value,lat:Number($('park-lat').value),lon:Number($('park-lon').value),type:$('park-type').value,
  short_term:$('park-short-term').value,night_parking:$('park-night').value,tariff_id:$('park-tariff').value};}
/** Whether the selected car park has edits that are not saved. */
function unsavedFields(){return selected&&formBaseline&&Object.entries(draft()).some(([key,value])=>value!==formBaseline[key]);}
/** Enable the controls that apply to the current state. */
function controls(){
  const blocked=!accessGranted||busy;
  $('park-fields').disabled=blocked;
  $('park-protection').disabled=$('park-discard').disabled=blocked;
  $('park-new').disabled=$('park-reload').disabled=$('park-toggle').disabled=blocked;
  $('park-previous').disabled=blocked||page===0;
  $('park-next').disabled=blocked||(page+1)*PAGE_SIZE>=filtered().length;
  document.querySelectorAll('[data-park-id]').forEach(button=>{button.disabled=blocked;});
}
/** Draw the current page of the filtered list. */
function renderList(){
  const visible=filtered();page=Math.min(page,Math.max(0,Math.ceil(visible.length/PAGE_SIZE)-1));
  $('park-count').textContent=`${visible.length} matching car park(s)`;
  $('park-page').textContent=visible.length?`Page ${page+1} of ${Math.ceil(visible.length/PAGE_SIZE)}`:'No matches';
  $('park-list').innerHTML=visible.length?visible.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE).map(p=>`<button type="button" data-park-id="${esc(p.id)}"><strong>${esc(p.address)}</strong><span>${esc(p.id)} · ${p.active?'Active':'Inactive'} · ${esc(p.tariff_id??'No tariff')}</span><span>${p.reference_locked?'Protected administrator details':'Follows reference imports'}</span></button>`).join(''):'<p>No car parks match these filters.</p>';
  controls();
}
/** Open the editor on a car park, or empty for a new one. */
function editor(record=null){
  selected=record;$('park-form').reset();
  $('park-id').value=record?.id??'';$('park-id').readOnly=!!record;
  $('park-address').value=record?.address??'';$('park-lat').value=record?.lat??'';$('park-lon').value=record?.lon??'';
  $('park-type').value=record?.type??'SURFACE CAR PARK';$('park-short-term').value=record?.short_term??'WHOLE DAY';$('park-night').value=record?.night_parking??'YES';
  const active=rates.filter(r=>!r.archived);
  const current=record?.tariff_id??'';
  const retained=current&&!active.some(r=>r.id===current)
    ?`<option value="${esc(current)}">${esc(current)} · Current assignment (unchanged)</option>`:'';
  $('park-tariff').innerHTML=`<option value="">${record&&!current?'No car tariff (unchanged)':'Choose a tariff'}</option>`+
    retained+active.map(r=>`<option value="${esc(r.id)}">${esc(r.id)} · ${esc(r.rules.label)}</option>`).join('');
  $('park-tariff').value=record?current:active.some(r=>r.id==='standard')?'standard':'';
  $('park-tariff').required=!record||!!current;
  $('park-editor-title').textContent=record?`${record.active?'Edit':'Inactive'} car park · ${record.id}`:'Add car park';
  $('park-save').textContent=record?'Save changes':'Create car park';
  $('park-protection').hidden=$('park-discard').hidden=!record;
  $('park-protection').textContent=record?.reference_locked?'Allow reference updates':'Protect reference details';
  $('park-toggle').hidden=!record;$('park-toggle').textContent=record?.active?'Deactivate car park':'Reactivate car park';
  formBaseline=draft();
  $('park-provenance').textContent=record?`${record.reference_locked?'Administrator-protected details':'Reference-imported details'}${record.updated_by?' · Last changed by '+record.updated_by:''}. Saving changes affects subsequent searches.`:'New entries use operator HDB and start active. Availability is unknown until readings are available.';
  controls();
}
/** Load the car parks and tariffs. */
async function load(){
  const generation=accessGeneration;
  const [records,tariffs]=await Promise.all([api('/api/admin/carparks?full=true'),api('/api/admin/tariffs')]);
  if(generation!==accessGeneration)throw staleAccess();
  parks=records;rates=tariffs;renderList();
}
/** Run one write at a time, keeping loaded data and edits if it fails. */
async function mutation(action){
  if(busy||!accessGranted)return;
  const generation=accessGeneration;busy=true;++selectionId;controls();
  try{await action();}
  catch(error){if(generation===accessGeneration&&!error.stale)status(error.message+' Previously loaded data and unsaved edits are retained.');}
  finally{if(generation===accessGeneration){busy=false;controls();}}
}
$('park-filter').addEventListener('input',()=>{page=0;renderList();});
$('park-protection-filter').addEventListener('change',()=>{page=0;renderList();});
$('park-show-inactive').addEventListener('change',()=>{page=0;renderList();});
$('park-previous').addEventListener('click',()=>{if(accessGranted&&!busy&&page>0){page--;renderList();}});
$('park-next').addEventListener('click',()=>{if(accessGranted&&!busy&&(page+1)*PAGE_SIZE<filtered().length){page++;renderList();}});
$('park-new').addEventListener('click',()=>{if(accessGranted&&!busy){++selectionId;editor();status('Enter the new car park details.');}});
$('park-form').addEventListener('input',()=>{++selectionId;});
$('park-form').addEventListener('change',()=>{++selectionId;});
$('park-list').addEventListener('click',async event=>{
  const button=event.target.closest('[data-park-id]');if(!accessGranted||!button||busy)return;
  const id=++selectionId;
  try{const record=await api('/api/admin/carparks/'+encodeURIComponent(button.dataset.parkId));if(id===selectionId){editor(record);status('Car park loaded.');}}
  catch(error){if(id===selectionId&&!error.stale)status(error.message+' Previously loaded data and unsaved edits are retained.');}
});
$('park-reload').addEventListener('click',()=>mutation(async()=>{
  const id=selected?.id;await load();editor(id?await api('/api/admin/carparks/'+encodeURIComponent(id)):null);status('Car park records reloaded.');
}));
$('park-form').addEventListener('submit',event=>{
  event.preventDefault();if(!accessGranted||!$('park-form').reportValidity())return;
  const payload=draft();
  if(selected){
    if(payload.tariff_id===(selected.tariff_id??''))delete payload.tariff_id;
    else if(!payload.tariff_id){status('Choose an active tariff or keep the current assignment. Removing a car tariff is not supported.');return;}
  }
  if(selected&&!window.confirm(`Save changes to ${selected.id}? These details will be protected from reference imports.`))return;
  mutation(async()=>{
    if(selected)payload.version=selected.version;else payload.id=$('park-id').value;
    const record=await api(selected?'/api/admin/carparks/'+encodeURIComponent(selected.id):'/api/admin/carparks',selected?'PUT':'POST',payload);
    editor(record);status('Car park saved.');
    try{await load();}catch(error){refreshFailure(error,'Car park saved, but the list could not refresh. Use Reload records.');}
  });
});
$('park-discard').addEventListener('click',()=>{if(accessGranted&&!busy&&selected){++selectionId;editor(selected);status('Unsaved field edits discarded. Use Reload records to check for newer changes.');}});
$('park-protection').addEventListener('click',()=>{
  if(!accessGranted||!selected||busy)return;
  if(unsavedFields()){status('Save your edited fields or discard them before changing import protection.');return;}
  const protectedDetails=!selected.reference_locked;
  if(!window.confirm(protectedDetails?`Protect ${selected.id} from reference imports?`:`Allow reference updates for ${selected.id}? The next matching import may replace its address, coordinates, type and parking hours. Tariff and active status are retained. This does not run an import.`))return;
  mutation(async()=>{
    const record=await api('/api/admin/carparks/'+encodeURIComponent(selected.id)+'/import-protection','PATCH',{protected:protectedDetails,version:selected.version});
    editor(record);status(record.reference_locked?'Car park details protected from reference imports.':'Reference updates allowed. Details change only when a matching reference import runs.');
    try{await load();}catch(error){refreshFailure(error,'Import protection saved, but the list could not refresh. Use Reload records.');}
  });
});
$('park-toggle').addEventListener('click',()=>{
  if(!accessGranted||!selected||busy)return;
  if(unsavedFields()){status('Save your edited fields or discard them before changing active status.');return;}
  if(!window.confirm(selected.active?`Deactivate ${selected.id}? It will be hidden from parking search; its history is retained.`:`Reactivate ${selected.id} for parking search?`))return;
  mutation(async()=>{
    const record=await api('/api/admin/carparks/'+encodeURIComponent(selected.id)+'/status','PATCH',{active:!selected.active,version:selected.version});
    editor(record);status(record.active?'Car park reactivated.':'Car park deactivated; history retained.');
    try{await load();}catch(error){refreshFailure(error,'Status saved, but the list could not refresh. Use Reload records.');}
  });
});
/** Confirm the administrator role, loading the workspace the first time. */
async function checkAccess(){
  const generation=accessGeneration;
  try{
    const user=await api('/api/account/me');
    if(generation!==accessGeneration)return;
    if(user.role!=='admin'){clearAccess('Administrator access required.');return;}
    const identity=user.id??user.username;
    if(accessUser!==null&&identity!==accessUser)clearAccess('Administrator account changed. Loading current account data…');
    accessUser=identity;accessGranted=true;
    $('park-identity').textContent=`Signed in as ${user.username}`;
    if($('park-workspace').hidden){await load();editor();$('park-workspace').hidden=false;status('Car park management ready.');}
  }catch(error){if(!error.stale)status(error.message+(accessGranted?' Access could not be rechecked. Previously loaded data and unsaved edits are retained.':' Use the administrator workspace to sign in, then return to retry.'));}
  finally{controls();}
}
/** Run one access check at a time. */
function verifyAccess(){
  if(!accessCheck)accessCheck=checkAccess().finally(()=>{accessCheck=null;});
  return accessCheck;
}
setInterval(()=>{if(!document.hidden)verifyAccess();},60000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)verifyAccess();});
window.addEventListener('pageshow',event=>{if(event.persisted)verifyAccess();});
verifyAccess();
