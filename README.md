# ParkSmart SG

A working parking decision-support baseline for Singapore: destination search, current availability, estimated cost, historical patterns, arrival-time estimates and adjustable ranking.

The complete schema is **13 PostgreSQL tables and 6 MongoDB collections**. See the
[schema/setup guide](docs/SCHEMA.md), [editable ERD](docs/schema.mmd),
[SVG diagram](docs/schema.svg), [SQL dictionary](docs/SCHEMA_SQL.md) and
[MongoDB dictionary](docs/SCHEMA_MONGO.md). `python -m app.schema check` inspects
without writes; `apply` installs missing compatible objects after checking both
databases; `export-sql` prints the ordered PostgreSQL script. Existing feature-specific
setup commands still work. [Isolated verification results](docs/SCHEMA_VERIFICATION.md)
supersede older pending-database notes below. Each group member must apply setup
to their own local databases after pulling; Git does not synchronise database state.

## Run the demo

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync --frozen
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://localhost:8000. The demo starts immediately with **synthetic** car parks, 35 days of hourly availability and illustrative tariffs. Accounts require live PostgreSQL mode. The UI explicitly labels demo data. It does not silently switch a failed live connection to demo data.

## Account CRUD (FR-09)

Live accounts support registration, viewing/editing the display name, sign-in,
sign-out and self-service account deletion. Open your account profile and expand
**Delete my account**. Type your exact username and current password before
choosing **Permanently delete my account**. Passwords are cleared from the form
after submission and when the dialog closes. Failed confirmation retains the
account; account changes cannot overlap a pending deletion in this UI.

`DELETE /api/account/me` accepts only `password` and `confirmation`. It requires
an authenticated session, valid CSRF token and same-origin checks. The server
locks the authenticated user's row, rechecks the current session/CSRF and verifies
the password. Five incorrect passwords temporarily lock account authentication
for 15 minutes, sharing the existing sign-in failure counter. Locked accounts
must wait before password confirmation succeeds.

Successful deletion permanently removes that user's profile, every session and
all their saved locations/plans through existing PostgreSQL foreign-key cascades.
Other accounts, parking reference/history data and administrator event history
are retained. Browser cookies and private saved-data state are cleared. Existing
audit events retain the original actor ID and username, even if the username is
registered again later. No new database migration is required; deletion also
works when optional saved-location/plan tables have not been installed. Existing
account-table setup and backup procedures still apply.

On a preserved, running stack, this smoke check creates/drops only its own
unique temporary PostgreSQL schema:

```sh
docker compose cp scripts/verify_account_deletion.py api:/tmp/verify_account_deletion.py
docker compose exec -e PYTHONPATH=/app api python /tmp/verify_account_deletion.py
```

It checks password/username confirmation, all-session revocation, owner-only
cascades, retained audit attribution, optional-table compatibility, transaction
rollback after dependent failure and concurrent login/deletion. Real database
and visual browser verification remain pending in this environment.

## Administrator workspace (FR-12)

Administrators can open `/admin` directly and sign in there, or use **Admin
workspace** from parking search. One workspace links to car parks, tariffs,
monitoring and change history; each management page links back. Registration
still creates only standard users. The first administrator must still be
provisioned by the database owner as documented under tariff management.

The workspace confirms the current session and administrator role, displays the
signed-in identity, and offers sign-out with the existing CSRF/session controls.
It rechecks access every 60 seconds while visible, on returning to the tab and
on restoration from the browser's page cache. Expired/revoked sessions, ordinary
accounts and verification failures hide and clear private workspace content.
Wrong-password and non-admin sign-ins do not grant access. Password fields clear
on submission. Session controls serialize overlapping workspace requests.

Feature cards distinguish missing setup from available read access. Car parks
require the existing management metadata table to open; car-park and tariff edits
also require administrator change-history setup. Monitoring remains available
without those optional tables. These checks report table presence, not database
health or schema integrity; open **Data monitoring** for operational diagnostics.
The overview does not access MongoDB, so a MongoDB outage alone cannot block the
workspace or its monitoring link.

`GET /api/admin/overview` returns only the authenticated administrator's public
identity and fixed module capabilities. Existing server-side authorization remains
authoritative on every module request. All `/api/admin/` responses, including
access-denied and service-error responses, use `Cache-Control: private, no-store`.
The workspace introduces no migration and never installs tables or changes roles.

On a preserved running stack, this PostgreSQL check uses only a unique temporary
schema to exercise empty, partial and complete setup states:

```sh
docker compose cp scripts/verify_admin_workspace.py api:/tmp/verify_admin_workspace.py
docker compose exec -e PYTHONPATH=/app api python /tmp/verify_admin_workspace.py
```

Live PostgreSQL and visual browser verification remain pending.

## Administrator change history (FR-16)

Administrators can open **Change history** at `/admin/history` to review car-park
creation/edits, deactivation/reactivation, tariff creation/edits, archive/restore
and tariff assignment. Each event includes the authenticated administrator's ID
and username, a server timestamp, record type/ID, action and before/after values.
Filters support exact record ID, username, type and action; 25-event pages use
cursor pagination. Snapshot details are expandable and displayed safely as text.

After deploying the updated code, pause administrator edits and install the
additive audit table explicitly after a PostgreSQL backup:

```sh
docker compose exec -T postgres pg_dump -U parksmart -d parksmart -Fc > parksmart-before-audit.dump
docker compose exec api python -m app.audit
curl http://localhost:8765/api/health
```

Health reports `databases.admin_history: ready`. Setup is repeatable and retains
existing events. Until setup succeeds, administrator changes fail and roll back;
they cannot bypass logging. Each mutation and event share one PostgreSQL
transaction. Failed validation, stale revisions and rejected changes create no
successful-change event. Event logging failures roll back business changes too.
Existing account/car-park setup requirements continue to apply.

