# Database schema and setup

ParkSmart uses **18 business tables and one migration-history table in PostgreSQL
(19 tables in total), plus six MongoDB collections** and the optional `forecast_log`. Tariff pricing is authoritative
in `tariff_pricing`, `tariff_band` and `tariff_band_price`. `rate_schedule.metadata`
contains annotations and representation hints, without competing pricing values.
`carpark_tariff` is the sole assignment table for cars and motorcycles.

The API still exchanges the same JSON objects. Live search/cost uses SQL pricing;
demo mode remains independent of databases. Favourites routes and UI are implemented.
Existing databases require the explicit coordinated migration below; starting a new
application build against the previous schema fails before application writes.

## Schema artefacts

- [ERD (SVG)](schema.svg) and [editable Mermaid source](schema.mmd).
- [SQL data dictionary](SCHEMA_SQL.md): database types, defaults, nullability,
  keys, checks, indexes and triggers, generated from PostgreSQL 16.
- [PostgreSQL setup SQL](schema.sql), generated from canonical application DDL.
- [MongoDB document dictionary](SCHEMA_MONGO.md), including incomplete job states.
- [Verification record](SCHEMA_VERIFICATION.md): executed checks and limits.

![PostgreSQL schema, including the technical migration ledger](schema.svg)

The ERD shows actual foreign keys. PostgreSQL does not enforce MongoDB
`carpark_id` references. A missing management row means an active, unprotected
car park. A car park has zero or one planning-area assignment. Saved plans retain
independent destination coordinates. Audit actor/entity identifiers are text
snapshots without foreign keys, so user deletion does not erase attribution.

PostgreSQL holds relational records because ownership, assignment categories,
uniqueness and complete tariffs need database constraints and atomic transactions.
MongoDB holds timestamped observations and operational history. Hourly summaries
are derived data that can be rebuilt explicitly. JSON remains useful for optional
annotations and API transport; pricing values now have typed relational columns.

## Ownership and database behaviour

| Area | Database behaviour | Application behaviour and limits |
|---|---|---|
| Reference records | Nullable operator and tariff-category foreign keys retain their existing deletion behaviour. Assignment foreign keys are non-null; no assignment row means unassigned. `carpark.source_code` is unique within an operator, non-empty and trimmed when present. | Existing text IDs and MongoDB references remain unchanged. Official imports supply source codes; unmatched or protected legacy records can remain null. Do not infer a verified source code from an arbitrary administrator-created ID. |
| Accounts and sessions | UUID account key; unique username; role/display-name checks; session ownership cascades on deletion. | Python normalises usernames, validates passwords and stores hashes. Sessions expire after 12 hours; expiry does not automatically delete rows. |
| Saved locations and plans | Owner foreign keys cascade; case-insensitive per-owner name uniqueness; coordinate/name/revision checks. | Owner/revision predicates provide optimistic concurrency. Plans do not reference saved locations or store quotes, reservations or forecasts. |
| Favourites | `(user_id, carpark_id)` primary key; both foreign keys cascade; reverse car-park index. | Authenticated routes and UI use owner-scoped helpers for idempotent membership changes. Deactivation retains favourites. |
| Current capacities | `(carpark_id, vehicle_category_id)` primary key; non-negative `total_lots`; observation time, source and update time. Car-park deletion cascades. | A missing row means unknown capacity; zero is a known value. Historical observations still retain their own total. Capacity is not a new forecasting fallback. |
| Management | Optional one-to-one car-park extension; cascading car-park foreign key. | Revisions/version checks protect edits. Imports preserve `reference_locked` catalogue fields and customised tariff assignments. Measured capacity is updated independently. |
| Vehicle tariffs | `carpark_tariff` holds both C and M assignments, with a composite tariff/category foreign key, one assignment per park/category, reverse lookup index and park-deletion cascade. | An absent C link means unassigned. Imported, customised and protected assignments retain their existing import rules. `carpark.rate_id` no longer exists. |
| Planning areas | `planning_area` stores codes, unique names and boundary polygons; `carpark_area` permits one assignment per car park. | Python performs point-in-polygon placement; no GIS extension is required. |
| Tariff pricing | Typed tables enforce numeric checks and cascading relationships. Deferred checks require one pricing row per tariff, bands only on band tariffs, contiguous ordinal order and exactly three day-type rows per band. Empty band schedules remain unknown prices. | Admin, seed and import paths share a transactional writer. No JSON synchronisation or projection-edit guards remain. Metadata, revision changes and audit insertion share the transaction. |
| Audit | Two audit indexes and an append-only trigger reject UPDATE, DELETE and TRUNCATE. | Each administrator mutation and its audit event share one transaction. Migration does not rewrite old events or invent administrator changes. A database owner can bypass triggers. |
| Migration history | `schema_migration` records migration identifiers, checksums and application times. | This is technical metadata, excluded from the 18 business-table count. Repeated migration does not create duplicate history entries. |

