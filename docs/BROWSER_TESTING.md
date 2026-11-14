# Headless browser and isolated database checks

These are separate evidence layers. Real database checks establish persistence
and transactions. Headless Chromium exercises actual HTML/CSS/JavaScript, forms,
native dialogs, keyboard events and renderer timing. Account-response fixtures
in the headless suite do **not** establish backend authentication or persistence.

## Real database checks

### Startup and verification checklist

- [ ] Inspect `git status --short` and preserve existing changes.
- [ ] Check free disk space with `df -h /private/tmp`. If Docker logs report
  `no space left on device`, free space before retrying; do not prune Docker
  volumes, remove raw history or reset Desktop as a shortcut.
- [ ] Check Docker Desktop with `docker desktop status`; if stopped, explicitly
  start it with `docker desktop start --timeout 60`.
- [ ] Confirm daemon readiness with `docker info` and inspect existing containers
  with `docker ps`. Starting Desktop is not permission to change the live stack.
- [ ] Validate the test definition: `docker compose -f compose.test.yaml config --quiet`.
- [ ] Check localhost ports 15432/17017 are free. If occupied, inspect the owning
  service; do not stop an unrelated database to free a port.
- [ ] Inspect any existing `parksmart-verification` containers before reuse.
  Use only `compose.test.yaml`; do not start the main `compose.yaml` or mount
  existing PostgreSQL/MongoDB volumes for these checks.
- [ ] Explicitly start the disposable test services with the command below.
- [ ] Confirm both services are healthy with `docker compose -f compose.test.yaml ps`.
- [ ] Configure both isolated-test URLs, then run the fail-fast database runner.
  Record actual passes, failures and skips in `VERIFICATION.md`.
- [ ] Review Node/headless results separately. Fixture-backed browser tests are
  not evidence of database persistence or real session enforcement.
- [ ] When finished with these disposable services, stop only this test project
  using `docker compose -f compose.test.yaml down`. Leave live volumes intact.

These boxes are a reusable checklist, not a record of completed execution.
Current execution outcomes belong in `VERIFICATION.md`.

Use already-running isolated PostgreSQL 16 and MongoDB 7 services. Alternatively,
with Docker running, explicitly start the disposable services:

```sh
docker compose -f compose.test.yaml up -d --wait
export PARKSMART_SCHEMA_TEST_PG_URL='postgresql://parksmart_test:disposable-test-only@127.0.0.1:15432/parksmart_test'
export PARKSMART_SCHEMA_TEST_MONGO_URL='mongodb://127.0.0.1:17017/'
uv run python -m scripts.verify_isolated_databases
```

`compose.test.yaml` is a separate project (`parksmart-verification`) with
localhost-only ports, temporary in-memory database directories and no project
volumes, application API, collector or imports. Its data is disposable. Stop it
after testing with the exact file/project, without affecting the live stack:

```sh
docker compose -f compose.test.yaml down
```

The runner refuses to proceed without both explicit test URLs and reachable
supported engine versions, instead of reporting skipped database checks as a
pass. It runs the full Python suite (including opt-in database tests), followed
by the existing saved-location, saved-plan, account-deletion, administrator,
car-park, tariff and audit smoke scripts. Each uses its existing unique temporary
schema/database cleanup. No application schema is installed or migrated. Use
test-only credentials; never point these checks at a production database.

## Pending real-session admin acceptance (FR-12–FR-16)

The existing headless suite's account fixtures do not close these checks. Use a
separately configured test application connected to isolated databases, real test
accounts, actual sign-in cookies and server-side session/role changes. The demo
server on port 8877 cannot verify real sessions. Do not use production accounts
or grant roles in the application database for this acceptance pass.

