// Browser workflows in demo mode with fixture responses: search, ordering, history dialog, favourites, locations and plans.
const { test, expect } = require('@playwright/test');
const { accountFixture, signIn, assertNoOverflow, capture } = require('./fixture.cjs');

test.beforeEach(async ({ page }) => {
  page.browserErrors = [];
  page.on('pageerror', error => page.browserErrors.push(error.message));
});
test.afterEach(async ({ page }) => { expect(page.browserErrors).toEqual([]); });

test('real demo search, priority ordering, keyboard history dialog and responsive layout', async ({ page }, testInfo) => {
  await page.goto('/');
  await expect(page.locator('#results .card').first()).toBeVisible();
  await expect(page.locator('#notice')).toContainText('synthetic');
  await assertNoOverflow(page);
  await page.locator('#preference').selectOption('cost');
  await expect(page.locator('#results .card .badge').first()).toHaveText('Lowest known cost');
  await page.locator('#ordering').selectOption('recommended');
  await expect(page.locator('#results .card .badge').first()).toHaveText('Top match');
  await page.locator('.history-btn[data-park]').first().focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('#history-dialog')).toBeVisible();
  await expect(page.locator('#history-rows tr')).toHaveCount(24);
  await capture(page, testInfo, 'history.png');
  await page.keyboard.press('Escape');
  await expect(page.locator('#history-dialog')).not.toBeVisible();
  await expect(page.locator('.history-btn[data-park]').first()).toBeFocused();
  await page.locator('#destination').fill('No such synthetic place 98765');
  await page.locator('#submit').click();
  await expect(page.locator('#status')).toContainText('Destination not found');
  await page.locator('#destination').fill('Chinatown');
  await page.locator('#submit').click();
  await expect(page.locator('#results-title')).toContainText('Chinatown');
  await assertNoOverflow(page);
  await capture(page, testInfo, 'search.png');
});

test('a delayed search cannot overwrite a newer priority result', async ({ page }) => {
  await page.goto('/');await expect(page.locator('#results .card').first()).toBeVisible();
  let release, started;
  const gate = new Promise(resolve => { release = resolve; });
  const requested = new Promise(resolve => { started = resolve; });
  await page.route('**/api/search?**', async route => {
    if (new URL(route.request().url()).searchParams.get('preference') === 'cost') {
      started(); await gate;
    }
    await route.continue();
  });
  await page.locator('#preference').selectOption('cost');await requested;
  await page.locator('#preference').selectOption('distance');
  await expect(page.locator('#results .badge').first()).toHaveText('Nearest option');
  const settled = page.waitForResponse(response => response.url().includes('/api/search?') && new URL(response.url()).searchParams.get('preference') === 'cost');
  release();await settled;
  await expect(page.locator('#results .badge').first()).toHaveText('Nearest option');
});

test('fixture favourites save, filter, nearby-coordinate reuse, removal and expiry cleanup', async ({ page }, testInfo) => {
  const state = await accountFixture(page);await signIn(page);
  await page.locator('.favourite-button').first().click();
  await expect(page.locator('.favourite-button').first()).toHaveText('Remove favourite');
  await page.locator('#favourites-open').click();
  await expect(page.locator('#favourites-list article')).toHaveCount(1);
  await page.locator('#favourites-filter').fill('does not match');
  await expect(page.locator('#favourites-list')).toContainText('No favourites match');
  await page.locator('#favourites-filter').fill('');
  await assertNoOverflow(page);
  await capture(page, testInfo, 'favourites-fixture.png');
  const search = page.waitForRequest(request => request.url().includes('/api/search?') && new URL(request.url()).searchParams.has('lat'));
  await page.locator('[data-favourite-action="use"]').click();
  const params = new URL((await search).url()).searchParams;
  expect(params.get('lat')).toBe('1.2847');expect(params.get('lon')).toBe('103.8324');
  await page.locator('#favourites-open').click();
  await page.locator('[data-favourite-action="remove"]').click();
  await expect(page.locator('#favourites-list')).toContainText('No favourites yet');
  state.expired = true;await page.locator('#favourites-reload').click();
  await expect(page.locator('#favourites-dialog')).not.toBeVisible();
  await expect(page.locator('#favourites-open')).not.toBeVisible();
  expect(await page.locator('#favourites-list').textContent()).not.toContain('Synthetic fixture car park');
});

