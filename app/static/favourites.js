/* Favourite car parks: save or remove them from search results, then list, filter and search around them.
 * Signed-in users only; current car park details are read again on each reload. */
(() => {
  let owner=null, rows=[], generation=0, ready=false, loading=false, busy=false, page=0;
  let parks=new Map((window.parkingResults??[]).map(park=>[park.id,park])), loadFromDialog=false;
  const PAGE_SIZE=10;
  /** Show a status message in the dialog and on the page. */
  const message=value=>{$('favourites-status').textContent=value;$('favourites-feedback').textContent=value;};
  /** Whether the car park is a favourite. */
  const saved=ident=>rows.some(row=>row.carpark_id===ident);
  /** Whether a favourite can be used as a search destination. */
  const usable=row=>row.active && row.lat!=null && row.lon!=null;
  /** Favourites matching the filter text. */
  function filtered(){
    const query=$('favourites-filter').value.trim().toLowerCase();
    return rows.filter(row=>`${row.address} ${row.carpark_id}`.toLowerCase().includes(query));
  }
  /** Enable the controls that apply and label each favourite button. */
  function controls(){
    const blocked=busy||loading||!ready;
    $('favourites-open').hidden=!owner;
    $('favourites-reload').disabled=busy||loading||!owner;
    $('favourites-filter').disabled=busy||loading;
    $('favourites-previous').disabled=blocked||page===0;
    $('favourites-next').disabled=blocked||(page+1)*PAGE_SIZE>=filtered().length;
    $('favourites-list').setAttribute('aria-busy',String(busy||loading));
    document.querySelectorAll('[data-favourite]').forEach(button=>{
      const active=saved(button.dataset.favourite);
      button.hidden=!owner;button.disabled=blocked||!owner;
      button.textContent=!ready?'Favourites unavailable':active?'Remove favourite':'Save favourite';
      button.setAttribute('aria-pressed',String(active));
      button.setAttribute('aria-label',`${active?'Remove':'Save'} favourite ${button.dataset.favourite}`);
    });
    document.querySelectorAll('[data-favourite-action]').forEach(button=>{
      const row=rows.find(row=>row.carpark_id===button.dataset.favouriteId);
      button.disabled=blocked||!owner||(button.dataset.favouriteAction==='use'&&!usable(row??{}));
    });
  }
  /** Draw the current page of favourites. */
  function render(){
    const visible=filtered();page=Math.min(page,Math.max(0,Math.ceil(visible.length/PAGE_SIZE)-1));
    $('favourites-count').textContent=`${visible.length} of ${rows.length} favourite(s)`;
    $('favourites-page').textContent=visible.length?`Page ${page+1} of ${Math.ceil(visible.length/PAGE_SIZE)}`:'No matches';
    $('favourites-list').innerHTML=visible.length?visible.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE).map(row=>
      `<article class="saved-location"><h3>${esc(row.address)}</h3><p>${esc(row.carpark_id)}${usable(row)?'':' · Unavailable in search'}</p><div class="location-actions"><button type="button" data-favourite-action="use" data-favourite-id="${esc(row.carpark_id)}">Find parking nearby</button><button type="button" data-favourite-action="remove" data-favourite-id="${esc(row.carpark_id)}">Remove favourite</button></div></article>`
    ).join(''):!ready?'<p>Load your favourites to view saved car parks.</p>':rows.length?'<p>No favourites match this address or ID.</p>':'<p>No favourites yet. Save a car park from your search results.</p>';
    controls();
  }
  /** Report a failed request; a 401 signs the user out. */
  function fail(error){
    if(error.status===401){accountUser=null;renderAccount();return;}
    message(`${error.message}${ready?' Showing your last loaded favourites.':''} Use Reload favourites to retry.`);
  }
  /** Load the user's favourites, ignoring a reply that arrives after the account changed. */
  async function reload(inDialog=false){
    if(!owner||busy)return;
    const id=++generation,user=owner;loadFromDialog=inDialog===true;loading=true;controls();message('Loading your favourites…');
    try{
      const data=await accountRequest('/api/favourites');
      if(id!==generation||user!==owner)return;
      rows=data;ready=true;render();message('Your favourites are up to date.');
    }catch(error){if(id===generation&&user===owner)fail(error);}
    finally{if(id===generation&&user===owner){loading=false;controls();}}
  }
  /** Reset when the signed-in account changes and load the new user's favourites. */
  function accountChanged(user){
    const next=user?.id??null;
    if(next===owner){controls();return;}
    ++generation;owner=next;rows=[];ready=false;busy=false;loading=false;page=0;
    $('favourites-filter').value='';$('favourites-dialog').close();message('');render();
    if(owner)reload();
  }
  /** Save or remove a favourite. */
  async function change(ident,remove){
    if(!owner||busy||loading||!ready)return;
    const park=parks.get(ident);
    if(!remove&&!park)return;
    const id=++generation,user=owner;busy=true;controls();message(remove?'Removing favourite…':'Saving favourite…');
    try{
      const result=await accountRequest(remove?'/api/favourites/'+encodeURIComponent(ident):'/api/favourites',
        remove?'DELETE':'POST',remove?null:{carpark_id:ident});
      if(id!==generation||user!==owner)return;
      rows=rows.filter(row=>row.carpark_id!==ident);
      if(!remove)rows.unshift({...result,address:park.address,lat:park.lat,lon:park.lon,active:true});
      render();message(remove?'Favourite removed.':'Car park saved to favourites.');
    }catch(error){if(id===generation&&user===owner)fail(error);}
    finally{if(id===generation&&user===owner){busy=false;controls();}}
  }
  $('favourites-open').addEventListener('click',()=>{
    if(!owner)return;$('favourites-dialog').showModal();reload(true);
  });
  $('favourites-close').addEventListener('click',()=>$('favourites-dialog').close());
  $('favourites-dialog').addEventListener('close',()=>{
    if(loading&&loadFromDialog&&!$('favourites-dialog').open){++generation;loading=false;controls();}
  });
  $('favourites-reload').addEventListener('click',()=>reload(true));
  $('favourites-filter').addEventListener('input',()=>{page=0;render();});
  $('favourites-previous').addEventListener('click',()=>{if(!busy&&!loading&&page>0){--page;render();}});
  $('favourites-next').addEventListener('click',()=>{if(!busy&&!loading&&(page+1)*PAGE_SIZE<filtered().length){++page;render();}});
  $('results').addEventListener('click',event=>{
    const button=event.target.closest('[data-favourite]');
    if(button)change(button.dataset.favourite,saved(button.dataset.favourite));
  });
  $('favourites-list').addEventListener('click',event=>{
    const button=event.target.closest('[data-favourite-action]');
    if(!button||busy||loading||!ready||!owner)return;
    const row=rows.find(row=>row.carpark_id===button.dataset.favouriteId);if(!row)return;
    if(button.dataset.favouriteAction==='remove')change(row.carpark_id,true);
    else if(button.dataset.favouriteAction==='use'&&usable(row)){
      window.savedLocations.useDestination({name:row.carpark_id,lat:row.lat,lon:row.lon});
      $('favourites-dialog').close();search();
    }
  });
  window.favourites={accountChanged,
    resultsChanged:results=>{parks=new Map(results.map(park=>[park.id,park]));controls();}};
  accountChanged(accountUser);
})();
