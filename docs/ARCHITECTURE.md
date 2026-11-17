# Architecture

The authoritative schema reference is [SCHEMA.md](SCHEMA.md), with the
[ERD](schema.svg), [SQL dictionary](SCHEMA_SQL.md), [MongoDB dictionary](SCHEMA_MONGO.md)
and [exported SQL](schema.sql). There are **18 business tables plus one migration
ledger in PostgreSQL**, and **six MongoDB collections**.

Use `python -m app.schema check` for read-only inspection, `apply` for fresh setup
or missing compatible objects, and `migrate --dry-run` followed by `migrate` for a
recognised historical upgrade. Inspection never initialises either database.
Existing installations need a verified backup/restore and both application images
rebuilt with `docker compose build api ingestor`; see the setup guide.

[The verification record](SCHEMA_VERIFICATION.md) distinguishes executed checks
from unexecuted checks. Older feature sections retain historical verification
notes; they are not new evidence for this migration.

```mermaid
flowchart TD
    Driver[Driver in browser] --> API[FastAPI REST API]
    API --> SQL[(PostgreSQL: reference data, accounts and tariff rules)]
    API --> Mongo[(MongoDB: observations and hourly summaries)]
    API --> Calculations[Distance, eligibility, demo cost, history and ranking]
    HDB[HDB availability] --> Poller[Ingestor: default 300 seconds]
    URA[URA availability and cached details] --> Poller
    Poller --> Mongo
    Poller --> Capacity[Current SQL capacity snapshots]
    Capacity --> SQL
    Reference[Official reference feeds] --> Importer[Reference conversion and protected import]
    Importer --> SQL
    SQL --> Pricing[Authoritative typed tariff rows and unified assignments]
    Pricing --> SQLPricing[Managed SQL pricing for live search and cost]
    API --> SQLPricing
    Calculations --> Driver
```

FastAPI serves the static frontend. Calculation helpers remain independent of
storage adapters. DemoStore uses explicitly synthetic in-memory data. LiveStore
requires both real databases and does not hide an outage by switching to demo.

## Relational model

The original reference tables remain `operator`, `vehicle_category`,
`rate_schedule` and `carpark`. Accounts and private data use `app_user`,
`auth_session`, `saved_location`, `parking_plan` and `favourite`. Administration
uses `carpark_management` and append-only `admin_event`. Vehicle/area reference
relationships use `carpark_tariff`, `planning_area`, `carpark_area` and
`carpark_capacity`. Authoritative pricing uses `tariff_pricing`, `tariff_band` and
`tariff_band_price`. `schema_migration` records technical migration history.

- Existing text car-park IDs are preserved, including the `URA-` prefix. MongoDB
  continues to store those IDs without a database-enforced foreign key.
- Nullable `carpark.source_code` stores verified operator source codes, unique
  within each operator. Imports populate codes; unknown/protected legacy records
  can remain null. The migration does not guess codes from administrator IDs.
- A car park has zero or one management row and zero or one planning-area
  assignment. Plans retain independent destination coordinates.
- Favourites are unique user/car-park memberships. User or car-park deletion
  cascades; deactivation retains membership. Saved locations are independent.
- Audit actor/entity identifiers are text snapshots without foreign keys. User
  deletion retains audit history.

### Current capacity

`carpark_capacity` stores one non-negative total per car park and vehicle type,
with source and observation time. Missing means unknown; zero is a known total.
HDB observations update it after MongoDB persistence using the sensor timestamp.
Older backfill data cannot replace newer capacity. URA imports retain the details
fetch time, including during cache reuse. Old URA observations can seed gaps with
`legacy_observation` provenance but cannot replace direct details.

Capacity synchronisation does not rewrite MongoDB totals or change forecasting
inputs. A SQL failure after MongoDB persistence is reported as partial ingestion;
observations remain saved. An explicit `python -m app.capacities reconcile`
preview, followed by `--apply`, can repair current capacity. Schema migration does
not scan history or rebuild summaries.

### Relational tariff authority

`tariff_pricing`, `tariff_band` and `tariff_band_price` hold all pricing values.
`rate_schedule.metadata` contains annotations and non-pricing representation hints.
The read-only `tariff_rules(id)` serializer reconstructs the existing API JSON.
Shared transactional writes preserve revisions, protected imports and audit
atomicity. Deferred checks enforce complete pricing and three day rows per band;
parent locks/version changes serialise child writes. Migration verifies original
API objects, typed prices and assignments before committing.

Live REST search/cost routes read managed SQL pricing through `LiveStore.costs`;
DemoStore retains the Python estimator. Storage preserves minute/session/band semantics, unknown
prices, ordered overlapping bands, coupon/electronic rounding and overnight caps.
Both cars and motorcycles use `carpark_tariff`, with one category-matched assignment
per park/category. The old carpark rate column and JSON synchronisation triggers
are removed. Startup rejects previous storage; explicit migration is required.

After distance and eligibility filtering, search sends one batch of candidate IDs
to `quote_carparks`, which resolves vehicle assignments and invokes `tariff_quote`
in one SQL statement. Empty searches do not query pricing. The detail endpoint
uses the same store method after its existing not-found/eligibility checks. Missing
assignments, incomplete results and SQL failures fail the request rather than
substituting Python prices. An unknown amount within a valid quote remains unknown.
This storage migration keeps response schemas unchanged. The earlier 9 November
route check returned the same quotes as the Python estimator on live data and
measured latency (benchmarks B-13 and B-14). Those timings are historical evidence;
see [current verification](SCHEMA_VERIFICATION.md) for this migration's checks.

### Favourite car parks