`GET /api/admin/events` is admin-only and private/no-store. It supports `entity`,
`entity_id`, `actor`, `action`, `before` and `limit` (1–100). No update/delete API
exists; database triggers also reject event updates, deletes and truncation.
These guards do not prevent a privileged database owner from bypassing them.
History begins with this rollout; earlier events cannot be reconstructed.
Reference imports, direct SQL, account actions and ingestion are outside this
administrator CRUD history. The assignment event captures old/new tariff IDs;
full car-park edits capture the car-park fields, including their assignment.

On an already preserved, running stack, the PostgreSQL smoke check creates and
drops only its own temporary schema and does not access MongoDB:

```sh
docker compose cp scripts api:/tmp/
docker compose exec -e PYTHONPATH=/app:/tmp api python -m scripts.verify_audit
```

It checks all supported actions, filters/cursors, actor/snapshots, repeat setup,
append-only guards and rollback after forced audit insertion failure.

## Ingestion monitoring (FR-15)

Administrators can open **Data monitoring** at `/admin/monitoring` after signing
in through parking search. It shows PostgreSQL reference counts, estimated MongoDB
reading/summary counts, summary-build readiness, and the live collector's last
attempt, successful update, accepted/rejected row counts and consecutive failures.
It refreshes every 60 seconds while visible and supports manual refresh. Failed
refreshes label retained values as belonging to the previous check.

Deploy both the updated API and ingestor with `docker compose up -d --build`.
The next live polling cycle creates/updates one MongoDB `ingestion_status` document;
no SQL migration is needed. Before that, collector status is **unknown**. An update
older than 10 minutes is **stale**; a failed attempt remains visible even if a
previous success was recent. Checkpoints survive collector restarts. A checkpoint
write failure is logged and does not stop ingestion. Historical `once --at`,
backfills, reference imports and standalone summary rebuilds do not update the live
checkpoint. Accepted counts describe validated/upserted rows, not new insertions.

**Recent collector attempts** shows up to 25 records, newest attempt IDs first,
with start/finish times, result, duration, validated/accepted/rejected counts and
a sanitized failure stage (fetch, validation or reading/summary writes). A failed
write may be partial, so accepted counts remain unknown on failure. Duration
measures elapsed time through collection, including initial monitoring overhead.
The table refreshes with the other diagnostics and clears when access is denied.

Deploy the updated API and collector together. Each live attempt creates a
MongoDB `ingestion_attempts` document and updates that same document on completion;
the standard `_id` index serves the bounded history read. No SQL migration or
additional index setup is required. History starts with this update; earlier
attempts cannot be reconstructed. Nonhistorical `once` requests are also recorded.
Historical `once --at`, backfills, imports and standalone summary rebuilds are not.

History writes are best effort with five-second time budgets and cannot turn a
successful collection into failure. Lost writes may leave gaps or `running`
entries after interruption; `running` does not prove a process is still active.
History and the existing checkpoint are separate writes, so they may disagree
during updates or after an outage. The latest 25 display limit does not delete
older attempts: documents remain stored without automatic expiry. No raw payloads
or exception messages are persisted in attempt records. Unavailable history is
reported separately while other diagnostics remain visible.

**Administrative ingestion jobs** separately shows the latest 25 CLI backfills,
reference imports (local or downloaded), and standalone summary rebuilds. Each
record includes its type, stage, result, start/finish times and elapsed duration.
Expand **Counts and options** for recorded file/reading/reference/summary counts
and whether a backfill skipped its summary rebuild. Backfills with skipped
unreadable or unusable files finish as **Completed with skipped files**. Failed
jobs can have partial writes; their displayed counts are the last recorded
checkpoints, not complete totals. Running progress updates every 500 backfill
files or 100 summarized car parks, and on completion.

These records are best-effort metadata in MongoDB `ingestion_jobs`, with the same
five-second write/read budgets and latest-25 read limit. They never update live
collector checkpoints or appear as live attempts. History starts after the API
and CLI code update; direct SQL, direct loader function calls, historical
`once --at` and failures before storage initialization are outside its scope.
There is no SQL migration, additional index setup or automatic history expiry.
Raw paths, payloads and exception messages are excluded. Metadata outages do not
change job results, and interrupted jobs may remain marked running.

The admin API is `GET /api/admin/monitoring`, with private/no-store responses.
Diagnostics are read-only: they do not start imports, rebuild summaries or delete
data. Empty summaries with stored readings indicate **build required**; nonempty
summaries alone do not prove complete coverage or freshness. Collector timestamps
show ingestion progress; per-carpark sensor freshness remains in parking results.
Current scope assumes one live collector; start/cancel/restart controls remain
deferred. Existing live-volume preservation rules still apply.

## Run PostgreSQL + MongoDB + live ingestion

Requires Docker Desktop/Engine with Compose. **For an existing MongoDB volume, preserve and migrate the legacy 90-day TTL index first** as described in `docs/ARCHITECTURE.md`. Starting the updated Compose stack disables TTL monitoring locally, and the API refuses to run until the old index is removed. For a fresh volume, start Docker and run:

```sh
docker compose up -d postgres mongo
docker compose build api
docker compose run --rm --no-deps api python -m app.schema check
docker compose run --rm --no-deps api python -m app.schema apply
docker compose run --rm --no-deps api python -m app.schema check
docker compose up -d api ingestor
docker compose exec api python -m app.ingest reference-auto
docker compose exec api python -m app.ingest once
```

Open http://localhost:8765. Live mode uses a separate port from the demo. The app binds only to localhost. Databases are isolated on the Compose network and use named persistent volumes; they are not published to the host. The included credentials are local-development defaults. `docker compose down` stops the services without deleting stored data.

