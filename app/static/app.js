const $ = id => document.getElementById(id);
const money = value => new Intl.NumberFormat('en-SG', {style:'currency', currency:'SGD'}).format(value);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let searchId = 0, historyId = 0, selectedPark = null, suggestId = 0, latestDestination = null, latestParkingSearch = null;
function sgInput(date) { return new Date(date.getTime()+8*3600000).toISOString().slice(0,16); }
$('arrival').value = sgInput(new Date(Date.now()+30*60000));
$('arrival').min = sgInput(new Date());
$('arrival').max = sgInput(new Date(Date.now()+7*86400000));
async function request(url) {
  const response = await fetch(url);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Please check your search details.');
  return data;
}
let currentReadings = new Map(), refreshingAvailability = false;
function renderAvailability(a, failed = false) {
  const age = a.updated_at ? Math.max(0, Math.floor((Date.now()-Date.parse(a.updated_at))/1000)) : null;
  const unknown = a.available === null || age === null;
  const stale = unknown || a.stale || age > 600;
  const state = unknown ? 'unknown' : stale ? 'stale' : a.available === 0 ? 'full' : 'available';
  const label = {unknown:'Unknown', stale:'Stale reading', full:'Full', available:'Available'}[state];
  const timestamp = unknown ? 'No current reading' : 'Updated ' + new Intl.DateTimeFormat('en-SG', {
    timeZone:'Asia/Singapore', day:'2-digit', month:'short', hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false
  }).format(new Date(a.updated_at)) + ` SGT · ${Math.floor(age/60)} min ago`;
  const percent = unknown ? null : Math.max(0, Math.min(100, a.available/a.total*100));
  return `<div class="availability"><span>${unknown ? 'Availability unknown' : `${a.available} of ${a.total} ${lotWord()} lots available`}</span><span class="availability-state ${state}">${label}</span></div>
    ${unknown ? '' : `<div class="meter ${state}" role="meter" aria-label="Available ${lotWord()} lots${stale ? ' (stale reading)' : ''}" aria-valuemin="0" aria-valuemax="${a.total}" aria-valuenow="${a.available}"><span style="width:${percent}%"></span></div>`}
    <p class="freshness">${failed ? 'Refresh unavailable · ' : ''}${esc(timestamp)}${state === 'stale' ? '<br>Current availability is unconfirmed.' : ''}</p>`;
}
function costTime(value) {
  return new Intl.DateTimeFormat('en-SG', {timeZone:'Asia/Singapore', day:'2-digit',
    month:'short', hour:'2-digit', minute:'2-digit', hour12:false}).format(new Date(value));
}
function renderCost(cost) {
  const tariff = cost.tariff;
  // Session and time-band tariffs (motorcycles, URA) describe themselves.
  const rules = tariff.summary ? [...tariff.summary] : [`Standard: ${money(tariff.standard_cents_per_minute/100)} per minute`];
  if (!tariff.summary && tariff.peak_cents_per_minute !== null) rules.push(`Peak: ${money(tariff.peak_cents_per_minute/100)} per minute, Mon–Sat 07:00–17:00`);
  if (!tariff.summary && tariff.night_cap_amount !== null) rules.push(`Overnight cap: ${money(tariff.night_cap_amount)}, 22:30–07:00 each night`);
  if (tariff.free_sunday_daytime) rules.push('Sunday daytime free: 07:00–22:30');
  return `<details class="cost-details"><summary>Cost breakdown · ${cost.amount == null ? 'price not published' : money(cost.amount)}</summary>
    <p>${esc(cost.basis)} · ${cost.verified ? 'Verified configured tariff' : 'Unverified estimate'}</p>
    <p>${esc(costTime(cost.arrival))} – ${esc(costTime(cost.departure))} SGT · ${cost.duration_minutes} minutes</p>
    <ul class="tariff-rules">${rules.map(rule=>`<li>${esc(rule)}</li>`).join('')}</ul>
    <table><caption class="sr-only">Parking cost by charging period</caption><thead><tr><th scope="col">Period</th><th scope="col">Minutes</th><th scope="col">Cost</th></tr></thead><tbody>${cost.breakdown.map(period=> {
      const minutes = [];
      if (period.standard_minutes) minutes.push(`${period.standard_minutes} standard`);
      if (period.peak_minutes) minutes.push(`${period.peak_minutes} peak`);
      if (period.free_minutes) minutes.push(`${period.free_minutes} free`);
      if (period.unpublished_minutes) minutes.push(`${period.unpublished_minutes} no published rate`);
      return `<tr><th scope="row">${period.period === 'overnight' ? 'Overnight' : 'Daytime'}<small>${esc(costTime(period.start))}<br>– ${esc(costTime(period.end))}</small></th><td>${period.minutes}<small>${esc(minutes.join(' · '))}</small></td><td>${period.amount == null ? 'Not published' : money(period.amount)}${period.cap_applied ? `<small>Cap applied<br>Saved ${money(period.cap_savings)}</small>` : ''}</td></tr>`;
    }).join('')}</tbody><tfoot><tr><th scope="row" colspan="2">Estimated total</th><td>${cost.amount == null ? 'Unknown' : money(cost.amount)}</td></tr></tfoot></table>
    <p class="fine">${esc(cost.caveat)} Starts at the selected minute.</p></details>`;
}
function forecastLabel(prediction) {
  return prediction.method==='latest-reading fallback'?'recent lots · fallback':prediction.available==null?'arrival estimate unavailable':'estimated lots at arrival';
}
function lotWord() {
  // Set by search(); absent before the first search, which defaults to cars.
  return globalThis.window?.parkingVehicle === 'M' ? 'motorcycle' : 'car';
}
function renderForecast(prediction) {
  const evidence=prediction.evidence;
  if(!evidence)return `<p class="freshness">${esc(prediction.method)} · ${prediction.sample_days} matching dates</p>`;
  const source=['historical','latest'].includes(evidence.source)?evidence.source:'unavailable';
  const label={historical:'Historical baseline',latest:'Recent-reading fallback',unavailable:'Estimate unavailable'}[source];
  const days=evidence.sample_days;
  const weekday=['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'][evidence.matching_weekday]??'Selected weekday';
  const hour=String(evidence.matching_hour).padStart(2,'0');
  return `<section class="forecast-explanation ${source}" aria-label="Arrival estimate explanation"><p class="forecast-heading"><strong>${label}</strong>${evidence.synthetic?'<span class="forecast-demo">Synthetic demo</span>':''}</p>
    <p class="freshness">${days} matching date${days===1?'':'s'} · ${evidence.history_days}-day window<br>For arrival ${esc(costTime(evidence.arrival))} SGT</p>
    <details><summary>Why this estimate?</summary><p>${esc(evidence.explanation)}</p>
    <dl><dt>Historical match</dt><dd>${weekday} ${esc(hour)}:00–${esc(hour)}:59 SGT</dd>
    <dt>Observed matching dates</dt><dd>${days} · minimum ${evidence.minimum_sample_days} for the historical baseline</dd>
    <dt>Capacity used</dt><dd>${evidence.capacity_total==null?'Unavailable':`${evidence.capacity_total} ${lotWord()} lots · ${evidence.capacity_stale?'stale reading':'recent reading'}`}<br>${evidence.capacity_updated_at?esc(costTime(evidence.capacity_updated_at))+' SGT':'No valid capacity timestamp'}</dd>
    <dt>Calculated</dt><dd>${esc(costTime(evidence.generated_at))} SGT · arrival ${evidence.lead_minutes} min ahead</dd>
    <dt>History interval</dt><dd>${esc(costTime(evidence.window_start))} – ${esc(costTime(evidence.window_end))} SGT<br>${evidence.window_basis==='hour_start'?'Selects hourly summaries by hour start.':'Selects readings by timestamp.'}</dd></dl>
    <ul>${evidence.warnings.map(warning=>`<li>${esc(warning)}</li>`).join('')}</ul>
    <p class="fine">No calibrated confidence interval is available. Current readings refresh separately; run a new search to recalculate this estimate.</p></details></section>`;
}
function resultBadge(park, index) {
  if (index > 0) return `Option ${index+1}`;
  const primary = park.ranking_evidence?.primary_sort ?? 'score';
  if (primary === 'cost') return park.cost.amount == null ? 'Price unknown' : 'Lowest known cost';
  if (primary === 'distance') return 'Nearest option';
  if (primary === 'availability') return park.prediction.fraction == null ? 'Estimate unavailable' : 'Highest estimated availability';
  return 'Top match';
}
function renderRanking(park) {
  const evidence=park.ranking_evidence;
  if(!evidence)return '';
  const labels={balanced:'Best balance',availability:'Availability',cost:'Lowest cost',distance:'Shortest distance'};
  const primary=evidence.primary_sort??'score';
  const orderingText={score:'Ordered by weighted score. Equal scores use shorter distance, then car park ID.',cost:'Ordered by lowest known cost first; unknown prices last. Equal costs use weighted score, then shorter distance and car park ID.',distance:'Ordered by shortest straight-line distance first. Equal distances use weighted score, then car park ID.',availability:'Ordered by highest estimated available-capacity fraction at arrival; unknown estimates last. Equal fractions use weighted score, then shorter distance and car park ID.'}[primary]??'Ordered by weighted score.';
  const factors={availability:'Arrival availability',cost:'Relative cost',distance:'Relative distance'};
  return `<details class="ranking-explanation"><summary>Why this rank?</summary>
    <p>${esc(labels[evidence.preference]??evidence.preference)} priority · ${esc(park.score)}/100 comparative score.</p>
    <table><caption>Weighted score contributions</caption><thead><tr><th scope="col">Factor</th><th scope="col">Weight</th><th scope="col">Points</th></tr></thead><tbody>${Object.entries(factors).map(([key,label])=>`<tr><th scope="row">${label}</th><td>${esc(Math.round(evidence.weights[key]*100))}%</td><td>${esc(evidence.points[key].toFixed(2))}</td></tr>`).join('')}</tbody></table>
    <p>Availability uses the arrival estimate’s available-capacity fraction.${evidence.availability_missing?' Availability is unknown and contributes zero points; this does not mean the car park is full.':''}</p>${evidence.cost_missing?'<p>The operator publishes no price for part of this stay, so cost contributes zero points; this does not mean the car park is expensive or free.</p>':''}
    <p>Cost points = weight × (1 − estimated cost / ${esc(money(evidence.cost_scale))}) × 100. Distance points = weight × (1 − distance / ${esc(evidence.distance_scale_m)} m) × 100. Scales use this search’s largest cost and distance, with minimums of $1 and 1 m.</p>
    <p>${orderingText}</p><p class="fine">All priority scores use all three factors. Scores depend on the returned options and are not probabilities or guarantees. Points are rounded for display; the total is rounded to one decimal. Current-reading refreshes do not recalculate ranking; run a new search to update it.</p></details>`;
}
function updateAvailabilityDisplays(failed = false) {
  document.querySelectorAll('[data-availability]').forEach(element => {
    const reading = currentReadings.get(element.dataset.availability);
    if (reading) element.innerHTML = renderAvailability(reading, failed);
  });
}
async function refreshAvailability() {
  if (refreshingAvailability || !currentReadings.size || document.hidden) return;
  refreshingAvailability = true;
  const generation = searchId, ids = [...currentReadings.keys()];
  $('availability-refresh').disabled = true;
  try {
    for (let offset=0; offset<ids.length; offset+=100) {
      const data = await request('/api/availability?' + new URLSearchParams({ids:ids.slice(offset, offset+100).join(','),vehicle:window.parkingVehicle??'C'}));
      if (generation !== searchId) return;
      for (const [ident, reading] of Object.entries(data.availability)) currentReadings.set(ident, reading);
    }
    updateAvailabilityDisplays();
    $('availability-status').textContent = 'Current availability refreshes every 60 seconds.';
  } catch (_) {
    if (generation !== searchId) return;
    updateAvailabilityDisplays(true);
    $('availability-status').textContent = 'Availability refresh failed. Showing last readings; retrying in 60 seconds.';
  } finally {
    refreshingAvailability = false;
    $('availability-refresh').disabled = false;
  }
}
$('availability-refresh').addEventListener('click', refreshAvailability);
setInterval(refreshAvailability, 60000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshAvailability(); });
function showMode(mode) {
  $('mode').textContent = mode === 'demo' ? 'DEMO EXPERIENCE' : 'LIVE DATA';
  $('notice').hidden = false;
  $('notice').textContent = mode === 'demo' ? 'You’re exploring the demo. Car parks, availability, history and prices are synthetic examples — not live parking advice.' : 'Live HDB and URA availability · Costs use HDB\'s and URA\'s published rates where imported; each result shows whether its tariff is verified. Distances are straight-line, not walking routes.';
  $('account-open').hidden = mode !== 'live' || !accountReady;
}
let accountUser = null, registering = false, accountReady = false, accountWrites = 0;
function csrfToken() {
  return decodeURIComponent(document.cookie.split('; ').find(part=>part.startsWith('parksmart_csrf='))?.slice(15) ?? '');
}
async function accountRequest(url, method='GET', body=null) {
  const headers = {'Accept':'application/json'};
  if (body) headers['Content-Type'] = 'application/json';
  if (method !== 'GET') headers['X-CSRF-Token'] = csrfToken();
  const accountWrite = method !== 'GET' && url.startsWith('/api/account/');
  if (accountWrite) ++accountWrites;
  try {
    const response = await fetch(url, {method, headers, credentials:'same-origin', cache:'no-store', body:body ? JSON.stringify(body) : undefined});
    if (response.status === 204) return null;
    const data = await response.json();
    if (!response.ok) {
      const error = new Error(typeof data.detail === 'string' ? data.detail : 'Please check the submitted details.');
      error.status = response.status; throw error;
    }
    return data;
  } finally { if (accountWrite) --accountWrites; }
}
function renderAccount() {
  window.accountDeletion?.accountChanged(accountUser);
  window.savedLocations?.accountChanged(accountUser);
  window.savedPlans?.accountChanged(accountUser);
  window.favourites?.accountChanged(accountUser);
  $('admin-workspace-link').hidden = accountUser?.role !== 'admin';
  $('account-guest').hidden = !!accountUser;
  $('account-profile').hidden = !accountUser;
  $('account-open').textContent = accountUser ? accountUser.display_name : 'Sign in';
  $('account-title').textContent = accountUser ? 'Your profile' : registering ? 'Create an account' : 'Sign in';
  $('account-submit').textContent = registering ? 'Create account' : 'Sign in';
  $('account-switch').textContent = registering ? 'Already have an account? Sign in' : 'Create an account';
  $('account-name').hidden = $('account-name-label').hidden = !registering;
  $('account-name').required = registering;
  $('account-password').autocomplete = registering ? 'new-password' : 'current-password';
  if (accountUser) {
    $('account-identity').textContent = `Signed in as ${accountUser.username}`;
    $('profile-name').value = accountUser.display_name;
  }
}
async function refreshAccount() {
  try { accountUser = await accountRequest('/api/account/me'); }
  catch (_) { accountUser = null; }
  renderAccount();
}
$('account-open').addEventListener('click', () => { $('account-status').textContent=''; renderAccount(); $('account-dialog').showModal(); });
$('account-close').addEventListener('click', () => $('account-dialog').close());
$('account-switch').addEventListener('click', () => { registering=!registering; $('account-status').textContent=''; renderAccount(); });
$('account-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (window.accountDeletion?.isBusy()) return;
  const button = $('account-submit'); button.disabled = true; $('account-status').textContent='';
  try {
    const payload = {username:$('account-username').value, password:$('account-password').value};
    if (registering) payload.display_name = $('account-name').value;
    accountUser = await accountRequest(registering ? '/api/account/register' : '/api/account/login', 'POST', payload);
    $('account-password').value=''; renderAccount(); $('account-status').textContent='Account ready.';
  } catch(error) { $('account-status').textContent=error.message; }
  finally { button.disabled=false; }
});
$('profile-form').addEventListener('submit', async event => {
  event.preventDefault(); if (window.accountDeletion?.isBusy()) return; $('account-status').textContent='';
  try { accountUser = await accountRequest('/api/account/me', 'PATCH', {display_name:$('profile-name').value}); renderAccount(); $('account-status').textContent='Profile saved.'; }
  catch(error) { $('account-status').textContent=error.message; }
});
$('account-logout').addEventListener('click', async () => {
  if (window.accountDeletion?.isBusy()) return;
  $('account-status').textContent='';
  try { await accountRequest('/api/account/logout', 'POST'); accountUser=null; registering=false; renderAccount(); $('account-status').textContent='Signed out.'; }
  catch(error) { $('account-status').textContent=error.message; }
});
const placeSelections = new Map();
let placeTimer = null;
function placeCoordinates(value) { const place = placeSelections.get(value); return place ? {lat:place.lat,lon:place.lon} : null; }
window.placeLookup = {coordinates: placeCoordinates};
function wantsPlaceLookup(query, items) {
  const text = query.trim();
  if (text.length < 3 || /^\s*-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?\s*$/.test(text) || placeSelections.has(query)) return false;
  return !items.some(d => String(d.value??d.name).toLowerCase() === text.toLowerCase());
}
const placeMessages = {
  no_matches: 'No places found on OneMap.',
  unavailable: 'External place lookup is unavailable.',
  busy: 'Place lookup is temporarily busy. Wait a moment, then edit the destination to retry.',
  error: 'Place lookup failed. Edit the destination to retry, or use a car park ID or coordinates.'
};
async function placeSuggestions(id, query, localCount) {
  let data;
  try { data = await request('/api/places?q='+encodeURIComponent(query)); }
  catch (_) { data = {status:'error', results:[]}; }
  if (id !== suggestId || query !== $('destination').value) return;
  const results = Array.isArray(data?.results) ? data.results.filter(d => d && typeof d.value === 'string' && Number.isFinite(d.lat) && Number.isFinite(d.lon)) : [];
  if (data?.status === 'ok' && results.length) {
    results.forEach(d => { placeSelections.delete(d.value); placeSelections.set(d.value, {lat:d.lat, lon:d.lon}); });
    while (placeSelections.size > 100) placeSelections.delete(placeSelections.keys().next().value);
    $('places').insertAdjacentHTML('beforeend', results.map(d=>`<option value="${esc(d.value)}" label="${esc(d.label??d.value)}"></option>`).join(''));
    $('destination-status').textContent = 'Choose a place, address or car park ID from suggestions. Place matches come from OneMap.';
    return;
  }
  const note = placeMessages[data?.status === 'ok' ? 'no_matches' : data?.status];
  if (!note) return;
  $('destination-status').textContent = localCount
    ? `Choose a place or car park ID from suggestions. ${note}`
    : `${note} Try a car park ID, an imported address or Singapore coordinates.`;
}
async function suggestions() {
  const id = ++suggestId;
  const query = $('destination').value;
  clearTimeout(placeTimer);
  $('places').replaceChildren();
  $('destination-status').textContent='Looking up known destinations…';
  try {
    const items = await request('/api/destinations?q='+encodeURIComponent(query));
    if (id !== suggestId) return;
    if (query !== $('destination').value) { $('destination-status').textContent=''; return; }
    $('places').innerHTML = items.map(d=>`<option value="${esc(d.value??d.name)}" label="${esc(d.label??d.name)}"></option>`).join('');
    $('destination-status').textContent=items.length?'Choose a place or car park ID from suggestions.':'No known match. Try another address, a car park ID or Singapore coordinates.';
    if (wantsPlaceLookup(query, items)) {
      $('destination-status').textContent += ' Searching OneMap places…';
      placeTimer = setTimeout(() => placeSuggestions(id, query, items.length), 350);
    }
  } catch (_) {
    if (id === suggestId && query !== $('destination').value) $('destination-status').textContent='';
    if (id === suggestId && query === $('destination').value) {
      $('places').replaceChildren();
      $('destination-status').textContent='Suggestions unavailable. Enter a known car park ID or Singapore coordinates, or retry.';
    }
  }
}
$('destination').addEventListener('input', suggestions);
async function search(event) {
  if (event) event.preventDefault();
  const id = ++searchId;
  if (!$('search-form').reportValidity()) {
    $('submit').disabled = false;
    $('priority-status').textContent = 'Review your search details. Priority and ordering have not been applied.';
    return;
  }
  latestDestination = null;
  latestParkingSearch = null;
  window.savedLocations?.searchStarted();
  window.savedPlans?.searchStarted();
  $('submit').disabled = true;
  $('status').textContent = 'Finding nearby options…';
  $('priority-status').textContent = 'Applying your priority and ordering…';
  $('results').replaceChildren();
  currentReadings.clear();
  $('availability-controls').hidden = true;
  const params = new URLSearchParams({destination:$('destination').value,arrival:$('arrival').value+'+08:00',duration:$('duration').value,radius:$('radius').value,preference:$('preference').value,history_days:$('history-days').value,vehicle:$('vehicle').value,ordering:$('ordering').value||'priority'});
  const savedCoordinates = window.savedLocations?.coordinates($('destination').value);
  const chosenCoordinates = savedCoordinates || window.placeLookup?.coordinates($('destination').value);
  if (chosenCoordinates) { params.set('lat',chosenCoordinates.lat); params.set('lon',chosenCoordinates.lon); }
  try {
    const data = await request('/api/search?'+params);
    if (id !== searchId) return;
    showMode(data.mode);
    window.parkingVehicle = data.vehicle;
    latestDestination = data.destination;
    latestParkingSearch = {destination:data.destination.name,lat:data.destination.lat,lon:data.destination.lon,arrival:data.arrival,
      duration:data.duration,radius:Number(params.get('radius')),preference:params.get('preference'),history_days:data.history_days};
    window.savedPlans?.searchCompleted(latestParkingSearch);
    window.savedLocations?.searchCompleted(data.destination);
    $('results-title').textContent = `Parking near ${data.destination.label??data.destination.name}`;
    const ordering=data.ordering??params.get('ordering'),priority=params.get('preference');
    const orderLabel=ordering==='priority'&&priority!=='balanced'?{cost:'Lowest known cost first; unknown prices last.',distance:'Shortest straight-line distance first.',availability:'Highest estimated available-capacity fraction at arrival first; unknown estimates last.'}[priority]:'Weighted score first: availability, cost and distance.';
    $('priority-status').textContent = `${orderLabel} All eligible options remain included.`;
    $('results-subtitle').textContent = `${data.results.length} options · ${data.duration/60} hour${data.duration===60?'':'s'} · ${data.history_days}-day history window · Straight-line distance`;
    $('status').textContent = data.results.length ? '' : (data.vehicle === 'M' ? 'No car parks with motorcycle lots in this area at this time.' : 'No eligible car parks in this area at this time.') + ' Try a larger radius or another destination.';
    currentReadings = new Map(data.results.map(p => [p.id, p.availability]));
    $('availability-controls').hidden = !data.results.length;
    $('availability-status').textContent = 'Current availability refreshes every 60 seconds.';
    $('results').innerHTML = data.results.map((p,i)=> {
      const a=p.availability, f=p.prediction;
      const direction = `https://www.google.com/maps/dir/?api=1&destination=${p.lat},${p.lon}&travelmode=driving`;
      return `<article class="card ${i===0?'best':''}"><div class="card-top"><span class="badge">${esc(resultBadge(p,i))}</span><span class="id">${esc(p.id)}</span></div><h3>${esc(p.address)}</h3><p class="park-type">${esc(p.type)} · ${esc(p.operator)}${p.planning_area ? ' · ' + esc(p.planning_area) : ''}</p><div class="metrics"><div class="metric"><strong>${p.cost.amount==null?'—':money(p.cost.amount)}</strong><small>${p.cost.amount==null?'price not published':'estimated total'}</small></div><div class="metric"><strong>${p.distance_m>=1000?(p.distance_m/1000).toFixed(1):p.distance_m}<span class="unit"> ${p.distance_m>=1000?'km':'m'}</span></strong><small>from destination</small></div><div class="metric"><strong>${f.available??'—'}</strong><small>${forecastLabel(f)}</small></div></div><div data-availability="${esc(p.id)}">${renderAvailability(a)}</div>${renderForecast(f)}<button type="button" class="favourite-button" data-favourite="${esc(p.id)}" hidden>Save favourite</button><div class="card-actions"><button class="history-btn" data-park="${esc(p.id)}">View typical day ↗</button><a href="${direction}" target="_blank" rel="noopener">Directions ↗</a></div>${renderCost(p.cost)}<p class="cost-note">${p.cost.verified?'Configured tariff':'Unverified tariff estimate'} · score ${p.score}/100</p>${renderRanking(p)}</article>`;
    }).join('');
    window.parkingResults = data.results;
    window.favourites?.resultsChanged(data.results);
  } catch (error) {
    if (id !== searchId) return;
    $('status').textContent = error.message;
    $('results-title').textContent = 'Let’s try that again.';
    $('priority-status').textContent = 'Priority and ordering could not be applied. Retry the search.';
    $('results-subtitle').textContent = 'Adjust your search or retry when the service is available.';
  } finally { if (id === searchId) $('submit').disabled = false; }
}
$('search-form').addEventListener('submit', search);
$('preference').addEventListener('change', search);
$('ordering').addEventListener('change', search);
$('arrival').addEventListener('change', search);
$('duration').addEventListener('change', search);
$('radius').addEventListener('change', search);
$('vehicle').addEventListener('change', search);
$('history-days').addEventListener('change', () => { search(); if ($('history-dialog').open) { $('history-window').value = $('history-days').value; loadHistory(); } });
$('results').addEventListener('click', event=>{
  const button = event.target.closest('[data-park]');
  if (!button) return;
  selectedPark=button.dataset.park;
  $('history-title').textContent = 'Typical availability · '+selectedPark;
  // Use the selected calendar day directly, independent of browser timezone.
  $('weekday').value = (new Date($('arrival').value.slice(0,10)+'T12:00:00Z').getUTCDay()+6)%7;
  $('history-window').value = $('history-days').value;
  $('history-dialog').showModal();
  loadHistory();
});
$('close-dialog').addEventListener('click',()=>$('history-dialog').close());
$('weekday').addEventListener('change',loadHistory);
$('history-window').addEventListener('change',loadHistory);
$('history-reload').addEventListener('click',loadHistory);
$('history-dialog').addEventListener('close', () => { ++historyId; });
function hourLabel(hour) { return String(hour).padStart(2,'0')+':00'; }
function historyTime(value) {
  return new Intl.DateTimeFormat('en-SG', {timeZone:'Asia/Singapore', year:'numeric', month:'short',
    day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false}).format(new Date(value));
}
function renderHistorySummary(data) {
  const summary = data.summary;
  function insight(hours, percent) {
    if (percent === null) return 'Needs at least two matching dates';
    const labels = hours.slice(0, 3).map(hourLabel).join(', ');
    return `${percent}% available · ${labels}${hours.length > 3 ? ` +${hours.length-3} more` : ''}`;
  }
  return `<div><strong>${summary.hours_with_observations}/24 hours</strong><span>with observations</span></div>
    <div><strong>${summary.hours_with_two_or_more_days}/24 hours</strong><span>with at least two sample dates</span></div>
    <div><strong>Highest availability</strong><span>${insight(summary.most_available_hours, summary.most_available_percent)}</span></div>
    <div><strong>Lowest availability</strong><span>${insight(summary.least_available_hours, summary.least_available_percent)}</span></div>`;
}
function renderHistoryChart(points) {
  return points.map(point=> {
    const missing = point.available_percent === null;
    const description = `${hourLabel(point.hour)} — ${missing ? 'No data' : point.available_percent+'% available'}; ${point.sample_days} of ${point.expected_sample_days} possible sample dates`;
    return `<div class="bar-col" tabindex="0" title="${description}" aria-label="${description}"><div class="bar-slot"><div class="bar ${missing ? 'no-data' : ''}" style="height:${missing ? 100 : point.available_percent}%"></div></div><small>${missing ? '—' : point.available_percent+'%'}</small><small>${String(point.hour).padStart(2,'0')}</small><small>${point.sample_days}d</small></div>`;
  }).join('');
}
async function loadHistory() {
  const id=++historyId;
  $('chart').replaceChildren();
  $('history-summary').replaceChildren();
  $('history-coverage').textContent='';
  $('history-rows').replaceChildren();
  $('history-data').hidden=true;
  $('chart-status').textContent='Loading historical pattern…';
  try {
    const data=await request(`/api/carparks/${encodeURIComponent(selectedPark)}/history?weekday=${$('weekday').value}&history_days=${$('history-window').value}&vehicle=${encodeURIComponent(window.parkingVehicle??'C')}`);
    if (id !== historyId) return;
    const summary = data.summary;
    $('chart-status').textContent=summary.status === 'no_data' ? `No matching history in the last ${data.history_days} days. Keep the importer running to build a pattern.` :
      (data.mode==='demo'?'Synthetic demo history':'Observed history')+` within the last ${data.history_days} days`+(summary.status === 'limited' ? ' · Limited samples: some hours have fewer than two matching dates.' : ' · Historical patterns, not a forecast.');
    $('history-summary').innerHTML=renderHistorySummary(data);
    $('history-coverage').textContent=`${historyTime(data.window_start)} – ${historyTime(data.window_end)} SGT. ${summary.observed_day_hour_buckets}/${summary.expected_day_hour_buckets} date/hour buckets observed (${summary.coverage_percent ?? '—'}%). ${summary.coverage_basis} ${data.method}`;
    $('chart').innerHTML=renderHistoryChart(data.points);
    $('history-rows').innerHTML=data.points.map(point=>`<tr><th scope="row">${hourLabel(point.hour)}</th><td>${point.available_percent === null ? 'No data' : point.available_percent+'%'}</td><td>${point.sample_days}</td><td>${point.expected_sample_days}</td></tr>`).join('');
    $('history-data').hidden=false;
  } catch(error) { if(id===historyId)$('chart-status').textContent=error.message+' Use Reload history to retry.'; }
}

suggestions();
request('/api/health').then(data => { accountReady = data.databases.accounts === 'ready'; showMode(data.mode); if (accountReady) refreshAccount(); }).catch(()=>{});
search();
