/* Saved locations: create, edit, filter, sort and delete private destinations, and search near one.
 * Uses the account and search helpers defined in app.js. */
(() => {
  let owner = null, rows = [], editing = null, selectedSearch = null, lastTarget = null;
  let generation = 0, busy = false, privateSearch = false;
  let page=0,lookupGeneration=0,looking=false,matches=[];
  const PAGE_SIZE=10;
  /** Saved locations matching the filter, sorted by name. */
  function filtered(){
    const query=$('locations-filter').value.trim().toLowerCase();
    const direction=$('locations-sort').value==='name_desc'?-1:1;
    return rows.filter(row=>row.name.toLowerCase().includes(query)).sort((a,b)=>
      direction*(a.name.localeCompare(b.name,'en',{sensitivity:'base'})||a.id.localeCompare(b.id)));
  }
  /** Cancel any place lookup and clear its results. */
  function clearLookup(clearQuery=true){
    ++lookupGeneration;looking=false;matches=[];
    if(clearQuery)$('location-lookup-query').value='';
    $('location-lookup-results').replaceChildren();$('location-lookup-status').textContent='';
  }
  /** Show a status message. */
  const message = value => { $('locations-status').textContent = value; };
  /** Enable the controls that apply to the current state. */
  function controls() {
    $('locations-open').hidden = !owner;
    $('locations-open').disabled = busy;
    $('location-save-current').hidden = !owner;
    $('location-save-current').disabled = !lastTarget || busy;
    $('location-fields').disabled = busy;
    $('location-lookup-query').disabled=busy;
    $('location-lookup-submit').disabled=busy||looking;
    $('locations-previous').disabled=busy||page===0;
    $('locations-next').disabled=busy||(page+1)*PAGE_SIZE>=filtered().length;
    $('location-new').disabled = $('locations-reload').disabled = busy;
    document.querySelectorAll('[data-location-action], [data-location-choice]').forEach(button=>{button.disabled=busy;});
  }
  /** Open the editor on a saved location, or empty for a new one. */
  function editor(location=null) {
    clearLookup();editing=location;
    $('location-form').reset();
    $('location-name').value=location?.name ?? '';
    $('location-lat').value=location?.lat ?? '';
    $('location-lon').value=location?.lon ?? '';
    $('location-editor-title').textContent=location?.id ? 'Edit saved location' : 'Add a location';
    $('location-submit').textContent=location?.id ? 'Save changes' : 'Save location';
    controls();
  }
  /** Draw the current page of saved locations. */
  function render() {
    const visible=filtered();page=Math.min(page,Math.max(0,Math.ceil(visible.length/PAGE_SIZE)-1));
    $('locations-count').textContent=`${visible.length} of ${rows.length} saved location(s)`;
    $('locations-page').textContent=visible.length?`Page ${page+1} of ${Math.ceil(visible.length/PAGE_SIZE)}`:'No matches';
    $('locations-list').innerHTML=visible.length ? visible.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE).map(location=>`<article class="saved-location"><h3>${esc(location.name)}</h3><p>${location.lat}, ${location.lon}</p><div class="location-actions"><button type="button" data-location-action="use" data-location-id="${esc(location.id)}">Find parking</button><button type="button" data-location-action="edit" data-location-id="${esc(location.id)}">Edit</button><button type="button" data-location-action="delete" data-location-id="${esc(location.id)}">Delete</button></div></article>`).join('') : rows.length?'<p>No saved names match your filter. Try another name or clear the filter.</p>':'<p>No saved locations yet. Add a destination or save one from your search results.</p>';
    controls();
  }
  /** Load the user's saved locations, ignoring a reply that arrives after the account changed. */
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
  /** Reset when the signed-in account changes, clearing any search that used a private location. */
  function accountChanged(user) {
    const next=user?.id ?? null;
    if(next!==owner) {
      ++generation;rows=[];editing=null;busy=false;lastTarget=null;page=0;
      $('locations-filter').value='';$('locations-sort').value='name_asc';
      $('locations-count').textContent='';$('locations-page').textContent='';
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
  /** Remember the destination of the completed search so it can be saved. */
  function searchCompleted(target) { lastTarget=target;controls(); }
  /** Note whether the new search uses a saved location. */
  function searchStarted() { privateSearch=!!selectedSearch && selectedSearch.name===$('destination').value;lastTarget=null;controls(); }
  /** Search near a saved location or favourite next. */
  function useDestination(target) {
    if(!owner) return;
    selectedSearch={...target};$('destination').value=target.name;
  }
  /** Coordinates of the chosen saved location, if the destination box still shows its name. */
  function coordinates(name) { return selectedSearch && selectedSearch.name===name ? {lat:selectedSearch.lat,lon:selectedSearch.lon} : null; }
  /** Forget the chosen saved location once the destination is edited. */
  function destinationChanged() { selectedSearch=null;lastTarget=null;latestDestination=null;controls(); }
  /** Run one save or delete at a time, then refresh the list and any search that used the location. */
  async function write(action, removed=null) {
    if(busy || !owner) return;
    clearLookup();busy=true;const id=++generation,user=owner;controls();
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
  $('locations-close').addEventListener('click',()=>{clearLookup();$('locations-dialog').close();});
  $('locations-dialog').addEventListener('close',()=>{clearLookup();controls();});
  $('locations-filter').addEventListener('input',()=>{page=0;render();});
  $('locations-sort').addEventListener('change',()=>{page=0;render();});
  $('locations-previous').addEventListener('click',()=>{if(!busy&&page>0){--page;render();}});
  $('locations-next').addEventListener('click',()=>{if(!busy&&(page+1)*PAGE_SIZE<filtered().length){++page;render();}});
  $('location-lookup-query').addEventListener('input',()=>{clearLookup(false);controls();});
  for(const id of ['location-lat','location-lon'])$(id).addEventListener('input',()=>{clearLookup(false);controls();});
  $('location-lookup-form').addEventListener('submit',async event=>{
    event.preventDefault();if(!owner||busy||looking||!$('location-lookup-form').reportValidity())return;
    const query=$('location-lookup-query').value.trim();
    if(!query){$('location-lookup-status').textContent='Enter an address, car park ID or destination preset.';return;}
    clearLookup(false);looking=true;const id=lookupGeneration,user=owner;controls();
    $('location-lookup-status').textContent='Looking up known destinations…';
    try{
      const data=await request('/api/destinations?q='+encodeURIComponent(query));
      if(id!==lookupGeneration||user!==owner)return;
      matches=data.slice(0,15);
      $('location-lookup-results').innerHTML=matches.map((target,index)=>`<button type="button" data-location-choice="${index}"><strong>${esc(target.label??target.name)}</strong><span>${esc(target.lat)}, ${esc(target.lon)}</span></button>`).join('');
      $('location-lookup-status').textContent=matches.length?'Choose a match to fill coordinates. Nothing is saved until you select Save location.':'No known destination matched. Try a car park ID, another address or enter coordinates manually.';
    }catch(error){if(id===lookupGeneration&&user===owner)$('location-lookup-status').textContent=error.message;}
    finally{if(id===lookupGeneration&&user===owner){looking=false;controls();}}
  });
  $('location-lookup-results').addEventListener('click',event=>{
    const button=event.target.closest('[data-location-choice]');if(!button||busy||!owner)return;
    const target=matches[Number(button.dataset.locationChoice)];if(!target)return;
    $('location-lat').value=target.lat;$('location-lon').value=target.lon;
    if(!$('location-name').value.trim())$('location-name').value=target.name.slice(0,60);
    const label=target.label??target.name;clearLookup(false);$('location-lookup-status').textContent=`Coordinates filled from ${label}. Review the name and coordinates, then save.`;controls();
  });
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