test('fixture saved locations create, reload and search with exact coordinates', async ({ page }) => {
  const state = await accountFixture(page);await signIn(page);
  await page.locator('#locations-open').click();
  await page.locator('#location-name').fill('Browser fixture destination');
  await page.locator('#location-lat').fill('1.2847');await page.locator('#location-lon').fill('103.8324');
  await page.locator('#location-submit').click();
  await expect(page.locator('#locations-list article')).toHaveCount(1);
  await page.locator('#locations-reload').click();
  await expect(page.locator('#locations-list')).toContainText('Browser fixture destination');
  expect(state.locations[0].lat).toBe(1.2847);
  const search = page.waitForRequest(request => request.url().includes('/api/search?') && new URL(request.url()).searchParams.get('destination') === 'Browser fixture destination');
  await page.locator('[data-location-action="use"]').click();
  const request = await search;
  expect(new URL(request.url()).searchParams.get('lon')).toBe('103.8324');
  await (await request.response()).finished();
  await expect(page.locator('#results-title')).toContainText('Browser fixture destination');
  await expect(page.locator('#locations-dialog')).not.toBeVisible();
});

test('fixture saved plans store inputs, duplicate as draft and rerun a fresh search', async ({ page }) => {
  const state = await accountFixture(page);await signIn(page);
  await expect(page.locator('#plan-save-current')).toBeEnabled();
  await page.locator('#plan-save-current').click();
  await page.locator('#plan-name').fill('Browser fixture plan');
  await page.locator('#plan-submit').click();
  await expect(page.locator('#plans-list article')).toHaveCount(1);
  expect(state.plans[0]).not.toHaveProperty('cost');expect(state.plans[0]).not.toHaveProperty('prediction');
  await page.locator('[data-plan-action="duplicate"]').click();
  await expect(page.locator('#plan-name')).toHaveValue('Browser fixture plan (copy)');
  expect(state.plans).toHaveLength(1);
  await page.locator('#plan-arrival-now').click();
  const search = page.waitForRequest(request => request.url().includes('/api/search?') && new URL(request.url()).searchParams.has('lat'));
  await page.locator('#plan-run').click();
  await (await (await search).response()).finished();
  await expect(page.locator('#submit')).toBeEnabled();
  await expect(page.locator('#plans-dialog')).not.toBeVisible();
});

for (const spec of [
  { path: '/admin/tariffs', workspace: 'tariff-workspace', draft: 'tariff-label', list: 'tariff-list' },
  { path: '/admin/carparks', workspace: 'park-workspace', draft: 'park-address', list: 'park-list' },
  { path: '/admin/history', workspace: 'audit-workspace', draft: 'audit-actor', list: 'audit-list' },
  { path: '/admin/monitoring', workspace: 'monitor-workspace', list: 'monitor-results' },
]) test(`fixture ${spec.path} clears private data after periodic role-loss detection`, async ({ page }, testInfo) => {
  const state = await accountFixture(page);await signIn(page);
  await page.clock.install();
  await page.goto(spec.path);await expect(page.locator(`#${spec.workspace}`)).toBeVisible();
  if (spec.draft) await page.locator(`#${spec.draft}`).fill('Private browser draft');
  await assertNoOverflow(page);
  await capture(page, testInfo, `${spec.workspace}-fixture.png`);
  state.user.role = 'user';await page.clock.fastForward(60000);
  await expect(page.locator(`#${spec.workspace}`)).not.toBeVisible();
  await expect(page.locator(`#${spec.list}`)).toBeEmpty();
  if (spec.draft) await expect(page.locator(`#${spec.draft}`)).toHaveValue('');
});