The private `/api/favourites` GET/POST and `/api/favourites/{id}` DELETE routes
derive the owner from the authenticated session, apply existing write protections
and private/no-store response headers. They call `app.favourites` rather than
querying reference data in the route. Existing idempotent insert/delete helpers
preserve original creation times and owner scoping. `favourite_details` joins
memberships to current car-park details and optional management status in one
list query after checking management-table presence. Inactive entries remain in
the list. No raw availability/history queries are added.

`favourites.js` provides result-card toggles and a filtered, ten-entry paginated
dialog. It ignores responses from previous account/request generations, clears
private state on sign-out/account changes or a 401 response, serialises writes
and labels retained records after transient failures. Account writes and saved
data retain their existing independent workflows. Search reuse passes the ID
and exact current coordinates through the saved-location destination hook, which
also clears the private selection on account change. Reuse searches nearby parks
under the current vehicle and eligibility rules; it does not guarantee inclusion.
Browser records are in memory only, and list reload refreshes current membership
and reference details. The membership persists no quotes, predictions or coordinates.

The existing table and cascades are reused without a schema change. Fresh
PostgreSQL persistence and visual browser verification of this API/UI increment
remain pending. See the [integration notes](SCHEMA_HANDOFF.md).

## Accounts (FR-09 / PG-01)

Live-mode users can register, sign in, read and update their own display name, and sign out. Passwords are stored as per-user salted scrypt hashes; only SHA-256 token digests are stored for sessions. Sessions expire after 12 hours. Five incorrect passwords lock a known account for 15 minutes. Registration always creates a `user`; no public endpoint grants `admin`. The browser uses HTTP-only, SameSite=Strict session cookies and a separate CSRF cookie plus request header for authenticated writes. The API checks Origin on account mutations. HTTPS sets Secure cookies; local HTTP is intended only for localhost development. Expired session rows are ignored but not automatically deleted. Self-service account deletion is implemented; password reset, email verification, public deployment and multi-instance rate limiting remain deferred.

Take a PostgreSQL backup and run `docker compose exec api python -m app.accounts` to install the schema. This creates only `app_user`, `auth_session` and their session index if absent; it does not rewrite carpark data. Check `databases.accounts` in `/api/health` afterward. If setup fails, preserve the original database and restore the backup to an isolated database before switching. Do not drop tables after users have registered. Migration and live persistence remain unverified until executed against a running PostgreSQL instance.

### Self-service account deletion

`DELETE /api/account/me` takes a current password and exact username confirmation.
The authenticated session supplies the target user ID; extra identity/role fields
are rejected. CSRF and origin checks apply. `accounts.delete_account` locks the
user row before rechecking the session, CSRF digest, expiry, confirmation and
password. Login uses the same user-row lock, serializing session creation with
deletion. Wrong passwords commit failure/lockout counters without deleting any
records; the existing five-attempt/15-minute policy applies to both sign-in and
deletion password confirmation.

Deleting the user cascades to all sessions and any installed saved-location, plan
and favourite tables in one transaction. Dependent failures roll back the entire deletion.
Optional personal-data tables need not exist. No new schema is introduced.
The independent administrator event table retains textual actor ID/username
attribution without a user foreign key. Public parking/reference/history data is
unaffected. This endpoint does not delete other users or expose account management
to administrators. Account deletion itself is outside FR-16's car-park/tariff audit
scope. A deleted username may be registered again with a new UUID.

The frontend requires explicit typed confirmation and uses existing account-change
hooks to clear saved data and invalidate private searches after success. A pending
account mutation prevents deletion from starting, and other account mutations
wait while deletion is pending, preventing a late profile response from restoring
the deleted user's UI. Inputs clear on success, account change and dialog close;
passwords clear immediately on submission. Late deletion responses from an earlier
account cannot replace the current account's UI. Other open tabs discover session
revocation on their next authenticated request; no cross-tab notification is added.

## Saved locations (FR-10)

`python -m app.locations` creates `saved_location` and its unique
`(user_id, lower(name))` index after account setup and a PostgreSQL backup.
It can be rerun without replacing rows. Every repository read/write scopes
records to the authenticated user's ID; administrators have no bypass into
another user's locations. UUIDs are generated server-side. The foreign key
cascades on self-service account deletion.

The API validates trimmed names, finite Singapore coordinates and revision
numbers. Updates increment revisions atomically; deletes compare the expected
revision. Failed writes check existence only within the same owner, returning
404 for missing/nonowned records and 409 for an owned record that changed.
The unique index prevents concurrent duplicate names per account. Writes use
the existing CSRF/origin controls, and no owner field is accepted from clients.

The browser keeps personal lists in memory, clearing them on account changes
and ignoring late list/write responses from an earlier account. Choosing a
saved destination supplies explicit coordinates to the existing search API;
typing another destination clears that selection. Private in-flight search
responses are invalidated on sign-out. Saved-location lookup uses local data only; the main search box can add OneMap
place matches (see **OneMap place lookup** below).
`scripts/verify_locations.py` verifies real PostgreSQL behavior only inside its
own temporary schema; it does not alter application users or saved locations.

### Saved-location lookup and list controls

The FR-10 editor reuses public `GET /api/destinations?q=...` for explicit
address/car-park-ID/preset lookup. At most 15 escaped selectable results appear.
Selecting a result fills coordinates and supplies a default name only if the
alias is blank; selection never writes a saved location. There is no external
geocoding or storage change. Lookup requests use their own generation and owner
guards, independent of saved-list reads and mutations. Query changes, manual
coordinate edits, editor resets, writes, dialog close and account changes
invalidate outstanding lookup responses. Errors and no matches preserve the
current editor values.

