# Baseline implementation plan — completed

**Status on 29 November 2026.** The entries below are kept as written at the time,
so many say that real-database or browser verification "remains pending". That
verification has since been run: the full Python suite and the seven feature smoke
scripts against real PostgreSQL 16 and MongoDB 7 (`scripts.verify_isolated_databases`,
17 and 26 November), the headless browser suite, and the real-session browser suite
covering accounts, favourites, saved locations and plans, SQL-priced search and all
five administrator pages under session expiry, revocation and demotion
(`npm run test:browser:real`, 26 November); results are in `VERIFICATION.md`.
OneMap place search is implemented to the contract below and was checked live on 26
November; URA car parks, rates and availability were loaded and checked live the same day.
On 27 November the history from 15 September 2025 was rebuilt from data.gov.sg's snapshots
and loaded (91.8 million readings). The forecast backtest and the offline TinyTimeMixer
comparison then ran on it, and on 27 and 28 November the benchmark suite was rerun on
79.3 million real readings; see the [evidence](evidence/README.md) and the
[benchmark findings](benchmarks/FINDINGS.md). Ingestion start and stop controls,
public-holiday tariffs and walking routes remain deferred, as listed below.

On 27 November the [database query coverage map](QUERY_COVERAGE.md) was checked
against the INF2003 project brief. It supersedes the provisional query categories
in the historical plan below and links each category to code and measured results.

1. [x] Define the carpark, operator, vehicle category and rate schedule relational model, plus timestamped MongoDB readings keyed by carpark number and lot type.
2. [x] Implement destination lookup, radius filtering, latest availability, configurable cost estimation, historical weekday/hour averages and weighted ranking.
3. [x] Build a responsive browser interface with meaningful empty/error states, data freshness and estimate provenance.
4. [x] Provide official HDB reference import, coordinate conversion and idempotent availability polling, with backoff on upstream errors.
5. [x] Package a zero-configuration synthetic demo and a PostgreSQL/MongoDB Docker deployment.
6. [x] Validate calculations, ingestion, API responses and browser interactions; document setup and boundaries.

## Baseline scope
Car lots only. Search known destination presets, imported addresses/carpark IDs or explicit Singapore coordinates. Distances are straight-line, not walking routes. Forecasts use observed weekday/hour availability fractions, with fresh latest-reading fallback. Configured tariff schedules support central peak windows, overnight caps and Sunday daytime exemptions. Public-holiday calendars and carpark-specific verified tariffs must be configured before relying on live cost estimates.

## Prioritized next steps — 29 October 2026

The baseline and increments below are implemented, but local automated tests do
not close the outstanding browser, database, accuracy or performance evidence
gaps. Complete a verification pass before adding another broad feature. The last
recorded regression result is 389 Python tests and 74 isolated frontend tests;
these counts are historical evidence, not a fresh run for this plan update.

| Order | Work | Completion evidence |
| --- | --- | --- |
| 1 | Browser verification of destination selection, tariff draft protection, ranking/forecast explanations and monitoring history | Record desktop/mobile layout, keyboard interactions, confirmation cancellation, delayed-response behavior and access-loss cleanup in `VERIFICATION.md`; distinguish demo fixtures from live flows. |
| 2 | Verify persistence and transaction behavior on preserved test databases | Run the documented isolated-schema PostgreSQL checks and verify MongoDB attempt/job lifecycle, restart gaps and independent metadata failures. Record actual outcomes and fix failures before claiming live readiness. |
| 3 | Measure forecast accuracy on stored history | Run the read-only backtester for representative IDs/dates at 30/60/120-minute horizons. Report coverage, paired persistence errors and method/window breakdowns without treating pooled cases as independent samples. |
| 4 | Recheck live data sufficiency and performance | Run the read-only dataset audit and representative 365-day timing checks against stored summaries; capture dataset size, coverage, environment and measured latency. |
| 5 | Reconcile requirements with evidence | Map authoritative FR wording to implementation, tests and remaining acceptance gaps. Keep undocumented FR numbers unassigned; select the next increment from an observed gap. |

