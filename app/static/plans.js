/* Parking plans: saved search settings (destination, arrival, stay, radius, priority and history window).
 * Running a plan performs a fresh search, so prices and availability are never stored. */
(() => {
  let owner=null,rows=[],editing=null,snapshot=null,busy=false,generation=0;
  let page=0;
  const PAGE_SIZE=10;
  /** Plans matching the filter and arrival status, in the chosen order. */
  function filtered(){
    const query=$('plans-filter').value.trim().toLowerCase(),status=$('plans-arrival-filter').value;
    const sort=$('plans-sort').value;
    return rows.filter(plan=>(plan.name+' '+plan.destination).toLowerCase().includes(query)&&
      (status==='ready'?searchable(plan.arrival):status==='review'?!searchable(plan.arrival):true)).sort((a,b)=>{
      const name=a.name.localeCompare(b.name,'en',{sensitivity:'base'})||a.id.localeCompare(b.id);
      if(sort==='arrival_asc'||sort==='arrival_desc')return (sort==='arrival_desc'?-1:1)*(Date.parse(a.arrival)-Date.parse(b.arrival))||name;
      return (sort==='name_desc'?-1:1)*name;
    });
  }
  /** A unique name for a copy of a plan, at most 60 characters. */
  function copyName(original){
    const names=new Set(rows.map(plan=>plan.name.toLowerCase()));
    for(let number=1;;number++){
      const suffix=number===1?' (copy)':` (copy ${number})`;
      let base=original;while(base.length+suffix.length>60)base=Array.from(base).slice(0,-1).join('');
      const name=base.trimEnd()+suffix;
      if(!names.has(name.toLowerCase()))return name;
    }
  }
  /** Show a status message. */
  const message=value=>{$('plans-status').textContent=value;};
  /** Enable the controls that apply to the current state. */
  function controls(){
    $('plans-open').hidden=!owner;$('plans-open').disabled=busy;
    $('plan-save-current').hidden=!owner;$('plan-save-current').disabled=!snapshot||busy;
    $('plans-previous').disabled=busy||page===0;$('plans-next').disabled=busy||(page+1)*PAGE_SIZE>=filtered().length;
    $('plan-fields').disabled=busy;$('plan-new').disabled=$('plans-reload').disabled=busy;
    document.querySelectorAll('[data-plan-action]').forEach(button=>{button.disabled=busy;});
  }
  /** Open the editor on a plan, or with the current search settings for a new one. */
  function editor(plan=null){
    editing=plan;$('plan-form').reset();
    $('plan-name').value=plan?.name??'';$('plan-destination').value=plan?.destination??'';
    $('plan-lat').value=plan?.lat??'';$('plan-lon').value=plan?.lon??'';
    $('plan-arrival').value=plan?.arrival?sgInput(new Date(plan.arrival)):sgInput(new Date(Date.now()+30*60000));
    $('plan-duration').value=plan?.duration??Number($('duration').value);
    $('plan-radius').value=plan?.radius??Number($('radius').value);
    $('plan-preference').value=plan?.preference??$('preference').value;
    $('plan-history').value=plan?.history_days??$('history-days').value;
    $('plan-editor-title').textContent=plan?.id?'Edit parking plan':'Add a parking plan';
    $('plan-submit').textContent=plan?.id?'Save changes':'Save plan';controls();
  }
  /** Whether a plan's arrival is between now and seven days ahead, so it can be searched. */
  function searchable(arrival){const stamp=Date.parse(arrival);return Number.isFinite(stamp)&&stamp>=Date.now()&&stamp<=Date.now()+7*86400000;}
  /** Draw the current page of plans. */
  function render(){
    const visible=filtered();page=Math.min(page,Math.max(0,Math.ceil(visible.length/PAGE_SIZE)-1));
    $('plans-count').textContent=`${visible.length} of ${rows.length} parking plan(s)`;
    $('plans-page').textContent=visible.length?`Page ${page+1} of ${Math.ceil(visible.length/PAGE_SIZE)}`:'No matches';
    $('plans-list').innerHTML=visible.length?visible.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE).map(plan=>`<article class="saved-location"><h3>${esc(plan.name)}</h3><p>${esc(plan.destination)}<br>${esc(historyTime(plan.arrival))} SGT · ${plan.duration} min · ${plan.radius} m<br>${esc(plan.preference)} · ${plan.history_days}-day history${searchable(plan.arrival)?'':' · Arrival needs review'}</p><div class="location-actions"><button type="button" data-plan-action="open" data-plan-id="${esc(plan.id)}">Review &amp; search</button><button type="button" data-plan-action="edit" data-plan-id="${esc(plan.id)}">Edit</button><button type="button" data-plan-action="duplicate" data-plan-id="${esc(plan.id)}">Duplicate as new plan</button><button type="button" data-plan-action="delete" data-plan-id="${esc(plan.id)}">Delete</button></div></article>`).join(''):rows.length?'<p>No plans match these filters. Change or clear the filters to see more plans.</p>':'<p>No parking plans yet. Save a displayed search or add a plan.</p>';
    controls();
  }
  /** Load the user's plans, ignoring a reply that arrives after the account changed. */
  async function reload(){
    if(!owner||busy)return;const id=++generation,user=owner;message('Loading your plans…');
    try{const data=await accountRequest('/api/plans');if(id===generation&&user===owner){rows=data;render();message('Review the arrival time before running a fresh search.');}}
    catch(error){if(id===generation&&user===owner)message(error.message);}
  }
  /** Reset when the signed-in account changes. */
  function accountChanged(user){
    const next=user?.id??null;
    if(next!==owner){++generation;rows=[];busy=false;editing=null;snapshot=next&&latestDestination?latestParkingSearch:null;page=0;
      $('plans-filter').value='';$('plans-arrival-filter').value='all';$('plans-sort').value='name_asc';
      $('plans-count').textContent='';$('plans-page').textContent='';
      $('plans-list').replaceChildren();editor();$('plans-dialog').close();message('');}
    owner=next;controls();
  }
  /** Forget the last search while a new one runs. */
  function searchStarted(){snapshot=null;controls();}
  /** Remember the completed search so it can be saved as a plan. */
  function searchCompleted(value){snapshot=value;controls();}
  /** Forget the last search once the destination is edited. */
  function destinationChanged(){snapshot=null;controls();}
  /** Run one save or delete at a time, then refresh the list. */
  async function write(action){
    if(!owner||busy)return;busy=true;const id=++generation,user=owner;controls();
    try{const saved=await action();if(id!==generation||user!==owner)return;
      editor(saved);message(saved?'Parking plan saved. Availability and prices will be recalculated when you search.':'Parking plan deleted.');
      try{const data=await accountRequest('/api/plans');if(id===generation&&user===owner){rows=data;render();}}
      catch(_){if(id===generation&&user===owner)message('Change saved, but the list could not refresh. Use Reload plans.');}
    }catch(error){if(id===generation&&user===owner)message(error.message);}
    finally{if(id===generation&&user===owner){busy=false;controls();}}
  }
  /** The editor's values as a plan request body. */
  function values(){return{name:$('plan-name').value,destination:$('plan-destination').value,lat:Number($('plan-lat').value),lon:Number($('plan-lon').value),
    arrival:$('plan-arrival').value+'+08:00',duration:Number($('plan-duration').value),radius:Number($('plan-radius').value),preference:$('plan-preference').value,history_days:Number($('plan-history').value)};}
  /** Select a value in a dropdown, adding it as an option first if it is missing. */
  function choose(id,value,label){
    const select=$(id);if(!Array.from(select.options).some(option=>option.value===String(value))){const option=document.createElement('option');option.value=String(value);option.textContent=label;select.append(option);}select.value=String(value);
  }
  $('plans-open').addEventListener('click',()=>{if(owner&&!busy){editor();$('plans-dialog').showModal();reload();}});
  $('plans-filter').addEventListener('input',()=>{page=0;render();});
  for(const id of ['plans-arrival-filter','plans-sort'])$(id).addEventListener('change',()=>{page=0;render();});
  $('plans-previous').addEventListener('click',()=>{if(!busy&&page>0){--page;render();}});
  $('plans-next').addEventListener('click',()=>{if(!busy&&(page+1)*PAGE_SIZE<filtered().length){++page;render();}});
  $('plans-close').addEventListener('click',()=>$('plans-dialog').close());
  $('plans-reload').addEventListener('click',()=>{if(!busy){editor();reload();}});
  $('plan-new').addEventListener('click',()=>{if(!busy){editor();message('Add a destination, coordinates and parking preferences.');}});
  $('plan-save-current').addEventListener('click',()=>{if(owner&&!busy&&snapshot){editor({...snapshot,name:snapshot.destination.slice(0,60)});$('plans-dialog').showModal();reload();}});
  $('plan-arrival-now').addEventListener('click',()=>{$('plan-arrival').value=sgInput(new Date(Date.now()+30*60000));});
  $('plan-form').addEventListener('submit',event=>{
    event.preventDefault();if(!$('plan-form').reportValidity())return;const payload=values(),existing=editing;
    write(()=>accountRequest(existing?.id?'/api/plans/'+encodeURIComponent(existing.id):'/api/plans',existing?.id?'PUT':'POST',existing?.id?{...payload,revision:existing.revision}:payload));
  });
  $('plan-run').addEventListener('click',()=>{
    if(!owner||busy||!$('plan-form').reportValidity())return;const draft=values();
    if(!searchable(draft.arrival)){message('Choose a future arrival within seven days, then run the search. Your saved plan has not changed.');$('plan-arrival').focus();return;}
    window.savedLocations.useDestination({name:draft.destination,lat:draft.lat,lon:draft.lon});
    $('arrival').min=sgInput(new Date());$('arrival').max=sgInput(new Date(Date.now()+7*86400000));$('arrival').value=$('plan-arrival').value;
    choose('duration',draft.duration,`${draft.duration} minutes`);choose('radius',draft.radius,`${draft.radius} m`);
    $('preference').value=draft.preference;$('history-days').value=String(draft.history_days);
    $('plans-dialog').close();search();
  });
  $('plans-list').addEventListener('click',event=>{
    const button=event.target.closest('[data-plan-action]');if(!button||busy)return;
    const plan=rows.find(item=>item.id===button.dataset.planId);if(!plan)return;
    if(button.dataset.planAction==='delete'){
      if(window.confirm(`Delete parking plan “${plan.name}”?`))write(async()=>{await accountRequest('/api/plans/'+encodeURIComponent(plan.id)+'?revision='+plan.revision,'DELETE');return null;});
    }else if(button.dataset.planAction==='duplicate'){
      const {id,revision,created_at,updated_at,...inputs}=plan;
      editor({...inputs,name:copyName(plan.name)});
      message('New plan draft created. Review its name and arrival time, then choose Save plan. The original has not changed.');
      $('plan-name').focus();
    }else{editor(plan);message(searchable(plan.arrival)?'Review the plan, then run a fresh search. Save edits separately.':'This arrival is past or more than seven days away. Update it before searching.');$('plan-arrival').focus();}
  });
  $('destination').addEventListener('input',destinationChanged);
  window.savedPlans={accountChanged,searchStarted,searchCompleted};
  accountChanged(accountUser);searchCompleted(latestParkingSearch);
})();
