# Baseline verification — 20 September 2026

See [SCHEMA_VERIFICATION.md](SCHEMA_VERIFICATION.md) for the 30 October 2026
schema implementation and real isolated PostgreSQL 16/MongoDB 7 results. This
later record supersedes earlier pending-database statements for the checks it
actually ran. It also records fresh local setup; it does not claim migration of an
existing dataset or visual browser validation.

## Completed

- 18 unit/API tests passed on Python 3.14.4. Two dependency deprecation warnings are emitted by Starlette's test client; no test failures.
- JavaScript syntax check passed.
- Docker application image built successfully on Python 3.12.
- PostgreSQL 16 and MongoDB 7 running with healthy service checks.
- Real database integration check passed: reference upserts, duplicate-snapshot idempotency, latest reading, hourly history and health.
- Official automatic reference import completed: 2,272 carparks with coordinate conversion and validated Singapore bounds.
- Live feed normalization returned 2,001 valid car-lot records in the tested snapshot; two invalid records were skipped.
- Imported four historical snapshots: 6 and 13 September 2026, at 18:00 and 18:30 Singapore time. These are sparse demonstration samples, not a complete historical dataset.
- Live search around Tiong Bahru Market returned 70 eligible results in approximately 0.078 seconds in a single local check. This is a smoke measurement, not a benchmark.
- Real forecast displayed matching weekday/hour averages with two sample dates. Missing history remained explicitly unknown.
- Browser checks: initial search, preference changes, empty results, history dialog, and live-data rendering succeeded.
- Responsive check at 390 px: document width equalled viewport width, with no horizontal overflow.

## Running state at the time of this 20 September check

Live app at the time: http://localhost:8765

Compose project: `parksmart-baseline`. At the time, API, ingestor, PostgreSQL and MongoDB were running. This does not verify their current state. Databases persist in named Docker volumes.

All code is saved in `/Users/tanyilin/Downloads/DS_-P3_76`. Changes are uncommitted and have not been pushed or published.

## Historical-window implementation — 21 October 2026

The 7/30/90/365-day API and demo UI changes pass the local unit/API suite. JavaScript syntax, Python compilation and Compose configuration checks pass. These checks do not verify live MongoDB execution or the one-second p95 target. The Docker daemon was unavailable during implementation, so actual document counts, `executionStats`, backup restoration, index removal and live integration remain pending. The earlier 0.078-second smoke result does not apply to the new history queries.

## Account requirement PG-01 — 21 October 2026

The local suite now passes 31 tests, including password verification, account lockout and mocked API cookie/CSRF flow. JavaScript syntax and `git diff --check` pass. The account schema is not installed automatically. Docker access is unavailable, so PostgreSQL migration, actual registration persistence, browser interaction and backup restoration are **not yet verified**. The account UI appears only when live health reports account tables ready.

## Dataset sufficiency audit NFR-04 — 22 October 2026

A read-only audit script now reports PostgreSQL row/join counts, MongoDB document sizes and date coverage for all four history windows, ID overlap, five destination samples, per-car-park day coverage and actual read-query result counts. Synthetic tests exercise empty windows and Singapore date boundaries. The local suite passes 33 tests. No live dataset report has been produced, so present-day cardinality and coverage remain **UNKNOWN**. The audit does not install indexes or change stored data.

## Six core functions — 22 October 2026

`scripts/verify_core_live.py` is a read-only API evidence check for nearby search, current availability, cost, historical analysis, arrival forecast and ranking. It rejects demo mode and reports gaps separately from successful observations. No live run has been completed because the Docker daemon is unavailable. The script does not establish prediction accuracy, complete history or latency performance.

## One-year backfill loader — 23 October 2026

Verified against local MongoDB 8 and PostgreSQL 16 (not the Docker images, which could not be downloaded in the test environment), using synthetic snapshot files in the backfill's format and size. The real backfill files were not available in that environment.

- The full local suite passes 50 tests, including stale-sensor rejection and re-run safety.
- Starting on a database with the legacy TTL index failed with the expected `RuntimeError`; after removing the index, initialization succeeded.
- 1,995 files loaded 3,788,505 readings in 2 minutes 8 seconds; 201,495 planted stale, zero-capacity and motorcycle rows were rejected. A second run inserted nothing and reported every reading as already stored.
- `tests/integration_check.py` passed, including the insert-only check.

Query timing on the same machine, with 2.8 million synthetic readings (80 car parks within 1.3 km of Tiong Bahru Market, every 15 minutes for 365 days), three runs each:

| Window | `/api/search` | `/api/carparks/{id}/history` |
|---|---|---|
| 30 days | 0.65–0.79 s | 0.09 s |
| 90 days | 1.66–1.82 s | 0.22 s |
| 365 days | 6.80–7.16 s | 0.74 s |

All windows returned correct sample-day counts (4, 13 and 52). The 365-day search misses the one-second goal, and search time grows with the number of car parks in the radius against a 15-second `maxTimeMS`. This is a single-machine measurement on synthetic data, not the benchmark harness.

## Real one-year load and hourly summaries — 23 October 2026

Run by a team member on Docker Desktop for Windows: 34,861 snapshot files loaded in about 50 minutes, inserting 66,880,898 readings, skipping 525,122 already stored and rejecting 2,138,150 (stale sensors, zero capacity, impossible counts). Six files had no usable readings. A 365-day search near Tiong Bahru Market then failed with `MaxTimeMSExpired` (HTTP 503), confirming the measurement above.

Hourly summaries were then added and verified on the test machine (two CPU cores) against the database above, which holds 6.6 million readings:

- Building summaries for 1,979 car parks took 2 minutes 27 seconds and produced 1,657,896 documents.
- Summary results matched the raw pipelines exactly in 1,944 comparisons with hour-aligned 7/30/90/365-day windows (forecasts and charts, zero difference) and in all 1,600 car-park forecasts using the app's minute-precise windows.
- A live write of 1,979 readings, including the summary refresh, took 0.48 seconds.
- The full local suite passes 54 tests, and `tests/integration_check.py` passes, including summary refresh and rebuild.

Response times, five runs each, same data as the table above:

| Window | `/api/search` before | after | `/api/carparks/{id}/history` before | after |
|---|---|---|---|---|
| 30 days | 0.65–0.79 s | 0.07–0.29 s | 0.09 s | 0.02–0.03 s |
| 90 days | 1.66–1.82 s | 0.09–0.11 s | 0.22 s | 0.03 s |
| 365 days | 6.80–7.16 s | 0.13–0.18 s | 0.74 s | 0.04–0.05 s |

The first search after startup is slower (0.29 s) while MongoDB loads its cache. The real one-year database has not yet been timed with summaries, and the benchmark harness has not been re-run.

## Historical availability analysis FR-05 — 23 October 2026

The combined local suite passes 71 tests, including Singapore window boundaries, partial
hour/date coverage, day weighting, zero versus missing availability, tied insights,
minimum sample counts and all four history-window API responses. JavaScript
syntax and isolated rendering/request checks pass, including cross-year window
labels, keyboard-focusable chart columns, error retry messaging and stale-response
protection. Live coverage excludes the first partial hour to match stored-summary
selection; demo coverage retains the raw-reading window semantics.
`git diff --check` passes. No browser is connected in this session, so
visual layout and interactive browser verification remain pending. These checks
do not verify live MongoDB execution, continuous data coverage or forecast accuracy.

## Tariff management FR-14 — 24 October 2026

The local Python suite passes 108 tests. New checks cover strict integer pricing,
verification-source requirements and server-recorded verification metadata,
administrator-only reads/writes, CSRF/origin enforcement, revision conflicts,
duplicate IDs, archived schedules, and default/assigned tariff archive protections.
Three isolated frontend workflow tests pass for create/archive/restore/assignment,
preserving edits after conflicts and blocking ordinary users. JavaScript syntax,
Python compilation and `git diff --check` also pass.

