/*
 * Tariff management page: create, edit, archive or restore per-minute car tariffs and assign them
 * to car parks. Writes carry the tariff's revision or the car park's expected tariff, so a change
 * made elsewhere is refused rather than overwritten. Access is rechecked every minute and when the
 * page is shown again.
 */
/** Shorthand for document.getElementById. */
const $ = id => document.getElementById(id);
/** Escape text for safe insertion into HTML. */
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let schedules = [], carparks = [], selected = null, selectedPark = null, busy = false, selectionId = 0;
let formBaseline = null;
let accessGranted = false, accessGeneration = 0, accessUser = null, accessCheck = null;
/** An error marking a reply received after access changed. */
const staleAccess = () => Object.assign(new Error('Previous administrator access state.'), {stale:true});
/** Show a status message. */
const status = message => { $('admin-status').textContent = message; };
/** Forget all loaded data and hide the workspace, showing the message. */
function clearAccess(message) {
  ++accessGeneration; ++selectionId;
  accessGranted=false; accessUser=null; busy=false;
  schedules=[]; carparks=[]; selected=null; selectedPark=null; formBaseline=null;
  $('tariff-workspace').hidden=true;
  ['admin-identity','tariff-list','admin-carparks','assignment-tariff'].forEach(id=>{
    $(id).textContent=''; $(id).innerHTML='';
  });
  ['tariff-id','tariff-label','tariff-standard','tariff-peak','tariff-cap','tariff-source','tariff-notes','tariff-filter','assignment-park','assignment-tariff'].forEach(id=>{$(id).value='';});
  ['tariff-central','tariff-sunday','tariff-verified','show-archived'].forEach(id=>{$(id).checked=false;});
  ['tariff-impact','tariff-verification','assignment-current','tariff-draft-status'].forEach(id=>{$(id).textContent='';});
  $('tariff-editor-title').textContent='New tariff';
  $('tariff-archive').hidden=true;
  syncFields(); status(message);
}
/** Report a failed list refresh after a save, keeping the data already shown. */
function refreshFailure(error, message) {
  if(error.stale)throw error;
  status(message+' Showing previously loaded data; unsaved edits are retained.');
}
/** The editor's current field values, serialised for comparison. */
function tariffDraft() {
  return JSON.stringify(['tariff-id','tariff-label','tariff-standard','tariff-peak','tariff-cap','tariff-source','tariff-notes'].map(id=>String($(id).value))
    .concat(['tariff-central','tariff-sunday','tariff-verified'].map(id=>!!$(id).checked)));
}
/** Whether the tariff editor has changes that are not saved. */
function unsavedTariff() { return formBaseline !== null && tariffDraft() !== formBaseline; }
/** Whether it is fine to replace the editor's contents, asking first if there are unsaved changes. */
function allowReplacement() {
  return !unsavedTariff() || window.confirm('Discard unsaved tariff changes and continue?');
}
/** Refuse archive and assignment actions while the tariff editor has unsaved changes. */
function requireSavedTariff() {
  if (!unsavedTariff()) return true;
  status('Save or discard your tariff edits before archiving, restoring or assigning a tariff.');
  return false;
}
/** The CSRF token from its cookie. */
function csrfToken() {
  return decodeURIComponent(document.cookie.split('; ').find(part=>part.startsWith('parksmart_csrf='))?.slice(15) ?? '');
}
/** Call the API with the CSRF header on writes; clears access on 401, and on 403 for reads. */
async function api(path, method='GET', body) {
  const generation=accessGeneration;
  const headers = {'Accept':'application/json'};
  if (body !== undefined) headers['Content-Type']='application/json';
  if (method !== 'GET') headers['X-CSRF-Token']=csrfToken();
  let response, data;
  try {
    response = await fetch(path, {method, headers, credentials:'same-origin', cache:'no-store', body:body === undefined ? undefined : JSON.stringify(body)});
    if(generation!==accessGeneration)throw staleAccess();
    if(response.status===401 || (response.status===403 && method==='GET')) {
      clearAccess(response.status===401 ? 'Session expired. Sign in from the administrator workspace, then return here.' : 'Administrator access required. Sign in with an administrator account.');
      throw staleAccess();
    }
    // A rejected write may be a CSRF failure rather than a revoked role.
    if(response.status===403 && method!=='GET') {
      await verifyAccess();
      if(generation!==accessGeneration)throw staleAccess();
    }
    data = await response.json();
  } catch(error) { if(generation!==accessGeneration)throw staleAccess(); throw error; }
  if(generation!==accessGeneration)throw staleAccess();
  if (!response.ok) throw new Error(response.status===401 ? 'Sign in from the parking search page, then return here.' :
    typeof data.detail === 'string' ? data.detail : 'Check the tariff fields and verification source.');
  return data;
}
/** Enable the fields and buttons that apply to the current state. */
function syncFields() {
  $('tariff-fields').disabled = !accessGranted || busy || !!selected?.archived;
  $('assignment-fields').disabled = !accessGranted || busy;
  $('tariff-peak').disabled = !$('tariff-central').checked;
  $('tariff-peak').required = $('tariff-central').checked;
  $('tariff-source').required = $('tariff-verified').checked;
  $('tariff-archive').disabled = !accessGranted || busy || (!selected?.archived && (selected?.id === 'standard' || selected?.assigned_carparks > 0));
  $('tariff-new').disabled = $('tariff-reload').disabled = !accessGranted || busy;
  $('tariff-discard').hidden = !unsavedTariff();
  $('tariff-discard').disabled = !accessGranted || busy;
  $('tariff-draft-status').textContent = unsavedTariff() ? 'Unsaved tariff changes. Save or discard them before changing assignments or archive status.' : '';
  document.querySelectorAll('[data-tariff]').forEach(button=>{ button.disabled=!accessGranted || busy; });
}
/** Open the editor on a tariff, or empty for a new one. */
function editor(tariff=null) {
  selected = tariff;
  const rules = tariff?.rules ?? {};
  $('tariff-form').reset();
  $('tariff-id').value = tariff?.id ?? '';
  $('tariff-id').readOnly = !!tariff;
  $('tariff-label').value = rules.label ?? '';
  $('tariff-standard').value = rules.cents_per_minute ?? 2;
  $('tariff-central').checked = !!rules.central;
  $('tariff-peak').value = rules.peak_cents_per_minute ?? 4;
  $('tariff-cap').value = rules.night_cap_cents ?? '';
  $('tariff-sunday').checked = !!rules.free_sunday;
  $('tariff-verified').checked = !!rules.verified;
  $('tariff-source').value = rules.verification_source ?? '';
  $('tariff-notes').value = rules.verification_notes ?? '';
  $('tariff-editor-title').textContent = tariff ? `${tariff.archived ? 'Archived tariff' : 'Edit tariff'} · ${tariff.id}` : 'New tariff';
  $('tariff-save').textContent = tariff ? 'Save changes' : 'Create tariff';
  $('tariff-archive').hidden = !tariff;
  $('tariff-archive').textContent = tariff?.archived ? 'Restore tariff' : 'Archive tariff';
  $('tariff-impact').textContent = !tariff ? 'Choose a unique ID. New schedules start active and unassigned.' :
    tariff.archived ? 'Restore this schedule before editing or assigning it.' :
    `${tariff.assigned_carparks} car park(s) use this schedule. Saving updates their future estimates.${tariff.id==='standard' ? ' This is the default for new imports and cannot be archived.' : tariff.assigned_carparks ? ' Reassign all car parks before archiving.' : ''}`;
  $('tariff-verification').textContent = rules.verified_by && rules.verified_at ? `Last verified by ${rules.verified_by} · ${new Date(rules.verified_at).toLocaleString('en-SG',{timeZone:'Asia/Singapore'})} SGT` : 'No recorded verification.';
  formBaseline = tariffDraft();
  syncFields();
}
/** Draw the tariff list for the filter and archive setting. */
function renderList() {
  const query = $('tariff-filter').value.trim().toLowerCase();
  const visible = schedules.filter(t=>(!t.archived || $('show-archived').checked) && `${t.id} ${t.rules.label}`.toLowerCase().includes(query));
  $('tariff-list').innerHTML = visible.length ? visible.map(t=>`<button type="button" data-tariff="${esc(t.id)}"><strong>${esc(t.rules.label)}</strong><span>${esc(t.id)} · ${t.archived ? 'Archived' : 'Active'} · ${t.rules.verified ? 'Verified' : 'Unverified'}</span><span>${t.assigned_carparks} assigned car park(s)</span></button>`).join('') : '<p>No matching tariff schedules.</p>';
  syncFields();
}
/** Show the chosen car park's current tariff and preselect it. */
function parkSelection() {
  selectedPark = carparks.find(p=>p.id === $('assignment-park').value.trim()) ?? null;
  $('assignment-current').textContent = selectedPark ? `${selectedPark.address} · Current tariff: ${selectedPark.tariff_id ?? 'none'}` : 'Choose a valid car park ID from the suggestions.';
  if (selectedPark && schedules.some(t=>!t.archived && t.id===selectedPark.tariff_id)) $('assignment-tariff').value = selectedPark.tariff_id;
}
/** Load the tariffs and car parks and fill the assignment lists. */
async function loadData() {
  const generation=accessGeneration;
  const [rates, parks] = await Promise.all([api('/api/admin/tariffs'), api('/api/admin/carparks')]);
  if(generation!==accessGeneration)throw staleAccess();
  schedules = rates; carparks = parks;
  renderList();
  $('admin-carparks').innerHTML = carparks.map(p=>`<option value="${esc(p.id)}">${esc(p.address)}</option>`).join('');
  $('assignment-tariff').innerHTML = schedules.filter(t=>!t.archived).map(t=>`<option value="${esc(t.id)}">${esc(t.id)} · ${esc(t.rules.label)}</option>`).join('');
  parkSelection();
}
/** Run one write at a time, keeping loaded data and edits if it fails. */
async function mutation(action) {
  if (busy || !accessGranted) return;
  const generation=accessGeneration;
  busy=true; ++selectionId; syncFields();
  try { await action(); }
  catch(error) { if(generation===accessGeneration && !error.stale) status(error.message+' Previously loaded data and unsaved edits are retained.'); }
  finally { if(generation===accessGeneration){busy=false; syncFields();} }
}
$('tariff-central').addEventListener('change',syncFields);
$('tariff-verified').addEventListener('change',syncFields);
$('show-archived').addEventListener('change',renderList);
$('tariff-filter').addEventListener('input',renderList);
$('assignment-park').addEventListener('input',parkSelection);
/** Refresh the unsaved-changes state after a field changes. */
function tariffEdited() {
  if(!accessGranted)return;
  ++selectionId; syncFields();
  status(unsavedTariff() ? 'Unsaved tariff changes.' : 'No unsaved tariff changes.');
}
$('tariff-form').addEventListener('input',tariffEdited);
$('tariff-form').addEventListener('change',tariffEdited);
$('tariff-discard').addEventListener('click',()=>{
  if(!accessGranted || busy || !unsavedTariff() || !window.confirm('Discard your unsaved tariff changes?'))return;
  ++selectionId; editor(selected); status('Unsaved changes discarded. Use Reload data to check for newer server changes.');
});
window.addEventListener('beforeunload',event=>{
  if(unsavedTariff()){event.preventDefault();event.returnValue='';}
});
$('tariff-new').addEventListener('click',()=>{ if(!accessGranted || busy || !allowReplacement())return; ++selectionId; editor(); status('New tariff ready to create.'); });
$('tariff-list').addEventListener('click',async event=>{
  const button = event.target.closest('[data-tariff]');
  if (!accessGranted || !button || busy || !allowReplacement()) return;
  const id=++selectionId;
  status('Loading tariff…');
  try { const tariff=await api('/api/admin/tariffs/'+encodeURIComponent(button.dataset.tariff)); if(id===selectionId) { editor(tariff); status('Tariff loaded.'); } }
  catch(error) { if(id===selectionId && !error.stale) status(error.message+' Previously loaded data and unsaved edits are retained.'); }
});
$('tariff-reload').addEventListener('click',()=>{
  if(!accessGranted || busy || !allowReplacement())return;
  return mutation(async()=>{
    const id=selected?.id;
    await loadData();
    editor(id ? await api('/api/admin/tariffs/'+encodeURIComponent(id)) : null);
    status('Tariffs and car park assignments reloaded.');
  });
});
$('tariff-form').addEventListener('submit',event=>{
  event.preventDefault();
  if(!accessGranted)return;
  if (!$('tariff-form').reportValidity() || selected?.archived) return;
  const payload = {label:$('tariff-label').value, cents_per_minute:Number($('tariff-standard').value),
    central:$('tariff-central').checked, peak_cents_per_minute:$('tariff-central').checked ? Number($('tariff-peak').value) : null,
    night_cap_cents:$('tariff-cap').value === '' ? null : Number($('tariff-cap').value), free_sunday:$('tariff-sunday').checked,
    verified:$('tariff-verified').checked, verification_source:$('tariff-source').value, verification_notes:$('tariff-notes').value};
  if (selected?.assigned_carparks && !window.confirm(`Update the tariff used by ${selected.assigned_carparks} car park(s)? This changes subsequent estimates.`)) return;
  mutation(async()=>{
    if(selected) payload.revision=selected.revision; else payload.id=$('tariff-id').value;
    const saved=await api(selected ? '/api/admin/tariffs/'+encodeURIComponent(selected.id) : '/api/admin/tariffs', selected ? 'PUT' : 'POST', payload);
    editor(saved);
    status('Tariff saved.');
    try { await loadData(); } catch (error) { refreshFailure(error,'Tariff saved, but the list could not refresh. Use Reload data.'); }
  });
});
$('tariff-archive').addEventListener('click',()=>{
  if(!accessGranted)return;
  if(!requireSavedTariff())return;
  if (!selected || busy || (!selected.archived && !window.confirm(`Archive ${selected.id}? It will no longer be available for new assignments.`))) return;
  mutation(async()=>{
    const saved = await api('/api/admin/tariffs/'+encodeURIComponent(selected.id)+'/archive','PATCH',{archived:!selected.archived, revision:selected.revision});
    editor(saved);
    status(saved.archived ? 'Tariff archived.' : 'Tariff restored.');
    try { await loadData(); } catch (error) { refreshFailure(error,'Archive status saved, but the list could not refresh. Use Reload data.'); }
  });
});
$('assignment-form').addEventListener('submit',event=>{
  event.preventDefault();
  if(!accessGranted)return;
  if(!requireSavedTariff())return;
  if (!$('assignment-form').reportValidity()) return;
  if(!selectedPark) { status('Choose a valid car park ID.'); return; }
  const park=selectedPark;
  const payload={tariff_id:$('assignment-tariff').value, expected_tariff_id:park.tariff_id};
  mutation(async()=>{
    const saved=await api('/api/admin/carparks/'+encodeURIComponent(park.id)+'/tariff','PUT',payload);
    Object.assign(park, saved); parkSelection(); status('Car park tariff assigned.');
    try { await loadData(); if(selected) editor(await api('/api/admin/tariffs/'+encodeURIComponent(selected.id))); }
    catch (error) { refreshFailure(error,'Tariff assigned, but the list could not refresh. Use Reload data.'); }
  });
});
/** Confirm the administrator role, loading the workspace the first time. */
async function checkAccess() {
  const generation=accessGeneration;
  try {
    const user=await api('/api/account/me');
    if(generation!==accessGeneration)return;
    if(user.role !== 'admin') { clearAccess('Administrator access required. Sign in with an existing administrator account.'); return; }
    const identity=user.id ?? user.username;
    if(accessUser!==null && identity!==accessUser)clearAccess('Administrator account changed. Loading current account data…');
    accessUser=identity; accessGranted=true;
    $('admin-identity').textContent=`Signed in as ${user.username}`;
    if($('tariff-workspace').hidden) {
      await loadData(); editor();
      $('tariff-workspace').hidden=false;
      status('Tariff management ready.');
    }
  } catch(error) { if(!error.stale)status(error.message+(accessGranted ? ' Access could not be rechecked. Previously loaded data and unsaved edits are retained.' : ' Use the administrator workspace to sign in, then return to retry.')); }
  finally { syncFields(); }
}
/** Run one access check at a time. */
function verifyAccess() {
  if(!accessCheck)accessCheck=checkAccess().finally(()=>{accessCheck=null;});
  return accessCheck;
}
setInterval(()=>{if(!document.hidden)verifyAccess();},60000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)verifyAccess();});
window.addEventListener('pageshow',event=>{if(event.persisted)verifyAccess();});
verifyAccess();