PostgreSQL enforces the declared keys, foreign keys and checks. API validation
still supplies stricter input limits, ownership and revision-conflict handling.
Timestamp defaults apply at insertion; update timestamps/revisions are maintained
by the relevant writers. No distributed transaction spans PostgreSQL and MongoDB.

### Capacity and source-code population

HDB live and historical writes preserve MongoDB observations first, then update
SQL capacity from the newest valid sensor timestamp. Older values cannot replace
newer capacity; conflicting totals at equal timestamps are reported. URA
capacity comes from its details response and retains the details-fetch timestamp
through cache reuse. Polling does not make cached details appear freshly fetched.

If SQL capacity synchronisation fails after MongoDB succeeds, the ingestion
attempt reports failure/partial progress and keeps the observations. Repeating
the write or running reconciliation repairs the lag. Unknown SQL car-park IDs are
skipped and counted; imports do not invent reference rows to satisfy foreign keys.

Schema setup does not scan the historical archive. After setup, explicitly preview
and apply capacity reconciliation using the existing latest-observation index:

```sh
docker compose run --rm --no-deps api python -m app.capacities reconcile
docker compose run --rm --no-deps api python -m app.capacities reconcile --apply
```

Use `--carpark ID` (repeatable) or `--limit N` to bound a review. URA capacities
recovered from old observations are labelled `legacy_observation`; they cannot
replace an authoritative `ura_details` capacity. A fresh details import supersedes
legacy-derived capacity. Reconciliation does not rebuild summaries or alter raw
totals. Re-run official reference imports to populate source codes from verified
feed mappings; absent mappings remain null.

### Relational tariffs and API JSON

`rate_schedule.metadata` preserves labels, verification, archive/revision fields,
attribution and custom non-pricing metadata. `tariff_rules(rate_id)` is a read-only
serializer that reconstructs the existing API `rules` object from those annotations
and authoritative typed rows. No persisted JSON object controls a price.

Internal `_wire_format` hints preserve missing/null fields and clock digit widths.
They contain field names, null markers, widths and per-band non-pricing extras;
they contain no price values or alternative clock times. Migration preflight reports
reserved-key collisions and unrepresentable values with affected tariff IDs. It
verifies exact reconstructed objects, typed prices and assignment mappings before
commit. The following table describes the unchanged API representation:

| Fields | Meaning and validation |
|---|---|
| Missing `kind`, or `kind: "minute"` | Per-minute pricing. `cents_per_minute`, optional `peak_cents_per_minute`, `central`, `night_cap_cents` and `free_sunday`. SQL rejects negative prices/caps; the admin API also applies its existing upper limits. |
| `kind: "session"`, `session_cents` | One charge per touched daytime/overnight session. The existing minute-rate editor cannot edit this scheme. |
| `kind: "bands"`, `system`, `bands` | Ordered URA bands with `start`/`end` times and `weekday`, `saturday`, `sunday_ph` prices as `[cents, block_minutes]` or null. `system` is `coupon` or `electronic`. |
| `label`, `verified`, `verification_source`, `verification_notes` | Display/verification metadata. Admin limits remain 120 characters for the label and 1,000/2,000 for source/notes; a verified admin edit requires a source. |
| `archived`, `revision` | Existing archive and optimistic revision metadata. Legacy missing values retain their current defaults. |
| `created_at/by`, `updated_at/by`, `verified_at/by`, `imported` | Attribution and import metadata. JSON timestamps are strings; actor names are not user foreign keys. |