The loaded private list supports case-insensitive name filtering, locale-aware
name sorting with ID tie-breaks, and ten-row pages. Filtering does not query the
server or persist personal search text. Page bounds are clamped after refresh or
deletion; filter/sort changes return to page one. Account changes clear filters,
counts, lists and lookup state in addition to the existing private-search cleanup.
Existing ownership, revision and CSRF validation continue to apply to every save.

## Saved parking plans (FR-11)

`python -m app.plans` installs `parking_plan` and a unique owner/lowercase-name
index after account setup and a backup. The table stores search inputs only:
resolved destination coordinates, a label, arrival timestamp and parking/search
preferences. Its account foreign key cascades on deletion. Plans are independent
of saved-location records, and do not require that optional table.

All operations scope SQL predicates to the session owner. Revisions protect edits
and deletes, and existence checks stay within the same owner to distinguish 404
from 409 without disclosing another user's plans. Private reads disable caching;
writes use existing CSRF/origin checks. The API accepts no stored prices, forecasts
or rankings. Past/far-future arrivals remain valid stored data; executing a search
still requires the existing time horizon. Naive arrivals mean Singapore time, with
minute precision used consistently in the plan editor.

The browser captures successful searches using request parameters rather than
subsequently edited controls. Opening a plan populates a review form. Running
restores its inputs, including custom duration/radius options, and invokes the
normal search API. It never reuses old result data or silently saves draft edits.
The shared saved-destination selection helper supplies coordinates and sign-out
cleanup for both personal workflows. The header wraps when needed to accommodate
the account, saved-location, saved-plan and administrator navigation controls.

`scripts/verify_plans.py` exercises PostgreSQL persistence, ownership, duplicate
names, revision conflicts and repeated setup using its own temporary schema.

### Plan organization and duplication

The loaded private plan list supports case-insensitive matching on plan names
and destination labels, search-ready/needs-review arrival filters, name/arrival
sorting and ten-record pages. Filter/sort changes return to page one; refreshed
list sizes clamp page bounds. Arrival classification matches the existing run
check: a future arrival within seven days. Running revalidates the current time
independently of previously rendered labels. Account changes clear all list
controls, counts and drafts.

Duplicating a saved plan creates only an editor draft. Its ID, revision and
creation/update timestamps are omitted; saving uses the existing create endpoint.
A copy name avoids case-insensitive collisions in the loaded list, truncating
without splitting Unicode characters. PostgreSQL remains authoritative for names,
including concurrent duplicates. The original arrival and every search input are
preserved; no automatic rescheduling or search occurs. Expired copies still need
arrival review before running. No storage model, endpoint or ownership rules
change in this increment.

## Administrator workspace (FR-12)

`/admin` serves a static shell with direct sign-in/sign-out and feature navigation.
`GET /api/admin/overview` requires the existing authenticated admin role and
returns a whitelisted public identity plus fixed module capabilities. A single
parameterized PostgreSQL table-presence query uses a five-second statement timeout.
The endpoint never contacts MongoDB or queries personal saved data. Monitoring
navigation therefore remains independent of optional management/audit setup and
MongoDB availability; PostgreSQL authentication must still work.

Car-park viewing requires reference and management tables; tariff viewing requires
reference assignment/rate tables. Editing either module requires the audit table.
History requires that table, and both history and monitoring are read-only. These
capabilities report presence only, not data readiness, connection health or full
schema validation. Existing endpoints continue to enforce authentication, CSRF,
validation, revisions and transactional logging regardless of navigation state.
No role or schema mutation is introduced.

The parking page displays one admin-only workspace link. Workspace access is
revalidated on manual refresh, every visible minute, visibility return and browser
page-cache restoration. Expiry, demotion or verification errors clear its private
content. Requests are serialized so sign-in/out and refresh cannot overlap within
this page. Module links use a fixed local route map, and dynamic text is escaped.
A middleware applies private/no-store caching to all admin API responses; the
outer generic error handler also sets it for unexpected service failures.
Existing admin module pages retain their own access checks and now link back to
the workspace; workspace polling does not extend to those other pages.

`scripts/verify_admin_workspace.py` verifies table-presence combinations using
only its own temporary PostgreSQL schema. Live sign-in, cookie behavior and
visual browser verification remain pending.

## Car park administration (FR-13)

`python -m app.carparks` installs optional additive management metadata after a
PostgreSQL backup. Absence of the table retains the original public search/import
behavior; the management API reports setup required. The public adapter excludes
inactive records when metadata exists. Deactivation does not remove reference
records or availability history. Administration is limited to HDB car records and
the existing tariff model; operator management is outside this feature.

Administrator detail edits set `reference_locked`, protecting all editable
reference fields from subsequent imports. A status-only change retains the
previous protection flag. Reference imports preserve custom tariff assignments
and skip protected rows. Metadata revisions and a hash of core reference fields,
tariff assignment and status form an opaque version. This detects concurrent
imports and assignment changes as well as management writes. IDs are immutable.

Reference imports and management writes share a PostgreSQL transaction advisory
lock scoped to the current schema. This coordinates metadata protection with
concurrent upserts; the collector must be paused during initial rollout, and all
writers must run the updated code. Imports take a shared lock on the default
tariff before modifying car parks. Management/assignment writes lock the target
tariff before the car park, avoiding reversed lock ordering. Metadata is read in
a fresh statement after acquiring the car-park row lock. This prevents a waiting
writer from validating stale joined metadata. Archive protections continue to
count assignments to inactive car parks too.

