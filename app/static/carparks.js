const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let parks=[],rates=[],selected=null,busy=false,page=0,selectionId=0,formBaseline=null;
const PAGE_SIZE=25;
const status=message=>{$('park-status').textContent=message;};
function csrfToken(){return decodeURIComponent(document.cookie.split('; ').find(part=>part.startsWith('parksmart_csrf='))?.slice(15)??'');}
async function api(path,method='GET',body){
  const headers={'Accept':'application/json'};
  if(body!==undefined) headers['Content-Type']='application/json';
  if(method!=='GET') headers['X-CSRF-Token']=csrfToken();
  const response=await fetch(path,{method,headers,credentials:'same-origin',cache:'no-store',body:body===undefined?undefined:JSON.stringify(body)});
  const data=await response.json();
  if(!response.ok) throw new Error(response.status===401?'Sign in from parking search, then return here.':typeof data.detail==='string'?data.detail:'Check the address, Singapore coordinates, parking hours and tariff.');
  return data;
}
function filtered(){
  const query=$('park-filter').value.trim().toLowerCase(),protection=$('park-protection-filter').value;
  return parks.filter(p=>(p.active||$('park-show-inactive').checked)&&`${p.id} ${p.address}`.toLowerCase().includes(query)&&
    (protection==='protected'?p.reference_locked:protection==='imported'?!p.reference_locked:true));
}
function draft(){return{address:$('park-address').value,lat:Number($('park-lat').value),lon:Number($('park-lon').value),type:$('park-type').value,
  short_term:$('park-short-term').value,night_parking:$('park-night').value,tariff_id:$('park-tariff').value};}