| FR / page | Real-session acceptance checks |
| --- | --- |
| FR-12 `/admin` | Sign in through the workspace; confirm real module reads. Revoke or expire that session, then refresh/return and confirm identity and modules clear. An ordinary account must receive 403 from protected endpoints. |
| FR-13 `/admin/carparks` | Open a real test record and edit a draft. Expire/revoke the session or demote the test administrator; confirm records, identity, draft fields, tariff choices and filters clear. |
| FR-14 `/admin/tariffs` | Open a real test tariff, edit fields and choose an assignment. Confirm the same cleanup on expiry/revocation/demotion, including discard of the dirty baseline. A CSRF-only write rejection with valid admin access must retain the draft. |
| FR-15 `/admin/monitoring` | Load real test diagnostics, then invalidate access. Confirm reference/history panels, attempt/job tables and checked timestamp clear; no ingestion action may be triggered. |
| FR-16 `/admin/history` | Load a real test audit event with applied filters/page state, then invalidate access. Confirm events, filter inputs and pagination clear; a different administrator starts from an unfiltered first page. |

Repeat expiry, session revocation and role demotion separately. Confirm 401 for
expired/revoked sessions and 403 for authenticated non-admin endpoint reads; all
admin responses must retain private/no-store cache headers. Check that late real
responses cannot restore the cleared view. Test transient connection failures
separately: retained same-account records/drafts must be labelled, while denied
writes must not change business records or add successful-change audit events.
Observe return-time and periodic checks separately and record the actual trigger.

Record the application revision, database versions, test-only account roles,
route/status, UI outcome and cleanup. Do not record passwords, session tokens or
CSRF values. Until executed with this environment, these are pending acceptance
checks rather than live-session verification evidence.

## Headless Chromium checks

Requires Node.js 20+ and the Python development environment. There is no frontend
build step. From the repository root:

```sh
uv sync --frozen
npm ci
npx playwright install chromium
npm run test:browser
```

The pinned Playwright dependency and lockfile are test tooling only. The runner
starts a synthetic demo API on `127.0.0.1:8877`, refuses to reuse another server,
and stops its server afterward. Chromium runs headlessly with a fresh isolated
context per test. It does not control open Chrome tabs or use a personal profile.
It does not connect to any database or require OneMap credentials. Singapore is
the browser timezone. Both projects run all scenarios:

| Project | Viewport | Input environment |
| --- | --- | --- |
| chromium-desktop | 1280 × 900 | Desktop Chromium |
| chromium-mobile | 390 × 844 | Chromium mobile/touch emulation |

`tests/browser/workflows.spec.cjs` covers:

- Actual demo search API, priority modes, failed-destination recovery, history
  dialog keyboard open/Escape/focus return, and horizontal-overflow checks.
- A deliberately delayed search response after a newer priority request.
- Fixture sign-in/out; favourites save/remove/filter, exact-coordinate reuse and
  expiry cleanup; saved-location creation/reload/reuse; saved-plan creation,
  duplicate-as-draft and fresh search without saved quote/forecast fields.
- All four management pages clearing private data after role loss detected by
  their periodic checks, using the browser's controlled clock.
- Tariff discard cancellation and failed-save draft retention; administrator
  workspace module links and sign-out cleanup.
- Uncaught browser JavaScript errors fail the test.

Private workflows intercept API responses in a per-test memory fixture. A visible
banner labels simulated accounts/persistence and synthetic parking on every page.
Fixtures expose live-mode account controls, while search calculations still use
the actual demo API. Fixtures make no claim about real SQL, session cookies,
CSRF enforcement, role grants, cross-account persistence or transactional writes;
those need the separate backend/database checks. The fixture merely asserts that
the browser sends its expected CSRF header and permitted saved-input fields.

The role-loss checks advance real browser timers under Playwright's test clock;
they do not prove native tab visibility or back/forward-cache restoration. Native
datalist popup selection, OS leave-page warnings, Safari/Firefox, physical mobile
devices, screen-reader behaviour and production live sessions remain separate
manual/browser acceptance checks.

## Results and screenshots

The HTML report is `playwright-report/index.html`. Test artifacts live under
`test-results/`: representative viewport screenshots are attached to the report,
and failures retain a screenshot and trace. Both directories and `node_modules/`
are ignored by Git. Inspect reports locally with:

```sh
npx playwright show-report
```

For a temporary browser cache, set the same `PLAYWRIGHT_BROWSERS_PATH` during
installation and execution. This session used `/tmp/parksmart-playwright-browsers`.
Test reports and fixtures contain no real accounts or credentials.