The management screen provides filtering, pagination, an editor and confirmation
for activation changes. API permissions and validation remain authoritative.
`scripts/verify_carparks.py` checks PostgreSQL behavior in its own temporary schema,
including legacy operation, import protection, inactive filtering, cross-screen
version conflicts, repeat setup and concurrent status changes. FR-16 now records
these administrator changes transactionally in the separate event table.

### Explicit reference-import protection

`PATCH /api/admin/carparks/{id}/import-protection` accepts only a strict boolean
`protected` and the current version hash. It uses the existing management/import
advisory lock, locks the target car-park row, checks the version and updates only
management protection/revision/actor/time metadata. Active status and the current
tariff/reference fields are preserved. A complete before/after `edit` event shares
the transaction, so logging failure rolls back the flag change. No new migration
or audit action type is introduced.

Releasing protection permits a future matching import to update reference details;
it does not execute an import or recover a former reference snapshot. Subsequent
manual detail edits protect the record again. The existing importer continues to
preserve tariff assignments and inactive status. The car-park PostgreSQL smoke
check now exercises release, a matching import, protection reapplication, blocked
reimport, stale-version rejection and inactive-record preservation.

The UI combines protection filtering with existing search/inactive controls.
Protection and active-status actions refuse to overwrite unsaved editor fields.
Dirty state compares against the displayed editor baseline, allowing metadata
changes even when a legacy archived tariff cannot be selected. Explicit discard
restores the loaded record; reloading is still required to fetch newer versions.

The car-park page tracks an access generation separately from its detail-selection
generation. Confirmed expiry or denied reads, non-admin identity checks and
administrator-account changes clear the catalogue, tariffs, identity, editor,
version baseline and filters. Older reads/writes and post-mutation refreshes
cannot repopulate cleared data or replace the access-loss message. This does not
cancel or undo accepted server writes. Write 403 responses recheck identity to
distinguish CSRF rejection from role loss; transient failures preserve drafts and
identify retained data. The server remains authoritative for every operation.

Serialised access checks run on entry, every 60 seconds while visible, on tab
return and persisted pageshow. Same-account success preserves the current editor;
returning after access loss reloads a clean workspace. Input/change and explicit
discard invalidate pending detail reads. No schema, API or shared access module
is introduced.

## Tariff administration (FR-14)

Administrator-only APIs and `/admin/tariffs` manage car schedules in the existing
`rate_schedule` table and its typed pricing children. The API `rules` object retains
the estimator's fields and adds `archived`,
`revision`, `verification_source`, `verification_notes`, `verified_by`, `verified_at`,
`created_by`, `created_at`, `updated_by` and `updated_at`. Legacy rules without these
fields remain active at revision zero. The shared writer stores annotations in
`metadata` and prices in relational rows; FR-16 still requires its separate event
table for administrator writes. Verification requires a source; verifier and time come from the server.
Public registration cannot grant administrator access; the database owner provisions
an existing account. Management reads require an admin session; writes also use
the existing CSRF and origin checks.

Updates and archive operations lock the target tariff row and compare its revision.
Archive checks assignment counts after acquiring that lock. Assignment locks the
same tariff row before updating the C row in `carpark_tariff`, so a concurrent archive cannot
leave a newly assigned tariff archived. Assignment also compares the expected
current tariff ID. Assigned schedules and the import default `standard` cannot be
archived; restored schedules can be edited and assigned again. Rows are retained,
and reference imports continue to preserve custom assignments. Updates immediately
affect subsequent estimates for all assigned car parks. This records current
verification/update metadata; FR-16 separately preserves successive before/after
snapshots.

`scripts/verify_tariffs.py` exercises real PostgreSQL operations in its own unique
temporary schema and removes that schema afterward; no MongoDB access is needed.

The FR-14 browser editor captures a baseline of the displayed text/rate fields
and checkboxes whenever a record/template is loaded or successfully saved.
Comparing current fields to that baseline drives the unsaved-status message and
explicit discard action. Reverting fields clears the marker. Failed saves keep
both the user's fields and the original revision for conflict recovery.

Record selection, new-template creation and reload require confirmation before
replacing an unsaved draft; cancellation performs no replacement request. Archive,
restore and assignment are blocked while the tariff draft is dirty, preventing
their follow-up refreshes from silently resetting the editor. Explicit discard
restores the loaded snapshot, not a new server version, and makes no write.
Form input/change events advance the selection generation so a pending detail
GET cannot overwrite a newly edited draft. The native beforeunload guard requests
a leave-page warning only for unsaved fields; browser behavior is not guaranteed.
No local/session storage, draft API, schema or authorization changes are added.

The tariff page also maintains an access generation independently of the detail
selection generation. Confirmed 401 responses, denied reads, non-admin identity
checks and administrator-account changes clear private arrays, identity, editor
fields, assignment choices and the dirty baseline. Reads, writes and refresh
continuations from earlier generations are ignored, including delayed errors and
post-save refresh failures. This does not cancel or reverse accepted server writes.
Write 403 responses revalidate identity before discarding data, distinguishing
CSRF failures from confirmed role loss; a failed identity check during a transient
outage preserves the draft and leaves server authorisation authoritative.

Access checks are serialised and run on entry, every 60 seconds while visible,
on visibility return and on persisted pageshow. Successful same-account checks
preserve the displayed editor; returning after access loss loads fresh data.
Ordinary service failures preserve drafts and identify retained data. Other
management pages retain their own existing access handling; no shared browser
access module or backend contract is introduced by this increment.

## MongoDB model