Docker is installed but its daemon is stopped, and no browser is connected.
Actual PostgreSQL persistence/concurrency and visual browser interaction remain
unverified. `scripts/verify_tariffs.py` is available to check real PostgreSQL CRUD,
custom-assignment preservation during reference imports, edited pricing and
concurrent archive/assignment using a uniquely named temporary schema. It has
not been executed against a database in this session. No live roles or database
records were changed, and tariff management requires an existing administrator.

## Saved locations FR-10 — 24 October 2026

The Python suite passes 133 tests, including validation, owner-scoped CRUD,
authentication, CSRF/origin checks, revision conflicts, duplicate-name handling,
private read cache controls and actionable missing-table errors. Ten isolated
frontend tests pass across saved locations and tariff management, including
coordinate reuse in search, save/edit/delete, deletion cancellation, preserved
form values after failure, late-response guards and private-search cleanup on
sign-out. JavaScript syntax, Python compilation and `git diff --check` pass.

The saved-location table requires the explicit additive setup documented in the
README, after account setup and a PostgreSQL backup. No live schema or user data
was changed in this session. `scripts/verify_locations.py` checks actual PostgreSQL
persistence, per-account uniqueness, ownership isolation, revision conflicts,
repeat setup and cascading cleanup in a temporary schema; it has not been run
against a database here. Real PostgreSQL and visual browser verification remain
pending.

## Car park management FR-13 — 24 October 2026

The combined Python suite passes 164 tests. New tests cover finite Singapore
coordinates, supported parking windows, controlled fields, version changes caused
by imports/assignments/status, admin and CSRF/origin checks, archived tariffs,
legacy assignment-list compatibility, optional public active filtering/import
protection and missing-setup guidance. Fourteen isolated frontend tests pass across
car parks, saved locations and tariffs. New workflows cover create/edit/status
changes, confirmation cancellation, inactive filters, pagination, escaped labels,
conflict recovery and ordinary-user restrictions. JavaScript syntax, Python
compilation and `git diff --check` pass.

No browser is connected. The real PostgreSQL smoke check in
`scripts/verify_carparks.py` has not run in this session; persistence, transaction
coordination and live visual behavior remain unverified. No management schema was
installed and no application database records were changed here. Deployment needs
the updated API/collector code, a PostgreSQL backup, paused collection during
initial additive setup and the verification procedure documented in the README.

## Saved parking plans FR-11 — 24 October 2026

The Python suite passes 203 tests and the isolated frontend suite passes 19 tests.
New coverage includes validated settings and Singapore arrival normalization,
owner-scoped CRUD, authentication, CSRF/origin checks, private read cache controls,
duplicate names, stale revisions and actionable missing-table errors. Result and
quote fields are rejected rather than persisted. Frontend checks cover immutable
displayed-search snapshots, plan CRUD, escaped labels, deletion cancellation,
conflict recovery, repeated fresh API searches, custom duration/radius choices,
expired-arrival review, account changes and private-search cleanup. Existing
car-park, location and tariff workflows continue to pass. JavaScript syntax,
Python compilation and `git diff --check` pass.

The additive plan table has not been installed in an application database here.
`scripts/verify_plans.py` provides an isolated-schema PostgreSQL check, but has not
been executed against a database in this session. Real PostgreSQL persistence,
schema rollout and visual browser verification remain pending. Running a plan
does not save draft edits or reserve a parking space.

## Ingestion monitoring FR-15 — 24 October 2026

The Python suite passes 217 tests and the frontend suite passes 22 tests. New
checks cover successful collection, rejected-row counts, failure/recovery metadata,
summary-write failures, checkpoint outages without interrupted ingestion, exact
staleness boundaries, unknown/empty states, independent component failures,
admin-only access and private/no-store responses. CLI tests verify historical
one-off ingestion does not replace live collector status. Frontend checks cover
escaped diagnostics, estimates, missing timestamps, retained-value warnings,
clearing private results after access denial and hidden-page refresh suppression.
JavaScript syntax, Python compilation and `git diff --check` pass.

Docker is installed but its daemon is not running. Real PostgreSQL/MongoDB
persistence, collector restart behavior and visual browser verification remain
pending. No application database records or schema were changed in this session.
Deploy both API and ingestor to begin recording the durable live checkpoint.

## Administrator event history FR-16 — 24 October 2026

The Python suite passes 239 tests and the isolated frontend suite passes 25 tests.
New transaction tests cover all nine administrator mutation paths (car-park and
tariff create/edit, activate/deactivate, archive/restore and assignment), correct
actor attribution, before/after snapshots, and rollback after audit insertion
failure. Revision conflicts produce no event. Additional checks cover snapshot
field allowlists, parameterized filters, bounded cursor pagination, administrator
permissions, private/no-store reads, query validation and missing-schema guidance.
Frontend tests exercise escaped snapshots and actor names, filters, forward/back
pagination, retained results after failure and private-result clearing on access
denial. Existing management tests now require the authenticated assignment actor.
JavaScript syntax, Python compilation and `git diff --check` pass.

`scripts/verify_audit.py` adds real PostgreSQL checks for all event actions,
repeat setup, append-only UPDATE/DELETE/TRUNCATE guards and atomic rollback.
It is provided but has not been run against a database in this session. Additive
application schema installation, live persistence and visual browser verification
remain pending. No application database records or schema were changed here.

## Account deletion FR-09 — 25 October 2026

The Python suite passes 258 tests and the isolated frontend suite passes 29 tests.
New checks cover owner-bound deletion, row locking, session/CSRF revalidation,
exact username confirmation, current-password verification, persistent failure
counters and lockout, missing/expired sessions, rollback/retry after deletion
failure, cookie clearing, required authorization/origin controls and rejection
of spoofed owner fields. Frontend checks cover confirmed deletion through the
shared account cleanup hooks, failed confirmation, password clearing, duplicate
submission, account changes, dialog close and waiting for in-flight account writes.
JavaScript syntax, Python compilation and `git diff --check` pass.

`scripts/verify_account_deletion.py` provides isolated-schema PostgreSQL checks
for actual all-session revocation, saved-location/plan cascades, other-user
preservation, retained audit attribution, absent optional tables, dependent-failure
rollback and concurrent login. It has not been run against a database in this
session. Live PostgreSQL and visual browser verification remain pending. No
application records were deleted or schemas installed while implementing this
feature. Account deletion requires no new migration.

## Saved-location usability FR-10 — 25 October 2026

The Python regression suite passes 258 tests and the frontend suite passes 35
tests. Six additional frontend workflows cover explicit lookup selection, escaped
results, custom-name preservation/default names, coordinate reuse in a saved
record, empty/error lookup results, ignored outdated responses after query/manual
edits, editor/close/account cleanup, local filtering/sorting/pagination, no-match
counts, and page clamping after deleting the last record on a page. Existing
account, saved-plan, administrator and private-search workflows continue to pass.
JavaScript syntax and `git diff --check` pass.

This increment changes the saved-location UI only and reuses the existing public
destination API and authenticated saved-location CRUD. No migration is needed.
Visual browser and live saved-location persistence verification remain pending;
no application records or schemas were changed during implementation.

## Saved-plan usability FR-11 — 25 October 2026

The Python regression suite passes 258 tests and the frontend suite passes 40
tests. Five new frontend workflows cover independent duplicate drafts, preserved
settings/expired arrivals, explicit POST creation without editing the original,
case-insensitive copy-name collisions, whole Unicode characters/name bounds,
local name/destination matching, arrival/name sorting, pagination, search-ready
versus past/distant arrival filters, empty matches, account cleanup and page
clamping after deletion. Existing fresh-search, stale-arrival review, CRUD,
privacy and administrator workflows continue to pass. JavaScript syntax and
`git diff --check` pass.

This increment changes the saved-plan UI only and reuses the authenticated plan
CRUD endpoints. No new schema is needed. Live database and visual browser
verification remain pending; no application records or schemas were changed.