The headless Chromium increment on 11 November covers part of item 1 with
24 desktop/mobile renderer checks: actual synthetic-demo search plus labelled
account/admin response fixtures. Native dialogs, keyboard focus return, delayed
search responses, draft retention, sign-out and periodic role-loss cleanup are
covered. Real authentication/persistence, native tab/BFCache behaviour, native
datalist popup selection and other browser engines remain unverified. See
[BROWSER_TESTING.md](BROWSER_TESTING.md) for exact scope and reproducible commands.
Item 2 remains blocked locally: test URLs are absent and Docker is not usable.
A separate disposable test Compose file and fail-fast isolated-database runner
are prepared. A Docker test-project startup on 11 November
created the test containers and briefly reached PostgreSQL health, but the engine
failed with disk-space errors before MongoDB health was confirmed. Recover host
space/Desktop and recheck both services before running integration checks. No
main-project startup or volume cleanup was performed. See `VERIFICATION.md`.

Database work depends on reachable services, preserved volumes and the existing
backup/TTL migration procedure. Inspect availability first; this plan does not
start services, install schemas, change roles or authorize destructive resets.
Use test accounts/isolated schemas for mutation checks. If an environment is
unavailable, finish independent checks and record the specific unresolved gap.

## Proposed next implementation

Schema-safety PR #7 merged into `main` on 15 November 2026 (`d1181fb`). Its
immutable migration registry and precise MongoDB index retirement are integrated
with `cody`'s existing favourites and live SQL-pricing work. The safety fix is
independent of that feature integration. The later relational-tariff authority
and unified vehicle-assignment cutover remains separate work; it must build on
the integrated routes rather than replace or duplicate them. See the combined
regression evidence in `VERIFICATION.md`.

Live SQL pricing integration is implemented for search and cost detail through
the existing managed tariff functions, with one pricing batch per search and
unchanged quote responses. Live-data parity and post-integration latency were
checked on 9 November (B-13, B-14); browser checks remain pending. Favourites
routes/UI are implemented: owner-scoped save/remove/list, inactive-state labels,
filtering/pagination and exact-coordinate nearby search reuse. Fresh isolated
database execution and visual browser verification remain pending. Final
relational tariff authority remains separate unfinished work.

For assessment-focused work, start with [database query coverage](QUERY_COVERAGE.md).
The existing retrieval, aggregation, latest-reading and write workloads have
recorded evidence in both engines, but are provisional categories: the exact
assessment rubric is not present in the repository. Obtain its wording before
choosing a new query feature. This partially addresses item 5 above; it does not
close authoritative requirement mapping or outstanding acceptance checks.

The benchmark workstream is tracked in [benchmarks/README.md](benchmarks/README.md),
with its A/B task IDs, evidence links and evidence rules. Every task except B-02 is
done: the SQL deliverables (A-01 to A-07) match the application's results, and the
PostgreSQL/MongoDB comparison ran at 1M to 66.9M synthetic readings with a run
manifest, raw timings, query plans and before/after schema inventories. Item 4
above is covered for stored summaries on synthetic data (B-05, B-13); the same
checks on the real full year wait on the archive (B-02).
FR-14 tariff-page access-loss handling is implemented with focused isolated
frontend checks: confirmed expiry/role denial clears private records, identity,
draft fields and assignments; older responses are invalidated; return-time and
visible-page periodic checks revalidate access. Temporary failures preserve
drafts and label retained data. Write 403 responses recheck identity to distinguish
CSRF failure from role loss. Visual browser and real-session checks remain pending.

FR-13 car-park management now has the same access-loss handling: private catalogue,
identity, editor fields, tariff choices and filters clear on confirmed loss;
older responses are ignored, and visible/return-time checks revalidate access.
Transient errors retain drafts; write 403 responses distinguish CSRF rejection
from confirmed role loss. Focused isolated frontend checks pass; visual browser
and real-session verification remain pending.