Six collections are provisioned by explicit schema setup. In addition to raw
readings and derived car and motorcycle summaries below, `ingestion_status` stores the latest
`live_collector` checkpoint, `ingestion_attempts` stores live-poll history and
`ingestion_jobs` stores administrative job history. The three monitoring collections
retain only their built-in `_id_` indexes and allow incomplete running/failed
documents. No strict validators or TTL indexes are installed. Their complete
field/type/lifecycle specification is in [SCHEMA_MONGO.md](SCHEMA_MONGO.md).

`availability_readings`: `carpark_id`, `lot_type`, `timestamp` (BSON date), `available`, `total`, `source`.

The unique `(carpark_id, lot_type, timestamp descending)` index makes repeated snapshots idempotent and supports carpark/time-range access. A new timestamp still creates a record when availability has not changed, so this is not change-only storage. Setup retires only the two exact historical default car-park/time and `location: 2dsphere` index definitions. Custom names or options are preserved and reported; these indexes are not created on new installations. New installations do not create a TTL index. Search uses a single batched MongoDB aggregation for the chosen 7, 30, 90 or 365-day weekday/hour average; the history chart uses a single-carpark aggregation returning 24 points. Both average within a Singapore calendar day before averaging across days. Raw records remain the source of truth. The old 90-day TTL index may still exist on an existing volume and must be migrated separately.

`hourly_summaries`: `carpark_id`, `hour_start` (BSON date), `day` (Singapore midnight), `weekday` (ISO 1–7), `hour` (0–23), `fraction`, `readings`. Unique on `(carpark_id, hour_start)`; searches and charts use `(carpark_id, weekday, hour, hour_start)`. `hourly_summaries_motorcycle` has the same structure for motorcycle readings.

The search and chart aggregations above were first run directly on raw readings. With a year of history loaded (66.9 million readings), a 365-day search failed with `MaxTimeMSExpired` after 15 seconds, so the app now runs the same calculation on stored summaries: each document is the average fraction of the valid car-lot readings in one Singapore hour, and searches average those across days. This is the idempotent hourly summary collection considered under **Query measurement** below. Results are identical to the raw pipelines for any window, verified in 3,544 comparisons; summaries exclude only the window's first partial hour. Every `write_readings` call recomputes the summaries for the hours it touched from all raw readings in those hours, and `python -m app.ingest summaries` rebuilds everything, one car park per aggregation with four in parallel. Rebuilding summaries does not modify raw readings. Live ingestion can upsert values at an existing observation identity; local backfill skips existing identities. The raw pipelines remain in `app/history.py` as the reference and for benchmarking.

Raw observations remain stored alongside summaries. The implementation therefore
does not deliver the progress report's proposed immutable, change-only records or
hourly replacement buckets, and does not guarantee a twelvefold storage reduction.
Those are documented design departures, not features introduced by this release.

## Existing-volume retention migration

**Do not start an old MongoDB volume under its former Compose configuration.** The TTL worker can delete readings older than 90 days on startup. The updated local Compose configuration disables TTL monitoring before application services start, and `LiveStore.initialize()` refuses to run while any TTL index remains on `availability_readings`. These protections do not recover readings already deleted.

1. With the old volume offline, make a full byte-for-byte volume snapshot. Record the volume name, snapshot location and checksum. Preserve this original snapshot untouched. Restore a second copy to an isolated test volume and verify that MongoDB can open it with TTL monitoring disabled.
2. On the isolated copy, record `db.availability_readings.getIndexes()`, total and 7/30/90/365-day car-lot counts, oldest and newest timestamps, distinct carpark IDs, representative BSON document sizes, and invalid or duplicate record counts. Confirm the exact TTL index name and key before proposing its removal. Run a small read-only search and history query against the restored copy.
3. Obtain explicit approval for the live index change after presenting that evidence. Stop the ingestor. Confirm another current backup and restore check. Remove only the verified 90-day TTL index with `dropIndex(<verified name>)`, retaining the unique compound index. Check `getIndexes()` and counts afterward, then restart the API and ingestor. The application never drops the index automatically.
4. If rollout fails, stop the API and ingestor, restore the verified snapshot to a separate volume, and point the stack at that volume after validation. Do not recreate the 90-day TTL index as a code rollback: it would again make older history eligible for deletion. Keep TTL monitoring disabled until the old index is confirmed absent.

The exact volume contents and current counts are **unknown** until this procedure runs. A 365-day API window reports observed sample days; it does not manufacture historical coverage.

## One-year backfill

`python -m app.ingest backfill [DIR]` loads saved snapshots of the official availability feed from local `*.json.gz` files (default `/data/raw`, mounted read-only from `RAW_DATA_DIR`). It makes no API requests.

Source coverage was audited before loading: 34,671 of 35,040 expected 15-minute snapshots from 15 Sep 2025 to 14 Sep 2026 (98.95%). Missing snapshots are the 00:00 slot on every day, where the archive returns no data, plus four consecutive slots on 20 Sep 2025 (21:15 to 22:00). A random sample of 100 files found no corrupt files, 1,981 to 2,111 car parks per snapshot and about 4% of readings from sensors that had stopped updating.

Safety: each snapshot goes through `normalize()`, the same validation as live polling. Readings whose `update_datetime` is more than 30 minutes before the snapshot time are rejected as stale sensors; live polling uses the same rule. Loading uses `insert_readings`, which only inserts: existing readings are never overwritten, and duplicates are skipped by the unique index, so the load is safe to re-run. It does not change indexes and requires the TTL migration above to have been completed, like any other `LiveStore` start.

## Query measurement

`scripts/audit_dataset.py` provides read-only NFR-04 evidence before performance benchmarking: relational row and join coverage, MongoDB document size and timestamp span, per-window count and local-date coverage, cross-database ID overlap, destination distribution and representative query outputs. The audit can scan the collection to determine its full timestamp span; this is an explicit offline inventory operation, not an application query. It makes no sufficiency claim from record count alone. It must not be used as a reason to start an unpreserved legacy MongoDB volume.