## Administrator workspace FR-12 — 26 October 2026

The Python suite passes 275 tests and the frontend suite passes 45 tests. New
checks cover empty/partial/complete module setup, audit-required editing, public
identity whitelisting, parameterized/bounded capability checks, admin-only access,
private/no-store success/denial/service-error responses and demo restrictions.
Frontend workflows exercise direct sign-in, incorrect passwords, ordinary-role
denial, setup-aware links, escaped content, fixed local routes, sign-out cleanup,
session expiry/demotion, transient failures, hidden-page polling suppression,
visibility/page-cache return and serialized requests. Existing CRUD and search
workflows continue to pass. JavaScript syntax, Python compilation and
`git diff --check` pass.

`scripts/verify_admin_workspace.py` provides a PostgreSQL setup-capability smoke
check isolated to its own temporary schema. It has not been executed against a
database in this session. Live PostgreSQL and visual browser verification remain
pending. No application schemas, roles or records were changed during this work.
The workspace requires no new migration and cannot grant administrator access.

## Car-park import protection FR-13 — 26 October 2026

The Python suite passes 287 tests and the frontend suite passes 50 tests. New
checks cover strict protection payloads, authenticated administrator/CSRF/origin
requirements, validated actor forwarding, conflict responses, stale-version
rejection, before/after audit events and rollback after logging failure. Tests
confirm active status and tariff assignment are retained. Frontend workflows
cover protecting/releasing details, confirmation cancellation, conflicts, unsaved
field guards, explicit discard, combined protection/inactive/name filters and
legacy unavailable tariff assignments. Existing management CRUD, privacy and
search checks continue to pass. JavaScript syntax, Python compilation and
`git diff --check` pass.

`scripts/verify_carparks.py` now checks actual protection release followed by a
matching reference import, preserved assignment/active state, protection
reapplication, blocked reimport and stale versions in its temporary PostgreSQL
schema. The extended database check has not been executed in this session;
live database and visual browser verification remain pending. No application
records were changed. No additional schema migration is required.

## Arrival-forecast explanations — 28 October 2026

Completed review and documentation of the in-progress forecast-evidence increment.
The Python regression suite passes 322 tests and the isolated Node frontend suite
passes 53 tests. Forecast checks cover minimum sample support, Singapore arrival
weekday/hour and lead time, exact windows, stale capacity, the ten-minute fallback
boundary, zero versus unknown, invalid/nonfinite counts and summary fractions,
future readings, synthetic provenance, all four windows and both store modes.
API checks confirm evidence reuses the existing batched store calls. Frontend
checks cover escaped explanations, fallback/unavailable labels and search-card
integration. Both modes in these API checks use a controlled demo-backed store;
they do not establish real PostgreSQL/MongoDB behavior.

JavaScript syntax, Python compilation and `git diff --check` pass. The default
uv cache was inaccessible in the sandbox, so Python tests ran through the already
installed `.venv/bin/python`. Two dependency deprecation warnings were emitted.
No live database or visual browser checks were performed, and no application
records or schemas were changed. Forecast accuracy and calibrated confidence
intervals remain unverified. Repository-root `AGENTS.md` now documents project
structure, behavioral contracts, preservation procedures and validation commands.

## Ranking explanations — 28 October 2026

The Python regression suite passes 333 tests and the isolated frontend suite
passes 56 tests. Eleven new Python cases cover all four preference weights,
contribution calculations, preservation of existing scores, shared scales,
zero-cost/zero-distance normalization, missing versus observed-zero availability,
score/distance/ID tie-breaks, invalid preferences, empty results and changing
candidate sets. Search API checks verify evidence is included and the existing
three batched store reads are not increased. These API checks use the synthetic
demo store rather than a real database.

Three new isolated frontend checks exercise weight/contribution tables, relative
scale and refresh explanations, unknown-versus-full wording, priority labels,
escaped dynamic content and responses without ranking evidence. The existing
search-card test also verifies the ranking explanation is integrated alongside
forecast and current-availability content. JavaScript syntax, Python compilation
and `git diff --check` pass. Python tests use the installed `.venv` and emit the
same two dependency deprecation warnings recorded above.

The scoring expression and its arithmetic order remain unchanged. At half-decimal
boundaries, separately summed points can round differently from the original
expression because of floating-point arithmetic; reconciliation checks allow the
documented half-tenth rounding difference. Displayed contributions are rounded
to two decimals. Real database and visual browser checks were not performed.
No schema migration, application record changes or additional database reads are
introduced. README, architecture and plan notes describe the API and user flow.

## Offline forecast backtesting — 28 October 2026

The Python regression suite passes 363 tests and the isolated frontend suite
passes 56 tests. Thirty new focused backtesting cases cover known MAE/RMSE/bias,
paired comparator populations, observed zero versus missing truth, stale capacity,
ten-minute fallback boundaries, equal date weighting, changing capacity,
Singapore/UTC equivalence, half-open issue grids, all history windows, joint
window/horizon groups, first partial-hour exclusion, and later origins using
previously held-out observations. An adversarial test changes current/future
readings while proving earlier predictions remain unchanged.

Input tests cover invalid/nonfinite counts, malformed dates/JSON, duplicate
records, input limits and pre-read configuration/work caps. MongoDB query-shape
tests check raw reads, strict issue-time cutoffs, forward truth selection,
numeric validity, timeouts and absence of output/merge stages. These mocked
checks do not verify actual MongoDB execution. A database-failure test verifies
client cleanup and no partial report or connection-detail disclosure.

An external CLI process ran against a four-reading synthetic JSONL fixture with
one scored historical case. It produced the expected lot MAE/RMSE of 10, bias of
−10, and paired persistence MAE of 50 (improvement of 40 lots). These numbers
validate the evaluator only; they are not real-data forecast accuracy. Empty
exports produce null errors and exit status 2. Python compilation, CLI help and
`git diff --check` pass. The existing two dependency warnings remain.

Docker inspection confirmed the daemon is stopped, and no local history export
was available. No real-data report, real MongoDB pipeline execution or measured
nationwide accuracy is claimed. No services were started, schema/indexes changed,
summaries rebuilt or application records modified. The online API/UI are unchanged.
README, architecture, plan and `BACKTESTING.md` document usage and limitations,
including missing historical ingestion times and concurrent-read repeatability.

## Destination identity and lookup — 28 October 2026

The Python regression suite passes 371 tests and the isolated frontend suite
passes 61 tests. Eight new Python tests cover shared addresses with distinct
coordinates, exact-ID/address collisions, exact matches surviving the 15-result
limit, partial-ID lookup, stable ordering across store order, preset-only empty
queries without store access, ambiguity rejection before history reads, chosen-ID
search coordinates/metadata, preserved presets/unique addresses/saved coordinates,
empty matches and query-length validation. API checks use the synthetic demo
store; actual PostgreSQL reference access is not verified here.

Four new isolated frontend tests cover escaped option values/labels, legacy
suggestion objects, clearing old options, out-of-order successes/failures,
programmatic input changes, empty/error guidance and selected-ID result headings
with preserved saved names. One additional saved-location workflow verifies
ID-labeled shared-address choices, copied coordinates and address-based aliases.
The existing saved-plan, privacy, search and administrator suites remain green.
JavaScript syntax, Python compilation and `git diff --check` pass. The two
existing dependency deprecation warnings remain.

No visual browser/native-datalist or live database verification was performed.
No external geocoder, migration or application record changes are introduced.
Ambiguous exact-address searches intentionally return HTTP 409 rather than
selecting a car park implicitly; callers can resubmit a specific ID or explicit
coordinates. README, architecture and plan notes document this behavior and the
additive public destination metadata. Existing backtesting work is preserved.

## Recent ingestion attempts FR-15 — 28 October 2026