test('fixture tariff save outage preserves a draft and discard cancellation keeps it', async ({ page }) => {
  const state = await accountFixture(page);await signIn(page);await page.goto('/admin/tariffs');
  await expect(page.locator('#tariff-workspace')).toBeVisible();
  await page.locator('[data-tariff="standard"]').click();
  await expect(page.locator('#tariff-label')).toHaveValue('Synthetic fixture tariff');
  await page.locator('#tariff-label').fill('Keep this browser draft');
  page.once('dialog', dialog => dialog.dismiss());await page.locator('#tariff-new').click();
  await expect(page.locator('#tariff-label')).toHaveValue('Keep this browser draft');
  state.failure = { path: '/api/admin/tariffs/standard', status: 503 };
  page.once('dialog', dialog => dialog.accept());await page.locator('#tariff-save').click();
  await expect(page.locator('#admin-status')).toContainText('Temporary fixture outage');
  await expect(page.locator('#tariff-label')).toHaveValue('Keep this browser draft');
  await expect(page.locator('#tariff-discard')).toBeVisible();
});

for (const tariffId of ['ura_car_FIXTURE', null]) {
  test(`fixture car-park metadata edit preserves ${tariffId ? 'an imported tariff' : 'no car tariff'}`, async ({ page }) => {
    const state = await accountFixture(page);
    state.park.tariff_id = tariffId;
    await signIn(page);
    await page.goto('/admin/carparks');
    await expect(page.locator('#park-workspace')).toBeVisible();
    await page.locator('[data-park-id="DEMO-11"]').click();
    await expect(page.locator('#park-editor-title')).toContainText('DEMO-11');
    await expect(page.locator('#park-tariff')).toHaveValue(tariffId ?? '');
    await expect(page.locator('#park-tariff option:checked')).toHaveText(
      tariffId ? `${tariffId} · Current assignment (unchanged)` : 'No car tariff (unchanged)');
    await expect(page.locator('#park-tariff')).toHaveJSProperty('required', !!tariffId);
    await page.locator('#park-address').fill('Updated fixture address');
    const saved = page.waitForRequest(request => request.method() === 'PUT' &&
      new URL(request.url()).pathname === '/api/admin/carparks/DEMO-11');
    page.once('dialog', dialog => dialog.accept());
    await page.locator('#park-save').click();
    const body = (await saved).postDataJSON();
    expect(body).toMatchObject({ address: 'Updated fixture address', version: '0'.repeat(64) });
    expect(body).not.toHaveProperty('tariff_id');
    await expect(page.locator('#park-status')).toHaveText('Car park saved.');
    expect(state.park.tariff_id).toBe(tariffId);
    await page.locator('#park-reload').click();
    await expect(page.locator('#park-status')).toHaveText('Car park records reloaded.');
    await expect(page.locator('#park-address')).toHaveValue('Updated fixture address');
    await expect(page.locator('#park-tariff')).toHaveValue(tariffId ?? '');
    await assertNoOverflow(page);
  });
}

test('fixture sign-out clears private saved-location drafts and favourite memberships', async ({ page }) => {
  await accountFixture(page);await signIn(page);
  await page.locator('.favourite-button').first().click();
  await expect(page.locator('.favourite-button').first()).toHaveText('Remove favourite');
  await page.locator('#locations-open').click();
  await page.locator('#location-name').fill('Private location draft');
  await page.keyboard.press('Escape');
  await expect(page.locator('#locations-dialog')).not.toBeVisible();
  await expect(page.locator('#locations-open')).toBeFocused();
  await page.locator('#account-open').click();await page.locator('#account-logout').click();
  await expect(page.locator('#account-status')).toHaveText('Signed out.');
  await expect(page.locator('#favourites-open')).not.toBeVisible();
  await expect(page.locator('#locations-open')).not.toBeVisible();
  await expect(page.locator('#location-name')).toHaveValue('');
  expect(await page.locator('#favourites-list').textContent()).not.toContain('Synthetic fixture car park');
});

test('fixture administrator workspace links and sign-out clear its identity and modules', async ({ page }) => {
  const state = await accountFixture(page);await signIn(page);await page.goto('/admin');
  await expect(page.locator('#workspace-private')).toBeVisible();
  await expect(page.locator('#workspace-modules a')).toHaveCount(4);
  await page.locator('#workspace-logout').click();
  await expect(page.locator('#workspace-private')).not.toBeVisible();
  await expect(page.locator('#workspace-identity')).toBeEmpty();
  await expect(page.locator('#workspace-modules')).toBeEmpty();
  expect(state.user).toBeNull();
});