`scripts/benchmark_history.py` performs a read-only comparison of raw record streaming, server-side hourly aggregation, and final server-side summaries using the same selected carpark IDs and time windows. It samples 1, 20 and 70 nearby IDs, uses five warmups and 30 timed runs in rotating order, checks result parity, and records returned rows/bytes, Python peak memory on a separate run and MongoDB `executionStats`. `--api-base` additionally measures search and chart response times. Capture collection/index sizes, server CPU and disk spill from the same run's MongoDB diagnostics; explain results and API times are separate measurements. The one-second p95 goal is unverified until representative 365-day data and live services are available. The final aggregation missed it on representative data, so the app now uses an idempotent hourly summary collection without deleting raw readings (see **MongoDB model**). The harness still measures the raw strategies; repeating it against the summaries is outstanding.

## Data quality and forecast interpretation

Feed timestamps without offsets are interpreted as Singapore local time. Negative counts, over-capacity readings, zero capacities and excessive future timestamps are rejected. Only vehicle category C is imported. Latest reading age remains visible and becomes stale after 10 minutes.

Historical availability is not a probability of obtaining a space. The baseline averages capacity fractions for the requested weekday and hour, weights days equally, then scales to the latest known capacity. At least two observed matching dates are required. A fresh latest reading is an explicitly low-confidence fallback, including for distant arrival times. No future observations are used. Each window uses a half-open UTC interval ending at one captured request time.

Search attaches `prediction.evidence` using the already retrieved summary and
latest reading, with no additional store calls. It reports the source
(`historical`, `latest` or `unavailable`), matching weekday/hour, sample dates,
minimum support, exact history boundaries, arrival and calculation times, lead
minutes, capacity timestamp/staleness and synthetic-data status. Live windows
select summaries by hour start; demo windows select readings by timestamp.
Historical estimates may use stale but valid capacity, with an explicit warning.
Invalid/nonfinite counts, impossible counts and future capacity readings cannot
support an estimate; invalid summary fractions/counts cannot support a historical
baseline. A valid recent reading can still provide the labeled fallback.

The browser presents these details in an expandable explanation with escaped
text. Automatic current-reading refreshes leave the displayed forecast evidence
at its original search time; another search recalculates it. No statistical
confidence interval or accuracy score is inferred from the sample count.

## Destination identity and suggestions

Public destination lookup uses presets and the existing store's active car park
reference list. Suggested car parks retain their address/coordinates and include
an exact ID `value`, address-plus-ID `label`, `kind` and `carpark_id`. Presets use
their name for value/label. Partial IDs and addresses match case-insensitively;
sorting prioritizes exact values, exact names, prefixes and substrings before a
stable name/value tie-break and the 15-result limit. Empty queries read no store.

Search resolves explicit coordinates first, then coordinate text, an exact car
park ID, preset name or unique exact address. Multiple exact address matches
raise HTTP 409 before any history/availability read. Exact IDs cannot be shadowed
by another car park's address. Known-carpark search responses retain `name`,
`lat` and `lon` with the additive suggestion metadata; the browser uses `label`
for the result heading while saved names continue to use the address.

The native datalist submits each car park's ID and displays its descriptive
label. Saved-location lookup displays that label but copies the selected
coordinates and address alias. Dynamic attributes/text are escaped. A new
suggestion request clears previous options, checks request generation and current
input before applying results, and announces empty/error states. Programmatic
input changes invalidate old results too. No external geocoding, new database
access pattern, schema or coordinate persistence behavior is introduced.

## Offline forecast evaluation

`app/backtest.py` provides rolling-origin evaluation through interchangeable raw
reading sources. `scripts/backtest_forecast.py` reads MongoDB without constructing
or initializing `LiveStore`, or loads a bounded JSONL export. It needs no
PostgreSQL connection, schema, indexes, stored summaries or upstream requests.

Training uses the existing raw weekday/hour aggregation with live hour-start
window selection and a strict sensor-timestamp cutoff before each issue time.
Reconstructing the current issue hour avoids leakage from completed stored
summaries. Capacity is also selected strictly before issue time. Predictions use
the existing `prediction_from_summary` calculation, including minimum sample
support, stale historical capacity and recent-reading fallback behavior.

Truth is the first valid reading at or after target arrival within a bounded
tolerance. Coverage retains cases without forecasts or truth; error accumulators
use scored cases only. Lot and capacity-fraction MAE/RMSE/bias are reported
separately, with window/horizon/carpark/method breakdowns. The baseline and fresh
persistence comparator are also measured on the same paired subset. Each case
has equal weight, so pooled results can reflect unequal carpark coverage.

No historical ingestion-arrival timestamps exist, and no cross-query database
snapshot is taken. Results describe retrospective sensor-time replay rather than
exact historical service knowledge. Dataset provenance, representativeness and
missingness require review. No real-data accuracy claim or calibrated confidence
interval is introduced. See `BACKTESTING.md` for commands, limits and report fields.

## Ranking evidence

`domain.rank` retains the existing score formula and default sort order, attaching a
`ranking_evidence` object to every ranked option. The object contains the selected
preference, weights and normalized factors for availability, cost and distance,
their unrounded point contributions, the shared cost/distance denominators,
whether availability is missing, and the tie-breaking order. It uses already
calculated costs, forecast fractions and straight-line distances; no additional
store reads or persistence are introduced.

