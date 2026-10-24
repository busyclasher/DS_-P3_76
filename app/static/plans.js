/* Saved search inputs; every run goes through the current parking-search API. */
(() => {
  let owner=null,rows=[],editing=null,snapshot=null,busy=false,generation=0;
  const message=value=>{$('plans-status').textContent=value;};
  function controls(){
    $('plans-open').hidden=!owner;$('plans-open').disabled=busy;
    $('plan-save-current').hidden=!owner;$('plan-save-current').disabled=!snapshot||busy;
    $('plan-fields').disabled=busy;$('plan-new').disabled=$('plans-reload').disabled=busy;
    document.querySelectorAll('[data-plan-action]').forEach(button=>{button.disabled=busy;});
  }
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
  function searchable(arrival){const stamp=Date.parse(arrival);return Number.isFinite(stamp)&&stamp>=Date.now()&&stamp<=Date.now()+7*86400000;}
  function render(){
    $('plans-list').innerHTML=rows.length?rows.map(plan=>`<article class="saved-location"><h3>${esc(plan.name)}</h3><p>${esc(plan.destination)}<br>${esc(historyTime(plan.arrival))} SGT · ${plan.duration} min · ${plan.radius} m<br>${esc(plan.preference)} · ${plan.history_days}-day history${searchable(plan.arrival)?'':' · Arrival needs review'}</p><div class="location-actions"><button type="button" data-plan-action="open" data-plan-id="${esc(plan.id)}">Review &amp; search</button><button type="button" data-plan-action="edit" data-plan-id="${esc(plan.id)}">Edit</button><button type="button" data-plan-action="delete" data-plan-id="${esc(plan.id)}">Delete</button></div></article>`).join(''):'<p>No parking plans yet. Save a displayed search or add a plan.</p>';
    controls();
  }
  async function reload(){
    if(!owner||busy)return;const id=++generation,user=owner;message('Loading your plans…');
    try{const data=await accountRequest('/api/plans');if(id===generation&&user===owner){rows=data;render();message('Review the arrival time before running a fresh search.');}}
    catch(error){if(id===generation&&user===owner)message(error.message);}
  }
  function accountChanged(user){
    const next=user?.id??null;
    if(next!==owner){++generation;rows=[];busy=false;editing=null;snapshot=next&&latestDestination?latestParkingSearch:null;
      $('plans-list').replaceChildren();editor();$('plans-dialog').close();message('');}
    owner=next;controls();
  }
  function searchStarted(){snapshot=null;controls();}
  function searchCompleted(value){snapshot=value;controls();}
  function destinationChanged(){snapshot=null;controls();}
  async function write(action){
    if(!owner||busy)return;busy=true;const id=++generation,user=owner;controls();
    try{const saved=await action();if(id!==generation||user!==owner)return;
      editor(saved);message(saved?'Parking plan saved. Availability and prices will be recalculated when you search.':'Parking plan deleted.');
      try{const data=await accountRequest('/api/plans');if(id===generation&&user===owner){rows=data;render();}}
      catch(_){if(id===generation&&user===owner)message('Change saved, but the list could not refresh. Use Reload plans.');}
    }catch(error){if(id===generation&&user===owner)message(error.message);}
    finally{if(id===generation&&user===owner){busy=false;controls();}}
  }
  function values(){return{name:$('plan-name').value,destination:$('plan-destination').value,lat:Number($('plan-lat').value),lon:Number($('plan-lon').value),
    arrival:$('plan-arrival').value+'+08:00',duration:Number($('plan-duration').value),radius:Number($('plan-radius').value),preference:$('plan-preference').value,history_days:Number($('plan-history').value)};}
  function choose(id,value,label){
    const select=$(id);if(!Array.from(select.options).some(option=>option.value===String(value))){const option=document.createElement('option');option.value=String(value);option.textContent=label;select.append(option);}select.value=String(value);
  }
  $('plans-open').addEventListener('click',()=>{if(owner&&!busy){editor();$('plans-dialog').showModal();reload();}});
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
    }else{editor(plan);message(searchable(plan.arrival)?'Review the plan, then run a fresh search. Save edits separately.':'This arrival is past or more than seven days away. Update it before searching.');$('plan-arrival').focus();}
  });
  $('destination').addEventListener('input',destinationChanged);
  window.savedPlans={accountChanged,searchStarted,searchCompleted};
  accountChanged(accountUser);searchCompleted(latestParkingSearch);
})();