FR-16 change history and FR-15 monitoring now have return-time/cache-restore
checks, request-generation guards and detected account-change cleanup. Change
history also checks access every 60 seconds while visible without rebuilding
same-account events or disabling filter edits; confirmed denial clears filters
and pagination as well as events. Monitoring preserves its existing periodic
snapshot refresh and clears all diagnostics before loading another account's
snapshot. Both preserve labelled results on transient same-account failures and
ignore old results/errors after a superseding return-time request. Focused isolated
frontend checks pass; real-session and visual-browser verification remain pending
for all four management pages. Existing server-side authorisation, CSRF, revision,
read-only monitoring and persistence contracts remain authoritative; no new
requirement number is assigned.

## Deferred scope and dependencies

- Start/cancel/restart ingestion controls need an execution model, concurrency
  and cancellation semantics, permissions, audit behavior and partial-write
  recovery requirements before implementation. Monitoring remains read-only.
- OneMap arbitrary-place geocoding has agreed failure behaviour below, but
  credentials, an authenticated provider check and request-limit handling remain
  prerequisites to implementation. Pedestrian routing remains separate deferred
  scope. Current lookup/distance labels remain.
- Carpark-specific verified tariffs and holiday rules need authoritative sources
  and supported-rule definitions. Existing tariffs remain explicitly qualified.
- TinyTimeMixer remains optional until baseline backtesting demonstrates a
  concrete accuracy gap and a model evaluation/deployment plan is agreed.

### Agreed OneMap lookup failure behaviour — 10 November 2026

Agreed before implementation; `app/onemap.py` now follows this contract and was checked live on 26 November.

| Situation | Application behaviour |
| --- | --- |
| Credentials missing | Label external lookup unavailable; keep existing preset/ID/address lookup usable. |
| No matches | Show “No places found”; preserve the typed query. |
| Expired token | Refresh once on the server; stop if authentication still fails. |
| Rate limited | Show “Place lookup is temporarily busy”; avoid automatic retry loops. |
| Timeout/provider failure | Show a retry message; retain entered inputs and any explicitly selected coordinates. |
| Invalid provider response | Reject unusable results; never substitute guessed coordinates. |
| Older response arrives | Ignore it after newer input or selection. |