Availability is the forecast fraction or zero if unknown. Cost and distance
factors are `1 - value / denominator`, where each denominator is the largest
value in the candidate set, floored at 1. All four preference scores remain weighted
combinations. Default `ordering=recommended` uses descending one-decimal score,
ascending distance and ascending car park ID. Optional `ordering=priority` uses
ascending known cost, ascending distance, or descending known arrival forecast
fraction for the selected priority, with unknown costs/fractions last. Best
balance still orders by score. Equal primary values use score, then distance
(where relevant), then ID. Known zero is distinct from unknown. The selected
`ordering`, `primary_sort` and ordered `tie_break` rules are returned in evidence,
and the response includes top-level `ordering`. The original score expression and arithmetic order are
preserved, including floating-point rounding at half-decimal boundaries.

The browser renders a keyboard-expandable contribution table and explains the
relative scales, missing availability and actual sorting/tie-breaks. It defaults
to Priority first, with Recommended score available as a separate control. Both
controls initiate a fresh search; request generations prevent late responses
from overwriting newer choices, including after invalid edited search details.
The applied-order status distinguishes pending, success and failure. Ordering
also determines the first-result badge; unknown cost or forecast values receive
an explicit unknown/unavailable label rather than a priority winner claim. This
presentation uses returned evidence without changing scores or ordering. Ordering
changes do not remove eligible candidates, add store reads or persist any new
saved-plan field; plan reuse uses the current browser ordering control.
Two-decimal displayed points
may differ slightly from the one-decimal total. Rankings and their explanations
remain snapshots from the displayed search when current readings refresh.
Relative scores are neither calibrated probabilities nor comparable across
different candidate sets. The existing unverified-tariff and forecast-support
labels remain visible beside the explanation.

## Baseline operating envelope

Single API instance and small assignment-scale dataset. Account writes are local-only and require explicit PostgreSQL schema setup. PostgreSQL and MongoDB use local-development credentials inside the Docker network. Production deployment would require credential management, HTTPS, backup/restore, monitoring, migration management, shared rate limiting and load testing.

## Ingestion monitoring (FR-15)

The administrator-only `GET /api/admin/monitoring` reports independent bounded
PostgreSQL and MongoDB checks, without calling upstream services. PostgreSQL count
queries use a five-second local statement timeout. MongoDB uses metadata document
estimates and a single `_id` checkpoint lookup with five-second operation limits,
plus the existing connection/server-selection limits. Responses whitelist fields,
omit database credentials/exception text and use private/no-store caching.

`app.monitoring.collect_once` wraps live fetching, normalization and
`write_readings`, including hourly-summary writes. It updates one MongoDB
`ingestion_status` document with `_id=live_collector`: attempt/result/finish,
last success, consecutive failures, accepted/rejected counts and newest batch
observation. Starting or failing a new attempt preserves the previous successful
batch metadata. Historical one-off requests bypass this checkpoint. No raw readings
or summaries are removed; no SQL schema or extra indexes are required. Checkpoint
writes are best effort and cannot turn otherwise successful ingestion into failure.
The checkpoint assumes a single live writer; it is not a complete job audit log.

FR-15 additionally records live attempt metadata in `ingestion_attempts`. Each
attempt receives an ObjectId before fetching, with a best-effort running upsert
and a terminal upsert to the same ID. The terminal update includes start/finish,
elapsed milliseconds, result, a fixed failure-stage category and known row counts.
Successful records include accepted counts and newest batch observation. Failed
writes may be partial: accepted counts remain null, while normalized/validated
counts can still be shown. Raw upstream payloads and exception strings are never
added to records or history-write warning messages.

History writes use five-second PyMongo operation budgets independently of data
writes and the existing checkpoint. Failed metadata writes do not change the
collection outcome; a successful terminal upsert can recover a failed initial
upsert. Lost terminal writes or process interruption can leave running records.
There is no transaction spanning history, checkpoint and availability writes,
so disagreement or gaps are possible. Nonhistorical `once` and polling use this
path; historical one-offs, backfills, imports and summary rebuilds bypass it.

The monitoring snapshot adds `attempts: {status, items, limit}`. A projected
`_id`-descending MongoDB cursor returns at most 25 documents, with a five-second
read budget/operation timeout. Response fields are allowlisted again, converting
the identifier to a string. Default ObjectIds order recent attempts by creation
ID, rather than completion time; they are not a global clock across collectors.
The existing `_id` index is sufficient, with no extra index setup or SQL schema.
Records are retained without expiry or automatic deletion. The display limit is
not a storage cap. Empty history is ready with an empty list; query failure is
unavailable and contributes to overall attention status without hiding other
component diagnostics. The same admin-only/private-no-store endpoint serves it.

The browser renders an escaped, horizontally scrollable table with Singapore
times, explicit missing counts, stages and running/finished results. Whole-request
failures retain and label the previous table; authorization failures clear it
with the other private diagnostics. A successful snapshot with history failure
replaces the previous table with its unavailable message. History begins at this
collector rollout and cannot reconstruct earlier runs or prove a running process
is still alive. It remains separate from FR-16 administrator mutation history.

Administrative CLI jobs use a separate `ingestion_jobs` collection and
`track_job` context. Backfill, local/downloaded reference import and standalone
summary rebuild commands record a running ObjectId, fixed stage names, numeric
progress fields, and a terminal success/failure result. Only allowlisted counters
and the summary-skipped boolean are accepted; no file paths, payloads or exception
text are persisted. Metadata writes have independent five-second budgets and
cannot replace an action's return value or original exception. Initialization
and argument-validation failures occur before job tracking begins.