The Python regression suite passes 379 tests and the isolated frontend suite
passes 64 tests. Eight new Python cases cover running-to-success history,
deterministic elapsed time, known batch counts, sanitized fetch/normalize/write
failure stages, unknown accepted counts after partial writes, independent history
outages without interrupted ingestion, terminal recovery after a lost start
write, running records after lost completion, bounded newest-25 ordering,
field allowlisting, retained older records and empty history. Existing API tests
also check the admin-only/private-no-store snapshot's new history field; CLI
tests confirm historical one-off requests create neither checkpoint nor history.

Three new frontend workflows exercise the escaped attempt table, timestamps,
missing counts, fixed stage descriptions, empty/unavailable history alongside
other diagnostics, retained prior tables after transient refresh failure and
private-history cleanup on access loss. Existing hidden-page refresh suppression
and monitoring permission tests remain green. JavaScript syntax, Python
compilation and `git diff --check` pass. The two existing dependency deprecation
warnings remain.

Storage tests use controlled in-memory collection doubles. No real MongoDB
persistence, index execution, restart/interruption recovery or visual browser
verification was performed. No application database records, schemas or indexes
were changed during implementation. Rollout requires the updated API and
collector; the first live attempt creates its history document. The existing
MongoDB preservation procedure still applies. History is best effort, retained
without expiry and limited to 25 records per dashboard read; it is not complete
job audit history or evidence that a running process is alive. README,
architecture and plan notes document rollout and these limits.

## Administrative ingestion jobs FR-15 — 28 October 2026

The Python regression suite passes 389 tests and the isolated frontend suite
passes 67 tests. Ten new Python cases verify separate job lifecycle/progress,
allowlisted counters, unchanged live checkpoints/attempts, skipped-file outcomes,
failed/incomplete counts, history outages preserving original action outcomes,
bounded/whitelisted reads with retained older records, local/downloaded reference
commands, backfill with/without summaries, summary failures and CLI dispatch/close.
The existing backfill fixture now checks initial and final progress against actual
insert counts after the final flush. API tests cover the additive admin-only
job snapshot, and live/historical one-off tests confirm no administrative job is
created by their paths.

Three new frontend workflows cover named job/stage/result labels, escaped
fallback text, expandable progress, incomplete/final count wording, skipped
summary options, empty/unavailable history, retained prior tables after transient
failure and cleanup after permission loss. JavaScript syntax, Python compilation
and `git diff --check` pass; the existing two dependency warnings remain.

UI guidance was read from the installed ui-ux-pro-max and ui-styling skills.
A targeted UX lookup matched web table overflow handling and empty-state guidance;
the implementation retains the existing vanilla stack, scrollable semantic tables
and native disclosure controls. Visual browser and real MongoDB verification
were not performed. No production job was launched and no application records,
schemas or indexes were changed during this work. History begins with updated
CLI execution, remains best effort, and cannot prove a running process is alive.
README, architecture and plan notes document rollout and partial-progress limits.

## Tariff draft protection FR-14 — 28 October 2026

The Python regression suite passes 389 tests and the isolated frontend suite
passes 74 tests. Seven new frontend workflows cover text/checkbox dirty tracking,
equivalent numeric display values, reverting fields, cancellation of new/reload/
record selection without requests, confirmed discard/replacement without writes,
archive/assignment blocking, successful save reset, conflict retention, delayed
detail responses after editing, conditional beforeunload handling and failed
reload preserving drafts. Existing creation/archive/restore/assignment and ordinary
user restrictions remain green. JavaScript syntax and `git diff --check` pass.
The existing two Python dependency warnings remain.

The installed UI/UX guidance was consulted for confirmation and feedback when
discarding edits. Existing vanilla HTML/JavaScript and native controls are retained.
These checks use controlled DOM/network doubles; no visual browser, actual native
confirmation/leave-warning interaction or live PostgreSQL check was performed.
Beforeunload prompts depend on browser rules and prior interaction. Drafts remain
in page memory only, with no autosave or recovery after reload. No API/schema or
application database records changed. README, architecture and plan notes describe
the behavior and conflict-recovery limits.

## Benchmark tracker preparation — 30 October 2026

Added `docs/benchmarks/README.md` from the locally available benchmark branch
snapshot `9c8ace5`, retaining its seven A tasks and sixteen B tasks, source
statuses and acceptance criteria. The tracker records missing upstream schema
tooling, archive dependencies, isolated benchmark storage and evidence layout.
README and plan links retain the shared project setup guidance. Existing
uncommitted `.gitignore` and plan changes were preserved.

Documentation checks confirmed all 23 task IDs occur once in order and local
Markdown link targets in the tracker, README and plan exist. `git diff --check`
passes. Application tests were not rerun for this documentation-only change.
No benchmark, database availability check, service startup, schema/index change
or data load was performed. No new latency or persistence evidence is claimed.

## Query evidence mapping — 9 November 2026

Added `docs/QUERY_COVERAGE.md` and linked it from README and the plan. The map
connects existing history retrieval, aggregation, latest-reading and write
workloads in both engines to implementation and recorded results. These are
provisional workload categories: no authoritative assessment rubric was found in
the repository, and its exact wording has been requested. No rubric sign-off or
new application feature is claimed.

Documentation checks confirmed all 23 local link targets in the new map exist.
CSV inspection found PostgreSQL and MongoDB rows in B-06 (32 rows), B-07 (40),
B-08 (64) and B-10 (12). Existing A-03 and A-04 JSON evidence records
`all_match: true`. These are inspections of previously recorded evidence, not
fresh query execution. The map explicitly distinguishes synthetic benchmark
readings from live application storage, count/sum comparisons from full equality,
and insert/upsert timings from complete CRUD behaviour.

`git diff --check` passes. Application tests were not rerun for this
documentation-only increment. No database connection, browser verification,
service startup, schema installation or application-data mutation was performed.
The next increment depends on the authoritative query-category and demonstration
requirements; previously documented integration and real-archive gaps remain.

## Live SQL pricing route integration — 9 November 2026

Live cost detail and search now use `LiveStore.costs` and the existing managed
`quote_carparks`/`tariff_quote` implementation. Search prices eligible candidates
in one SQL statement for the selected vehicle. DemoStore retains synthetic Python
pricing. Existing validation, eligibility, result/ranking shapes, unknown-price
semantics and tariff metadata remain. Missing assignments, incomplete/mismatched
batch results and SQL failures produce a service error without Python fallback.
No new schema or frontend change is introduced; existing pricing setup is required.

Ten new isolated route/store tests pass for car/motorcycle dispatch, batching,
matching search/detail quotes, empty/ineligible/not-found requests, unknown amounts
and ranking, missing assignments/car parks, malformed batches and database failure.
Two opt-in PostgreSQL route tests were added alongside the existing SQL parity
tests, but were skipped because an isolated PostgreSQL URL is not configured.
The isolated route tests use synthetic DemoStore candidates and controlled SQL
adapter doubles; they do not establish actual PostgreSQL query execution.

Focused tests: **47 passed, 10 skipped** before adding the opt-in route tests.
Final Python regression: **451 passed, 71 skipped**, with two existing dependency
deprecation warnings. `uv run pytest -q` could not access the default uv cache;
the permitted installed-environment fallback `.venv/bin/python -m pytest -q`
produced the regression result. The isolated Node frontend suite passes **77**
tests. Changed Python modules/tests compile and `git diff --check` passes.

No database service, schema migration or data write was initiated. Fresh real
database route execution, visual browser checks and latency measurement remain
pending; prior benchmark timings predate this route integration. README,
architecture, plan, schema hand-off and query coverage describe the implemented
path and separate outstanding work.

## SQL pricing routes on live data and benchmarks — 9 November 2026

The routes at commit `2e212cb` were started read-only against the local live stack's
databases in a throwaway container (the running API and collector were not touched)
and compared with the running API, which still prices in Python. Thirty searches
(five preset destinations, cars and motorcycles, 2-hour and 3-hour stays from 11:00
and a 10-hour overnight stay from 20:00) returned no errors and 1,086 quotes identical
field for field; the cost route returned the same quote as search for all 42 car
parks checked. All 2,272 live car parks have a car tariff and every car park with
motorcycle lots has a motorcycle tariff, so no live search reaches the no-fallback
error.

