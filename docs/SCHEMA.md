# Database schema and setup

ParkSmart uses **13 PostgreSQL tables and 6 MongoDB collections**. The four original
reference tables retain their baseline definitions, except that `rate_schedule` gains
a unique `(id, vehicle_category_id)` key for the tariff junction. Six additional tables support
accounts, saved destinations/plans, car-park management and administrator history;
three more support per-vehicle tariffs (`carpark_tariff`) and planning areas
(`planning_area`, `carpark_area`).
No new business tables or REST endpoints are introduced by the schema tooling.

## Schema artefacts

- [ERD (SVG)](schema.svg) and [editable Mermaid source](schema.mmd).
- [Complete SQL data dictionary](SCHEMA_SQL.md): types, nullability, defaults, keys,
  checks, indexes and the audit trigger, generated from PostgreSQL 16.
- [PostgreSQL setup SQL](schema.sql), generated from the existing application DDL.
- [MongoDB document dictionary](SCHEMA_MONGO.md), including incomplete job states.

![Thirteen-table PostgreSQL ERD](schema.svg)

The diagram shows actual foreign keys. A dotted connector is non-identifying; the
solid car-park/management connector is identifying. A circle means optional. The
three nullable reference FKs permit a car park without an operator/tariff or a
tariff without a vehicle category, even though normal application writes supply
those references. The one many-to-many relationship is real: `carpark_tariff` links
car parks to the tariffs for vehicles other than cars (one HDB motorcycle tariff is
shared by many car parks, and one car park can have tariffs for several vehicles).

**View `carpark_search`.** Car search reads one view that joins `carpark`, `operator` and
`rate_schedule`, exposing each car park with its operator name and car tariff rules. It is
created with the other reference DDL (only when missing), so start-up, `apply` and
fresh installs all get it. Because the view depends on those columns, PostgreSQL
rejects type changes to them until the view is dropped in an explicit migration.
Motorcycle search reads the same columns from `carpark_tariff` instead, since the view
follows `carpark.rate_id` and URA motorcycle-only car parks have no car tariff. Planning
areas and management are joined onto either at query time, so the view depends only on
the core reference tables and never on the optional ones.

## Ownership and design decisions

| Area | Database behaviour | Application behaviour / rationale |
|---|---|---|
| Reference data | `operator` → `carpark`; `vehicle_category` → `rate_schedule` → `carpark`; nullable FKs, default NO ACTION deletion | Public reads use inner joins; incomplete references can therefore disappear from search. Do not silently tighten legacy constraints. |
| Accounts | `username` is unique, but PostgreSQL TEXT uniqueness is case-sensitive. UUID PK; checked user/admin role | Python strips and lowercases usernames, permits 3–32 letters/digits/underscores, validates passwords and hashes them with scrypt. Public registration cannot grant admin. |
| Sessions | BYTEA token hash PK; user FK ON DELETE CASCADE; timestamps required | SHA-256 digests of session/CSRF tokens; 12-hour expiry checked on reads. Expired rows are not automatically deleted. |
| Saved locations | User FK ON DELETE CASCADE; unique `(user_id, lower(name))`; coordinate/name/revision checks | Owner-only reads/writes and optimistic revision checks. UUIDs generated in Python, not by a SQL default. |
| Parking plans | Same ownership and name uniqueness, checked search parameters | Coordinates and destination text are independent of saved locations. No saved-location FK, car-park reservation, stored quote or stored prediction. Arrival is TIMESTAMPTZ, not constrained to the future in SQL; rerunning requires arrival review. |
| Management | `carpark_id` is both PK and cascading FK: each car park has zero or one metadata row | Missing metadata means active/unprotected. Text creator/updater names are snapshots, not user FKs. Revisions and a version hash protect edits; imports respect `reference_locked`. |
| Vehicle tariffs | `carpark_tariff` PK `(carpark_id, vehicle_category_id)`; car park FK ON DELETE CASCADE; composite FK `(rate_id, vehicle_category_id)` → `rate_schedule(id, vehicle_category_id)`; CHECK excludes cars | Cars keep `carpark.rate_id`, so the existing tariff screens and a car park's single car rate are unchanged. The composite FK stops a car tariff being linked as a motorcycle tariff. Imports take Gin's locks in the same order as assignments and skip protected car parks. |
| Planning areas | `planning_area` keyed by URA code, unique name, JSONB boundary polygons; `carpark_area` PK and cascading FK on `carpark_id` (zero or one area per car park), FK to `planning_area` | Same zero-or-one extension pattern as management, so `carpark` needs no new column. Placement is a point-in-polygon test in Python; no GIS extension is required. |
| Audit | BIGSERIAL PK, checked entity/action, JSONB before/after snapshots; UPDATE/DELETE/TRUNCATE rejected by trigger | `actor_id`, `actor_username` and entity IDs are historical text, not FKs. Account deletion retains attribution. A privileged DB owner can alter triggers: append-only is an application integrity control, not tamper-proof storage. |