The combined setup above includes accounts, saved locations/plans, management and
audit tables. A fresh database's first `check` reports missing objects (exit 1);
blocked/unavailable results require investigation. For upgrades, verify a backup
restore and follow the [rollout procedure](docs/SCHEMA.md#existing-database-rollout)
before applying. Rebuild the API image after pulling code so setup uses the new
version. Each member runs these steps for their own local installation. The older
account-only setup remains available:

```sh
docker compose exec -T postgres pg_dump -U parksmart -d parksmart -Fc > parksmart-before-accounts.dump
docker compose exec api python -m app.accounts
curl http://localhost:8765/api/health
```

The health response reports `databases.accounts: ready` once the tables exist. Keep the backup until the account flow is verified. If setup fails, restore that backup to an isolated PostgreSQL database, validate it, then switch the app to that database. Do not drop account tables after users have registered.

The reference command downloads the official HDB CSV, converts SVY21 / EPSG:3414 to WGS84 / EPSG:4326, and upserts 2,000+ reference carparks. If the download service is unavailable, download the CSV from the official dataset page, then:

```sh
docker compose cp HDBCarparkInformation.csv api:/tmp/reference.csv
docker compose exec api python -m app.ingest reference /tmp/reference.csv
```

The ingestor polls availability every 60 seconds with exponential backoff, retaining old readings during upstream outages. `DATA_GOV_API_KEY` is optional; place it in `.env` to request higher API rate limits. Never commit `.env`.

```sh
docker compose ps
docker compose logs --tail=30 ingestor
curl http://localhost:8765/api/health
```

A healthy API confirms both databases are reachable; it does **not** mean reference data has been imported or readings are fresh. Check result timestamps and importer logs too.

## What is implemented

- Responsive browser UI with destination suggestions, arrival time, duration, radius, preference controls, ranking, history chart, freshness labels and Google Maps directions.
- Search five destination presets, imported carpark addresses/IDs, or `latitude, longitude`. This baseline does not geocode arbitrary landmarks or postal codes. The reference addresses provide broader coverage without a geocoding API key.
- Haversine distance filtering up to 5 km; these are straight-line distances, not pedestrian routes.
- Short-term and night-parking eligibility across the requested interval; unknown schedule strings are conservatively excluded.
- Configurable minute-based pricing, central peak intervals, overnight caps and Sunday daytime exemptions.
- Latest availability and selectable 7, 30, 90 or 365-day historical weekday/hour averages (30 days by default). Forecasts need at least two matching dates; otherwise a reading no older than 10 minutes is a low-confidence fallback. Otherwise availability remains unknown. A selected window may contain fewer observed days than its length.
- Each historical day contributes equally. Rankings use available-capacity fraction (45%), relative cost (30%) and relative distance (25%), with alternative weights for each preference. Missing availability scores zero. Scores are comparative, not probabilities.
- Car and motorcycle availability (HDB lot type `Y` and URA motorcycle lots are both stored as `M`; heavy-vehicle lots are skipped). Idempotent MongoDB upserts, invalid-row rejection, and a unique compound index. Raw readings are retained without automatic expiry. Searches and charts read the `hourly_summaries` collection (one average per car park and hour), which live polling keeps current, and motorcycles use `hourly_summaries_motorcycle`; see **Hourly summaries** below.
- PostgreSQL reference tables: `operator`, `vehicle_category`, `rate_schedule`, `carpark`, plus `carpark_tariff` (tariffs for vehicles other than cars), `planning_area` and `carpark_area`. Reference imports preserve any custom rate assignments.
- URA car parks, rates and live availability, HDB's published charges (including the Central Area tariff) and URA Master Plan 2019 planning areas; see **Motorcycles, URA car parks and planning areas** below.
- Optional live-mode PostgreSQL accounts: registration, sign-in, profile name update and sign-out. Hashed passwords and session tokens, account lockout, same-site cookies and CSRF checks protect the local flow. Registration grants only the `user` role. Account tables require the explicit setup above.
- FastAPI validation and interactive API documentation at `/docs`.

## Destination search

Destination suggestions show each matching car park's address and ID. Selecting
a car park inserts its exact ID, so car parks sharing an address remain distinct.
Search also accepts known preset names, unique exact addresses and Singapore
`latitude, longitude` coordinates. Partial addresses and partial car park IDs
find suggestions; choose a suggestion before searching. This lookup covers the
application's active reference data and presets, without external geocoding.

An exact car park ID takes precedence over another car park's matching address.
If a typed exact address belongs to several car parks, search asks you to select
a specific ID instead of silently choosing one. Explicit saved coordinates
continue to select their original destination. Search-result headings identify
the chosen car park by address and ID. Saved-location lookup uses the same labels
and retains the address as its default alias.

Suggestions clear when a new lookup begins and show empty/error guidance when
lookup fails. Late responses cannot replace suggestions for a newer input.
Manual ID/coordinate search remains available during suggestion failures.

`GET /api/destinations?q=...` retains `name`, `lat` and `lon`, adding `value`,
`label` and `kind` (`preset` or `carpark`), plus `carpark_id` for car parks.
Results are limited to 15, ordered by exact submitted value, exact name, prefix,
then substring matches, with stable name/value ordering within each group.
An empty query returns presets without reading car parks.
`GET /api/search` returns 409 for an ambiguous exact address, with actionable
text; exact IDs, presets and explicit coordinates retain their existing flow.
No schema setup or migration is required.

## Current availability (FR-03)

Search results show available car lots and total capacity, with Available, Full,
Stale reading or Unknown status and the reading timestamp in Singapore time.
Readings older than 10 minutes are unconfirmed; missing data is never shown as
zero available lots. The page refreshes current counts every 60 seconds while
visible and provides a **Refresh availability** button. Failed refreshes retain
the last reading with a warning. Arrival forecasts and ranking update on search.
Demo readings remain synthetic and do not receive new observations automatically.

`GET /api/availability?ids=A1,A2` returns the latest availability for up to 100
distinct car park IDs in one batch, plus the data mode and response timestamp.
Unknown IDs return 404. Known car parks without a valid reading return Unknown.

## Arrival forecast explanations

Each search result distinguishes a **Historical baseline**, a **Recent-reading
fallback**, and **Estimate unavailable**. Expand **Why this estimate?** for the
matching Singapore weekday/hour, observed date count, selected history window,
capacity and its timestamp, calculation time and arrival lead time. Synthetic
demo estimates and stale capacity are explicitly labeled.

Historical baselines require at least two matching dates and a valid known
capacity. A fallback repeats a reading no more than ten minutes old; it does not
predict changes before arrival. Unknown estimates remain distinct from zero lots.
Sample counts do not measure accuracy, and no calibrated confidence interval or
probability of obtaining a space is available. Current availability refreshes
separately; run a new search to recalculate the arrival estimate.

`GET /api/search` includes this context in each result's `prediction.evidence`,
using the same captured search time and history interval as the forecast. This
adds no per-result database queries or schema changes.

## Forecast backtesting

The read-only `python -m scripts.backtest_forecast` tool evaluates historical
weekday/hour forecasts at rolling issue times, with default horizons of 30, 60
and 120 minutes. Reports include coverage, lot/fraction MAE, RMSE and signed bias,
plus fresh-reading persistence on matched cases. Results break down by window,
horizon, window/horizon, car park and forecast method.

Use preserved MongoDB history or a small raw JSONL export. Raw training is clipped
before issue time to prevent future readings in completed hourly summaries from
leaking into predictions. Missing truth remains unscored. Sensor timestamps
cannot establish historical ingestion arrival times. No real-data accuracy result
has been produced here; synthetic tests verify the evaluator's behavior.

See [the backtesting guide](docs/BACKTESTING.md) for commands, input format,
metrics and limits. No migration or change to online forecasts is required.

## Ranking explanations

Expand **Why this rank?** on a result to see its active priority, weights and
availability/cost/distance point contributions. Every priority uses all three
factors; **Lowest cost** gives cost more weight rather than sorting by price alone.

| Priority | Arrival availability | Cost | Distance |
| --- | --- | --- | --- |
| Best balance | 45% | 30% | 25% |
| Availability | 70% | 15% | 15% |
| Lowest cost | 20% | 65% | 15% |
| Shortest distance | 20% | 15% | 65% |

Availability points are `100 × weight × predicted available-capacity fraction`.
Unknown availability contributes zero points, while retaining its unknown label.
Cost points are `100 × weight × (1 − estimated cost / cost scale)`; distance uses
the same formula with distance and distance scale. Scales are the highest cost
and distance among this search's eligible returned options, with minimums of S$1
and 1 m. Expanding the radius can therefore change an existing option's score.

The total retains its existing one-decimal rounding. Contribution points display
two decimals and may differ slightly from the total because of rounding. Equal
displayed scores use shorter distance, then car park ID. Scores compare this
search's options; they are not probabilities or guarantees. The existing tariff
and forecast caveats still apply. Current-reading refreshes do not recalculate
ranking; run a new search or change priority to recalculate it.

`GET /api/search` adds `ranking_evidence` to each result: `preference`, `weights`,
normalized `factors`, unrounded `points`, `cost_scale`, `distance_scale_m`,
`availability_missing` and `tie_break`. Existing score and ordering behavior are
retained, with no additional database reads or schema changes.

## Historical availability analysis (FR-05)

Choose **View typical day** on a result. Inside the dialog, select a weekday and
a rolling 7, 30, 90 or 365-day window. The chart uses Singapore time and a fixed
0–100% available-capacity scale, with visible sample-date counts. Striped columns
mean no data; 0% means observed zero available capacity. Expand **View hourly
data** for a keyboard-accessible table or use **Reload history** to retry a failed
request.

Highest/lowest hourly summaries compare only hours with at least two matching
sample dates; ties are preserved in the API. Sparse and empty history are labeled.
Coverage counts matching Singapore date/hour buckets with at least one valid
car-lot reading. Live coverage uses stored summaries selected by hour start,
excluding the first partial hour of the window. Demo coverage uses raw readings
and includes partially overlapping hours.
It does not establish continuous collection or forecast accuracy. A 365-day
selection does not imply 365 days of stored data.

`GET /api/carparks/{id}/history?weekday=4&history_days=30` returns the 24 hourly
points, sample dates and possible dates per hour, exact window boundaries,
timezone, aggregation method and coverage/insight summary. Weekdays are 0–6
(Monday–Sunday). Each matching date contributes equally within an hour; live
processing uses bounded MongoDB aggregations over stored hourly summaries and
returns only the hourly profile, without loading raw historical readings into the API.
The response reports `window_basis` as `hour_start` in live mode and
`reading_timestamp` in demo mode.

## Saved locations (FR-10)

Signed-in users can open **Saved locations** to create, view, edit and delete their
own destinations. Use **Save this destination** after a successful search to fill
in its coordinates, or enter a name and Singapore coordinates manually. Choose
**Find parking** on a saved location to reuse its coordinates with the current
arrival time, duration and preferences. Saved aliases do not require geocoding.

The editor's **Find a known destination** lookup uses existing presets and active
car-park addresses/IDs already in the application. Choose a result to fill its
coordinates; an empty alias receives a shortened destination name, while an
existing alias is preserved. Review the fields and press **Save location** to
persist the change. Lookup does not search arbitrary Singapore addresses or call
an external geocoder. Empty/error results leave existing coordinates intact, so
manual entry remains available. Pending results are ignored after query/manual
coordinate edits, editor changes, dialog close or account changes.

Filter your saved locations by name, sort A–Z/Z–A and browse ten records per page.
Filtering/sorting runs in the browser against your own loaded list and sends no
additional requests. Counts distinguish an empty collection from a filter with
no matches. Reload and successful writes refresh the list and keep pagination
within its remaining pages. Filters and lookup state clear on account changes.
These usability improvements require no new database schema or API endpoints.

Names are required, limited to 60 characters and unique per account without case
distinction. Coordinates must be within the same Singapore bounds as parking
search. Other users' records return 404. Writes require the existing session,
CSRF token and origin checks. Revision checks reject outdated edits/deletes with
409; reload locations before retrying. Deletion requires confirmation in the UI.
Personal lists and pending private-search responses are cleared on account changes.

Saved locations require live PostgreSQL mode and a separate additive setup after
the account tables exist. On a preserved running stack, take a backup, then run:

```sh
docker compose exec -T postgres pg_dump -U parksmart -d parksmart -Fc > parksmart-before-locations.dump
docker compose exec api python -m app.locations
curl http://localhost:8765/api/health
```

Health reports `databases.locations: ready` when the table exists. The setup is
idempotent and does not replace existing locations. Retain the backup until live
CRUD is verified. Demo mode does not enable personal saved locations.

| Method | Endpoint | Purpose |
|---|---|---|
| GET / POST | `/api/locations` | List personal locations / create one |
| GET / PUT | `/api/locations/{id}` | View / update an owned location |
| DELETE | `/api/locations/{id}?revision=1` | Delete an owned location at its current revision |

Create payloads contain `name`, `lat` and `lon`; updates also require `revision`.
The server derives ownership from the session and generates the UUID. Run
`node --test tests/locations_ui.test.cjs` for isolated frontend workflow checks.
To check actual PostgreSQL CRUD and isolation without touching application records:

```sh
docker compose cp scripts/verify_locations.py api:/tmp/verify_locations.py
docker compose exec -e PYTHONPATH=/app api python /tmp/verify_locations.py
```

The smoke check creates and removes only a unique temporary schema, testing
persistence, ownership isolation, duplicate-name races, revision conflicts,
repeat setup and cascading cleanup of its synthetic accounts.

## Saved parking plans (FR-11)

Signed-in users can choose **Save displayed search** after a successful search,
or open **Saved plans** to add, view, edit and delete personal plans. A plan stores
its name, destination label/coordinates, arrival, duration, radius, ranking priority
and history window. The saved snapshot uses the inputs that produced the displayed
results, even if controls were subsequently changed. Prices, availability and
rankings are not stored.

Choose **Review & search**, review the arrival time, then **Run fresh parking
search**. This runs the current search API with the form's inputs and recalculates
availability, cost and ranking. Past arrivals or arrivals more than seven days away
must be changed before running; they are not silently rescheduled. **Set arrival
to 30 minutes from now** is available for convenience. Running does not save draft
edits: use **Save changes** separately. Plans are not reservations.

Filter the list by plan name or destination, show only search-ready arrivals or
arrivals needing review, and sort by name or arrival time. Ten plans appear per
page. Counts distinguish an empty collection from no matching plans. These
controls work locally on your loaded list and reset when the account changes.
An arrival is search-ready only while it is in the future and within seven days;
the run action always rechecks this before searching.

**Duplicate as new plan** opens an unsaved copy with the same destination,
coordinates, arrival and preferences. It chooses an available copy name from your
loaded list, keeping it within the name limit. Review the name and arrival, then
choose **Save plan** to create a separate record. The original is unchanged;
duplication does not reschedule, save or run anything automatically. Concurrent
name conflicts are still checked by the server and leave the draft available for
renaming. These plan usability improvements need no new schema or API endpoints.

Custom durations/radii are restored even if they are outside the main form's
preset choices. Plans have independent destination coordinates; editing/deleting a
saved location does not change a plan. Plan names are unique per user without case
distinction. Ownership, CSRF/origin checks, private read cache controls, revisions
and deletion confirmation follow the saved-location pattern. Private lists/forms
and outstanding requests are cleared or ignored when the account changes.

On a preserved running stack with the updated image and account tables installed,
back up PostgreSQL and install the separate additive plan table:

```sh
docker compose exec -T postgres pg_dump -U parksmart -d parksmart -Fc > parksmart-before-plans.dump
docker compose exec api python -m app.plans
curl http://localhost:8765/api/health
```

Health reports `databases.plans: ready` when the table exists. The setup is
idempotent. The saved-location table is not required for plans, and personal plans
are disabled in demo mode.

| Method | Endpoint | Purpose |
|---|---|---|
| GET / POST | `/api/plans` | List personal plans / create one |
| GET / PUT | `/api/plans/{id}` | View / update an owned plan |
| DELETE | `/api/plans/{id}?revision=1` | Delete at its current revision |

Create/update bodies contain `name`, `destination`, `lat`, `lon`, ISO `arrival`,
integer `duration` (1–1440 minutes), integer `radius` (100–5000 metres),
`preference` and `history_days` (7/30/90/365). Updates also require `revision`.
Arrival times without an offset are interpreted as Singapore time and stored at
minute precision. CRUD permits older/far-future plans; the normal search horizon
is enforced when running a search. No client owner IDs or stored quote fields are
accepted. See `/docs` for the full schema.

Run `node --test tests/plans_ui.test.cjs` for isolated workflow checks. To verify
real PostgreSQL operations using only a unique temporary schema:

```sh
docker compose cp scripts/verify_plans.py api:/tmp/verify_plans.py
docker compose exec -e PYTHONPATH=/app api python /tmp/verify_plans.py
```

## Car park management (FR-13)

Signed-in administrators can open **Car parks** from **Admin workspace**, or go
to `/admin/carparks`, with
links to tariff management and parking search. Search by ID/address, browse pages
of 25 records, and include inactive entries when needed. The editor supports
creating HDB car-park records, editing addresses, Singapore coordinates, type,
parking restrictions and the assigned active tariff. IDs are immutable.

Deactivate/reactivate actions require confirmation. Inactive entries disappear
from public parking search and suggestions, while their PostgreSQL records and
MongoDB history remain intact. The history API remains available for existing IDs.
New manual records show unknown availability until genuine readings exist.

Saving details protects the record from later reference imports. Deactivating an
untouched imported entry alone preserves its ability to receive reference updates
while keeping it inactive. Custom tariff assignments remain preserved. Stale
edits/status changes return 409; version checks also detect changes from reference
imports and the separate tariff-assignment screen.

Administrators can explicitly **Protect reference details** or **Allow reference
updates** on an existing car park. Allowing updates releases the protection flag;
it does not fetch data or restore old values immediately. The next matching
reference import may replace the address, coordinates, type and parking hours.
Tariff assignment, active status and history remain intact, including for inactive
records. A manually created ID with no matching imported record will not change.
Saving a detail edit always enables protection again.

Use the **Reference updates** filter to find protected or import-following records
alongside the existing address/ID search and inactive toggle. Protection changes
require confirmation and the loaded version, and are recorded as `edit` events
with before/after protection values in change history. Stale versions return 409;
a failed audit write rolls back the protection change. Unsaved field edits block
both protection and active-status actions. Save those fields first, or explicitly
choose **Discard unsaved field edits**; use **Reload records** for the latest
server version. This improvement uses the existing metadata and audit tables and
needs no additional migration.

The feature uses an additive `carpark_management` table. Existing searches and
imports continue to work before setup. On a preserved stack rebuilt with this
code, pause the collector, back up PostgreSQL and install the metadata table:

```sh
docker compose stop ingestor
docker compose exec -T postgres pg_dump -U parksmart -d parksmart -Fc > parksmart-before-carpark-management.dump
docker compose exec api python -m app.carparks
docker compose start ingestor
curl http://localhost:8765/api/health
```

All API/collector services must use the updated image before enabling this feature.
Health reports `databases.carpark_management: ready` after setup. Keep the backup
until the live flow is verified. The setup can be rerun without replacing records.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/admin/carparks?full=true` | List full management records, including inactive entries |
| POST | `/api/admin/carparks` | Create an active HDB car park |
| GET / PUT | `/api/admin/carparks/{id}` | View / update details with the loaded version |
| PATCH | `/api/admin/carparks/{id}/status` | Deactivate/reactivate with the loaded version |
| PATCH | `/api/admin/carparks/{id}/import-protection` | Set `protected` true/false with the loaded `version` |

All endpoints require administrator access; writes also require CSRF/origin checks.
The existing compact `GET /api/admin/carparks` and tariff-assignment endpoint remain
available for tariff management. FR-16 preserves administrator changes in its
separate transactional event table after explicit setup.

Run `node --test tests/carparks_ui.test.cjs` for isolated frontend workflow checks.
To verify real PostgreSQL behavior using only a unique temporary schema:

```sh
docker compose cp scripts/verify_carparks.py api:/tmp/verify_carparks.py
docker compose exec -e PYTHONPATH=/app api python /tmp/verify_carparks.py
```

## Tariff management (FR-14)

In live mode, sign in with an existing administrator account and choose **Tariffs**
in **Admin workspace**, or open `/admin/tariffs`. Ordinary users cannot read or change management
data. Every write requires a valid session, CSRF token and same-origin checks.

- Create, list, view and edit car tariff schedules, including standard/central peak
  rates, an optional overnight cap and an optional Sunday daytime exemption.
  Enter rates and caps as whole integer cents; zero is supported.
- Mark a tariff verified only with a nonempty source reference. Optional notes,
  verification time and the administrator's username are recorded. Saving explicitly
  reaffirms verification; clearing the verified checkbox clears its verifier/time.
- Archive unassigned schedules and restore them later. Archived schedules remain
  visible through **Include archived tariffs** but cannot be edited or assigned.
  Reassign all car parks before archiving a schedule. The `standard` schedule is
  protected because new reference imports depend on it.
- Assign active schedules to individual car parks. Imports preserve those custom
  assignments. Edits affect subsequent estimates for every assigned car park.
- Revision checks return 409 for outdated edits/archive operations; assignments
  require the expected current tariff ID. Reload data before retrying conflicts.

The tariff editor marks unsaved changes and offers **Discard unsaved changes**.
Choosing another schedule, **New tariff** or **Reload data** asks before replacing
a draft. Cancelling keeps the fields and sends no replacement request. Saving
successfully clears the draft marker; failed saves and revision conflicts retain
the fields. Review or copy your edits before confirming a conflict-recovery reload.

Save or discard tariff edits before archiving/restoring or submitting an
assignment. Discard restores the last loaded tariff (or the blank new-tariff
template) without writing to the server; it does not fetch newer server changes.
Edits made while tariff details are loading invalidate that late response.
The page requests the browser's standard leave-page warning for an unsaved draft,
subject to browser support and user-interaction rules. Drafts are not autosaved
or stored across page reloads. Existing server permissions and revision controls
remain authoritative; this increment needs no migration or API change.

The existing `rate_schedule.rules` JSONB stores the rules, archive status,
verification source/notes, verifier/time, revision and creation/update metadata.
Tariff rules need no additional schema; FR-16 now requires the additive audit
table for administrator writes (see setup above). Public registration always grants `user`.
The database owner can provision an existing administrator explicitly, after the
account setup/backup procedure above, using PostgreSQL:

```sql
UPDATE app_user SET role='admin' WHERE username='your_existing_username';
```

API endpoints (all administrator-only):

| Method | Endpoint | Purpose |
|---|---|---|
| GET / POST | `/api/admin/tariffs` | List schedules / create a schedule |
| GET / PUT | `/api/admin/tariffs/{id}` | View / update a schedule |
| PATCH | `/api/admin/tariffs/{id}/archive` | Archive or restore with its current revision |
| GET | `/api/admin/carparks` | List car parks and current tariff assignments |
| PUT | `/api/admin/carparks/{id}/tariff` | Assign an active tariff with the expected current ID |

See `/docs` for payloads and validation limits. Run `node --test
tests/tariffs_ui.test.cjs` for isolated frontend workflow tests. On an already
preserved, running Compose stack, verify actual PostgreSQL operations:

```sh
docker compose cp scripts/verify_tariffs.py api:/tmp/verify_tariffs.py
docker compose exec -e PYTHONPATH=/app api python /tmp/verify_tariffs.py
```

This smoke check creates and removes only a unique temporary PostgreSQL schema.
It exercises assignment, archive/restore, import preservation, price updates and
concurrent archive/assignment. It does not provision administrators or modify
application records. FR-16 records these administrator changes in a separate
transactional event table after the explicit setup above.

## Pricing and forecast limits

FR-04 cost estimates update when the arrival time or parking duration changes.
Expand **Cost breakdown** on a result to see the selected interval in Singapore
time, configured per-minute rates, standard/peak/free minutes, each daytime or
overnight charge, and any overnight-cap savings. Line items sum to the displayed
total. An overnight cap spans midnight and applies separately to each night.

`GET /api/carparks/{id}/cost?arrival=2026-10-23T12:00:00%2B08:00&duration=120`
returns the same detailed estimate as search, plus the car park ID and data mode.
Use an arrival between now and seven days ahead and a duration of 1–1440 minutes.
Unknown car parks return 404; invalid inputs or a stay outside permitted parking
hours return 422. Estimates charge from the selected minute, ignoring seconds.

**All imported carparks start with an unverified standard tariff assumption**: S$0.02/minute and a S$5 overnight cap (22:30–07:00). This is not a verified per-carpark quotation. Rates differ for central areas, special facilities and payment systems. Configure the appropriate rate record and assign it to the relevant carparks before using prices for real travel decisions. The `verified` field is never automatically set by an import.

Rate rules are JSON in `rate_schedule.rules`: `cents_per_minute`, `peak_cents_per_minute`, `central`, `night_cap_cents`, `free_sunday`, `verified`, `label`. Supported central peak hours are Monday–Saturday 07:00–17:00. Sunday exemptions are optional and must be enabled only for eligible sites. Grace periods, public holidays, daily caps and special tariffs are not implemented. Arrival minutes are charged starting at the selected minute. No prediction guarantees a space, and the baseline has not been accuracy-backtested.

Live history starts empty. The selected window does not imply that all its days are populated. To add an individual historical snapshot (official API coverage permitting):

```sh
docker compose exec api python -m app.ingest once --at 2026-09-13T18:00:00
```

Do not bulk-fetch history from the official API without rate limiting; to load the team's saved one-year snapshots, see **Load the one-year history** below. Existing installations may still have the former 90-day MongoDB TTL index. **Before starting an existing MongoDB volume**, follow the preservation and migration runbook in `docs/ARCHITECTURE.md`; the API refuses to start while an availability TTL index exists. TinyTimeMixer is explicitly deferred and is not required to run the application.

## Motorcycles, URA car parks and planning areas

The search form has a **Vehicle** choice (Car or Motorcycle). The API takes the same choice as `vehicle=C` or `vehicle=M` on `/api/search`, `/api/availability`, `/api/carparks/{id}/cost` and `/api/carparks/{id}/history` (default `C`). A motorcycle search lists only car parks with a motorcycle tariff, and uses motorcycle availability and history.

Cars keep their tariff in `carpark.rate_id`, which the tariff administration screens edit. Other vehicles are linked through the `carpark_tariff` junction table, keyed by car park and vehicle category, whose composite foreign key makes sure a linked tariff belongs to that vehicle category. Imported URA and HDB motorcycle tariffs use rule formats the administration screens cannot edit, so those screens list them as read-only and refuse changes (HTTP 409).

After `python -m app.schema apply` has reported `ready`, load the data in this order:

```sh
docker compose exec api python -m app.ingest backfill --vehicle motorcycle   # motorcycle history, then HDB tariffs
docker compose exec api python -m app.ingest ura                             # URA car parks and rates (needs URA_ACCESS_KEY)
docker compose exec api python -m app.ingest planning-areas                  # planning area of every car park
```

- **HDB tariffs** (`python -m app.ingest tariffs`, also run by the motorcycle backfill and by reference imports): installs HDB's published charges as verified tariffs. These are $0.60 per half-hour outside the Central Area; $1.20 per half-hour from 7am to 5pm Monday to Saturday at HDB's 16 listed Central Area car parks; and $0.65 per motorcycle lot per day or night session. Car parks still on the default `standard` tariff (or an HDB tariff) are moved to the matching HDB tariff. Any other assignment made by an administrator is kept, and protected car parks are skipped. Daily caps, grace periods and free-parking schemes are not modelled.
- **URA** needs a URA Data Service access key in `.env` (`URA_ACCESS_KEY=`; never commit it). The import reads URA's car park list and rates; car parks are stored as `URA-<code>`. Identical rates share one tariff, so there are far fewer tariffs than car parks. Coupon car parks are charged per started half-hour; electronic ones per minute. URA lists charging hours for each car park. For time outside those hours URA publishes no rate, so a stay that includes such time shows **price not published** instead of a total, and earns no cost points in the ranking (the same as the most expensive option). A rate URA lists as $0.00, such as Sunday daytime, is shown as free. Once the key is set, live polling also collects URA availability every cycle. A URA failure is logged and never stops HDB collection.
- **Planning areas** downloads URA's Master Plan 2019 planning area boundaries from data.gov.sg (or reads a GeoJSON file given as an argument). It then places every car park in the area that contains it. New car parks from later imports are placed automatically. Search results show the planning area.

URA availability has no backfill, so URA forecasts build up from live polling.

## Load the one-year history

The team's backfill is a folder of saved API snapshots (`raw/YYYY-MM-DD/HH/snapshot-*.json.gz`): 34,671 snapshots at 15-minute intervals from 15 Sep 2025 to 14 Sep 2026, about 870 MB. It is not in Git because of its size. Loading reads only these local files; it makes no API requests.

1. The API refuses to start while the legacy TTL index exists, so remove it first on an existing volume (see `docs/ARCHITECTURE.md`).
2. Tell Docker where the folder is by adding a line like this to `.env` in the project folder, then recreate the containers:

   ```sh
   RAW_DATA_DIR=C:\Users\USER\carpark-project\raw
   docker compose up -d --build
   ```

3. Load a single day first to check the setup, then the full year:

   ```sh
   docker compose exec api python -m app.ingest backfill /data/raw/2026-09-07
   docker compose exec api python -m app.ingest backfill
   ```

Every snapshot passes through the same validation as live polling, plus stale-sensor rejection (no update for over 30 minutes before the snapshot, which removes sensors that have been frozen since as early as 2018). Loading inserts only; it never overwrites a stored reading, and re-running skips readings already loaded. A test at the same scale loaded three weeks (1,995 files, 3.8 million readings) in about two minutes, so a full year should take roughly 30 to 40 minutes. Budget several GB of disk for MongoDB.

The backfill ends on 14 Sep 2026, so the default 30-day window will not include it. Choose the 90 or 365-day window to use it.

The backfill command rebuilds the hourly summaries when it finishes (skip with `--no-summaries`).

## Hourly summaries

Forecasts and the typical-day chart average stored hourly summaries rather than raw readings. With a year of history, averaging raw readings needed about two million documents per search and exceeded the 15-second query limit; summaries reduce that to about 52 documents per car park.

- **Live polling** refreshes the summaries for every hour it writes to, so new readings appear in forecasts straight away.
- **Existing databases** need a one-off build after updating to this version. `/api/health` reports `databases.summaries: build required` until then, and forecasts show no history:

  ```sh
  docker compose exec api python -m app.ingest summaries
  ```

  This reads all raw readings and takes a while on a full year (about 2.5 minutes per 6.6 million readings on a two-core test machine). It only writes to `hourly_summaries` and can be re-run at any time. Re-run it after deleting or editing raw readings by hand.

## Tests

```sh
uv run pytest -q
```

The suite covers tariff boundaries, timezones, data normalization, coordinate conversion, ranking, parking eligibility, forecasts, API validation and empty results. To test actual database persistence inside the running Compose application:

```sh
docker compose cp tests/integration_check.py api:/tmp/integration_check.py
docker compose exec -e PYTHONPATH=/app api python /tmp/integration_check.py
```

This creates and removes only uniquely named integration fixtures. See `docs/VERIFICATION.md` for the checks performed during implementation and `docs/PLAN.md` for scope and next steps.

To assess whether the live datasets are sufficient for a realistic demonstration, first follow the MongoDB volume-preservation procedure in `docs/ARCHITECTURE.md`. On a running, preserved stack, run the **read-only** NFR-04 audit:

```sh
docker compose cp scripts/audit_dataset.py api:/tmp/audit_dataset.py
docker compose exec -T -e PYTHONPATH=/app api python /tmp/audit_dataset.py > dataset-audit.json
```

The JSON records PostgreSQL car-park/rate counts, MongoDB document sizes and date span, car-lot readings and matched IDs for each 7/30/90/365-day window, observed/missing Singapore dates, five destination coverage checks, per-car-park day coverage for a nearby sample and a small read-only query demonstration. It also flags an active TTL index. Counts are not an atomic snapshot if ingestion continues. The official brief sets no minimum record count, so the report is evidence for review, **not an automatic pass**. Do not start an old MongoDB volume solely to run this audit before taking the offline backup.

Once the preserved live stack is running, check the six core parking functions through read-only API calls:

```sh
python -m scripts.verify_core_live --api-base http://localhost:8765 > core-live-check.json
```

This checks nearby search, a fresh availability reading, a cost estimate, nonempty history, a forecast with at least two sample days, and ranking across five destinations; it also checks all four history-window responses for one car park. `ALL SIX OBSERVED` is a functional smoke result, not evidence of forecast accuracy, complete historical coverage or the one-second p95 target. An `EVIDENCE GAPS` or `UNVERIFIED` result must be investigated before a live-demo claim.

To compare raw retrieval, hourly aggregation and final server-side aggregation on a preserved test copy or a migrated live database, run the read-only harness from a container with database access:

```sh
docker compose cp scripts/benchmark_history.py api:/tmp/benchmark_history.py
docker compose exec -e PYTHONPATH=/app api python /tmp/benchmark_history.py --api-base http://localhost:8000
```

It uses five warmups and 30 timed runs per case. The default Compose databases are not published to the host. No one-second performance target has been verified yet.

The [benchmark task tracker](docs/benchmarks/README.md) records the SQL aggregation
and PostgreSQL/MongoDB comparison work, dependencies and required evidence.
The current harness still compares raw-reading strategies; direct stored-summary
benchmarking and the broader comparison matrix remain pending.

## Project layout

```text
app/domain.py       Pricing, distance, forecasts and ranking
app/store.py        PostgreSQL / MongoDB and synthetic demo adapters
app/accounts.py     PostgreSQL accounts, password and session operations
app/ingest.py       Reference import, availability polling, backfill loading and summary rebuilds
app/history.py      History windows, raw reference pipelines and hourly summary pipelines
app/ura.py          URA Data Service client, car park/rate parsing and availability
app/areas.py        Planning area boundaries and car park placement
app/vehicle_tariffs.py  Vehicle tariff links and HDB's published tariffs
app/main.py         REST API and eligibility checks
app/static/         Browser interface
compose.yaml        Local two-database deployment
Dockerfile          Reproducible application image
uv.lock             Locked Python dependencies
```

## Sources

- [HDB Carpark Availability, data.gov.sg](https://data.gov.sg/datasets/d_ca933a644e55d34fe21f28b8052fac63/view), live endpoint `https://api.data.gov.sg/v1/transport/carpark-availability`.
- [HDB Carpark Information, data.gov.sg](https://data.gov.sg/datasets/d_23f946fa557947f93a8043bbef41dd09/view).
- [HDB Short-Term Parking](https://www.hdb.gov.sg/parking/other-parking-matters/shortterm-parking).
- [URA Parking Coupons](https://www.ura.gov.sg/car-parks/short-term-parking/parking-coupons/).
- [HDB Short-Term Parking Charges](https://www.hdb.gov.sg/parking/other-parking-matters/shortterm-parking/shortterm-parking-charges).
- [URA Data Service](https://eservice.ura.gov.sg/maps/api/) (car park details, rates and availability).
- [Master Plan 2019 Planning Area Boundary (No Sea), data.gov.sg](https://data.gov.sg/datasets/d_4765db0e87b9c86336792efe8a1f7a66/view).
- [Singapore Open Data Licence](https://data.gov.sg/open-data-licence).

Public data remains attributed to its source. Synthetic demo data is generated locally and is kept separate from the live databases.