Credentials and provider tokens must remain server-side. Coordinate retention
does not permit silently applying a previous selection to newly edited text;
preserve existing destination-identity and explicit-coordinate contracts.
Provider checks must inspect authentication errors in response bodies as well
as HTTP status. Before implementation, configure credentials locally and verify
one authenticated search without logging credentials or tokens. See the official
[Search](https://www.onemap.gov.sg/apidocs/search),
[authentication](https://www.onemap.gov.sg/apidocs/authentication) and
[token verification](https://www.onemap.gov.sg/apidocs/docs/verifyingsearchapitoken)
documentation. No provider quota or rate-limit value has been established here.

For each selected increment, finish focused implementation/tests, appropriate
regression checks and README/architecture/verification updates together.

## Implemented increments — verification pending

Parking-result priority controls now offer Priority first and Recommended score.
The first-result badge follows the applied order and labels unknown costs or
forecasts explicitly, rather than presenting them as a priority winner.
Priority first sorts by cost, distance or forecast capacity fraction, retaining
all eligible candidates and putting unknown values last. Existing score weights
and default API ordering are preserved; no schema or saved-plan field is added.
Focused domain/API and isolated frontend tests cover ordering, ties, unknowns,
batched reads and stale/failed/invalidated requests. Fresh visual browser checks
remain pending.

FR-14 tariff draft protection is implemented with dirty-state feedback, explicit
discard, confirmation before replacement, archive/assignment guards and late
detail-response invalidation. Failed saves retain drafts. No API or schema change
is needed; visual browser and native leave-warning verification remain pending.

FR-15 administrative job history is implemented for CLI backfills, local or
downloaded reference imports, and standalone summary rebuilds. Separate MongoDB
metadata and a latest-25 monitoring table show stages, recorded counts and
success/failure/skipped-file outcomes without replacing live collector state.
Real database and visual browser verification remain pending. Job controls remain
deferred; metadata is best effort and starts at rollout.

FR-15 recent live-attempt history is implemented with best-effort running/terminal
MongoDB metadata and a read-only latest-25 table in monitoring. It includes known
row counts, duration and sanitized failure stages, with independent failure
reporting and existing administrator access controls. No SQL migration or extra
indexes are required. Real MongoDB and visual browser verification remain pending;
history starts at rollout and may have gaps after metadata-write failures.

Destination search now distinguishes shared-address car parks using ID-valued,
address-plus-ID suggestions. Exact IDs take precedence over address matches;
ambiguous typed addresses require a specific ID. Partial-ID lookup, deterministic
suggestion ordering, stale-response protection and actionable lookup states are
implemented. Saved-coordinate reuse remains intact. External geocoding remains
deferred, and real database/visual browser checks remain pending.

Forecast backtesting has a read-only rolling-origin evaluator for preserved
MongoDB history and bounded JSONL exports. It clips raw training before issue
time, reports coverage and grouped errors, and compares fresh-reading persistence
on paired cases. Real-dataset execution remains pending; sensor timestamps cannot
reconstruct historical ingestion arrival times. See `BACKTESTING.md` for usage.

Ranking explanations are implemented with per-factor weights/contributions,
relative cost/distance scales, missing-availability context and deterministic
tie-breaks. Existing scores and ordering are preserved. This increment needs no
schema setup; visual browser and real database verification remain pending.

Arrival-forecast explanations are implemented: historical, recent-reading fallback
and unavailable states show sample support, Singapore arrival/hour context,
history boundaries, capacity freshness and synthetic-data warnings. The context
reuses existing batched reads and introduces no migration. Accuracy backtesting,
real database execution and visual browser verification remain separate work.

FR-14 tariff management is implemented for existing live-mode administrator
accounts: create/view/edit, archive/restore, verification details and car-park
assignment. Real PostgreSQL and browser verification remain pending in this
environment. FR-10 saved-location CRUD and parking-search reuse are implemented
for signed-in live users, including known-destination coordinate lookup, saved-name
filtering, sorting and ten-record pagination. Additive table setup and live
verification remain pending.
FR-12 has a central administrator workspace with direct sign-in/out, setup-aware
module links, periodic/return-time access validation and private admin API cache
controls. No role-grant or setup automation is introduced; live database/browser
verification remains pending.
FR-13 car-park CRUD is integrated with the administrator UI, including protected
reference edits, active tariff selection, deactivation/reactivation and public
search filtering. Import protection can be explicitly enabled/released with
version checks and transactional audit events; protection filters and unsaved-edit
guards support the workflow. Additive metadata setup and live database/browser verification
remain pending. FR-11 saved-plan CRUD and review/re-run integration are implemented,
including name/destination and arrival-status filters, name/arrival sorting,
pagination and explicit duplicate-as-new drafts,
pending additive plan-table setup and live verification. FR-15's read-only ingestion
monitoring dashboard is implemented, with database checks, estimated history
counts and durable live-collector checkpoints. Live database/browser verification
remains pending. FR-16 administrator event history is implemented with transactional
car-park/tariff snapshots, admin-only filters/pagination and append-only database
guards; additive audit-table setup and live verification remain pending.
Start/cancel/restart job controls remain proposed scope.

Authenticated OneMap geocoding; pedestrian route distances; curated official carpark-specific rates and public-holiday calendars; real-dataset forecast backtesting and optional TinyTimeMixer. FR-09 account CRUD includes registration, sign-in, profile viewing/editing, sign-out and password-confirmed self-service deletion, with session revocation and cascading saved-data removal. Database rollout and live verification remain pending. No neural model dependency in this baseline.