Benchmarks B-13 and B-14 were rerun at full size with `--arrival 11:00`, with main's
code (`0851239`) run alongside as a Python-priced control. Search medians are 18 to
52 ms higher with SQL pricing and its 95th percentile is at most 283 ms; throughput
under load rises from about 20 to 27 requests per second, and 20 users stay under one
second at the 95th percentile. See the benchmark findings.

The time-of-day test in `tests/test_vehicles.py` now searches from the next 11:00
instead of two hours from now, so a two-hour motorcycle stay never crosses a session
boundary. Full Python suite with the isolated PostgreSQL and MongoDB test databases:
**522 passed**. A browser check of search and cost remains pending.

## Favourite car-park API and browser integration — 9 November 2026

Implemented authenticated list/add/remove routes using the existing membership
table and helpers, plus a joined owner-scoped read model for current address,
coordinates and optional active status. Result cards offer save/remove toggles;
the header opens a filterable ten-entry paginated dialog. Inactive memberships
remain visible with search reuse disabled. Nearby search reuse passes the chosen
ID and exact coordinates through the existing saved-location destination hook.
No quote, forecast or coordinates are stored in a membership, and no schema
change or new dependency is required.

Seventeen new isolated API/service checks cover session ownership, idempotent
HTTP operations, owner/quote-field rejection, CSRF/origin checks, private cache
headers on success/errors, service failures, missing-setup guidance and joined
detail reads with/without management setup. Eight new isolated Node workflows
cover save/remove feedback, loading/failure states, escaped labels, filtering and
pagination, inactive entries, shared-address coordinate reuse, duplicate clicks,
previous-account reads/writes, expiry and closing a pending dialog read. These
use controlled database/network/DOM doubles, not real persistence or a browser.

The existing opt-in database membership test now checks joined inactive details;
an additional opt-in test exercises the HTTP routes against an isolated schema
with controlled authentication. These database checks were not executed because
isolated PostgreSQL/MongoDB test URLs are not configured.

Final validation after incorporating upstream `f4242de`: `UV_CACHE_DIR=/tmp/parksmart-uv-cache
uv run pytest -q` reports **468 passed, 72 skipped**, with two existing dependency
deprecation warnings. `node --test tests/*.test.cjs` reports **85 passed**.
Changed browser scripts pass `node --check`; changed Python modules/tests compile;
`git diff --check` passes. An initial regression run exposed the pre-existing
clock-dependent motorcycle-session assertion; the upstream `667fcf9` fix was
incorporated rather than adding a separate implementation of that fix. Upstream
SQL-pricing benchmark evidence was preserved when reconciling documentation.

A temporary localhost-only in-memory browser fixture was started and then stopped.
Actual visual checks could not run because the computer-use tool reported
`Computer Use permissions are not granted`. No screenshot, desktop/mobile layout,
keyboard/dialog behaviour or real favourites persistence is claimed as verified.
No application database was contacted, migrated or modified. Real database
execution and visual checks for this increment remain pending. README,
architecture, plan, query coverage and schema integration notes were updated.

## Parking-result priority ordering — 9 November 2026

Reviewed the recent SQL-pricing and favourites changes before extending the
existing weighted-priority control. The browser now defaults to Priority first
and offers Recommended score separately. Priority first sorts by known cost,
straight-line distance or estimated available-capacity fraction at arrival;
unknown costs/fractions follow known values. Best balance still uses score.
Eligible candidates and weighted-score calculations remain unchanged. Equal
primary values use weighted score, then distance where relevant, then ID.

The search API accepts `ordering=recommended|priority`, retaining `recommended`
as its default for existing clients. Response/evidence fields identify the
applied mode and primary/tie-breaking rules. Browser status messages and per-card
explanations describe the actual ordering. New request generations invalidate
older responses, including when newly edited search details fail form validation.
The selection uses no schema, dependency, extra database read or saved-plan field.
Saved-plan reuse applies the current browser ordering control.

Focused Python checks report **71 passed**. Final `UV_CACHE_DIR=/tmp/parksmart-uv-cache
uv run pytest -q` reports **480 passed, 72 skipped**, with two existing dependency
deprecation warnings. Domain/API cases cover priority ordering, unchanged scores,
zero versus unknown, deterministic ties, balanced-mode compatibility, validation
and one batch each for candidates, pricing, summaries and latest readings.
`node --test tests/*.test.cjs` reports **90 passed**. Five added isolated frontend
cases cover accurate ordering explanations, both control-change requests, late
success/failure responses, failed requests and invalid-input cancellation.
JavaScript syntax, changed Python compilation and `git diff --check` pass.

These are unit/API and controlled DOM/network checks. No fresh visual browser,
database persistence or latency verification was performed. Computer-use
permission was unavailable earlier in this session; no desktop/mobile layout or
native select interaction is claimed as verified. No database service was
started and no application schema/data was changed. README, architecture and
plan describe the two ordering modes and the remaining visual verification gap.

## First-result priority badge — 9 November 2026

The first card now describes its applied ordering: Top match for weighted score,
Lowest known cost, Nearest option or Highest estimated availability. Unknown
prices/forecast fractions receive Price unknown or Estimate unavailable instead
of a priority winner label. Known zero stays valid. Other cards retain their
option numbers; legacy responses without ordering evidence retain Top match.
Scores, ordering, storage and API behaviour are unchanged.

Two added isolated frontend cases cover every mode, known zero, unknown values,
later option numbering and the legacy fallback. The focused ranking suite passes
10 tests; the full Node suite passes **92**. `UV_CACHE_DIR=/tmp/parksmart-uv-cache
uv run pytest -q` reports **480 passed, 72 skipped**, with two existing dependency
deprecation warnings. JavaScript syntax and `git diff --check` pass. README,
architecture and plan notes were updated.

No fresh browser or database check was performed; the browser permission gap
recorded above remains. These are controlled rendering checks, not evidence of
desktop/mobile layout. No services, schemas or application data were changed.

## OneMap lookup prerequisite review — 10 November 2026

Recorded the user-agreed lookup failure contract in `PLAN.md`. Official OneMap
documentation was reviewed for authenticated search, token generation/expiry and
authentication errors in JSON response bodies. Presence-only inspection found no
configured values for `ONEMAP_EMAIL`, `ONEMAP_PASSWORD`, `ONEMAP_EMAIL_PASSWORD`,
`ONEMAP_ACCESS_TOKEN` or `ONEMAP_TOKEN` in the process environment or local `.env`.
No credential values were printed. This checks conventional names only, not all
possible credential stores.

No authenticated provider call, integration, browser verification or database
operation was performed. Request limits and authenticated access remain
unverified. This is documentation-only work; application tests were not rerun.

## Tariff-page administrator access loss — 10 November 2026

FR-14 tariff management now clears private identity, schedules, draft fields,
assignment choices and dirty-state tracking after confirmed session expiry or
administrator denial. It rechecks access on entry, every 60 seconds while
visible, on visibility return and on persisted pageshow. Administrator-account
changes clear the previous editor before loading current data. Access generations
invalidate older reads, writes, failures and post-save refresh continuations.
Write 403 responses recheck identity to distinguish CSRF rejection from confirmed
role loss; temporary failures retain drafts and identify previously loaded data.
Server-side permissions, CSRF, revisions and transactional writes are unchanged.

The focused tariff suite now contains **23 passing isolated frontend tests**,
including 13 new cases for 401/403 cleanup (including non-JSON denials), returning
after demotion/sign-in, transient failures, CSRF versus role denial, delayed write
success/failure across sessions, pending details/parallel reads, denial during
post-save refresh, administrator-account changes and serialised visibility/cache
restore checks. These tests use controlled DOM, timers and network responses.

