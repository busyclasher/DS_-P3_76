const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let schedules = [], carparks = [], selected = null, selectedPark = null, busy = false, selectionId = 0;
let formBaseline = null;
const status = message => { $('admin-status').textContent = message; };
function tariffDraft() {
  return JSON.stringify(['tariff-id','tariff-label','tariff-standard','tariff-peak','tariff-cap','tariff-source','tariff-notes'].map(id=>String($(id).value))
    .concat(['tariff-central','tariff-sunday','tariff-verified'].map(id=>!!$(id).checked)));
}
function unsavedTariff() { return formBaseline !== null && tariffDraft() !== formBaseline; }
function allowReplacement() {
  return !unsavedTariff() || window.confirm('Discard unsaved tariff changes and continue?');
}
function requireSavedTariff() {
  if (!unsavedTariff()) return true;
  status('Save or discard your tariff edits before archiving, restoring or assigning a tariff.');
  return false;
}
function csrfToken() {
  return decodeURIComponent(document.cookie.split('; ').find(part=>part.startsWith('parksmart_csrf='))?.slice(15) ?? '');
}
async function api(path, method='GET', body) {
  const headers = {'Accept':'application/json'};
  if (body !== undefined) headers['Content-Type']='application/json';
  if (method !== 'GET') headers['X-CSRF-Token']=csrfToken();
  const response = await fetch(path, {method, headers, credentials:'same-origin', body:body === undefined ? undefined : JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) throw new Error(response.status===401 ? 'Sign in from the parking search page, then return here.' :
    typeof data.detail === 'string' ? data.detail : 'Check the tariff fields and verification source.');
  return data;
}
function syncFields() {
  $('tariff-fields').disabled = busy || !!selected?.archived;
  $('assignment-fields').disabled = busy;
  $('tariff-peak').disabled = !$('tariff-central').checked;
  $('tariff-peak').required = $('tariff-central').checked;
  $('tariff-source').required = $('tariff-verified').checked;
  $('tariff-archive').disabled = busy || (!selected?.archived && (selected?.id === 'standard' || selected?.assigned_carparks > 0));
  $('tariff-new').disabled = $('tariff-reload').disabled = busy;
  $('tariff-discard').hidden = !unsavedTariff();
  $('tariff-discard').disabled = busy;
  $('tariff-draft-status').textContent = unsavedTariff() ? 'Unsaved tariff changes. Save or discard them before changing assignments or archive status.' : '';
  document.querySelectorAll('[data-tariff]').forEach(button=>{ button.disabled=busy; });
}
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
function renderList() {
  const query = $('tariff-filter').value.trim().toLowerCase();
  const visible = schedules.filter(t=>(!t.archived || $('show-archived').checked) && `${t.id} ${t.rules.label}`.toLowerCase().includes(query));
  $('tariff-list').innerHTML = visible.length ? visible.map(t=>`<button type="button" data-tariff="${esc(t.id)}"><strong>${esc(t.rules.label)}</strong><span>${esc(t.id)} · ${t.archived ? 'Archived' : 'Active'} · ${t.rules.verified ? 'Verified' : 'Unverified'}</span><span>${t.assigned_carparks} assigned car park(s)</span></button>`).join('') : '<p>No matching tariff schedules.</p>';
  syncFields();
}
function parkSelection() {
  selectedPark = carparks.find(p=>p.id === $('assignment-park').value.trim()) ?? null;
  $('assignment-current').textContent = selectedPark ? `${selectedPark.address} · Current tariff: ${selectedPark.tariff_id ?? 'none'}` : 'Choose a valid car park ID from the suggestions.';
  if (selectedPark && schedules.some(t=>!t.archived && t.id===selectedPark.tariff_id)) $('assignment-tariff').value = selectedPark.tariff_id;
}
async function loadData() {
  const [rates, parks] = await Promise.all([api('/api/admin/tariffs'), api('/api/admin/carparks')]);
  schedules = rates; carparks = parks;
  renderList();
  $('admin-carparks').innerHTML = carparks.map(p=>`<option value="${esc(p.id)}">${esc(p.address)}</option>`).join('');
  $('assignment-tariff').innerHTML = schedules.filter(t=>!t.archived).map(t=>`<option value="${esc(t.id)}">${esc(t.id)} · ${esc(t.rules.label)}</option>`).join('');
  parkSelection();
}
async function mutation(action) {
  if (busy) return;
  busy=true; ++selectionId; syncFields();
  try { await action(); }
  catch(error) { status(error.message); }
  finally { busy=false; syncFields(); }
}
$('tariff-central').addEventListener('change',syncFields);
$('tariff-verified').addEventListener('change',syncFields);
$('show-archived').addEventListener('change',renderList);
$('tariff-filter').addEventListener('input',renderList);
$('assignment-park').addEventListener('input',parkSelection);
function tariffEdited() {
  ++selectionId; syncFields();
  status(unsavedTariff() ? 'Unsaved tariff changes.' : 'No unsaved tariff changes.');
}
$('tariff-form').addEventListener('input',tariffEdited);
$('tariff-form').addEventListener('change',tariffEdited);
$('tariff-discard').addEventListener('click',()=>{
  if(busy || !unsavedTariff() || !window.confirm('Discard your unsaved tariff changes?'))return;
  ++selectionId; editor(selected); status('Unsaved changes discarded. Use Reload data to check for newer server changes.');
});
window.addEventListener('beforeunload',event=>{
  if(unsavedTariff()){event.preventDefault();event.returnValue='';}
});
$('tariff-new').addEventListener('click',()=>{ if(busy || !allowReplacement())return; ++selectionId; editor(); status('New tariff ready to create.'); });
$('tariff-list').addEventListener('click',async event=>{
  const button = event.target.closest('[data-tariff]');
  if (!button || busy || !allowReplacement()) return;
  const id=++selectionId;
  status('Loading tariff…');
  try { const tariff=await api('/api/admin/tariffs/'+encodeURIComponent(button.dataset.tariff)); if(id===selectionId) { editor(tariff); status('Tariff loaded.'); } }
  catch(error) { if(id===selectionId) status(error.message); }
});
$('tariff-reload').addEventListener('click',()=>{
  if(busy || !allowReplacement())return;
  return mutation(async()=>{
    const id=selected?.id;
    await loadData();
    editor(id ? await api('/api/admin/tariffs/'+encodeURIComponent(id)) : null);
    status('Tariffs and car park assignments reloaded.');
  });
});
$('tariff-form').addEventListener('submit',event=>{
  event.preventDefault();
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
    try { await loadData(); } catch (_) { status('Tariff saved, but the list could not refresh. Use Reload data.'); }
  });
});
$('tariff-archive').addEventListener('click',()=>{
  if(!requireSavedTariff())return;
  if (!selected || busy || (!selected.archived && !window.confirm(`Archive ${selected.id}? It will no longer be available for new assignments.`))) return;
  mutation(async()=>{
    const saved = await api('/api/admin/tariffs/'+encodeURIComponent(selected.id)+'/archive','PATCH',{archived:!selected.archived, revision:selected.revision});
    editor(saved);
    status(saved.archived ? 'Tariff archived.' : 'Tariff restored.');
    try { await loadData(); } catch (_) { status('Archive status saved, but the list could not refresh. Use Reload data.'); }
  });
});
$('assignment-form').addEventListener('submit',event=>{
  event.preventDefault();
  if(!requireSavedTariff())return;
  if (!$('assignment-form').reportValidity()) return;
  if(!selectedPark) { status('Choose a valid car park ID.'); return; }
  const park=selectedPark;
  const payload={tariff_id:$('assignment-tariff').value, expected_tariff_id:park.tariff_id};
  mutation(async()=>{
    const saved=await api('/api/admin/carparks/'+encodeURIComponent(park.id)+'/tariff','PUT',payload);
    Object.assign(park, saved); parkSelection(); status('Car park tariff assigned.');
    try { await loadData(); if(selected) editor(await api('/api/admin/tariffs/'+encodeURIComponent(selected.id))); }
    catch (_) { status('Tariff assigned, but the list could not refresh. Use Reload data.'); }
  });
});
(async()=>{
  try {
    const user=await api('/api/account/me');
    if(user.role !== 'admin') throw new Error('Administrator access required. Sign in with an existing administrator account.');
    $('admin-identity').textContent=`Signed in as ${user.username}`;
    await loadData(); editor();
    $('tariff-workspace').hidden=false;
    status('Tariff management ready.');
  } catch(error) { status(error.message); }
})();