PostgreSQL handles reference relationships, ownership, uniqueness, cascades and
atomic changes. Each car-park/tariff mutation and its audit event share one SQL
transaction. If audit insertion fails, the business change rolls back.

Timestamp defaults apply on insert. `updated_at` and revision increments are set
by application updates, not automatic SQL triggers. The SQL CHECK only requires a
positive revision; conflict detection depends on owner/revision predicates in the
application's UPDATE/DELETE statements.

MongoDB stores time-stamped observations, derived hourly summaries and flexible
operational records. `carpark_id` links logically to SQL `carpark.id`; neither DB
enforces a cross-database FK. Audit dataset checks can identify unmatched IDs.
Summaries are reproducible derived data, not a replacement for raw history.

### Tariff JSONB contract

`rate_schedule.rules` is a NOT NULL JSONB column. SQL does not enforce its internal
shape. Keeping the existing JSONB design avoids changing the estimator and CRUD
interfaces; flexibility is traded for application-enforced field validation.
This does not establish that the JSONB object is itself a normalised relational
tariff model. The relational links and the embedded rule object should be
explained separately in the report.

| Fields | Stored types and behaviour |
|---|---|
| `label` | String, 1–120 characters in admin validation. |
| `cents_per_minute`, `peak_cents_per_minute` | Integer cents/minute, 0–10,000; peak required when central, removed on a non-central admin save. Legacy default objects may still include it. |
| `central`, `free_sunday`, `verified` | Booleans. |
| `night_cap_cents` | Integer 0–1,000,000 or JSON null (no cap). |
| `verification_source`, `verification_notes` | Strings, maximum 1,000 / 2,000 characters; source required for verified admin input. Source presence is not independent proof of a tariff. |
| `archived`, `revision` | Boolean and integer. Legacy objects without them are treated as active at revision zero; no mass backfill is needed. |
| `created_at`, `updated_at`, `verified_at` | ISO timestamp strings inside JSONB; verified time may be null. These are not SQL timestamp columns. |
| `created_by`, `updated_by`, `verified_by` | Username strings; verifier may be null. Attribution has no user FK. |

The unverified default tariff is seeded only when `standard` is absent. Setup never
overwrites customised rules or existing assignments. Changes in JSONB are made by
the tariff application, not by a schema migration.

Example of an administrator-created rule (metadata is optional on older rows):

```json
{"label":"Example tariff","cents_per_minute":2,"central":false,"night_cap_cents":null,"free_sunday":false,"verified":false,"verification_source":"","verification_notes":"","archived":false,"revision":1,"created_at":"2026-10-30T02:00:00+00:00","created_by":"admin","updated_at":"2026-10-30T02:00:00+00:00","updated_by":"admin","verified_at":null,"verified_by":null}
```

## Explicit schema CLI

`python -m app.schema` supports `check`, `apply` and `export-sql`. Check/apply require
both `DATABASE_URL` and `MONGO_URL` explicitly; `MONGO_DATABASE` defaults to
`parksmart`. PostgreSQL targets the `public` schema. Credentials are never printed.
The CLI does not load `.env` itself; Compose supplies its configured environment.

| Operation | Behaviour |
|---|---|
| `check` | Read-only SQL transaction plus Mongo metadata/sample existence reads. Reports missing objects, incompatible definitions, unavailable databases and warnings separately. Never calls `LiveStore.initialize()`. |
| `apply` | Preflights both stores and blocks on drift, unavailable services or TTL indexes. Installs SQL in one transaction, then Mongo collections/indexes. Missing constraints on existing tables are validated when added; invalid rows cause SQL rollback. |
| `export-sql` | Prints ordered, transactional SQL without connecting. The exported SQL is for a fresh database/review; it does **not** perform drift or Mongo preflight. Use `apply` for checked upgrades. |

Commands emit JSON, with exit **0** for ready, **1** for missing/blocked/failed/partial,
and **2** for configuration/usage errors. A ready schema does not mean there is
reference data, complete history, fresh readings or verified pricing.

`check` compares SQL columns (including defaults and nullability), keys/checks/FKs,
indexes, table options, trigger definition/enabled state and audit function body
against a generated catalogue contract. It conservatively rejects extra columns,
constraints, triggers and unique indexes on managed tables. Extra non-unique valid
indexes are warnings. Renamed constraints/indexes may be reported as drift even
when semantically equivalent: review them, do not blindly drop them. Unrelated
tables are outside the contract. Mongo validators, capped/time-series collections
and non-default collations are not installed or silently changed.
The target SQL schema must already exist; a missing `public` schema is blocked to
prevent PostgreSQL search-path fallback into another namespace.

SQL setup order is base tables → accounts/sessions → locations/plans → management
→ audit, with missing default records seeded without replacement. Existing
`python -m app.accounts`, `.locations`, `.plans`, `.carparks` and `.audit` commands
remain available, but do not provide the combined preflight.

