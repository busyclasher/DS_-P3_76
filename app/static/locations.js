/* Private saved destinations; account and search helpers come from app.js. */
(() => {
  let owner = null, rows = [], editing = null, selectedSearch = null, lastTarget = null;
  let generation = 0, busy = false, privateSearch = false;
  const message = value => { $('locations-status').textContent = value; };
  function controls() {
    $('locations-open').hidden = !owner;
    $('locations-open').disabled = busy;
    $('location-save-current').hidden = !owner;
    $('location-save-current').disabled = !lastTarget || busy;
    $('location-fields').disabled = busy;
    $('location-new').disabled = $('locations-reload').disabled = busy;
    document.querySelectorAll('[data-location-action]').forEach(button=>{button.disabled=busy;});
  }
  function editor(location=null) {
    editing=location;
    $('location-form').reset();
    $('location-name').value=location?.name ?? '';
    $('location-lat').value=location?.lat ?? '';
    $('location-lon').value=location?.lon ?? '';
    $('location-editor-title').textContent=location?.id ? 'Edit saved location' : 'Add a location';
    $('location-submit').textContent=location?.id ? 'Save changes' : 'Save location';
    controls();
  }
  function render() {
    $('locations-list').innerHTML=rows.length ? rows.map(location=>`<article class="saved-location"><h3>${esc(location.name)}</h3><p>${location.lat}, ${location.lon}</p><div class="location-actions"><button type="button" data-location-action="use" data-location-id="${esc(location.id)}">Find parking</button><button type="button" data-location-action="edit" data-location-id="${esc(location.id)}">Edit</button><button type="button" data-location-action="delete" data-location-id="${esc(location.id)}">Delete</button></div></article>`).join('') : '<p>No saved locations yet. Add a destination or save one from your search results.</p>';
    controls();
  }
  async function reload() {
    if(!owner) return;
    const id=++generation, user=owner;
    message('Loading your saved locations…');
    try {
      const data=await accountRequest('/api/locations');
      if(id!==generation || user!==owner) return;
      rows=data;render();message('Your saved locations are up to date.');
    } catch(error) { if(id===generation && user===owner) message(error.message); }
  }
  function accountChanged(user) {
    const next=user?.id ?? null;
    if(next!==owner) {
      ++generation;rows=[];editing=null;busy=false;lastTarget=null;
      $('locations-list').replaceChildren();editor();message('');
      $('locations-dialog').close();
      if(selectedSearch || privateSearch) {
        selectedSearch=null;privateSearch=false;$('destination').value='';
        ++searchId; latestDestination=null; currentReadings.clear();
        $('availability-controls').hidden=true;$('submit').disabled=false;$('status').textContent='';
        $('results').replaceChildren();$('results-title').textContent='Choose a destination';$('results-subtitle').textContent='';
      }
      lastTarget=next ? latestDestination : null;
    }
    owner=next;controls();
  }
  function searchCompleted(target) { lastTarget=target;controls(); }
  function searchStarted() { privateSearch=!!selectedSearch && selectedSearch.name===$('destination').value;lastTarget=null;controls(); }
  function useDestination(target) {
    if(!owner) return;
    selectedSearch={...target};$('destination').value=target.name;
  }
  function coordinates(name) { return selectedSearch && selectedSearch.name===name ? {lat:selectedSearch.lat,lon:selectedSearch.lon} : null; }
  function destinationChanged() { selectedSearch=null;lastTarget=null;latestDestination=null;controls(); }
  async function write(action, removed=null) {
    if(busy || !owner) return;
    busy=true;const id=++generation,user=owner;controls();
    try {
      const result=await action();
      if(id!==generation || user!==owner) return;
      if(removed && selectedSearch?.id===removed.id) {
        selectedSearch=null;$('destination').value=`${removed.lat}, ${removed.lon}`;search();
      }
      if(result) {
        editor(result);
        if(selectedSearch?.id===result.id) {
          selectedSearch=result;$('destination').value=result.name;search();
        }
      } else editor();
      message('Saved locations updated.');
      try {
        const data=await accountRequest('/api/locations');
        if(id===generation && user===owner) {rows=data;render();}
      } catch (_) { if(id===generation && user===owner) message('Change saved, but the list could not refresh. Use Reload locations.'); }
    } catch(error) { if(id===generation && user===owner) message(error.message); }
    finally { if(id===generation && user===owner) {busy=false;controls();} }
  }
  $('locations-open').addEventListener('click',()=>{
    if(busy || !owner) return;
    editor();$('locations-dialog').showModal();reload();
  });
  $('locations-close').addEventListener('click',()=>$('locations-dialog').close());
  $('locations-reload').addEventListener('click',()=>{if(!busy) {editor();reload();}});
  $('location-new').addEventListener('click',()=>{if(!busy) {editor();message('Add a name and Singapore coordinates.');}});
  $('location-save-current').addEventListener('click',()=>{
    if(!owner || !lastTarget || busy) return;
    editor({name:lastTarget.name.slice(0,60),lat:lastTarget.lat,lon:lastTarget.lon});
    $('locations-dialog').showModal();reload();
  });
  $('location-form').addEventListener('submit',event=>{
    event.preventDefault();
    if(!$('location-form').reportValidity()) return;
    const payload={name:$('location-name').value,lat:Number($('location-lat').value),lon:Number($('location-lon').value)};
    const existing=editing;
    write(()=>accountRequest(existing?.id ? '/api/locations/'+encodeURIComponent(existing.id) : '/api/locations',existing?.id ? 'PUT' : 'POST',existing?.id ? {...payload,revision:existing.revision} : payload));
  });
  $('locations-list').addEventListener('click',event=>{
    const button=event.target.closest('[data-location-action]');
    if(!button || busy) return;
    const location=rows.find(row=>row.id===button.dataset.locationId);
    if(!location) return;
    if(button.dataset.locationAction==='use') {
      useDestination(location);
      $('locations-dialog').close();search();
    } else if(button.dataset.locationAction==='edit') {editor(location);message('Edit the name or coordinates, then save.');}
    else if(button.dataset.locationAction==='delete' && window.confirm(`Delete saved location “${location.name}”?`)) {
      write(async()=>{
        await accountRequest('/api/locations/'+encodeURIComponent(location.id)+'?revision='+location.revision,'DELETE');
        return null;
      }, location);
    }
  });
  $('destination').addEventListener('input',destinationChanged);
  window.savedLocations={accountChanged,searchCompleted,searchStarted,coordinates,useDestination};
  accountChanged(accountUser);
  searchCompleted(latestDestination);
})();
