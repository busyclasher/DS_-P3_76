// Browser-only response fixtures. No database persistence or backend auth evidence.
const { expect } = require('@playwright/test');

async function accountFixture(page) {
  const state = {
    user: null, expired: false, failure: null, favourites: [], locations: [], plans: [], writes: [],
  };
  const park = { id: 'DEMO-11', address: 'Synthetic fixture car park', lat: 1.2847, lon: 103.8324,
    type: 'SURFACE CAR PARK', short_term: 'WHOLE DAY', night_parking: 'YES', tariff_id: 'standard',
    active: true, reference_locked: false, version: '0'.repeat(64) };
  state.park = park;
  const tariff = { id: 'standard', archived: false, revision: 0, assigned_carparks: 1,
    rules: { label: 'Synthetic fixture tariff', cents_per_minute: 2 } };
  await page.context().addCookies([{ name: 'parksmart_csrf', value: 'browser-fixture-csrf', url: 'http://127.0.0.1:8877' }]);
  await page.addInitScript(() => {
    document.addEventListener('DOMContentLoaded', () => {
      const banner = document.createElement('p');
      banner.id = 'browser-fixture-notice';
      banner.textContent = 'BROWSER TEST FIXTURE: synthetic parking; simulated accounts and persistence.';
      banner.style.cssText = 'padding:12px;background:#fff0bb;color:#111;font-weight:bold;';
      document.body.prepend(banner);
    });
  });
  await page.route('**/api/**', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, method = request.method();
    const reply = (data, status = 200) => route.fulfill({ status, json: data });
    if (path === '/api/health') return reply({ mode: 'live', databases: { accounts: 'ready' } });
    // Exercise the actual demo API calculations. Live mode here only exposes account controls;
    // the persistent visible fixture banner labels the simulated environment on every page.
    if (path === '/api/search') {
      const response = await route.fetch();
      const data = await response.json();
      return route.fulfill({ response, json: { ...data, mode: 'live' } });
    }
    if (!path.startsWith('/api/account/') && !path.startsWith('/api/admin/') &&
        !['/api/favourites', '/api/locations', '/api/plans'].some(base => path.startsWith(base))) return route.continue();
    if (state.failure && path.startsWith(state.failure.path)) return reply({ detail: 'Temporary fixture outage' }, state.failure.status);
    if (method !== 'GET') {
      expect(request.headers()['x-csrf-token']).toBe('browser-fixture-csrf');
      state.writes.push({ path, method, body: request.postDataJSON() });
    }
    if (path === '/api/account/login') {
      state.expired = false;
      state.user = { id: 'fixture-user', username: 'browser-user', display_name: 'Browser User', role: 'admin' };
      return reply(state.user);
    }
    if (path === '/api/account/logout') { state.user = null; return route.fulfill({ status: 204 }); }
    if (!state.user || state.expired) return reply({ detail: 'Session expired' }, 401);
    if (path === '/api/account/me') return reply(state.user);
    if (path.startsWith('/api/admin/') && state.user.role !== 'admin') return reply({ detail: 'Administrator access required' }, 403);
    if (path === '/api/admin/tariffs') return reply([tariff]);
    if (path === '/api/admin/tariffs/standard') return reply(tariff);
    if (path === '/api/admin/carparks') return reply([park]);
    if (path === '/api/admin/carparks/DEMO-11') {
      if (method === 'PUT') {
        Object.assign(park, request.postDataJSON(), { version: '1'.repeat(64), reference_locked: true });
      }
      return reply(park);
    }
    if (path === '/api/admin/monitoring') return reply({ status: 'healthy', checked_at: new Date().toISOString(),
      reference: { status: 'ready', carparks: 1 }, history: { status: 'ready', readings_estimate: 10, summaries_estimate: 2 },
      collector: { status: 'unknown', last_result: 'unknown' }, attempts: { status: 'ready', limit: 25, items: [] },
      jobs: { status: 'ready', limit: 25, items: [] } });
    if (path === '/api/admin/events') return reply({ items: [{ id: 1, occurred_at: new Date().toISOString(),
      actor_username: 'browser-user', entity_type: 'tariff', entity_id: 'standard', action: 'edit',
      before: { label: 'Old fixture tariff' }, after: { label: 'Synthetic fixture tariff' } }], next_cursor: null });
    if (path === '/api/admin/overview') return reply({ user: state.user, checked_at: new Date().toISOString(),
      modules: ['carparks', 'tariffs', 'monitoring', 'history'].map(id => ({ id, title: id, description: 'Fixture module', note: 'Fixture ready', available: true })) });
    if (path.startsWith('/api/favourites')) {
      if (method === 'GET') return reply(state.favourites);
      if (method === 'POST') {
        const body = request.postDataJSON();
        expect(Object.keys(body)).toEqual(['carpark_id']);
        const row = { carpark_id: body.carpark_id, created_at: new Date().toISOString(), address: park.address,
          lat: park.lat, lon: park.lon, active: true };
        if (!state.favourites.some(item => item.carpark_id === row.carpark_id)) state.favourites.push(row);
        return reply(row);
      }
      state.favourites = state.favourites.filter(row => row.carpark_id !== decodeURIComponent(path.split('/').at(-1)));
      return route.fulfill({ status: 204 });
    }
    for (const [base, key] of [['/api/locations', 'locations'], ['/api/plans', 'plans']]) {
      if (!path.startsWith(base)) continue;
      if (method === 'GET') return reply(state[key]);
      const body = request.postDataJSON();
      for (const forbidden of ['cost', 'prediction', 'forecast', 'score', 'user_id']) expect(body).not.toHaveProperty(forbidden);
      if (method === 'POST') {
        const row = { ...body, id: `${key}-${state[key].length + 1}`, revision: 0 };
        state[key].push(row); return reply(row);
      }
      throw new Error(`Unexpected fixture operation: ${method} ${path}`);
    }
    throw new Error(`Unimplemented fixture endpoint: ${method} ${path}`);
  });
  return state;
}

async function signIn(page) {
  await page.goto('/');
  await expect(page.locator('#results .card').first()).toBeVisible();
  await page.locator('#account-open').click();
  await page.locator('#account-username').fill('browser-user');
  await page.locator('#account-password').fill('fixture-password-only');
  await page.locator('#account-submit').click();
  await expect(page.locator('#account-status')).toHaveText('Account ready.');
  await page.locator('#account-close').click();
  await expect(page.locator('#favourites-open')).toBeVisible();
}

async function assertNoOverflow(page) {
  const sizes = await page.evaluate(() => ({ viewport: innerWidth, content: document.documentElement.scrollWidth }));
  expect(sizes.content).toBeLessThanOrEqual(sizes.viewport);
}

async function capture(page, testInfo, name) {
  const body = await page.screenshot({ path: testInfo.outputPath(name) });
  await testInfo.attach(name, { body, contentType: 'image/png' });
}

module.exports = { accountFixture, signIn, assertNoOverflow, capture };
