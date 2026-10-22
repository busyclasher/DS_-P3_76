# Architecture

```mermaid
flowchart TD
    Driver[Driver in browser] --> API[FastAPI REST API]
    API --> SQL[(PostgreSQL: reference data and tariff schedules)]
    API --> Mongo[(MongoDB: availability readings)]
    API --> Calculations[Distance, eligibility, cost, history and ranking]
    HDB[Official HDB availability API] --> Poller[60-second ingestor]
    Poller --> Mongo
    CSV[Official HDB reference CSV] --> Importer[SVY21 coordinate conversion and upsert]
    Importer --> SQL
    Calculations --> Driver
```

The API serves its own static frontend, avoiding a separate frontend toolchain and cross-origin configuration. Pure functions implement calculations independently of the database adapters. DemoStore is in-memory and explicitly synthetic. LiveStore requires both real databases and fails visibly if unavailable.

## Relational model

- `operator(id, name)` → `carpark.operator_id`
- `vehicle_category(id, name)` → `rate_schedule.vehicle_category_id`
- `rate_schedule(id, rules JSONB)` → `carpark.rate_id`
- `carpark(id, address, lat, lon, operator_id, rate_id, type, night_parking, short_term)`
- `app_user(id, username, password_hash, display_name, role, created_at, updated_at, failed_logins, locked_until)`
- `auth_session(token_hash, csrf_hash, user_id, created_at, expires_at)` → `app_user.id`

The HDB carpark number is `carpark.id`, also stored as `carpark_id` in MongoDB. The tariff JSON supports extensibility without copying rules into every carpark. Structured coordinates, operators and carpark attributes remain relational. Account tables are additive and installed by an explicit command after backup. They are absent in demo mode. Saved locations and planning areas remain deferred.

## Accounts (PG-01)

Live-mode users can register, sign in, read and update their own display name, and sign out. Passwords are stored as per-user salted scrypt hashes; only SHA-256 token digests are stored for sessions. Sessions expire after 12 hours. Five incorrect passwords lock a known account for 15 minutes. Registration always creates a `user`; no public endpoint grants `admin`. The browser uses HTTP-only, SameSite=Strict session cookies and a separate CSRF cookie plus request header for authenticated writes. The API checks Origin on account mutations. HTTPS sets Secure cookies; local HTTP is intended only for localhost development. Expired session rows are ignored but not automatically deleted. Account deletion, password reset, email verification, public deployment and multi-instance rate limiting are deferred.

Take a PostgreSQL backup and run `docker compose exec api python -m app.accounts` to install the schema. This creates only `app_user`, `auth_session` and their session index if absent; it does not rewrite carpark data. Check `databases.accounts` in `/api/health` afterward. If setup fails, preserve the original database and restore the backup to an isolated database before switching. Do not drop tables after users have registered. Migration and live persistence remain unverified until executed against a running PostgreSQL instance.

## MongoDB model

`availability_readings`: `carpark_id`, `lot_type`, `timestamp` (BSON date), `available`, `total`, `source`.

The unique `(carpark_id, lot_type, timestamp descending)` index makes repeated snapshots idempotent and supports carpark/time-range access. New installations do not create a TTL index. Search uses a single batched MongoDB aggregation for the chosen 7, 30, 90 or 365-day weekday/hour average; the history chart uses a single-carpark aggregation returning 24 points. Both average within a Singapore calendar day before averaging across days. Raw records remain the source of truth. The old 90-day TTL index may still exist on an existing volume and must be migrated separately. Stored hourly aggregates remain deferred until a representative benchmark establishes a need.

## Existing-volume retention migration

**Do not start an old MongoDB volume under its former Compose configuration.** The TTL worker can delete readings older than 90 days on startup. The updated local Compose configuration disables TTL monitoring before application services start, and `LiveStore.initialize()` refuses to run while any TTL index remains on `availability_readings`. These protections do not recover readings already deleted.

1. With the old volume offline, make a full byte-for-byte volume snapshot. Record the volume name, snapshot location and checksum. Preserve this original snapshot untouched. Restore a second copy to an isolated test volume and verify that MongoDB can open it with TTL monitoring disabled.
2. On the isolated copy, record `db.availability_readings.getIndexes()`, total and 7/30/90/365-day car-lot counts, oldest and newest timestamps, distinct carpark IDs, representative BSON document sizes, and invalid or duplicate record counts. Confirm the exact TTL index name and key before proposing its removal. Run a small read-only search and history query against the restored copy.
3. Obtain explicit approval for the live index change after presenting that evidence. Stop the ingestor. Confirm another current backup and restore check. Remove only the verified 90-day TTL index with `dropIndex(<verified name>)`, retaining the unique compound index. Check `getIndexes()` and counts afterward, then restart the API and ingestor. The application never drops the index automatically.
4. If rollout fails, stop the API and ingestor, restore the verified snapshot to a separate volume, and point the stack at that volume after validation. Do not recreate the 90-day TTL index as a code rollback: it would again make older history eligible for deletion. Keep TTL monitoring disabled until the old index is confirmed absent.

The exact volume contents and current counts are **unknown** until this procedure runs. A 365-day API window reports observed sample days; it does not manufacture historical coverage. Backfill requires a separate source-coverage and safety review.

## Query measurement

`scripts/audit_dataset.py` provides read-only NFR-04 evidence before performance benchmarking: relational row and join coverage, MongoDB document size and timestamp span, per-window count and local-date coverage, cross-database ID overlap, destination distribution and representative query outputs. The audit can scan the collection to determine its full timestamp span; this is an explicit offline inventory operation, not an application query. It makes no sufficiency claim from record count alone. It must not be used as a reason to start an unpreserved legacy MongoDB volume.

`scripts/benchmark_history.py` performs a read-only comparison of raw record streaming, server-side hourly aggregation, and final server-side summaries using the same selected carpark IDs and time windows. It samples 1, 20 and 70 nearby IDs, uses five warmups and 30 timed runs in rotating order, checks result parity, and records returned rows/bytes, Python peak memory on a separate run and MongoDB `executionStats`. `--api-base` additionally measures search and chart response times. Capture collection/index sizes, server CPU and disk spill from the same run's MongoDB diagnostics; explain results and API times are separate measurements. The one-second p95 goal is unverified until representative 365-day data and live services are available. If the final aggregation misses it, evaluate an idempotent hourly summary collection without deleting raw readings, then repeat the same benchmark before selecting a strategy.

## Data quality and forecast interpretation

Feed timestamps without offsets are interpreted as Singapore local time. Negative counts, over-capacity readings, zero capacities and excessive future timestamps are rejected. Only vehicle category C is imported. Latest reading age remains visible and becomes stale after 10 minutes.

Historical availability is not a probability of obtaining a space. The baseline averages capacity fractions for the requested weekday and hour, weights days equally, then scales to the latest known capacity. At least two observed matching dates are required. A fresh latest reading is an explicitly low-confidence fallback, including for distant arrival times. No future observations are used. Each window uses a half-open UTC interval ending at one captured request time.

## Baseline operating envelope

Single API instance and small assignment-scale dataset. Account writes are local-only and require explicit PostgreSQL schema setup. PostgreSQL and MongoDB use local-development credentials inside the Docker network. Production deployment would require credential management, HTTPS, backup/restore, monitoring, migration management, shared rate limiting and load testing.