function unsavedFields(){return selected&&formBaseline&&Object.entries(draft()).some(([key,value])=>value!==formBaseline[key]);}
function controls(){
  $('park-fields').disabled=busy;
  $('park-protection').disabled=$('park-discard').disabled=busy;
  $('park-new').disabled=$('park-reload').disabled=$('park-toggle').disabled=busy;
  $('park-previous').disabled=busy||page===0;
  $('park-next').disabled=busy||(page+1)*PAGE_SIZE>=filtered().length;
  document.querySelectorAll('[data-park-id]').forEach(button=>{button.disabled=busy;});
}
function renderList(){
  const visible=filtered();page=Math.min(page,Math.max(0,Math.ceil(visible.length/PAGE_SIZE)-1));
  $('park-count').textContent=`${visible.length} matching car park(s)`;
  $('park-page').textContent=visible.length?`Page ${page+1} of ${Math.ceil(visible.length/PAGE_SIZE)}`:'No matches';
  $('park-list').innerHTML=visible.length?visible.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE).map(p=>`<button type="button" data-park-id="${esc(p.id)}"><strong>${esc(p.address)}</strong><span>${esc(p.id)} · ${p.active?'Active':'Inactive'} · ${esc(p.tariff_id??'No tariff')}</span><span>${p.reference_locked?'Protected administrator details':'Follows reference imports'}</span></button>`).join(''):'<p>No car parks match these filters.</p>';
  controls();
}
function editor(record=null){
  selected=record;$('park-form').reset();
  $('park-id').value=record?.id??'';$('park-id').readOnly=!!record;
  $('park-address').value=record?.address??'';$('park-lat').value=record?.lat??'';$('park-lon').value=record?.lon??'';
  $('park-type').value=record?.type??'SURFACE CAR PARK';$('park-short-term').value=record?.short_term??'WHOLE DAY';$('park-night').value=record?.night_parking??'YES';
  const active=rates.filter(r=>!r.archived);
  $('park-tariff').innerHTML='<option value="">Choose a tariff</option>'+active.map(r=>`<option value="${esc(r.id)}">${esc(r.id)} · ${esc(r.rules.label)}</option>`).join('');
  $('park-tariff').value=active.some(r=>r.id===record?.tariff_id)?record.tariff_id:record?'':active.some(r=>r.id==='standard')?'standard':'';
  $('park-editor-title').textContent=record?`${record.active?'Edit':'Inactive'} car park · ${record.id}`:'Add car park';
  $('park-save').textContent=record?'Save changes':'Create car park';
  $('park-protection').hidden=$('park-discard').hidden=!record;
  $('park-protection').textContent=record?.reference_locked?'Allow reference updates':'Protect reference details';
  $('park-toggle').hidden=!record;$('park-toggle').textContent=record?.active?'Deactivate car park':'Reactivate car park';
  formBaseline=draft();
  $('park-provenance').textContent=record?`${record.reference_locked?'Administrator-protected details':'Reference-imported details'}${record.updated_by?' · Last changed by '+record.updated_by:''}. Saving changes affects subsequent searches.`:'New entries use operator HDB and start active. Availability is unknown until readings are available.';
  controls();
}
async function load(){
  const [records,tariffs]=await Promise.all([api('/api/admin/carparks?full=true'),api('/api/admin/tariffs')]);
  parks=records;rates=tariffs;renderList();
}
async function mutation(action){
  if(busy)return;busy=true;++selectionId;controls();
  try{await action();}catch(error){status(error.message);}finally{busy=false;controls();}
}
$('park-filter').addEventListener('input',()=>{page=0;renderList();});
$('park-protection-filter').addEventListener('change',()=>{page=0;renderList();});
$('park-show-inactive').addEventListener('change',()=>{page=0;renderList();});
$('park-previous').addEventListener('click',()=>{if(!busy&&page>0){page--;renderList();}});
$('park-next').addEventListener('click',()=>{if(!busy&&(page+1)*PAGE_SIZE<filtered().length){page++;renderList();}});
$('park-new').addEventListener('click',()=>{if(!busy){++selectionId;editor();status('Enter the new car park details.');}});
$('park-list').addEventListener('click',async event=>{
  const button=event.target.closest('[data-park-id]');if(!button||busy)return;
  const id=++selectionId;
  try{const record=await api('/api/admin/carparks/'+encodeURIComponent(button.dataset.parkId));if(id===selectionId){editor(record);status('Car park loaded.');}}
  catch(error){if(id===selectionId)status(error.message);}
});
$('park-reload').addEventListener('click',()=>mutation(async()=>{
  const id=selected?.id;await load();editor(id?await api('/api/admin/carparks/'+encodeURIComponent(id)):null);status('Car park records reloaded.');
}));
$('park-form').addEventListener('submit',event=>{
  event.preventDefault();if(!$('park-form').reportValidity())return;
  const payload=draft();
  if(selected&&!window.confirm(`Save changes to ${selected.id}? These details will be protected from reference imports.`))return;
  mutation(async()=>{
    if(selected)payload.version=selected.version;else payload.id=$('park-id').value;
    const record=await api(selected?'/api/admin/carparks/'+encodeURIComponent(selected.id):'/api/admin/carparks',selected?'PUT':'POST',payload);
    editor(record);status('Car park saved.');
    try{await load();}catch(_){status('Car park saved, but the list could not refresh. Use Reload records.');}
  });
});
$('park-discard').addEventListener('click',()=>{if(!busy&&selected){editor(selected);status('Unsaved field edits discarded. Use Reload records to check for newer changes.');}});
$('park-protection').addEventListener('click',()=>{
  if(!selected||busy)return;
  if(unsavedFields()){status('Save your edited fields or discard them before changing import protection.');return;}
  const protectedDetails=!selected.reference_locked;
  if(!window.confirm(protectedDetails?`Protect ${selected.id} from reference imports?`:`Allow reference updates for ${selected.id}? The next matching import may replace its address, coordinates, type and parking hours. Tariff and active status are retained. This does not run an import.`))return;
  mutation(async()=>{
    const record=await api('/api/admin/carparks/'+encodeURIComponent(selected.id)+'/import-protection','PATCH',{protected:protectedDetails,version:selected.version});
    editor(record);status(record.reference_locked?'Car park details protected from reference imports.':'Reference updates allowed. Details change only when a matching reference import runs.');
    try{await load();}catch(_){status('Import protection saved, but the list could not refresh. Use Reload records.');}
  });
});
$('park-toggle').addEventListener('click',()=>{
  if(!selected||busy)return;
  if(unsavedFields()){status('Save your edited fields or discard them before changing active status.');return;}
  if(!window.confirm(selected.active?`Deactivate ${selected.id}? It will be hidden from parking search; its history is retained.`:`Reactivate ${selected.id} for parking search?`))return;
  mutation(async()=>{
    const record=await api('/api/admin/carparks/'+encodeURIComponent(selected.id)+'/status','PATCH',{active:!selected.active,version:selected.version});
    editor(record);status(record.active?'Car park reactivated.':'Car park deactivated; history retained.');
    try{await load();}catch(_){status('Status saved, but the list could not refresh. Use Reload records.');}
  });
});
(async()=>{
  try{const user=await api('/api/account/me');if(user.role!=='admin')throw new Error('Administrator access required.');
    $('park-identity').textContent=`Signed in as ${user.username}`;await load();editor();$('park-workspace').hidden=false;status('Car park management ready.');}
  catch(error){status(error.message);}
})();