There is no distributed transaction. If SQL commits and Mongo fails, JSON reports
`status: partial`, `postgres_committed: true` and whether Mongo setup began. Preserve
the successful additions, resolve the cause, run `check` and retry. No automatic
rollback deletes data. Stop schema-changing tools and ingestion during rollout;
the setup advisory lock serialises cooperating SQL setup commands only.

### Fresh local deployment

Each group member following the local Docker configuration has separate databases.
Pulling code does not update those databases. Each person must rebuild the API
image and run explicit schema setup on their own machine. Existing data needs the
preservation procedure below before applying; a genuinely fresh volume does not
need a backup of an empty database.

These commands use the project's Compose service environment and internal DB
network. On **existing volumes**, follow the preservation procedure below first.

```sh
docker compose up -d postgres mongo
docker compose build api
docker compose run --rm --no-deps api python -m app.schema check
docker compose run --rm --no-deps api python -m app.schema apply
docker compose run --rm --no-deps api python -m app.schema check
docker compose up -d api ingestor
```

An initial `check` exit 1 is expected for missing objects. Do not ignore a blocked
or unavailable result. Wait for the database health checks before applying.
`run --no-deps` works even when the API cannot start because of legacy TTL indexes.
The default application startup still installs only the original reference schema
and observation/summary indexes; use explicit setup for all thirteen tables.

Import reference data and rebuild historical summaries as separate operational
steps after schema readiness. Setup does not create accounts, promote admins,
download history or rebuild a year of summaries.

### Existing database rollout

1. Record current versions, schema report and data counts. Back up PostgreSQL and
   verify restoration into an isolated target before applying additions.
2. For an old Mongo volume, follow the **Existing-volume retention migration** in
   [ARCHITECTURE.md](ARCHITECTURE.md#existing-volume-retention-migration): preserve
   the offline volume first, restore a separate copy with TTL monitoring disabled,
   and inspect the exact index and historical coverage.
3. A legacy availability TTL index requires the runbook's explicit live-index
   approval. Remove only the verified old index after the backup/restore checks.
   `apply` never removes indexes, changes TTL settings, or discards readings.
4. Run check/apply/check while writers are stopped. Compare original records and
   counts, then start services and check feature readiness. If raw history exists
   without summaries, explicitly run `python -m app.ingest summaries` afterwards.
5. Restore to a separate database/volume if recovery is needed. Never restore the
   old expiry rule as a code rollback, and never run `docker compose down -v` on
   project data as a migration step.

## Reproducing verification and generated artefacts

Use PostgreSQL **16** and MongoDB **7** in isolated containers, with random localhost
ports. Set `PARKSMART_SCHEMA_TEST_PG_URL` and `PARKSMART_SCHEMA_TEST_MONGO_URL` to
those test instances. Tests create/drop only UUID-named SQL schemas and Mongo
databases; they do not use the application's public schema. Mongo TTL monitoring
must be disabled in the test instance while testing legacy TTL fixtures.

For example, start disposable instances (no project volume mounts):

```sh
docker run --rm -d --name parksmart-schema-pg -e POSTGRES_USER=parksmart -e POSTGRES_PASSWORD=schema-test-only -e POSTGRES_DB=parksmart_schema_test -p 127.0.0.1::5432 postgres:16-alpine
docker run --rm -d --name parksmart-schema-mongo -p 127.0.0.1::27017 mongo:7 --setParameter ttlMonitorEnabled=false
docker port parksmart-schema-pg 5432
docker port parksmart-schema-mongo 27017
```

Use the reported port numbers in a PowerShell session, after both services are
ready (replace `PG_PORT` and `MONGO_PORT`):

```powershell
$env:PARKSMART_SCHEMA_TEST_PG_URL='postgresql://parksmart:schema-test-only@127.0.0.1:PG_PORT/parksmart_schema_test'
$env:PARKSMART_SCHEMA_TEST_MONGO_URL='mongodb://127.0.0.1:MONGO_PORT'
```

```sh
uv run pytest -q --basetemp .pytest_cache/schema-verification
node --test tests/*.test.cjs
```

Without the two test environment variables, real schema integration tests are
explicitly skipped. A green unit suite alone is not a live-database verification.
Afterwards stop only these disposable containers with
`docker stop parksmart-schema-pg parksmart-schema-mongo`; `--rm` removes them.

Regeneration uses `DATABASE_URL` pointing to isolated PostgreSQL 16:

```sh
uv run python -m scripts.generate_schema_contract
uv run python -m scripts.generate_schema_docs
npx --yes --package=@mermaid-js/mermaid-cli@12.0.0 mmdc -i docs/schema.mmd -o docs/schema.svg -t neutral -b white
```

The contract generator creates a random schema, executes canonical DDL, reads its
catalogue and rolls back the entire fixture before writing artefacts. A source
hash prevents using a stale contract after DDL changes. Commit the generated
contract, dictionary, SQL and diagrams together. The renderer is a development
tool, not a Python or application runtime dependency. See
[SCHEMA_VERIFICATION.md](SCHEMA_VERIFICATION.md) for the actual verification record.