The relational representation preserves band order and first-match selection,
including overlaps, midnight wrapping and equal start/end meaning all day. A
covered free band differs from an uncovered minute: uncovered time produces an
unknown total. Coupon charging rounds per continuous equivalent-price stretch;
electronic charging retains exact arithmetic and half-up period rounding.
Night caps apply per overnight period, not per calendar day. No public-holiday
calendar, grace-period model or new tariff policy is introduced.

Managed SQL pricing and live search read typed rows and the unified assignment
junction. The Python estimator remains the independent demo and parity reference.
Writers take the import advisory lock where applicable, lock tariffs, then lock
car parks; child-row changes also lock/version the parent. Reads are assembled in
a fresh statement after the parent lock. Concurrent revision conflicts and audit
failures roll back the whole edit. A stale repeatable-read writer fails rather
than committing an incomplete tariff.

Car-park administration remains car-only. An omitted `tariff_id` preserves the
current assignment; an unchanged ID preserves imported or archived assignments.
A different ID requires an active car tariff. Explicit null can preserve an already
absent assignment but cannot remove an existing one. The editor shows the actual
imported/unassigned state and omits unchanged assignments.

## Explicit schema CLI

`python -m app.schema` supports `check`, `apply`, `migrate` and `export-sql`.
Database operations require explicit `DATABASE_URL` and `MONGO_URL`;
`MONGO_DATABASE` defaults to `parksmart`. PostgreSQL targets `public`. The CLI
does not read `.env` itself; Compose supplies the configured environment.

| Operation | Behaviour |
|---|---|
| `check` | Read-only inspection of tables, columns, constraints, indexes, views, managed functions/aggregates, triggers, seeds, collections and TTL configuration. Reports recognised `migration_required` states separately from missing objects, incompatible definitions and unavailable stores. Never calls the initialiser. |
| `apply` | Fresh setup or installation of missing compatible objects. Preflights both stores, performs SQL setup in one transaction, then creates missing MongoDB collections/indexes. It does not rewrite old column definitions. |
| `migrate --dry-run` | Read-only preview of a recognised historical upgrade. Validates the starting structure and legacy tariff data without applying changes. |
| `migrate` | Explicit upgrade through the frozen bridge, then `20261116_relational_tariffs`. Converts metadata and unifies assignments; validates exact tariff/assignment preservation before SQL commit. All pending SQL steps and ledger additions use one transaction. |
| `export-sql` | Prints ordered SQL for a fresh database/review without connecting. It does not provide historical migration, drift inspection or MongoDB preflight. |

Historical SQL/catalogue snapshots are pinned under `app/schema_baselines` to
`283e82e` (four tables), `638a10d` (ten), `8ba1de8` (thirteen), and both released
nineteen-table installations (`78af17a` and `0851239`). They are not regenerated
from current DDL. Migration identities come from immutable, verified payloads,
separate from the source hash used to check generated documentation. The two
released bridge checksums are recognised without changing existing ledger rows
or application timestamps. Unknown migration IDs/checksums and missing
predecessors block setup; inspection reports recognised pending migrations.
Unknown column/index/view/trigger changes are
refused rather than automatically rewritten. Extra valid non-unique indexes are
warnings; extra constraints and unique indexes can change accepted data and are
incompatible. The two reading indexes retired on 8 November 2026 (`carpark_id, timestamp`
and `location` 2dsphere) are reported as retired-index warnings only when their
historical default names, ordered keys and effective options match exactly.
`apply` or `migrate` drops only those recognised definitions. Custom names,
partial filters, sparse/hidden settings, collations and other customised options
are preserved. TTL indexes always block setup before writes. The target SQL
namespace must already exist to prevent search-path
fallback. MongoDB validators, capped/time-series options and collations are not
silently changed.

A ready schema does not prove reference-data coverage, current observations,
verified tariffs or completed application features. Check the emitted JSON and
exit status. If SQL commits and MongoDB setup fails, the result explicitly reports
partial completion. Preserve the committed additions, fix the cause and retry;
there is no automatic destructive rollback across the two databases.

Existing account/location/plan/management/audit setup commands remain available
for their own objects. They do not replace the combined preflight or perform the
new migration automatically.

### Fresh local deployment

Every installation has its own local databases. Pulling code does not update
them. For genuinely empty volumes:

