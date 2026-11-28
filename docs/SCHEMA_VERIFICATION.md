# Relational tariff cutover verification — 16 November 2026

Implemented on the relational tariff cutover branch (merged as PR #9), based on `79dbbb7` after safety
PR #7 and `cody` PR #8 merged. The target remains **19 PostgreSQL tables and six
MongoDB collections**. Prices now come solely from typed tables; both vehicle
categories use `carpark_tariff`. API JSON is reconstructed without changing its shape.

| Check | Actual result |
|---|---|
| Full Python suite with isolated database URLs | **707 passed**, no failures or skips; 185.57 seconds. Two existing dependency deprecation warnings. |
| JavaScript unit suite | **145 passed**, no failures or skips. |
| Chromium desktop/mobile browser suite | **28 passed** in 22.9 seconds. Demo search is real; account/admin workflows use route fixtures. Imported and absent car-assignment metadata edits preserve their links and omit unchanged `tariff_id`. |
| SQL pricing parity | **3,548 full quotes matched** the independent Python estimator across minute, session and band pricing, boundaries, rounding, overnight caps and unknown totals. |
| Historical migrations | All five pinned releases (4, 10, 13 and both previous 19-table versions) upgraded. Exact reconstructed metadata/API objects, prices and C/M assignments were preserved; null C links remained absent. Existing ledger checksums and timestamps were retained. |
| Migration safety | Read-only checks/previews, recognised pending versus unknown drift, checksum/version rejection, reserved-key collisions, category mismatches, projection disagreement and complete transaction rollback exercised. Partial MongoDB completion remains explicit and retryable. |
| Relational integrity/concurrency | Deferred completeness, non-negative values, parent deletion/cascades, revisions, transactional audit rollback, archive/import races, absent-assignment races and stale repeatable-read writers exercised. Explicit minute tariffs remain editable; imported session/band restrictions remain. |
| MongoDB | Unique observations, summaries, incomplete monitoring records, exact historical index retirement, custom index preservation and TTL blocking passed. |
| Existing verifiers | Tariff, car-park and audit scripts passed on isolated SQL schemas. Packaged `tests.integration_check` passed upsert/idempotency, history/forecast and summary checks. |
| Packaged CLI and live API | Separate image fresh setup/check/repeat apply passed. Old-schema startup failed before writes. Preview/migration/repeat migration passed. Synthetic live health, C/M search and SQL costs, account creation and favourites passed. |
| Backup/restore rehearsal | Synthetic current and previous-schema PostgreSQL/MongoDB stores restored into separate disposable databases. All table/document hashes, counts, sequence state and MongoDB indexes matched. Migration first passed on the restored old copy, then on the original synthetic test database. |
| Fresh benchmark smoke | [Separate evidence](benchmarks/results/schema-cutover-20261116/README.md): 15 query rows and 63 quotes across 30 cases matched; both capacity paths stored 15 expected records. Small synthetic timings do not replace historical full-size benchmarks. |
| Generated artefacts | Contract and SQL export match canonical definitions. SQL dictionary/Mermaid regenerated; SVG rendered and preview inspected, including mandatory pricing and three day-row cardinality. |

Tests used disposable PostgreSQL 16/MongoDB 7 containers with random per-test
schemas/databases, loopback ports and no project-volume mounts. The two existing
Starlette/httpx and AnyIO deprecation warnings are unrelated to this change.
The deterministic motorcycle daytime correction from `cody` is retained.
The disposable containers, anonymous test volumes and final test-image tag were
removed after verification; synthetic backup/evidence files remain locally.

Review found and fixed an archived-import assignment gap, explicit-minute editor
classification, stale-snapshot child-write protection, and migration preflight
classification/partial-object handling. The old bridge payload and all five
historical fixtures remain byte-for-byte unchanged.

The [packaged rehearsal record](benchmarks/results/schema-cutover-20261116/packaged-rehearsal.json)
distinguishes the full API/restore rehearsal image from the final rebuilt image.
Only partial-object migration handling changed between them. Fresh and old-schema
CLI checks were repeated on the final image, whose 61 packaged application and
dependency files matched the checkout; frozen payloads and the target contract
also verified inside it.

**No project or teammate database was migrated.** The backup rehearsal proves the
mechanics on synthetic records; each member must verify restoration of their own
backup and follow [the rollout procedure](SCHEMA.md#existing-database-rollout).
This PR still requires review/merge. Live feed downloads, the team's real archive,
production-scale benchmarks and live-data browser interaction were not repeated.
No retention settings or historical summaries are changed automatically.

---

# Archived schema safety verification — 14 November 2026

Implemented on the schema safety fixes branch (merged as PR #7), based on `0851239`. This release fixes
migration identity and MongoDB index retirement. It does not perform the later
relational-authority or unified-assignment cutover. The target remains 19 SQL
tables and six MongoDB collections; the PostgreSQL catalogue is unchanged.

| Check | Actual result |
|---|---|
| Full Python suite with isolated database URLs configured | **564 passed**, no failures or skips, two existing dependency deprecation warnings; 112.88 seconds. |
| JavaScript suite, `node --test tests/*.test.cjs` | **77 passed**, no failures or skips. |
| Historical releases | Four-, ten- and thirteen-table upgrades passed. Both nineteen-table release fixtures passed inspection, preview, apply and repeated migration while preserving their original checksum, `applied_at` and customised tariff. |
| Migration identity | Frozen bridge payload checksum verified; changing runtime DDL does not change migration identity. Unknown IDs/checksums, missing predecessors, payload tampering and incompatible catalogues are rejected. |
| Index retirement | Only both exact historical default definitions were removed. Custom names, partial/sparse/hidden/collated variants and custom sphere indexes survived setup unchanged. TTL blocking and preservation tests passed. |
| Generated artefacts | SQL export matches canonical output; source hash and 19-table/six-collection contract checks passed. No ERD changes were needed. |
| Packaged application | Built `parksmart-schema-safety:20261114`; verified frozen payload bytes and loaded the 19-table contract inside that image without database access. |

Verification used disposable PostgreSQL 16.15 and MongoDB 7.0.45 containers with
loopback ports 55436/57076, no project-volume mounts and TTL monitoring disabled.
Each database test created and removed its own random SQL schema/Mongo database.
The disposable containers, their test volumes and the temporary image were removed
after verification. An independent code review found no actionable safety issues.
The deterministic daytime motorcycle test correction from `cody` is included
unchanged so its expected single-session price no longer depends on wall-clock time.

No project or teammate database was migrated. Real-data backup restoration,
production-scale benchmarks, live feed downloads and browser interactions were
not repeated for this safety release. `cody` remains its owner's merge dependency;
the larger tariff-storage/assignment PR follows after that merge.

---

# Archived schema verification — 6 November 2026

Implemented on the schema release branch (merged as PR #5), based on `8ba1de8`. The target is
**18 business tables plus `schema_migration` (19 SQL tables), and six MongoDB
collections**. The current release is an additive tariff bridge: JSON remains
authoritative and the live API retains Python pricing.

## Executed for this release

Verification used dedicated PostgreSQL **16.15** and MongoDB **7.0.45** containers,
bound to loopback ports 55436/57076, with no project database-volume mounts. Each
database test used its own random SQL schema and MongoDB database. MongoDB TTL
monitoring was disabled before exercising the legacy-index fixtures.
The three disposable database/API containers, their test volumes/network and the
separately tagged test image were removed after verification.

| Check | Actual result |
|---|---|
| Full Python suite with both integration URLs configured | **509 passed**, no skips or failures, two existing dependency deprecation warnings; final run 94.14 seconds. |
| JavaScript suite, `node --test tests/*.test.cjs` | **77 passed**, no failures or skips. |
| SQL tariff parity | Full response equality for **3,548 benchmark stays**, including **436 unknown totals**; prices, breakdowns, rounding, caps and metadata compared with the existing Python estimator. |
| Historical upgrades | Actual pinned four-table `283e82e`, ten-table `638a10d` and thirteen-table `8ba1de8` fixtures upgraded and repeated successfully on PostgreSQL 16/MongoDB 7. Existing IDs, custom tariffs, account data, audit records and readings were preserved. |
| Inspection and failure handling | Read-only previews, unknown drift, wrong views/indexes/functions/aggregate definitions, unsupported tariff rules, SQL rollback, TTL preservation and explicit post-commit partial completion exercised. |
| Capacity/favourites | Negative/zero capacity, timestamp/source ordering, source-code uniqueness, protected imports, read-only reconciliation, concurrent duplicate favourites and deletion cascades passed. |
| Cross-database ingestion | Injected URA SQL failure retained HDB/URA raw observations, reported a write failure, and retried using the original details-fetch timestamp. |
| Existing feature verifiers | Account deletion, locations, plans, audit/car-park management, tariffs and partial admin workspace verification ran within the database suite. The HTTP-to-database test also passed. |
| Existing `python -m tests.integration_check` | Passed upsert, raw idempotency, latest lookup, history/forecast summaries, insert-only backfill, scoped summary rebuild and health checks on disposable restored stores. |
| Packaged deployment | Built a separate `parksmart-schema-check:20261106` image using the unchanged locked dependencies. Fresh CLI setup reported `ready`. Final-image `check` reported `ready`; `migrate --dry-run` reported `planned` without commits. |
| Running image smoke check | Home, all five actual administrator pages, destination lookup and `/api/health` returned HTTP 200. Health reported `status: ok`. The synthetic fixture intentionally had raw observations without historical summaries, so `build required` was expected. |
| Backup/restore rehearsal | PostgreSQL `pg_dump`/`pg_restore` and MongoDB `mongodump`/`mongorestore` restored synthetic records into separate disposable databases. Counts and content hashes matched across all 19 SQL tables and six collections; restored-schema inspection reported `ready`. |
| Generated artefacts | SQL export and contract hash matched canonical DDL. Dictionary/Mermaid source regenerated; SVG rendered with Mermaid CLI 12.0.0 and installed headless Chrome. PNG preview inspected for all 19 entities and relationships. |

The two warnings concern Starlette/httpx TestClient integration and AnyIO's
deprecated BlockingPortal alias. No dependency upgrade was needed.

The first full run exposed outdated tests from the benchmark merge: bounding-box
arguments/query counts, a SQL-whitespace assertion, and a clock-dependent
motorcycle session assertion. Test doubles now model the current query contract
and retain batching checks. An actual history-response regression from that merge
was also repaired: the documented `timezone` and `method` fields were restored.
The new startup catalogue query required updating its existing TTL-test stub.

The backup rehearsal used a synthetic custom tariff, car park, owner, favourite,
capacity, audit event, raw observation and incomplete monitoring record. The
PostgreSQL restore needed its newly created, empty default `public` schema removed
before restoring the schema-containing archive. No existing project schema was
dropped. An initial smoke probe used the nonexistent `/admin/events` page; the
actual `/admin/history` page was subsequently checked successfully.

## Remaining deployment and feature work

No normal project database or teammate database was migrated. The disposable
restore is evidence about the migration mechanics, not a verified backup of the
team's real dataset. Each teammate must inspect and back up their own database,
verify restoration, rebuild both images and run the explicit migration described
in [SCHEMA.md](SCHEMA.md).

Live URA/HDB downloads, the team's full archive, production-scale performance,
full historical rebuilding and visual browser interactions were not exercised in
this run. No TTL index was removed. Favourites routes/UI, switching live endpoints
to SQL pricing, making relational tariffs authoritative and unifying car/motorcycle
assignments remain separate work; see [SCHEMA_HANDOFF.md](SCHEMA_HANDOFF.md).

---

# Archived verification — 30 October 2026

The following sections record earlier releases and are not the current schema count.

Implementation reviewed against application baseline `08367d3`. The original four
reference table definitions and all six existing feature table definitions remain
unchanged. This work adds schema inspection/setup, shared Mongo index declarations,
generated review artefacts and reproducible integration checks.

## Executed

The Docker engine was available for this run. Verification used newly created,
disposable **PostgreSQL 16.15** (`postgres:16-alpine`) and **MongoDB 7.0.45** (`mongo:7`)
containers, random ports bound only to `127.0.0.1`, and no application-volume mounts.
Mongo TTL monitoring was disabled before loading legacy TTL fixtures. Each pytest
case used a separate UUID-named SQL schema/Mongo database and cleaned it up.
The initial disposable containers were removed after verification. A second pair
was used for the complete pre-push run, including the HTTP integration check below.
These test instances are separate from the normal local application databases.

| Check | Actual result |
|---|---|
| Full Python suite with integration URLs configured, final pre-push run | **424 passed**, two dependency deprecation warnings, 30.08 seconds; includes all **35 schema checks** and the HTTP integration test. No integration cases skipped. |
| Existing JavaScript suite, `node --test tests/*.test.cjs` | **74 passed**, no failures or skips. |
| Existing `python -m tests.integration_check` on disposable stores | Passed SQL upsert, raw-reading idempotency, latest lookup, history/forecast summaries, backfill, summary rebuild and health checks. |
| `python -m app.schema apply` then `check` on disposable stores | `ready`; all ten tables/five collections present, no missing/incompatible objects or warnings. |
| Generated SQL execution | Installed the same PostgreSQL catalogue as the CLI and canonical DDL. |
| Mermaid source/SVG | Exported with Mermaid CLI 12.0.0; PNG preview visually checked for all ten entities, readable fields, optionality and cardinality. |
| Source consistency | Contract hash and SQL export match existing DDL; `git diff --check` passed. |
| Locked dependencies and container build | `uv sync --frozen` checked 28 packages; `docker compose build api` succeeded with the locked runtime dependencies. |
| Normal local Compose startup | Fresh schema applied successfully; PostgreSQL, MongoDB and API containers healthy. `/api/health` reports accounts, locations, plans, management, audit and summaries ready. |
| Running container HTTP smoke check | Home, all five administrator pages and `/api/destinations` returned HTTP 200. This checks serving/startup, not visual interactions. |

The full suite includes 389 pre-existing Python tests and 35 schema checks, all
run together against the final implementation. The two warnings
concern the existing Starlette/httpx TestClient integration and AnyIO's deprecated
BlockingPortal alias; no dependency migration was attempted here.

### Database behaviour exercised

- Fresh setup creates ten tables, five collections, expected indexes, default
  reference records and the audit function/trigger.
- Baseline upgrade from the original four tables preserves a reference car park,
  a customised standard tariff and an observation older than 90 days.
- Repeat setup preserves customised rules and monitoring records. Missing SQL
  checks/indexes/triggers are restored. Missing seed-table primary keys are
  restored before seeding, without duplicate defaults.
- Inspection uses a PostgreSQL read-only transaction and performs no Mongo write
  commands. It leaves an empty schema empty. Both unavailable stores prevent setup.
- Altered column types/defaults, foreign-key deletion behaviour, index definitions,
  audit function bodies and disabled audit triggers block application of changes.
  Index-name collisions with unrelated tables also block before writes.
- Invalid existing rows cause missing-check installation to fail and the entire
  PostgreSQL transaction to roll back. No new feature tables survive that failure.
- Existing database verifier functions were executed in separate isolated schemas:
  `verify_account_deletion`, `verify_locations`, `verify_plans`, `verify_tariffs`,
  `verify_audit` (which also runs `verify_carparks`) and `verify_admin_workspace`.
  They cover owner access, case-insensitive saved-name uniqueness, stale revisions,
  FKs, account deletion cascades, retained audit attribution, append-only history,
  transactional audit rollback, import protection and feature readiness.
- Duplicate observations fail the compound unique index; summary refresh/rebuild
  produces the expected values. Minimal running and failed monitoring records are
  accepted without strict validators.
- Legacy TTL and conflicting Mongo unique-index fixtures block setup before SQL
  changes. The TTL index remains in place; no migration code removes it.
- Equivalent custom Mongo index names survive both explicit setup and normal
  `LiveStore.initialize()` startup.
- A simulated Mongo outage after SQL commit produces explicit `partial` completion;
  rerunning after restoring access completes setup without deleting SQL additions.
- A missing target SQL namespace cannot fall back through the search path, and
  malformed Mongo configuration returns a sanitised configuration error.
- A real HTTP-to-database integration test exercises registration/session cookies,
  CSRF rejection, saved-location creation and case-insensitive duplicates, revision
  conflicts, independent saved plans, administrator permissions and feature readiness,
  tariff creation with an audit event, monitoring, and account deletion. It verifies
  that sessions/locations/plans cascade while the audit actor survives. Fixtures
  and administrator promotion are confined to the isolated test schema.

## Local installation and remaining scope

Before the pre-push local installation, this Docker engine had no containers or
volumes. The normal `parksmart-baseline` Compose database volumes were created
fresh, so there was no pre-existing dataset to back up or migrate. The built image
ran `check` (missing objects only), `apply` (ready) and `check` (ready). The local API
is available at `http://localhost:8765`; the two databases and API remain running.

This installs schema and default reference records only. No car-park reference
import, availability download, continuous collector, historical backfill or full
summary rebuild was run. No normal local account or administrator was created.
Parking searches require reference/history data before they can show useful results.
Visual browser flows and backup restoration of the team's dataset remain untested.

Fresh setup and baseline upgrade passed on real isolated databases. Each group
member must pull the implementation and apply it to their own local database.
Existing datasets still require verified backups/restores, current inspection and
any required legacy TTL-index approval. Follow [SCHEMA.md](SCHEMA.md) and the
existing retention runbook. Fixture success does not establish data coverage,
production query performance or forecast accuracy.

See the schema guide for exact test provisioning commands and environment variables.
Test containers are disposable and must not be reused as application storage.

## Addendum: motorcycles, URA and planning areas (30 Oct 2026)

The results above record the ten-table release. This change adds `carpark_tariff`,
`planning_area`, `carpark_area`, the `rate_schedule (id, vehicle_category_id)` unique
key and `hourly_summaries_motorcycle`, so a fresh setup now reports 13 tables and 6
collections (`test_fresh_readonly_check_apply_and_repeat` updated accordingly).

| Check | Result |
|---|---|
| Full Python suite against PostgreSQL 16 and MongoDB 7 | **446 passed**, none skipped (424 existing, plus 17 unit and 5 database tests in `test_vehicles.py` and `test_vehicles_integration.py`). |
| JavaScript suite, `node --test tests/*.test.cjs` | **77 passed** (74 existing, plus 3 in `unpublished_cost_ui.test.cjs`). |
| Upgrade from a database set up by the ten-table release | `check` reported only the three tables, the new key (constraint and index) and the new collection as missing, nothing incompatible; `apply` then `check` reached `ready` with existing car parks and tariffs unchanged. |
| ERD | Regenerated with Mermaid CLI; PNG preview checked for the three new tables and their relationships. |

The URA Data Service and the data.gov.sg planning-area download could not be reached
from the test environment, so their parsers were first tested against the documented
formats. Both imports were then run on a team member's laptop (31 Oct 2026): URA gave
724 car parks, 35 distinct tariffs and 281 motorcycle links, skipping 663 heavy-vehicle
rows and one car row (C0010) that had neither coordinates nor rates. All 55 planning
areas loaded, and all 2,997 car parks were placed.
