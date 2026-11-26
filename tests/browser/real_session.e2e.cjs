// Real-session checks: the application in live mode against disposable PostgreSQL 16 and
// MongoDB 7 databases, with real accounts, cookies, CSRF tokens, role checks and writes.
// Run with `npm run test:browser:real` after the setup in docs/BROWSER_TESTING.md.
// Session changes (expiry, revocation, demotion) go through scripts/real_session_db.py,
// which only touches this suite's own e2e_ accounts.
const { test, expect, request: playwrightRequest } = require('@playwright/test');
const { execFileSync } = require('node:child_process');
const path = require('node:path');

if (process.env.PARKSMART_E2E !== '1') throw new Error('Set PARKSMART_E2E=1 and point DATABASE_URL/MONGO_URL at disposable databases');

const python = path.resolve(process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python');
const suffix = Date.now().toString(36);
const accounts = { admin: `e2e_admin_${suffix}`, user: `e2e_user_${suffix}`, other: `e2e_other_${suffix}` };
const PASSWORD = 'e2e-only-password-2026';
const tariffId = `e2e-tariff-${suffix}`;

const db = (operation, ...names) => execFileSync(python, ['-m', 'scripts.real_session_db', operation, ...names],
  { env: process.env, encoding: 'utf8' });

async function login(context, baseURL, username) {
  const response = await context.request.post('/api/account/login', { data: { username, password: PASSWORD }, headers: { Origin: baseURL } });
  expect(response.status(), `sign-in as ${username}`).toBe(200);
}

async function signedInPage(browser, baseURL, username) {
  const context = await browser.newContext();
  await login(context, baseURL, username);
  const page = await context.newPage();
  page.browserErrors = [];
  page.on('pageerror', error => page.browserErrors.push(error.message));
  return { context, page };
}

test.describe.configure({ mode: 'serial' });

test.beforeAll(async ({ baseURL }) => {
  const api = await playwrightRequest.newContext({ baseURL });
  for (const [role, username] of Object.entries(accounts)) {
    const response = await api.post('/api/account/register', { data: { username, password: PASSWORD, display_name: `E2E ${role}` }, headers: { Origin: baseURL } });
    expect(response.status(), `register ${username}`).toBe(201);
  }
  await api.dispose();
  db('promote', accounts.admin);
});

test('anonymous and ordinary sessions are refused by administrator endpoints, privately', async ({ baseURL }) => {
  const anonymous = await playwrightRequest.newContext({ baseURL });
  for (const pathName of ['/api/admin/overview', '/api/admin/tariffs', '/api/admin/events', '/api/admin/insights', '/api/admin/forecast-accuracy', '/api/favourites']) {
    const response = await anonymous.get(pathName);
    expect(response.status(), `anonymous ${pathName}`).toBe(401);
    expect(response.headers()['cache-control']).toBe('private, no-store');
  }
  await anonymous.dispose();
  for (const [username, expected] of [[accounts.user, 403], [accounts.admin, 200]]) {
    const api = await playwrightRequest.newContext({ baseURL });
    const signIn = await api.post('/api/account/login', { data: { username, password: PASSWORD }, headers: { Origin: baseURL } });
    expect(signIn.status()).toBe(200);
    for (const pathName of ['/api/admin/overview', '/api/admin/carparks', '/api/admin/tariffs', '/api/admin/events', '/api/admin/monitoring', '/api/admin/insights', '/api/admin/forecast-accuracy']) {
      const response = await api.get(pathName);
      expect(response.status(), `${username} ${pathName}`).toBe(expected);
      expect(response.headers()['cache-control']).toBe('private, no-store');
    }
    await api.dispose();
  }
});

test('favourites, saved locations and saved plans persist in PostgreSQL and stay private to their owner', async ({ browser, baseURL }) => {
  const first = await signedInPage(browser, baseURL, accounts.user);
  let page = first.page;
  await page.goto('/');
  await expect(page.locator('#results .card').first()).toBeVisible();
  const parkId = (await page.locator('#results .card .id').first().textContent()).trim();
  await page.locator('.favourite-button').first().click();
  await expect(page.locator('.favourite-button').first()).toHaveText('Remove favourite');
  await page.locator('#locations-open').click();
  await page.locator('#location-name').fill('E2E saved location');
  await page.locator('#location-lat').fill('1.2847'); await page.locator('#location-lon').fill('103.8324');
  await page.locator('#location-submit').click();
  await expect(page.locator('#locations-list article')).toHaveCount(1);
  await page.keyboard.press('Escape');
  await page.locator('#plan-save-current').click();
  await page.locator('#plan-name').fill('E2E saved plan');
  await page.locator('#plan-submit').click();
  await expect(page.locator('#plans-list article')).toHaveCount(1);
  expect(page.browserErrors).toEqual([]);
  await first.context.close();

  // A new session for the same account reads the same rows back from the database.
  const again = await signedInPage(browser, baseURL, accounts.user);
  page = again.page;
  await page.goto('/');
  await expect(page.locator('#results .card').first()).toBeVisible();
  await page.locator('#favourites-open').click();
  await expect(page.locator('#favourites-list article')).toHaveCount(1);
  await expect(page.locator('#favourites-list')).toContainText(parkId);
  await page.keyboard.press('Escape');
  await page.locator('#locations-open').click();
  await expect(page.locator('#locations-list')).toContainText('E2E saved location');
  await page.keyboard.press('Escape');
  await page.locator('#plans-open').click();
  await expect(page.locator('#plans-list')).toContainText('E2E saved plan');
  const ownLocations = await (await again.context.request.get('/api/locations')).json();
  const locationId = (ownLocations.items ?? ownLocations)[0].id;
  expect(page.browserErrors).toEqual([]);
  await again.context.close();

  // Another account sees none of it, and cannot read the row by its ID.
  const other = await signedInPage(browser, baseURL, accounts.other);
  page = other.page;
  await page.goto('/');
  await expect(page.locator('#results .card').first()).toBeVisible();
  await page.locator('#favourites-open').click();
  await expect(page.locator('#favourites-list article')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await page.locator('#locations-open').click();
  await expect(page.locator('#locations-list article')).toHaveCount(0);
  expect((await other.context.request.get(`/api/locations/${locationId}`)).status()).toBe(404);
  expect(page.browserErrors).toEqual([]);
  await other.context.close();
});

test('search prices every result in PostgreSQL, and the cost route gives the same quotes', async ({ page }) => {
  const searched = page.waitForResponse(response => response.url().includes('/api/search?') && response.ok());
  await page.goto('/');
  const response = await searched;
  const body = await response.json();
  const params = new URL(response.url()).searchParams;
  expect(body.results.length).toBeGreaterThan(5);
  for (const result of body.results.slice(0, 10)) {
    const quote = await page.request.get(`/api/carparks/${encodeURIComponent(result.id)}/cost?` +
      new URLSearchParams({ arrival: params.get('arrival'), duration: params.get('duration'), vehicle: params.get('vehicle') || 'C' }));
    expect(quote.status()).toBe(200);
    expect((await quote.json()).cost.amount, result.id).toBe(result.cost.amount);
  }
  await expect(page.locator('#results .card').first()).toBeVisible();
});

test('administrator creates and edits a tariff and edits a car park; each change commits with its audit event', async ({ browser, baseURL }) => {
  const { context, page } = await signedInPage(browser, baseURL, accounts.admin);
  await page.goto('/admin/tariffs');
  await expect(page.locator('#tariff-workspace')).toBeVisible();
  await page.locator('#tariff-new').click();
  await page.locator('#tariff-id').fill(tariffId);
  await page.locator('#tariff-label').fill('E2E tariff');
  await page.locator('#tariff-standard').fill('3');
  const created = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/api/admin/tariffs'));
  await page.locator('#tariff-save').click();
  expect((await created).status()).toBe(201);
  await expect(page.locator('#admin-status')).toContainText('Tariff saved.');
  await page.waitForLoadState('networkidle');
  await page.locator('#tariff-label').fill('E2E tariff, edited');
  const edited = page.waitForResponse(r => r.request().method() === 'PUT' && r.url().endsWith(`/api/admin/tariffs/${tariffId}`));
  await page.locator('#tariff-save').click();
  expect((await edited).status()).toBe(200);
  await page.waitForLoadState('networkidle');
  await page.reload();
  await expect(page.locator('#tariff-list')).toContainText('E2E tariff, edited');

  // A write without its CSRF token is refused, keeps the draft and adds no audit event.
  const events = async () => (await (await context.request.get(`/api/admin/events?entity=tariff&entity_id=${tariffId}`)).json()).items;
  expect((await events()).map(e => e.action).sort()).toEqual(['create', 'edit']);
  await page.locator(`[data-tariff="${tariffId}"]`).click();
  await expect(page.locator('#tariff-label')).toHaveValue('E2E tariff, edited');
  await expect(page.locator('#tariff-save')).toBeEnabled();
  await page.locator('#tariff-label').fill('Draft kept after CSRF rejection');
  // Same valid session cookie, but a CSRF cookie (and so header) from no session: only the CSRF check can refuse it.
  const realCsrf = (await context.cookies()).find(cookie => cookie.name === 'parksmart_csrf');
  expect(realCsrf).toBeTruthy();
  await context.addCookies([{ ...realCsrf, value: 'not-this-session-token' }]);
  const refused = page.waitForResponse(r => r.url().endsWith(`/api/admin/tariffs/${tariffId}`) && r.request().method() === 'PUT');
  await page.locator('#tariff-save').click();
  expect((await refused).status()).toBe(403);
  await expect(page.locator('#tariff-label')).toHaveValue('Draft kept after CSRF rejection');
  await context.addCookies([realCsrf]);
  expect((await (await context.request.get(`/api/admin/tariffs/${tariffId}`)).json()).rules.label).toBe('E2E tariff, edited');
  expect(await events()).toHaveLength(2);

  // Car park metadata edit, then put the address back.
  page.on('dialog', dialog => dialog.accept());
  await page.goto('/admin/carparks');
  await expect(page.locator('#park-workspace')).toBeVisible();
  const park = page.locator('#park-list [data-park-id]').first();
  const parkId = await park.getAttribute('data-park-id');
  await park.click();
  await expect(page.locator('#park-editor-title')).toContainText(parkId);
  await expect(page.locator('#park-save')).toBeEnabled();
  const address = await page.locator('#park-address').inputValue();
  expect(address.length).toBeGreaterThan(0);
  // Each save waits for its own PUT and for the list refresh after it, since the page ignores clicks while busy.
  const saveAddress = async value => {
    await page.locator('#park-address').fill(value);
    const put = page.waitForResponse(r => r.request().method() === 'PUT' && r.url().endsWith(`/api/admin/carparks/${parkId}`));
    await page.locator('#park-save').click();
    expect((await put).status()).toBe(200);
    await expect(page.locator('#park-status')).toHaveText('Car park saved.');
    await page.waitForLoadState('networkidle');
    expect((await (await context.request.get(`/api/admin/carparks/${parkId}`)).json()).address).toBe(value);
  };
  await saveAddress(`${address} (E2E)`);
  await saveAddress(address);
  const parkEvents = (await (await context.request.get(`/api/admin/events?entity=carpark&entity_id=${parkId}&actor=${accounts.admin}`)).json()).items;
  expect(parkEvents.filter(e => e.action === 'edit')).toHaveLength(2);

  await page.goto('/admin/history');
  await expect(page.locator('#audit-workspace')).toBeVisible();
  await expect(page.locator('#audit-list')).toContainText(tariffId);
  expect(page.browserErrors).toEqual([]);
  await context.close();
});

const pages = [
  { path: '/admin', workspace: 'workspace-private', list: 'workspace-modules' },
  { path: '/admin/tariffs', workspace: 'tariff-workspace', list: 'tariff-list', draft: 'tariff-label' },
  { path: '/admin/carparks', workspace: 'park-workspace', list: 'park-list', draft: 'park-address' },
  { path: '/admin/monitoring', workspace: 'monitor-workspace', list: 'monitor-results' },
  { path: '/admin/history', workspace: 'audit-workspace', list: 'audit-list', draft: 'audit-actor' },
];
for (const spec of pages) {
  for (const loss of ['expire', 'revoke', 'demote']) {
    test(`${spec.path} clears private data after real session ${loss === 'demote' ? 'demotion' : loss === 'expire' ? 'expiry' : 'revocation'}`, async ({ browser, baseURL }) => {
      const { context, page } = await signedInPage(browser, baseURL, accounts.admin);
      await page.clock.install();
      await page.goto(spec.path);
      await expect(page.locator(`#${spec.workspace}`)).toBeVisible();
      await expect(page.locator(`#${spec.list}`)).not.toBeEmpty();
      if (spec.draft) await page.locator(`#${spec.draft}`).fill('Private browser draft');
      db(loss, accounts.admin);
      try {
        // Expired or revoked sessions are signed out (401); a demoted account is signed in but refused (403).
        expect((await context.request.get('/api/account/me')).status()).toBe(loss === 'demote' ? 200 : 401);
        const denied = await context.request.get('/api/admin/overview');
        expect(denied.status()).toBe(loss === 'demote' ? 403 : 401);
        expect(denied.headers()['cache-control']).toBe('private, no-store');
        await page.clock.fastForward(60000);
        await expect(page.locator(`#${spec.workspace}`)).not.toBeVisible();
        await expect(page.locator(`#${spec.list}`)).toBeEmpty();
        if (spec.draft) await expect(page.locator(`#${spec.draft}`)).toHaveValue('');
        expect(page.browserErrors).toEqual([]);
      } finally {
        if (loss === 'demote') db('promote', accounts.admin);
        await context.close();
      }
    });
  }
}

test('the /admin sign-in form opens the workspace and sign-out ends the real session', async ({ browser }) => {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto('/admin');
  await page.locator('#workspace-username').fill(accounts.admin);
  await page.locator('#workspace-password').fill(PASSWORD);
  await page.locator('#workspace-login-form button[type="submit"]').click();
  await expect(page.locator('#workspace-private')).toBeVisible();
  await expect(page.locator('#workspace-modules a')).toHaveCount(4);
  await page.locator('#workspace-logout').click();
  await expect(page.locator('#workspace-private')).not.toBeVisible();
  expect((await context.request.get('/api/account/me')).status()).toBe(401);
  await context.close();
});

test('account deletion needs the right password, then removes the account', async ({ browser, baseURL }) => {
  const { context, page } = await signedInPage(browser, baseURL, accounts.other);
  await page.goto('/');
  await expect(page.locator('#results .card').first()).toBeVisible();
  await page.locator('#account-open').click();
  await page.locator('#account-delete-details summary').click();
  await page.locator('#account-delete-username').fill(accounts.other);
  await page.locator('#account-delete-password').fill('not-the-right-password');
  await page.locator('#account-delete-form button[type="submit"]').click();
  await expect(page.locator('#account-status')).not.toContainText('Account deleted');
  expect((await context.request.get('/api/account/me')).status()).toBe(200);
  await page.locator('#account-delete-username').fill(accounts.other);
  await page.locator('#account-delete-password').fill(PASSWORD);
  await page.locator('#account-delete-form button[type="submit"]').click();
  await expect(page.locator('#account-status')).toContainText('Account deleted');
  const relogin = await context.request.post('/api/account/login', { data: { username: accounts.other, password: PASSWORD }, headers: { Origin: baseURL } });
  expect(relogin.status()).toBe(401);
  await context.close();
});