```sh
docker compose up -d postgres mongo
docker compose build api ingestor
docker compose run --rm --no-deps api python -m app.schema check
docker compose run --rm --no-deps api python -m app.schema apply
docker compose run --rm --no-deps api python -m app.schema check
docker compose up -d api ingestor
```

The initial check normally reports missing objects. Investigate incompatible or
unavailable results. Load reference data and history separately after readiness.
Setup does not create accounts, promote administrators, download history, reconcile
capacities or rebuild historical summaries.

### Existing database rollout

1. Stop writers with `docker compose stop api ingestor`. Record current versions,
   schema reports and data counts. Back up PostgreSQL and verify restoration into
   an isolated target before changing the original database.
2. For an old MongoDB volume, follow [Existing-volume retention migration](ARCHITECTURE.md#existing-volume-retention-migration):
   preserve the offline volume first, restore a separate copy with TTL monitoring
   disabled, then inspect the exact index and history coverage.
3. A legacy availability TTL index blocks setup/migration. The retention runbook
   requires explicit approval before removing that verified index from the live
   volume. No schema command removes it or changes TTL settings automatically.
4. Rebuild **both** application images and run the explicit upgrade while writers
   remain stopped:

```sh
docker compose build api ingestor
docker compose run --rm --no-deps api python -m app.schema check
docker compose run --rm --no-deps api python -m app.schema migrate --dry-run
docker compose run --rm --no-deps api python -m app.schema migrate
docker compose run --rm --no-deps api python -m app.schema check
```

5. Compare preserved records/counts and inspect the migration result. Run the
   smoke checks in [SCHEMA_HANDOFF.md](SCHEMA_HANDOFF.md#local-upgrade-smoke-checks)
   with ingestion stopped, then restart `api` and `ingestor` and check health. Reconcile
   capacity explicitly if needed. If history lacks summaries, run
   `python -m app.ingest summaries` explicitly; migration does not start it.
6. Rollback means restoring the verified backup into a separate database/volume
   and running the matching previous application version. There is no automatic
   reverse migration. Old and new builds must not write simultaneously. Do not
   reintroduce an expiry rule or use `docker compose down -v` as a migration step.

## Reproducing verification and generated artefacts

Use isolated PostgreSQL **16** and MongoDB **7**, without project volume mounts:

```sh
docker run --rm -d --name parksmart-schema-pg -e POSTGRES_USER=parksmart -e POSTGRES_PASSWORD=schema-test-only -e POSTGRES_DB=parksmart_schema_test -p 127.0.0.1::5432 postgres:16-alpine
docker run --rm -d --name parksmart-schema-mongo -p 127.0.0.1::27017 mongo:7 --setParameter ttlMonitorEnabled=false
docker port parksmart-schema-pg 5432
docker port parksmart-schema-mongo 27017
```

After both services are ready, substitute their reported ports in PowerShell:

```powershell
$env:PARKSMART_SCHEMA_TEST_PG_URL='postgresql://parksmart:schema-test-only@127.0.0.1:PG_PORT/parksmart_schema_test'
$env:PARKSMART_SCHEMA_TEST_MONGO_URL='mongodb://127.0.0.1:MONGO_PORT'
```

```sh
uv run pytest -q --basetemp .pytest_cache/schema-verification
node --test tests/*.test.cjs
```

Tests create/drop only random SQL schemas and MongoDB databases. Without the
integration URLs, database tests are skipped; unit results alone do not verify
migration. Afterwards stop only these disposable instances with
`docker stop parksmart-schema-pg parksmart-schema-mongo`.

Regeneration requires `DATABASE_URL` pointing to isolated PostgreSQL 16:

```sh
uv run python -m scripts.generate_schema_contract
uv run python -m scripts.generate_schema_docs
npx --yes --package=@mermaid-js/mermaid-cli@12.0.0 mmdc -i docs/schema.mmd -o docs/schema.svg -t neutral -b white
```

The contract generator creates a random temporary schema and rolls it back before
writing artefacts. A source hash rejects stale target contracts. Historical
contracts can be reproduced with `python -m app.schema_baselines.generate`, which
reads the pinned SQL snapshots rather than current DDL. Commit generated SQL,
contracts, dictionaries and diagrams together. Record actual results in
[SCHEMA_VERIFICATION.md](SCHEMA_VERIFICATION.md), including skips and untested limits.