Full validation: `UV_CACHE_DIR=/tmp/parksmart-uv-cache uv run pytest -q` reports
**480 passed, 72 skipped**, with the two existing dependency deprecation warnings.
The final `node --test tests/*.test.cjs` run reports **105 passed**. Both changed
JavaScript files pass `node --check`; `git diff --check` passes. No Python module
was changed. Earlier uncommitted OneMap planning documentation was preserved.

No real-session/database or visual browser checks were performed. Chrome access
was denied by the computer-use tool earlier in this session, so native browser
return/cache behaviour remains unverified. No service was started, schema
installed, account modified or application database contacted. Other management
pages were inspected only: car-park management retains entry-only checks, while
audit/monitoring have denial-aware cleanup. Their full access-loss parity remains
separate work. README, architecture and plan describe this tariff-only increment.

## Car-park management administrator access loss — 10 November 2026

FR-13 car-park management now clears identity, catalogue, editor fields, tariff
choices, version baseline and filters after confirmed expiry or administrator
denial. Serialised checks run on entry, every 60 seconds while visible, on tab
return and on persisted pageshow. An administrator-account change reloads a clean
editor. Access generations reject responses/errors from earlier sessions,
including pending details, parallel list loads, writes and post-save/protection/
status refreshes. Write 403 responses recheck identity before discarding a draft;
CSRF-only denial and temporary failures preserve edits and label retained data.
Input/change and explicit discard also invalidate pending detail reads.

The focused suite passes **25 isolated frontend tests**, including 16 new cases
for 401/403 cleanup, non-JSON denials, return-time role changes/recovery, retained
draft/version after transient failures, CSRF rejection, late write success/error,
pending detail and parallel list responses, denied refreshes after all three
mutation types, administrator-ID changes, hidden-page polling, serialised
visibility/cache restore checks and edit/discard invalidation. Existing create,
edit, activation, import-protection, stale-version and filtering workflows pass.
These are controlled DOM/network/timer tests, not real browser or database checks.

Full regression: `UV_CACHE_DIR=/tmp/parksmart-uv-cache uv run pytest -q` reports
**480 passed, 72 skipped**, with two existing dependency deprecation warnings.
`node --test tests/*.test.cjs` reports **121 passed**. Both changed JavaScript files
pass `node --check`, and `git diff --check` passes. No Python module changed.

README, architecture and plan describe the implemented behaviour. Visual browser
and real-session checks remain pending; the earlier computer-use permission gap
was not resolved or retested here. No service was started, schema installed or
application database contacted. No server-side permission, CSRF, version,
import-protection or transactional-audit contract changed. Clearing browser state
does not cancel or undo accepted writes. Audit/monitoring parity remains separate.

## Change-history and monitoring access handling — 11 November 2026

FR-16 change history and FR-15 monitoring now revalidate on visibility return and
persisted pageshow. Return-time requests can supersede pending identity/data
requests; generation checks reject older responses, late errors and delayed JSON
bodies, including their finalisers. Concurrent return events for the current
generation share a request. Both clear private results on confirmed denial and
detected administrator-ID changes before loading replacement data. Non-JSON
401/403 responses are handled as denial. Same-account transient failures retain
labelled results; failures after account changes cannot retain the prior view.

Change history also checks access every 60 seconds while visible without
rebuilding same-account events or disabling filter controls. Explicit requests
supersede background checks. Confirmed access loss clears filter inputs, applied
filters and all pagination state; account changes load the first unfiltered page.
Same-account checks preserve expanded event DOM, cursors and unsubmitted filter
fields. Monitoring retains its existing periodic read-only snapshot refresh and
clears results, attempt/job tables and the checked timestamp on access loss.

Focused isolated frontend suites pass **31 tests** (13 history and 18 monitoring),
including 19 new cases covering non-JSON denial/recovery, return/cache checks,
hidden-page polling, coalesced events, account changes with replacement-request
failure, preserved filters/cursors, late successes/denials/network errors,
superseded identity checks, delayed JSON and filter interaction during background
checks. These use controlled DOM/network/timer fixtures, not actual browsers.

Full regression: `UV_CACHE_DIR=/tmp/parksmart-uv-cache uv run pytest -q` reports
**480 passed, 72 skipped**, with the two existing dependency deprecation warnings.
The final `node --test tests/*.test.cjs` run reports **140 passed**. All four changed
JavaScript files pass `node --check`; `git diff --check` passes. No Python modules
changed. README, architecture and plan describe this increment.

No visual browser, native focus/cache-restore or real-session/database checks
were performed; the earlier browser-permission gap was not retested. No service
was started, schema installed or application database contacted. No backend query,
permission, audit storage or ingestion behaviour changed. Monitoring remains
read-only; OneMap and ingestion controls remain deferred. Real-session and visual
verification of the four management pages remain outstanding.

## Headless core workflows and database preflight — 11 November 2026

Added pinned Playwright 1.65.0 test tooling, a localhost-only demo web-server
configuration and 12 browser scenarios, each run in desktop (1280 × 900) and
mobile/touch-emulated (390 × 844) headless Chromium. The isolated Chromium build
was downloaded to `/tmp/parksmart-playwright-browsers`; no open Chrome tabs or
personal browser profiles were used. No application implementation changed.

Final `PLAYWRIGHT_BROWSERS_PATH=/tmp/parksmart-playwright-browsers npm run
test:browser`: **24 passed**. Actual demo-API checks cover priority ordering,
destination-error recovery, history dialog keyboard open/Escape/focus return,
and an older search response arriving after a newer request. Account workflows
use explicit per-test response fixtures with a visible synthetic/simulated-data
banner: sign-in/out, favourites save/remove/filter/coordinate reuse/expiry,
saved-location creation/reload/reuse, saved-plan inputs/duplicate draft/rerun,
all four management pages' periodic role-loss cleanup, tariff discard cancellation
and failed-save draft retention, and administrator workspace links/sign-out.
Browser page errors fail tests. Tested search, favourites and management screens
pass document-width overflow assertions at both viewport sizes.

Screenshots are attached in the local HTML report `playwright-report/index.html`;
raw artifacts are in `test-results/`, both ignored by Git. Visually inspected
desktop search/history-dialog and mobile favourites/change-history screenshots.
This is renderer evidence for these cases, not screen-reader certification,
native datalist popup selection, back/forward-cache/visibility restoration,
OS leave warnings, Safari/Firefox or physical-device verification. Controlled
browser timers drive role-loss checks. Private fixtures do not establish backend
authentication, CSRF enforcement or database persistence; their assertions cover
browser requests/state only. Live parking/forecast accuracy remains unverified.

Real-database checks could not execute: neither isolated-test URL was configured,
and Docker was unreachable even after a permitted read-only daemon check outside
the filesystem sandbox. The targeted schema/vehicle/capacity/favourites/SQL-cost
test attempt reported **10 passed, 40 skipped**; the passes use controlled
adapters, not actual databases. No persistence pass is claimed.

Prepared `compose.test.yaml`: a separate disposable PostgreSQL 16/MongoDB 7
project with localhost ports, tmpfs storage and no project volumes or collectors.
Its Compose configuration validates. Added `scripts.verify_isolated_databases`,
which requires explicit URLs/reachable engine versions and runs the full Python
suite plus seven existing isolated-schema smoke scripts. Missing-URL preflight
was checked to exit **2** with setup guidance. Successful runner/database execution
remains pending. No database service, schema, record or persistent volume was
started/modified, and the headless demo server stopped after its test run.

Regression: `UV_CACHE_DIR=/tmp/parksmart-uv-cache uv run pytest -q` reports
**480 passed, 72 skipped**, with the two existing dependency deprecation warnings.
`node --test tests/*.test.cjs` reports **140 passed**. New JavaScript files pass
`node --check`, the Python runner compiles, and `git diff --check` passes. README,
plan and `BROWSER_TESTING.md` document execution, evidence boundaries and remaining
database prerequisites. Browser tooling adds no frontend build step.