Backfill callbacks report every 500 files and after final batch flush; summary
callbacks report every 100 car parks and completion. A backfill plus its optional
summary rebuild shares one job, so a summary failure retains known backfill
counts but marks the job failed. Unusable/unreadable files produce
`completed_with_gaps` on otherwise successful completion. Failed/running counts
are checkpoint values and can omit later partial writes; `counts_complete` is
true only on terminal success, including success with explicitly skipped files.
This flag does not establish complete historical data coverage.

The snapshot adds independent `jobs: {status, items, limit}` diagnostics with
allowlisted fields and the latest 25 ObjectIds. Empty history is ready; read
failure is unavailable and contributes to overall attention status. Existing
admin authorization and private/no-store caching apply. No extra indexes, SQL
schema or deletion/expiry are introduced. Records are retained, start at rollout,
and may have gaps or stale running entries after metadata failures/interruption.
The live collector checkpoint and attempt collection remain separate. The
read-only UI uses a scrollable semantic table, textual statuses and expandable
progress, with the existing retained-data and access-loss cleanup behavior.

A missing checkpoint is unknown, a failed latest attempt is failed, and successful
collection older than ten minutes is stale. A partial history service failure
retains independent reference and checkpoint diagnostics. An unavailable PostgreSQL
authentication service can prevent access to the endpoint altogether. Browser
refreshes preserve and label earlier values after transient errors, clear them on
access denial and pause automatic refresh while the page is hidden. Summary count
readiness does not verify complete historical coverage or up-to-date summaries.

Monitoring now refreshes on visibility return and persisted pageshow, coalescing
overlapping return events for the current request. A return-time refresh can
supersede a pending refresh. Request generations reject stale identity/snapshot
responses, delayed JSON bodies and late errors, and prevent old finalisers from
unlocking newer requests. Confirmed denial and detected administrator-ID changes
clear every diagnostic table and checked timestamp before replacement data is
loaded. A failed request after an account change cannot retain the previous
account's snapshot. These are browser-only, read-only changes; ingestion and
monitoring-storage contracts are unchanged.

## Administrator event history (FR-16)

`python -m app.audit` explicitly installs `admin_event` and indexes after a
PostgreSQL backup. Its serial ID determines list order; `occurred_at` is assigned
by PostgreSQL. The record contains actor ID/username, entity type/ID, action and
before/after JSONB snapshots. Actor identifiers are retained as text without an
account foreign key so later account removal cannot erase attribution. Snapshot
fields are whitelisted; credentials and session tokens are never included.

All car-park and tariff administrator mutations call `audit.record` using their
existing connection before transaction commit. Revision and locking rules remain
in force. An unavailable/missing audit table or failed event insertion rolls back
the mutation; no best-effort logging or separate commit is used. Standalone tariff
assignment now receives the authenticated actor and logs its prior/new tariff IDs.
No historical events are invented for existing records or reference imports.

The administrator-only listing API uses bound exact filters and descending serial
ID cursor pagination (default 50, maximum 100), with a five-second statement
timeout and private/no-store responses. The viewer uses 25-event pages. Events may
receive IDs before concurrent transactions commit; refresh the first page to see
newly committed entries. Application APIs expose no event mutation. A database
trigger rejects UPDATE/DELETE/TRUNCATE, including no-op statements. A database
owner can still disable guards, so this is not a tamper-proof external audit log.

`scripts/verify_audit.py` uses only its uniquely named temporary PostgreSQL schema.
It covers existing management workflows, all event actions, pagination/filtering,
setup idempotence, immutable-event guards and atomic rollback on simulated event
storage failure. The application schema and user records are never modified by it.

The event viewer checks administrator access every 60 seconds while visible,
on visibility return and persisted pageshow. Same-account background checks leave
filter controls enabled and preserve displayed/expanded events, applied filters,
cursor history and unsubmitted filter fields. Explicit filter requests supersede
those checks. Return-time checks supersede pending data requests; replacement
loads use the last successfully applied page/filters. Concurrent return events
for the current generation share a request.

The viewer clears event HTML, filter inputs, applied filters and all cursors on
confirmed 401/403 denial or non-admin identity; a detected administrator-ID change
clears them before fetching an unfiltered first page. Denial is recognised before
JSON parsing, including non-JSON error responses. Generation checks cover both
fetch and JSON parsing so old successes/errors cannot repopulate a cleared view
or overwrite newer state. Transient failures preserve labelled results for the
same account. No backend endpoint, event query or persistence contract changes.

## OneMap place lookup

`app/geocode.py` wraps the OneMap Search API (`/api/common/elastic/search`) and
token generation (`/api/auth/post/getToken`); `GET /api/places` in `app/main.py`
exposes it. The client is created from environment variables at startup and
kept on `app.state.geocoder`. Data flow: browser text → our server → OneMap →
filtered `{name, value, label, lat, lon, postal, kind: "place"}` rows → browser
datalist. The selected place's coordinates are sent to `/api/search` as explicit
`lat`/`lon`, so `resolve_destination` never calls OneMap and its precedence rules
are unchanged. Place values are `NAME, Singapore POSTAL`, and the browser maps each
exact value to its coordinates (at most 100 entries in memory).

Contracts: tokens and passwords stay server-side and are never logged (failures
log only an error class or HTTP code). Authentication errors are read from the
JSON body as well as the status, because OneMap can report an invalid token with
HTTP 200. A rejected or expired token is refreshed at most once per lookup, and
only when an email and password are configured. Results outside 1.15–1.5° N,
103.55–104.15° E or without numeric coordinates are dropped. Each request has a
5-second timeout, and a 120-a-minute in-process budget protects the shared quota
(our setting, not a measured provider limit). There is no database, schema or
stored-data change.