## Docker startup checklist and attempt — 11 November 2026

Added a reusable startup/verification checklist to `BROWSER_TESTING.md`, covering
working-tree preservation, disk space, Desktop/daemon readiness, port availability,
separate Compose selection, health, isolated-test URLs, evidence and scoped cleanup.

At the user's request, `docker desktop start --timeout 60` initially succeeded;
`docker info` reported engine **29.4.1**. An existing unrelated `postgres-db`
container was observed on port 5433; no container-specific command targeted it.
Localhost test ports 15432/17017 were free and the test Compose definition validated.
`docker compose -f compose.test.yaml up -d --wait --wait-timeout 90` created and
started only `parksmart-verification-postgres-1` and
`parksmart-verification-mongo-1`. PostgreSQL reached healthy; MongoDB health was
not confirmed before the daemon became unavailable. The hanging Compose wait was
interrupted. No real-database tests ran after this attempt.

Docker Desktop logs reported a failed update download and Linux engine/VM log
write failures with **no space left on device**. A subsequent disk check showed
about **3.7 GiB** available on the host data filesystem (99% reported capacity).
Desktop status reported stopped while the start command reported already running;
daemon calls returned `Docker Desktop is unable to start`. A normal
`docker desktop stop --timeout 60` timed out with processes still running. No
forced termination, reset, prune, volume removal or personal-file cleanup was
performed. Test containers may remain created; their final runtime state could
not be inspected after the engine failure. Existing data integrity is not verified
by these startup checks.

Further startup/integration execution is blocked pending additional host disk
space and recovery of Docker Desktop. Resume by checking Desktop/daemon state
and the test project's containers before reissuing its scoped startup command.
Do not treat the initially healthy PostgreSQL service as evidence that the whole
test environment is ready. `git diff --check` passes; application tests were not
rerun for this documentation/startup-only work. Earlier browser/test changes were
preserved.

## Real-session admin verification preflight — 11 November 2026

At the user's request, rechecked readiness for actual FR-12–FR-16 sessions.
Neither `PARKSMART_SCHEMA_TEST_PG_URL` nor
`PARKSMART_SCHEMA_TEST_MONGO_URL` is configured. Disposable database ports
15432/17017 and test API ports 8877/8878 are unavailable. Docker Desktop could not
retrieve its status; a separate read-only daemon check outside the filesystem
sandbox timed out after eight seconds. The host disk check showed about 4.8 GiB
free. No new Docker restart, database/schema/account mutation or session test
was attempted after this failed preflight.

Added the FR-by-FR real-session acceptance matrix to `BROWSER_TESTING.md`,
including expiry/revocation/demotion, actual 401/403/private-cache responses,
private-view/draft/filter cleanup, stale responses, CSRF-only rejection and
transient failures. This matrix is pending work, not executed evidence. Existing
fixture browser results do not confirm real-session behaviour. Real-session
verification remains blocked until isolated database services and a test API
are available. `git diff --check` passes; application tests were not rerun for
these documentation/preflight-only changes. Existing staged changes were retained.

## Schema-safety integration with cody — 15 November 2026

Reviewed Gin's schema-safety branch at `86584a3` and merged GitHub PR #7 into
`main` as `d1181fb`. GitHub reported a cleanly mergeable, non-draft PR with no
submitted reviews, commit statuses or check runs. Its recorded isolated-database
evidence is in `SCHEMA_VERIFICATION.md`; that evidence was reviewed, not rerun
locally. A fresh branch-only run passed 484 Python tests with 80 skipped and
77 isolated frontend tests. Focused migration/index checks passed 44 with 56
database-dependent skips; the branch diff passed `git diff --check`.

Merged the updated `main` into `cody` without conflicts. Existing favourites,
SQL pricing, priority ordering and administrator access-handling code was retained.
Combined regression: 523 Python tests passed, 83 skipped, with the two existing
dependency deprecation warnings; 140 isolated frontend tests passed. Headless
Chromium passed all 24 desktop/mobile scenarios using the temporary browser at
`/tmp/parksmart-review-browsers`. These cover the synthetic demo and labelled
account/admin response fixtures, not real account sessions or persistence.

Frozen migration bytes, both accepted deployed ledger checksums, current schema
source/contract hash and changed Python syntax passed local checks. The staged
integration diff passed `git diff --cached --check`. Before merging `cody` into
`main`, normalised CRLF endings in its eight changed benchmark CSV files to LF.
Parsed CSV rows and values are identical before and after this cleanup. The
full branch diff and working-tree whitespace checks now pass. This cleanup
changes no application code or benchmark measurements.

No database service was started, schema applied, ledger rewritten or stored index
modified. Isolated database URLs remain absent, so fresh combined database and
real-session acceptance remain pending. The JSON-authoritative tariff bridge is
unchanged: relational authority and unified vehicle assignments require a separate
coordinated cutover after the favourites/SQL-pricing integration reaches `main`.

## Relational tariff cutover on a copy of the live data — 17 November 2026

The local live stack was backed up (PostgreSQL dump and MongoDB archive, kept outside
the repository) and restored twice into throwaway PostgreSQL 16 and MongoDB 7
containers; the live volumes were not migrated. `main` (`79dbbb7`) reported the copy
`ready`. The cutover branch reported `migration_required` from profile
`schema_nineteen_78af17a`; `migrate --dry-run` planned `20261116_relational_tariffs`,
and `migrate` committed it in 0.7 s, after which `check` reported `ready`. Every
table kept its row count except `carpark_tariff` (208 to 2,480: the 2,272 car
assignments moved from `carpark.rate_id`) and `schema_migration` (one new row). All
4 tariffs rebuilt by `tariff_rules(id)` equal the former `rate_schedule.rules`
exactly, the car assignments and 208 motorcycle links are unchanged, and all 2,272
`carpark_search` rows are identical.

`main`'s API on the unmigrated copy and the branch's API on the migrated copy were
compared on 1,147 requests: searches for the five preset destinations, cars and
motorcycles, four arrivals (weekday 11:00 and 21:00, Saturday, Sunday), 2-hour and
10-hour stays and every preference; the cost route for 161 car-park IDs (one unknown); history,
availability and destination lookup. Status codes matched and, apart from the
request-time fields (`generated_at`, history window bounds and reading age), every
response was identical, including all 3,893 search results. The HDB reference,
HDB tariff and planning-area imports then ran on both copies against the same
download: both added the same 2 new car parks (assigned `hdb-standard`) and ended
with identical car parks, assignments, tariffs and areas. One collector poll on the
migrated copy stored 2,205 readings and synchronised 2,198 capacities.

Search was about twice as slow on the branch (median 155 ms against 79 ms; the cost
route 70 ms against 30 ms) because reading the view's `rate` column ran
`tariff_rules()` once per car park, and the cost route and named-destination searches
read all 2,272 car parks (25 ms before, 92 ms after). `LiveStore.carparks` now reads
`rate_id` and serialises each distinct tariff once in the same statement, keeping the
row order. With that change the comparison above was repeated with no differences;
search median is 89 ms and the cost route 33 ms. A new isolated-database test checks
the rows equal a per-row `tariff_rules()` read for both vehicle categories, with and
without a bounding box. These are spot timings; B-13 and B-14 were rerun after
the merge (19 November, below).

With the isolated PostgreSQL 16 and MongoDB 7 test databases,
`scripts.verify_isolated_databases` passed: **708 Python tests** and all seven
feature smoke scripts. `node --test tests/*.test.cjs` passed **145** and headless
Chromium passed all **28** desktop/mobile scenarios.

## Relational tariff cutover on the local live stack and benchmark rerun — 19 November 2026

After pull request 9 merged (`c0bed57`), the local live stack was backed up again
(PostgreSQL dump with 19 tables of data and a MongoDB archive with 3,525,223 readings,
kept outside the repository) and migrated with writers stopped: `check` reported
`migration_required` for `20261116_relational_tariffs` only, `migrate --dry-run`
planned it, `migrate` committed it, and `check` then reported `ready` with both
migrations applied and no tariff errors. Car parks (2,272) and tariffs (4) were
unchanged; `carpark_tariff` went from 208 to 2,480 rows (2,272 car and 208 motorcycle
links) and `carpark_search` still returns 2,272 rows. The collector was left stopped,
as it was found.

On the migrated stack, A-01 found the store's query identical to the direct junction
join for 2,272 car rows and 208 motorcycle rows, and A-06 found all 1,203 managed SQL
quotes identical to the Python estimator (21 cases, three stays); SQL pricing per
search took 8 to 29 per cent longer than on 8 November because each quote now checks
that its tariff is complete. Both results replace the earlier files, which are kept
under dated names in `docs/benchmarks/results`.

B-13 and B-14 were rerun at full size (66.9 million synthetic readings) with
`--arrival 11:00`. Main's previous code (`79dbbb7`) ran first on the unmigrated
benchmark database as a control; the benchmark database was then migrated (2,273 car
parks, 2,273 car links) and the merged code ran on the same data. Search medians rose
from 64 to 113 ms to 74 to 130 ms (8 to 19 ms per search), the 95th percentile stayed
at most 146 ms, and 20 concurrent users ran at 27.2 against 27.7 requests per second
with a 95th percentile of 0.91 s against 0.88 s, with no errors. Details are in
`docs/benchmarks/FINDINGS.md`; the control results are the `-before-cutover` files.

On this branch, with the isolated PostgreSQL 16 and MongoDB 7 test databases,
`scripts.verify_isolated_databases` passed **708 Python tests** and all seven feature
smoke scripts; `node --test tests/*.test.cjs` passed **145** and headless Chromium
passed all **28** desktop and mobile scenarios.

## Real-session browser suite, insights, dataset audit and live backtest — 26 November 2026

On `main` after pull request 10 (`0f90d40`), plus this change:

- **Real-session browser suite.** `npm run test:browser:real` ran the application in
  live mode against a disposable PostgreSQL 16 database and MongoDB 7 database loaded
  with the official HDB reference data, planning areas, tariffs and one live poll.
  All 21 scenarios passed, three runs in a row: administrator endpoints refuse
  anonymous (401) and ordinary (403) sessions with `private, no-store`; favourites,
  saved locations and plans persist across sessions and are invisible to another
  account (404 by ID); every search price equals the cost route's quote; tariff create
  and edit and car-park edits commit with their audit events, and a save with the
  wrong CSRF token is refused (403) with the draft kept and no event written; on all
  five administrator pages, session expiry, revocation and demotion (each separately)
  are answered with 401 or 403 and clear the page's records, drafts and filters; the
  `/admin` sign-in form and sign-out work; account deletion refuses a wrong password
  and then removes the account. Expiry, revocation and demotion were made in the
  database by `scripts/real_session_db.py`, which only touches `e2e_` accounts.
- **Administrator insights.** `GET /api/admin/insights` was run read-only against the
  local live data: 2,272 car parks considered, 138 ms. For Sunday 20:00 over 30 days,
  1,701 car parks in 29 planning areas had averages from two or more dates; Rochor was
  busiest (42.6 per cent free) and Choa Chu Kang quietest (67.5 per cent). Most other
  weekday-hour slots have fewer than two dates in the live history and return only the
  region and all-Singapore rows. A full-schema test checks every figure of the report
  on fixed data.
- **Dataset audit (NFR-04)** and **forecast backtest** on the live data, recorded in
  [`docs/evidence`](evidence/README.md): 3,527,422 readings over about 15 collection
  days; the weekday-and-hour baseline could not be scored on the live history (no case
  had two earlier dates for its weekday and hour); the latest-reading fallback was off
  by 5.3 lots (3.9 percentage points) at 30 to 120 minutes.
- **User manual.** A fresh install could leave motorcycles without tariffs when
  `reference-auto` finished before the collector's first poll (0 motorcycle links
  against 208 after `python -m app.ingest tariffs`). The manual now runs `tariffs`
  after the first reading.
- **Regression.** `scripts.verify_isolated_databases`: 711 Python tests and all seven
  feature smoke scripts passed; after the real-session helper's own guard tests were
  added, the full Python suite passed 717. `node --test tests/*.test.cjs`: 145 passed;
  headless fixture suite: 28 passed.

## OneMap and URA on the local live stack — 26 November 2026

With a team OneMap account and URA Data Service access key in the local `.env` (never
committed; none of the credentials appear in the container logs):

- **OneMap.** Token login and search worked on the first attempt; OneMap accepts the
  `Bearer` form. Search near "Tiong Bahru Plaza" (80 results), "Bugis Junction" (29) and
  suggestions for "plaza singapura" resolved to the right places with
  `"source": "OneMap"`; "zzqx nowhere place" gave 404 "No places found" with the typed
  text. OneMap's first result is not always the place typed ("National Library" returned
  a university library first, "NATIONAL LIBRARY" second), so an exact name match, then a
  name starting with the typed text, now outranks OneMap's order. Abbreviations OneMap
  does not know, such as "SIT Punggol", still need the full name or a suggestion.
- **URA.** After a PostgreSQL backup, `python -m app.ingest ura` loaded 724 URA car parks,
  36 distinct tariffs and 282 motorcycle links in under 3 seconds and placed every car
  park in a planning area. Of 3,962 URA rows, 663 heavy-vehicle rows (out of scope) and 1
  invalid row were skipped. The schema check stayed `ready` with no tariff errors. Car
  results near Chinatown rose from 29 to 91 (62 URA car parks, all priced) and
  motorcycle results include 64 URA car parks; the cost route gave the same price as
  search. The collector stores URA availability every poll (86 car and 55 motorcycle
  lot readings in the first), and from the first poll after the import URA lot counts
  synchronise with no unmatched URA references.

## History load and real-data benchmark — 27 and 28 November 2026

- **History (B-02).** 41,667 snapshots from 15 September 2025 to 27 November 2026 were
  downloaded with `scripts/fetch_history.py` (0 failures, 443 times with no snapshot at
  data.gov.sg) and loaded with `python -m app.ingest backfill` after a backup: 87,907,669
  readings inserted, 1,248,715 already stored, 2,700,655 rejected by validation. Six
  snapshots (20 September 2025, 22:15 to 23:30) held no valid record and were skipped. The
  local stack then held 91.8 million readings from 2,098 car parks, the summaries were
  rebuilt, and the schema check reports `ready`.
  [Evidence](benchmarks/results-real/B-02-history-load.md)
- **Real-data benchmark.** `run_all --source real --arrival 11:00` on a copy of those
  readings (full size 79,309,386, identical in both benchmark databases). Every parity check
  passed and the application schema inventories before and after were unchanged. The
  laptop slept at 23:48 during B-07 at full size (battery empty, lid closed); the remaining
  steps were resumed at 07:34 on mains power against the same loaded data, with B-07 timed
  again from the start. Every winner matches the synthetic run; the differences, and why
  real readings make raw reads slower, are in the [findings](benchmarks/FINDINGS.md).
- **Loader fix.** Reading the archive one car park at a time ran at about 2,000 readings a
  second (11 hours for the full size), because the archive is stored in time order. The
  loader now reads it through an `archive_time_order` index, in time order, and loaded the
  full size in 23 minutes.

## Deliberate limitations

Unverified default tariffs until per-carpark rules are configured; no public-holiday or special-tariff handling; destination lookup limited to presets, car park numbers, coordinates and OneMap places (OneMap does not know some abbreviations); straight-line distances. Forecast accuracy is measured on one week and 20 car parks, so it shows a direction rather than a settled ranking. TinyTimeMixer is evaluated offline (`scripts/ttm_backtest.py`) and is not served by the application. Load was measured on one laptop with a single API process (B-14: 20 users reach 1.31 s at the 95th percentile on the real readings). No production deployment.
