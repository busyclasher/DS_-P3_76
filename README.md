# ParkSmart SG

A working parking decision-support baseline for Singapore: destination search, current availability, estimated cost, historical patterns, arrival-time estimates and adjustable ranking.

**To install and use the application, start with the [user manual](USER_MANUAL.md).** This README is the full technical reference.

The schema contains **18 business tables plus one migration-history table in
PostgreSQL (19 total), and six MongoDB collections** plus an optional forecast log. See the
[schema/setup guide](docs/SCHEMA.md), [editable ERD](docs/schema.mmd),
[SVG diagram](docs/schema.svg), [SQL dictionary](docs/SCHEMA_SQL.md) and
[MongoDB dictionary](docs/SCHEMA_MONGO.md).

`python -m app.schema check` inspects without writes. `apply` creates fresh or
missing compatible objects; `migrate --dry-run` previews a recognised historical
upgrade, and `migrate` applies it. `export-sql` prints fresh PostgreSQL setup SQL.
Existing feature-specific setup commands remain available. Each group member
must migrate their own local databases after pulling; Git does not synchronise
stored data. The [verification record](docs/SCHEMA_VERIFICATION.md) separates
executed checks from pending checks.

## Relational tariff storage

- Current capacity and favourite membership tables are installed, with database
  checks, foreign keys and owner-scoped favourite storage helpers.
- Official reference imports populate nullable source codes, unique per operator.
  Existing car-park IDs, historical observations and custom assignments remain.
- Typed tariff tables are the sole pricing source. Metadata-only JSONB preserves
  annotations; the read-only serializer reconstructs unchanged API JSON. Existing
  live cost/search routes calculate quotes through managed PostgreSQL pricing.
  Demo mode retains the Python estimator for synthetic tariffs.
- Favourite car parks can now be saved, listed, removed and reused in search by
  signed-in users. Both vehicle categories use the `carpark_tariff` junction,
  with one assignment per park/category. See the
  [integration hand-off](docs/SCHEMA_HANDOFF.md).
- MongoDB keeps timestamp-based observations and derived summaries. New
  timestamps can contain unchanged values; summaries do not replace raw history.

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
all their saved locations/plans and installed favourites through PostgreSQL
foreign-key cascades.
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

## Favourite car parks

In live mode, signed-in users can select **Save favourite** on a search result,
or **Remove favourite** to undo it. Open **Favourites** in the header to view saved
car parks, filter by address or ID, and browse ten records per page. Each entry
includes its car-park ID, so shared addresses remain distinguishable.
**Find parking nearby** uses that entry's current coordinates and ID with the
current vehicle, arrival and preferences; it does not guarantee the favourite
itself will be eligible or ranked first. Inactive car parks remain saved and are
labelled unavailable in search, with search reuse disabled; they can be removed.

Favourites store membership and creation time only, independently of saved
locations and plans. Prices, forecasts and coordinates are not persisted in the
membership. The list reads current reference details. Repeated saves keep one
membership and its original creation time; repeated removal is harmless. Account
or car-park deletion cascades through memberships. Sign-out/account changes clear
the private browser state and invalidate previous requests. Failed refreshes label
retained data; session expiry clears it when a request returns 401. Browser state
is not synchronised automatically across tabs; reload the list for current state.

| Endpoint | Behaviour |
| --- | --- |
| `GET /api/favourites` | Current user's memberships with address, coordinates and active status, newest first with an ID tie-break. |
| `POST /api/favourites` | Accepts only `{ "carpark_id": "A1" }`; idempotently saves and returns the membership (HTTP 200). |
| `DELETE /api/favourites/{id}` | Removes only the current user's membership; returns HTTP 204 even when already absent. |

All endpoints require sign-in and return private/no-store responses, including
errors. Writes use the existing CSRF and origin checks. Missing car parks return
404; a concurrent removal preventing addition returns 409. Missing setup returns
503 with operator guidance. No schema is installed by these routes: the existing
`favourite` table must be present through the documented schema procedure.
Demo mode has no account favourites. Live persistence and visual browser checks
for this API/UI increment remain pending; automated tests use controlled doubles
unless isolated database URLs are explicitly configured.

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

Change history rechecks administrator access every 60 seconds while visible,
on returning to the tab and on restoring a cached page. Successful same-account
checks preserve displayed events, expanded details, pagination and entered
filters; use **Apply filters / refresh** to fetch events. Confirmed expiry or
administrator denial clears events, filter values and pagination. A detected
administrator-account change also clears that state before loading the first
unfiltered page. Temporary failures retain and label earlier results. Return-time
checks supersede pending page requests; late results/errors cannot restore an
older view. An interrupted page request is replaced using the last successfully
applied filters and page, preserving any unsubmitted filter edits.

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

Monitoring also refreshes on returning to the tab and restoring a cached page,
revalidating administrator access first. These return-time checks supersede
pending requests, so late responses cannot replace current diagnostics or restore
cleared data. Confirmed access loss and detected administrator-account changes
clear all prior diagnostics, attempt/job tables and the checked timestamp.
Temporary same-account failures retain labelled results. Neither this refresh
behaviour nor the dashboard starts or cancels ingestion jobs.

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

## Administrator insights

`GET /api/admin/insights` (administrators only) reports, for one weekday and hour,
the typical share of free lots in every planning area and region and across
Singapore, ranked from busiest to quietest, plus how many car parks use each tariff.
MongoDB averages each car park's hourly summaries for that weekday and hour (the
pipeline search uses for forecasts); PostgreSQL joins those averages to planning
areas and lot counts and aggregates them with `GROUP BY ROLLUP`, `FILTER`,
`HAVING` and a `rank()` window. A car park counts only when its average comes from
at least two dates and its lot count is known; areas need at least `min_carparks`
such car parks (default 3).

```sh
curl -b cookies.txt 'http://localhost:8765/api/admin/insights?arrival=2026-11-29T20:00:00%2B08:00&history_days=30&vehicle=C'
```

Parameters: `arrival` (default: the current hour), `history_days` (7, 30, 90 or
365), `vehicle` (`C` or `M`) and `min_carparks` (1 to 50). The response is
private and never cached.

## Forecast log and accuracy

Each live search records the forecasts it returned in the MongoDB `forecast_log`
collection, after the response is sent; the first forecast for a car park, lot type,
arrival and history window is kept. `GET /api/admin/forecast-accuracy?days=7`
(administrators only) compares every logged forecast whose arrival has passed with
the first reading up to ten minutes after it, using a `$lookup` served by the
readings' unique index, and reports the mean absolute error, bias and RMSE in lots
and in percentage points of capacity per method and horizon. `forecast_log` is
optional: `python -m app.schema apply` creates it, and until then the schema check
only warns, the API still starts and nothing is logged. On 66.9 million synthetic
readings, scoring 2,000 forecasts took 156 ms with no collection scan.

## Run PostgreSQL + MongoDB + live ingestion

Requires Docker Desktop/Engine with Compose. **For an existing MongoDB volume, preserve and migrate the legacy 90-day TTL index first** as described in `docs/ARCHITECTURE.md`. Starting the updated Compose stack disables TTL monitoring locally, and the API refuses to run until the old index is removed. For a fresh volume, start Docker and run:

```sh
docker compose up -d postgres mongo
docker compose build api ingestor
docker compose run --rm --no-deps api python -m app.schema check
docker compose run --rm --no-deps api python -m app.schema apply
docker compose run --rm --no-deps api python -m app.schema check
docker compose up -d api ingestor
docker compose exec api python -m app.ingest reference-auto
docker compose exec api python -m app.ingest once
```

Open http://localhost:8765. Live mode uses a separate port from the demo. The app binds only to localhost. Databases are isolated on the Compose network and use named persistent volumes; they are not published to the host. The included credentials are local-development defaults. `docker compose down` stops the services without deleting stored data.

The combined setup includes accounts, saved locations/plans, management, audit,
capacity, favourite and authoritative tariff tables. A fresh database's first `check` reports missing objects (exit 1);
blocked/unavailable results require investigation. For upgrades, verify a backup
restore and follow the [rollout procedure](docs/SCHEMA.md#existing-database-rollout)
before running `migrate --dry-run` and `migrate`. Stop API/ingestion writers and
rebuild both images with `docker compose build api ingestor` so neither service
uses stale setup code. Each member runs these steps for their own local installation. The older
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

The ingestor polls availability every 300 seconds by default with exponential backoff, retaining old readings during upstream outages. `DATA_GOV_API_KEY` is optional; place it in `.env` to request higher API rate limits. Never commit `.env`.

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
- PostgreSQL reference tables: `operator`, `vehicle_category`, `rate_schedule`, `carpark`, plus the unified `carpark_tariff` assignment junction, `planning_area`, `carpark_area`, `carpark_capacity` and three authoritative typed pricing tables. Car search reads car parks, operators and car tariffs through the `carpark_search` view. Reference imports preserve custom rate assignments.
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

**Any Singapore place (OneMap).** With `ONEMAP_EMAIL` and `ONEMAP_PASSWORD` set
(a free OneMap account, server-side only), a destination that matches no preset,
car park ID, address or coordinates is looked up with OneMap's search API, and
suggestions add OneMap places (`kind: "place"`) after the local matches when there
are fewer than five and the text has at least four characters. Search near a place
reports `"source": "OneMap"` in its destination. The behaviour follows the contract
in `docs/PLAN.md`: without credentials the rules above apply unchanged; no matches
gives 404 "No places found" with the typed text; a rejected or expired token is
refreshed once on the server and then the lookup stops; rate limiting gives 503
"temporarily busy" with no retry loop; timeouts, provider errors and unusable
responses give 503 and coordinates are never guessed; results outside Singapore are
dropped. An exact name match, then a name starting with the typed text, outranks
OneMap's own order. Results are cached for ten minutes per query. Tokens and
credentials are never logged or sent to the browser.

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
factors when calculating its score. The **Order results** control determines
whether that score or the selected priority determines the first result.

The browser defaults to **Priority first**:

- **Best balance** orders by weighted score.
- **Lowest cost** orders by estimated total, with known free prices first and
  unknown prices last.
- **Shortest distance** orders by straight-line metres from the destination.
- **Availability** orders by estimated available-capacity fraction at arrival,
  with unknown estimates last. This uses the forecast fraction, not the number
  of lots or a probability of finding a space.

Choose **Recommended score** to order by the existing weighted score for any
priority. Both modes include all eligible options. Changing priority or ordering
runs a fresh search and announces the applied order. Failed/invalid requests
report that the new order was not applied; older responses cannot replace it.
The first-result badge follows the applied ordering: Top match for score,
Lowest known cost, Nearest option or Highest estimated availability. If every
cost or arrival estimate is unknown, its badge says Price unknown or Estimate
unavailable rather than claiming a priority winner. Known zero values stay distinct.
The ordering selection is a current browser control and is not stored in saved
plans; rerunning a plan uses the current ordering control.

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
two decimals and may differ slightly from the total because of rounding.
Recommended-score ties use shorter distance, then car park ID. Priority-first
ties use weighted score, then shorter distance (where relevant), then car park ID.
Scores compare this
search's options; they are not probabilities or guarantees. The existing tariff
and forecast caveats still apply. Current-reading refreshes do not recalculate
ranking; run a new search or change priority to recalculate it.

`GET /api/search` adds `ranking_evidence` to each result: `preference`, `weights`,
normalized `factors`, unrounded `points`, `cost_scale`, `distance_scale_m`,
`availability_missing`, `cost_missing`, `ordering`, `primary_sort` and `tie_break`.
The optional `ordering=recommended|priority` parameter defaults to `recommended`
for existing API clients; the browser explicitly sends its selected mode. The
response also includes top-level `ordering`. Score calculation is unchanged and
sorting introduces no additional database reads or schema changes.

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

Car-park management rechecks administrator access every 60 seconds while visible,
on returning to the tab and on restoring a cached page. Confirmed session expiry
or administrator denial clears the identity, catalogue, editor fields, tariff
choices and filters, then hides the workspace. Older responses cannot restore
the previous state. Signing in again or switching administrator accounts loads
a clean editor; unsaved drafts are discarded after confirmed access loss.
Temporary service failures preserve drafts and label retained data. Write 403
responses recheck identity, so a CSRF error alone does not discard an authorised
administrator's draft. Clearing the page does not undo accepted server writes.
Editing or discarding the displayed fields also invalidates pending detail reads.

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

The tariff page rechecks administrator access every 60 seconds while visible,
when returning to the tab and when restoring a cached page. Confirmed session
expiry or administrator denial clears the identity, schedules, draft fields and
assignment choices, hides the workspace and ignores responses from the previous
access state. Returning after signing in reloads a clean workspace; switching
administrator accounts also clears the previous draft. Unsaved edits are lost
after confirmed access loss. Temporary service failures retain drafts and label
previously loaded data. A rejected write triggers an access check so a CSRF error
alone does not discard an authorised administrator's draft. Clearing the browser
workspace does not undo an already accepted server write.

`rate_schedule.metadata` stores archive status, verification source/notes,
verifier/time, revision and creation/update metadata. The shared transactional
writer stores prices in the three typed tables; `tariff_rules(id)` reconstructs API JSON.
FR-16 also requires the audit table for administrator writes (see setup above). Public registration always grants `user`.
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

The fallback `standard` record is an **unverified assumption** of S$0.02/minute and a S$5 overnight cap (22:30–07:00). HDB tariff imports provide published standard/Central Area car rates and motorcycle sessions; URA imports provide scheduled bands. Existing custom assignments are preserved. Review each tariff's verification metadata and coverage rather than treating every imported car park as having the fallback rate.

Typed PostgreSQL rows are authoritative for minute rates, motorcycle sessions and ordered URA bands. Metadata-only JSONB preserves annotations; `tariff_rules(id)` reconstructs the unchanged API JSON. Central peak hours are Monday–Saturday 07:00–17:00. Sunday exemptions must be enabled only for eligible sites. A missing band produces an unknown price; a covered free band produces zero. Grace periods, a public-holiday calendar and general daily caps remain unimplemented. Arrival minutes are charged starting at the selected minute. See the [pricing contract](docs/SCHEMA.md#relational-tariffs-and-api-json); no prediction guarantees a space.

Live history starts empty. The selected window does not imply that all its days are populated. To add an individual historical snapshot (official API coverage permitting):

```sh
docker compose exec api python -m app.ingest once --at 2026-09-13T18:00:00
```

Do not bulk-fetch history from the official API without rate limiting; to load the team's saved one-year snapshots, see **Load the one-year history** below. Existing installations may still have the former 90-day MongoDB TTL index. **Before starting an existing MongoDB volume**, follow the preservation and migration runbook in `docs/ARCHITECTURE.md`; the API refuses to start while an availability TTL index exists. TinyTimeMixer is explicitly deferred and is not required to run the application.

## Motorcycles, URA car parks and planning areas

The search form has a **Vehicle** choice (Car or Motorcycle). The API takes the same choice as `vehicle=C` or `vehicle=M` on `/api/search`, `/api/availability`, `/api/carparks/{id}/cost` and `/api/carparks/{id}/history` (default `C`). A motorcycle search lists only car parks with a motorcycle tariff, and uses motorcycle availability and history.

Cars and motorcycles use `carpark_tariff`, keyed by car park and vehicle category, whose composite foreign key requires a category-matching tariff. Administration remains car-only. Imported tariffs retain their editing restrictions (HTTP 409); an unchanged imported assignment or an absent assignment can survive a car-park metadata edit. The editor omits unchanged assignments. Explicit null cannot remove an existing link.

After fresh `apply` or an existing-database `migrate`, and a subsequent `check`,
have reported `ready`, load the data in this order:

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

**Without the archive.** data.gov.sg serves the snapshot for any past time, so the
same folder can be rebuilt from the API: `python -m scripts.fetch_history --start
2025-09-15T00:00 --end 2026-11-28T00:00 --out raw --workers 4` saves one snapshot
per 15 minutes in the layout above (about 31 KB each, 42,000 for that period,
about 1.5 hours with --workers 8), skips files it already has, and backs off on rate limits. Load it with
the same `backfill` command. Set `DATA_GOV_API_KEY` for higher rate limits.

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
node --test tests/*.test.cjs
```

For actual renderer checks, use the pinned Playwright suite:

```sh
npm ci
npx playwright install chromium
npm run test:browser
```

It runs headless Chromium at desktop/mobile sizes against a localhost-only demo
server, with fresh browser contexts. Search uses actual synthetic demo APIs;
private workflows use explicitly labelled response fixtures and do not establish
real persistence or authentication. It does not control open Chrome tabs.
See [headless browser and isolated database checks](docs/BROWSER_TESTING.md) for
scope, reports, screenshots and the separate disposable PostgreSQL/MongoDB setup.
With explicit isolated-test URLs configured, `uv run python -m
scripts.verify_isolated_databases` runs the database-enabled suite and existing
feature smoke scripts; it refuses to proceed when services are unavailable.
`npm run test:browser:real` runs the real-session suite: the application against
disposable databases with real accounts, cookies, CSRF tokens and role changes
(21 scenarios; setup in [BROWSER_TESTING.md](docs/BROWSER_TESTING.md#real-session-suite-fr-09fr-16)).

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

The JSON records PostgreSQL car-park/rate counts, MongoDB document sizes and date span, car-lot readings and matched IDs for each 7/30/90/365-day window, observed/missing Singapore dates, five destination coverage checks, per-car-park day coverage for a nearby sample and a small read-only query demonstration. It also flags an active TTL index. Counts are not an atomic snapshot if ingestion continues. The official brief sets no minimum record count, so the report is evidence for review, **not an automatic pass**. Do not start an old MongoDB volume solely to run this audit before taking the offline backup. The audit of the team's local live data on 26 November is in [docs/evidence](docs/evidence/README.md): 3.5 million readings, but only about 15 days with collection, so forecasts there rarely have the two matching dates they need. The history from 15 September 2025 was then rebuilt from data.gov.sg and loaded on 27 November ([B-02](docs/benchmarks/results-real/B-02-history-load.md)): 91.8 million readings, so forecasts now have a year of matching dates.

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

It uses five warmups and 30 timed runs per case, and also times the stored-summary strategy the application uses. The default Compose databases are not published to the host. The one-second target is checked in **Benchmarks** below (B-13).

## Benchmarks

Live `/api/search` and `/api/carparks/{id}/cost` use the existing managed
`tariff_quote` function through `LiveStore.costs`. Search quotes all eligible
nearby candidates in one SQL statement, using car or motorcycle assignments.
Response fields, caps, breakdowns, verification labels and unknown amounts are
preserved. Missing assignments or unavailable pricing return a service error;
there is no Python-price fallback. Existing schema migration/setup must already
be complete; requests do not install pricing objects. The route integration has
automated coverage. On 9 November, on live data, it returned the same 1,086 quotes
as the Python-priced API (30 searches, cars and motorcycles, three stays), and its
latency was measured in B-13 and B-14. A browser check remains pending.

The INF2003 database query map links each Task D CRUD operation to PostgreSQL
and MongoDB code and before-and-after results. It also covers the brief's
examples of queries, views and integrity constraints, with a measured comparison
of the same query in both engines for the team demonstration.
[Database query coverage](docs/QUERY_COVERAGE.md)

The table below records the benchmark work and its linked evidence at the recorded
benchmark revisions. It is not a claim that this schema release has completed all
progress-report features. The current schema adds checked view/index setup,
capacities, favourite storage, source codes and authoritative typed tariffs. Live SQL-pricing
integration and favourites routes/UI are implemented, and the explicit relational
cutover unifies vehicle assignments. B-13 and B-14 were rerun with SQL route pricing on
9 November and again after the cutover on 19 November, with the previous code as a
same-day control; the other benchmarks do not involve pricing. Those timings do not
measure the new favourites workflow.

The SQL aggregation work (A tasks) and the PostgreSQL/MongoDB performance comparison (B tasks). The [evidence index](docs/benchmarks/README.md) links every result file; the [findings](docs/benchmarks/FINDINGS.md) explain the results and the [environment](docs/benchmarks/ENVIRONMENT.md) records the machine and memory budget.

```sh
pip install -r scripts/bench/requirements.txt
python -m scripts.bench.run_all --arrival 11:00                       # every benchmark at every size (about 3 hours)
python -m scripts.bench.run_all --sizes 1M --harness-size 1M          # quick check
python -m scripts.bench.run_all --source real --raw-dir <raw folder>  # import a snapshot folder, then run on real readings
BENCH_RESULTS=docs/benchmarks/results-real BENCH_CHARTS=docs/benchmarks/charts-real \
  python -m scripts.bench.run_all --source real --arrival 11:00       # the real run of 28 November, into its own folders
```

The benchmarks run in their own containers (`python -m scripts.bench.infra up`, ports 55432 and 57017) and never touch the application's databases.

**Status:** `TODO` · `IN PROGRESS` · `DONE` · `BLOCKED`

| ID | Task | What to do (done when) | Needs | Status |
|---|---|---|---|---|
| A-01 | SQL view for search and cost | One view joining `carpark`, `operator`, active `carpark_management` and `rate_schedule`, used by search. Added to the schema setup (`app/schema.py` and its contract) so `python -m app.schema apply` creates it on every database. Done as `carpark_search` (car parks with operator and car tariff), kept through main's motorcycle and planning-area changes. Car search reads the view; motorcycle search reads the same columns from the `carpark_tariff` junction, because URA motorcycle-only car parks have no car tariff. Management and planning areas are joined at query time, so the view depends only on the core tables created before it and never on optional ones. Contract regenerated on PostgreSQL 16, all tests pass with real databases. On live data the store's query matches main's direct join row for row (2,272 car parks, 208 with motorcycle tariffs), and a server running main's code returns the same search results as this branch in 20 of 20 cases (five presets, cars and motorcycles, 30 and 365 days). Rechecked on 5 Nov after main's query optimisations: still 20 of 20, with main's bounding box applied to the view. Rechecked on 7 Nov after merging main into the schema release, on the migrated local stack: identical rows and 20 of 20 again. Rechecked on 8 Nov after the latest reading went back to one query and the two unused reading indexes were retired: identical rows and 20 of 20. Rechecked on 19 Nov after the relational tariff cutover, on the migrated local stack: the store's query matches the direct junction join row for row (2,272 car parks, 208 with motorcycle tariffs); old code cannot run on the new schema, so the API comparison against the previous code was made on a restored copy on 17 Nov (1,147 requests identical, `docs/VERIFICATION.md`). [Parity, 19 Nov](docs/benchmarks/results/A-01-search-parity.json), [parity with the API comparison, 8 Nov](docs/benchmarks/results/A-01-search-parity-20261108.json) | Team review, as it changes shared search and setup code | `DONE` |
| A-02 | Aggregate query | A `GROUP BY` and `HAVING` query, for example tariff usage by verification status. Result saved. Done as two queries on the `carpark_search` view. Tariff usage by car park type, tariff and verification, `HAVING count(*) >= 10` (keeps 5 groups covering 2,254 of 2,273 car parks, removes 5 groups of 19) with `FILTER` counts. Car parks per region and planning area with `GROUP BY ROLLUP` subtotals and `HAVING` (28 of the 32 planning areas that have HDB car parks are kept, 4 small ones removed, region totals always kept). Since main's HDB tariffs arrived every car park is on a verified tariff, 16 of them on the Central Area tariff. [Tariff usage](docs/benchmarks/results/A-02-carpark-mix.csv), [planning areas](docs/benchmarks/results/A-02-planning-areas.csv) | None | `DONE` |
| A-03 | Occupancy by weekday and hour in SQL | Same output as the MongoDB hourly summaries, on the same car parks and window. Results match. Done: two-level `GROUP BY` with equal day weighting; identical keys and sample-day counts against MongoDB raw readings and summaries, largest difference 6.7e-16. [Parity](docs/benchmarks/results/A-03-occupancy-parity.json) | B-03 | `DONE` |
| A-04 | Latest reading per car park in SQL | Two versions, `DISTINCT ON` and `ROW_NUMBER()`. Both match the MongoDB result. Done, plus a third version (`LATERAL ... LIMIT 1`); all three match MongoDB for 1, 20 and 29 car parks. [Parity](docs/benchmarks/results/A-04-latest-parity.json) | B-03 | `DONE` |
| A-05 | Nearby search in SQL | Bounding box on the indexed `(lat, lon)` columns. Same car parks as the current Python filter for the five presets. Done: identical car parks for all 5 presets at 500 m, 1.5 km and 5 km; the bounding box reaches the `carpark_coordinates` index through the view, and from 4 to 16 November the planner combined it with `carpark_rate_id_idx`, which the relational tariff cutover removed with `carpark.rate_id`. [Parity](docs/benchmarks/results/A-05-nearby-parity.json) | None | `DONE` |
| A-06 | Cost estimate as a SQL function | Expand the stay per minute with `generate_series`, classify normal, peak and night minutes, cap each night with `GROUP BY` and `LEAST`, then sum. Matches the Python estimator on 1,000 random stays. If the app calls it, add it to the schema setup like A-01. Done as `bench.estimate_cost_cents`, now covering every tariff kind the app has: HDB minute rates, motorcycle sessions (`count(DISTINCT ...)` over sessions) and URA time bands (electronic charged pro rata and summed exactly over an `lcm` aggregate, coupon charged per started block over each stretch found with a gaps-and-islands window query, and NULL when a minute has no published rate). 0 mismatches over 3,548 stays, including HDB's real tariffs and 436 unknown-cost stays; five deliberate faults each cause between 34 and 542 mismatches, so the check catches errors. The recorded benchmark function stays in `bench`; this schema release separately provides managed relational SQL pricing. Live route integration was pending at that benchmark revision and is now implemented: on 9 November the SQL-priced routes returned the same 1,086 quotes as the Python-priced live API (30 searches, cars and motorcycles, three stays). Measured on the local stack (7 Nov, repeated on 8 Nov on the latest code): that pricing (`quote_carparks`) gives the same quote as the Python estimator for all 1,203 car parks in the preset searches (cars and motorcycles, three stays); per search of cars it takes 15 to 40 ms against 6 to 26 ms in Python for 2- and 3-hour stays, and 23 to 55 ms against 33 to 96 ms for a 10-hour overnight stay. Rerun on 19 Nov after the relational tariff cutover: all 1,203 quotes identical again; SQL pricing per car search takes 17 to 50 ms for 2- and 3-hour stays and 27 to 65 ms overnight, 8 to 29 per cent more than on 8 Nov (median 21 per cent), because each quote now also checks that its tariff is complete (Python unchanged). [Parity](docs/benchmarks/results/A-06-cost-parity.json), [managed pricing, 19 Nov](docs/benchmarks/results/A-06-managed-pricing.json), [managed pricing, 8 Nov](docs/benchmarks/results/A-06-managed-pricing-20261108.json) | None | `DONE` |
| A-07 | Hourly occupancy materialized view | PostgreSQL materialized view, refreshed with `REFRESH MATERIALIZED VIEW CONCURRENTLY`. Matches the MongoDB summaries. Done as `bench.hourly_occupancy`: identical to MongoDB `hourly_summaries` row for row (254,069 rows at 1M, largest difference 1.1e-16). [Parity and timings](docs/benchmarks/results/A-07-matview-parity.json) | B-03 | `DONE` |
| B-01 | Run the latest `main` locally | Back up both databases, drop the old 90-day expiry index, stop the app and collector, rebuild **both** images (`docker compose build api ingestor`), run `python -m app.schema check`, `apply` (from the schema release on, `migrate --dry-run` and `migrate` for an existing database), `check`, restart, then `python -m app.ingest summaries`. `/api/health` reports everything ready. Redone on 5 Nov after main's query optimisations: backups restore-checked, schema check found exactly the 4 indexes the optimisations added, `apply` and the recheck report `ready` with no warnings, both summaries rebuilt, and health is ready for every component. Redone on 7 Nov for the schema release: backups restore-checked, `check` blocked as expected (22 missing objects, `carpark` without `source_code`), `migrate --dry-run` recognised the 13-table schema, `migrate` took 2 s, the recheck reports `ready` with no warnings, every count is unchanged, and the first poll filled the new capacity table. Redone on 8 Nov for the bulk capacity write, the retired reading indexes and the single-query latest reading: both images rebuilt, `check` reported the two indexes as retired, `apply` dropped them, every count unchanged, the first poll took about 0.5 s from fetch to stored (1.5 s before) and health is ready. [Evidence](docs/benchmarks/results/B-01-local-setup.md) | None | `DONE` |
| B-02 | Load the full year | Load the one-year archive with `python -m app.ingest backfill` and rebuild the summaries. Counts recorded. Done on 27 November without the archive: 41,667 snapshots from 15 September 2025 to 27 November 2026 downloaded from data.gov.sg (`scripts/fetch_history.py`, 1.1 GB, not in Git) and loaded through the backfill's validation, 87,907,669 readings inserted and 2,700,655 rejected. The local stack holds 91.8 million readings from 2,098 car parks with rebuilt summaries. [Evidence](docs/benchmarks/results-real/B-02-history-load.md) | B-01 | `DONE` |
| B-03 | Mirror readings into PostgreSQL | Same readings at 1M, 5M, 20M and full size in a separate `bench` PostgreSQL schema and a separate MongoDB database. Row counts match. Done with **synthetic** readings shaped like the real data (real HDB car parks and capacities, every 15 minutes for 365 days), and on 27 November with the **real** readings of B-02: the full size is 79,309,386 car-lot readings of the same 1,909 car parks over 14.5 months, identical in both databases ([real datasets](docs/benchmarks/results-real/datasets.jsonl)). The real loader reads the archive in time order (about 23 minutes for the full size; one car park at a time it would have taken about 11 hours). Full size is 66,891,360 readings, identical in both databases (row counts, checksums, and the same first and last timestamp read back from each). Building MongoDB's indexes on the full year takes 105 s; from 4 to 8 Nov, with two more indexes declared on readings, it took 553 s. [Datasets](docs/benchmarks/results/datasets.jsonl) | B-02 | `DONE` |
| B-04 | Fair configuration | Give both databases the same memory budget (PostgreSQL `shared_buffers` and `work_mem`, MongoDB cache size). Settings and machine specs written down before any timing. Done: same container (4 CPUs, 3 GB) and the same 1 GB cache for both; every run reads the settings back from the servers into its manifest. Equal settings are not equal total memory, because `work_mem` (and twice it for hashes) applies per operation and per worker and MongoDB has its own 100 MB per-stage limits; the environment note says so and the plans record any spill to disk. [Environment](docs/benchmarks/ENVIRONMENT.md) | B-01 | `DONE` |
| B-05 | Re-run `benchmark_history.py` | Run it against hourly summaries on the full year, with `--api-base`. Results saved. Done at 5M, the largest size the harness can finish (it requires 30 runs of every strategy and a 60 s limit per MongoDB aggregation; at 20M and above its raw strategies exceed that). Added the missing summary strategy, checked by the harness's own parity test. Rerun after main's query optimisations, whose raw forecast pipeline grouped every reading before filtering and exceeded the harness's 60 s limit; it was restored to filter first (identical results). 70 car parks over 365 days: raw 10.2 s, hourly 8.1 s, final 3.6 s, summaries 109 ms (94 times faster than raw); API search 95th percentile at most 149 ms. [Results](docs/benchmarks/results/B-05-benchmark-history.json) | B-02 | `DONE` |
| B-06 | History retrieval | SQL against MongoDB, every size, with and without index. Done. With an index, history stays flat as data grows 66 times: 1 car park over 30 days takes 5 ms in PostgreSQL and 9 ms in MongoDB at full size. Over 365 days MongoDB slows to 3.0 s at full size while PostgreSQL stays at 49 ms (explained in the findings). [Results](docs/benchmarks/results/B-06-history.csv), [chart](docs/benchmarks/charts/B-06-history-scaling.png) | B-03, B-04 | `DONE` |
| B-07 | Weekday and hour aggregation | SQL `GROUP BY`, SQL materialized view, MongoDB raw and MongoDB summaries, every size. Done. Full size, 20 car parks over a year: PostgreSQL `GROUP BY` 427 ms, materialized view 135 ms, MongoDB raw pipeline 43 s, MongoDB summaries 252 ms, all four identical, and no operation spilled to disk in either engine. Keeping them current: the materialized view builds in 109 s, the app's MongoDB summary rebuild takes 34 minutes (40 on 5 Nov and 23 before main's 4 November changes). [Results](docs/benchmarks/results/B-07-aggregation.csv), [build costs](docs/benchmarks/results/B-07-precompute.csv), [charts](docs/benchmarks/charts/B-07-aggregation.png) | A-03, A-07, B-04 | `DONE` |
| B-08 | Latest reading per car park | SQL (both versions) against MongoDB, every size. Done. Latest reading for 70 car parks at full size: MongoDB pipeline 1.0 ms, PostgreSQL `LATERAL` 2.1 ms, `DISTINCT ON` and `ROW_NUMBER()` 2.8 s (their sort spills 80 MB to disk). The app's method is that pipeline again since 8 Nov (`LiveStore.latest`, timed directly: 1.0 ms); the one `find_one` per car park it used from 4 to 8 Nov returns the same readings in 29.7 ms, 30 times slower. With the index forced off, `LATERAL` becomes the slowest (89 s for 20 car parks). [Results](docs/benchmarks/results/B-08-latest.csv), [chart](docs/benchmarks/charts/B-08-latest.png) | A-04, B-04 | `DONE` |
| B-09 | Nearby search | Python filter against SQL with and without the index. Done. Real 2,273 HDB car parks: the app's two paths take 3.8 ms (destination by name: Python filter over all rows) and 1.7 ms (by coordinates: SQL box, then Python distance); SQL alone 1.7 ms. On a 100 times copy (227,300 rows): 240 ms, 17 ms and 10 ms. [Results](docs/benchmarks/results/B-09-nearby.csv) | A-05 | `DONE` |
| B-10 | Write speed | Bulk inserts of 2,000-reading batches and a 1M load in both databases, with and without indexes. Rows per second. Done. One poll of 2,000 readings with the unique key: PostgreSQL `COPY` 295,421 rows/s, MongoDB `insert_many` 120,337 rows/s; on the collector's upsert path PostgreSQL 44,524 and MongoDB 31,944 rows/s. Loading 1M readings: PostgreSQL 1.7 s, MongoDB 6.0 s. Since the schema release each write also synchronises current capacities into PostgreSQL. With a read and an upsert per car park (7 Nov) that took 1.67 s per collector poll and 2.79 s per backfill batch, about 2.6 hours over the year's archive. Since 8 Nov it is one read and one multi-row upsert per call: 68 ms per poll (whole write 214 ms instead of 1.8 s) and 1.0 s per batch, about an hour over the archive, most of it the read-back of each car park's latest reading from MongoDB. [Results](docs/benchmarks/results/B-10-writes.csv), [chart](docs/benchmarks/charts/B-10-writes.png), [capacity sync](docs/benchmarks/results/B-10-capacity-sync.csv) | B-03, B-04 | `DONE` |
| B-11 | Storage size | Table plus index size against collection plus index size, every size. Done. On disk per reading, including indexes: PostgreSQL 83.7 bytes, MongoDB 51.1 bytes thanks to compression, the same at every size. Full size: 5.3 GB against 3.3 GB. From 4 to 8 Nov two more indexes on readings raised MongoDB to 63.6 bytes (4.1 GB); they served no query and were retired on 8 Nov. [Results](docs/benchmarks/results/B-11-storage.csv), [chart](docs/benchmarks/charts/B-11-storage.png) | B-03 | `DONE` |
| B-12 | Time-series storage options | BRIN against B-tree index on time in PostgreSQL, and a native time-series collection against a normal collection in MongoDB. Speed and storage. Done. Full size: BRIN on time is 0.125 MB against 458 MB for a B-tree and nearly as fast (24 against 20 ms for one day across all car parks). MongoDB's native time-series collection takes 106 MB against 3.3 GB and is faster per car park (6.9 against 11.1 ms), but slower for all-car-park time slices (354 against 151 ms with a timestamp index). [Results](docs/benchmarks/results/B-12-timeseries.csv), [structures](docs/benchmarks/results/B-12-structures.csv), [chart](docs/benchmarks/charts/B-12-timeseries.png) | B-03, B-04 | `DONE` |
| B-13 | API latency | `/api/search` and the history chart at 30, 90 and 365 days. Is the 95th percentile under one second? Done. Full size, rerun on 19 Nov after the relational tariff cutover (`--arrival 11:00`): search medians are 74 to 130 ms and the 95th percentile is at most 146 ms across five destinations and three windows (up to 104 car parks per search), the history chart at most 14 ms, so the one-second target is met. A control run of the previous code (main at `79dbbb7`) on the same data that morning gave medians of 64 to 113 ms: the cutover adds 8 to 19 ms (12 to 22 per cent) per search, from the completeness check each quote now runs. On 9 Nov the 95th percentile was at most 283 ms on the code of that day. SQL pricing adds 18 to 52 ms to a search median against a Python-priced control run the same evening. On the 8 Nov code, with the single-query latest reading back, search medians were 5 to 30 ms lower than on 5 Nov (30-day window, same car parks), close to their 31 Oct speed. [Results](docs/benchmarks/results/B-13-api.csv), [control before the cutover](docs/benchmarks/results/B-13-api-before-cutover.csv), [control with Python pricing](docs/benchmarks/results/B-13-api-python-pricing.csv), [chart](docs/benchmarks/charts/B-13-api.png) | B-02 | `DONE` |
| B-14 | Concurrent users | 1, 5, 10 and 20 users on `/api/search`, idle and while the collector is inserting. Requests per second and 95th percentile. Done. Rerun on 19 Nov after the relational tariff cutover: throughput still levels off at about 27 requests per second (27.2 at 20 users idle, against 27.7 for the previous code on the same data that morning), and 20 users stay under one second at the 95th percentile (0.91 s idle and 0.95 s while writing, against 0.88 and 0.91 s); a single user gets 9.7 requests per second against 11.4, the per-search cost of the completeness check. With search priced in SQL (9 Nov), throughput levels off at about 27 requests per second from 10 users, against about 20 with Python pricing in a control run the same evening (18 that morning, 16 on 5 Nov, 21 on 31 Oct; one application process), because the pricing work moved into PostgreSQL. Latency then grows with the queue, but 20 users now stay under one second at the 95th percentile (0.95 s, against 1.31 s with Python pricing). Writing at 60 times the collector's rate made little difference; 0 errors. [Results](docs/benchmarks/results/B-14-concurrency.csv), [control before the cutover](docs/benchmarks/results/B-14-concurrency-before-cutover.csv), [control with Python pricing](docs/benchmarks/results/B-14-concurrency-python-pricing.csv), [chart](docs/benchmarks/charts/B-14-concurrency.png) | B-13 | `DONE` |
| B-15 | Findings | Latency against data size charts, and for each benchmark which database wins, by how much, why (query plan evidence) and when to choose which. Written in `docs/benchmarks/FINDINGS.md`. Done: [findings](docs/benchmarks/FINDINGS.md) with a when-to-choose-which summary, a result table and conclusion for every benchmark, the explanation for MongoDB's per-car-park slowdown backed by query plans, and caveats. Nine [charts](docs/benchmarks/charts) from `python -m scripts.bench.charts`. Rewritten from the 9 November rerun on the 8 November code, with a section for each code change measured. Main's query optimisations (5 Nov): the per-car-park latest reading 28 times slower, search medians 24 to 39 ms higher, throughput down from 21 to 16 requests per second, the bounding box speeding coordinate searches 2 to 15 times, and two extra indexes adding 0.8 GB and 460 s of index build. The schema release (7 Nov): migration in 2 s with every count unchanged, identical search, SQL pricing with the same quotes as Python, and a capacity sync costing 1.7 s per poll. The 8 Nov changes: latest reading 30 times faster again, search 5 to 30 ms faster and 18 requests per second, MongoDB back to 51 bytes per reading and a 105 s index build, and the capacity sync 25 times faster per poll. The plans show one kind of spill to disk, PostgreSQL's sort for `DISTINCT ON` and `ROW_NUMBER()` in B-08. On 28 November a section was added comparing the real-data run with the synthetic one: every winner holds; raw reads are slower, because real car parks report at their own times, so 20 car parks' readings for a year sit on 6.5 times as many table pages (PostgreSQL's raw profile 9.4 s against 427 ms, the summaries and materialized view barely change); and 20 concurrent users reach 1.31 s at the 95th percentile (21 requests per second) while a single search stays under 177 ms. [Evidence index](docs/benchmarks/README.md) | All B tasks | `DONE` |
| B-16 | One-command rerun | One script that runs every benchmark and regenerates all CSVs and charts, so anyone can reproduce the results. Done: `python -m scripts.bench.run_all` starts the databases, loads every size and runs every benchmark in order, rewriting all results. It also runs the A parity checks before any timing, writes a [run manifest](docs/benchmarks/results/manifest.json) (commit, machine, memory settings read back from the servers, datasets, IDs, windows and indexes), keeps every timed run in [results/timings](docs/benchmarks/results/timings), takes application schema inventories [before](docs/benchmarks/results/inventory-before.json) and [after](docs/benchmarks/results/inventory-after.json) (both environments unchanged), redraws the charts and rewrites the results table below with `python -m scripts.bench.summary`. The 9 November run on the 8 November code completed in one go in 174 minutes ([run log](docs/benchmarks/results/B-16-run-log.json)); B-13 and B-14 were then repeated with a daytime arrival. `--arrival HH:MM` fixes that arrival for runs at any hour. Since the schema release the setup step runs `python -m app.schema migrate` instead of `apply`, so benchmark databases set up earlier are upgraded rather than blocked, and the suite also runs B-10's capacity-sync test. `--source real --raw-dir <folder>` runs the same suite on the real archive, tested on a sample of real readings; `--sizes`, `--skip-app` and `--harness-size` give partial runs. The real-data run started on 27 November and took 3.7 hours of steps; the laptop slept during B-07 at full size, and the remaining steps were run the next morning on the same loaded data, B-07 from the start ([run log](docs/benchmarks/results-real/B-16-run-log.json)). `BENCH_RESULTS` and `BENCH_CHARTS` send a run's results and charts to other folders, so the real run keeps its own. | All B tasks | `DONE` |

Benchmark copies (A-03, A-04, A-07 and every B task) live only in the `bench` schema and the separate MongoDB database. Never add or drop indexes on the app's own tables or collections, and run `python -m app.schema check` after benchmark work to confirm the app schema is untouched.

Every B task uses the same machine, data and memory budget, checks both databases return the same result before timing, does 5 warm-up runs and 30 timed runs, and records the median and 95th percentile. Save the query plans (`EXPLAIN ANALYZE` and `executionStats`) and the raw CSV in `docs/benchmarks/results/`.

Headline results, generated from the result CSVs by `python -m scripts.bench.summary --readme`:

| Date | Task | Database | Data size | Index | Median | p95 | Notes |
|---|---|---|---|---|---|---|---|
| 19 Nov 2026 | A-06 | PostgreSQL | 109 car parks | - | 48.7 ms | 51.4 ms | Managed SQL pricing for one search: Tampines Central, weekday 08:30, 2 h; Python estimator 16.6 ms; 1,203 quotes identical |
| 19 Nov 2026 | A-06 | PostgreSQL | 109 car parks | - | 65.3 ms | 70.4 ms | Managed SQL pricing for one search: Tampines Central, weekday 21:00, 10 h (overnight); Python estimator 97.0 ms; 1,203 quotes identical |
| 9 Nov 2026 | B-05 | MongoDB | 5M | yes | 108.8 ms | 142.1 ms | Summaries, 70 car parks, 365-day forecast; raw strategy 10.2 s |
| 9 Nov 2026 | B-06 | PostgreSQL | 66.9M | yes | 49.0 ms | 59.4 ms | History, 1 car park, 365 days |
| 9 Nov 2026 | B-06 | MongoDB | 66.9M | yes | 3.0 s | 3.4 s | History, 1 car park, 365 days |
| 9 Nov 2026 | B-07 | PostgreSQL | 66.9M | yes | 427.2 ms | 569.4 ms | Weekday and hour profile, 20 car parks, 365 days: GROUP BY on raw readings |
| 9 Nov 2026 | B-07 | PostgreSQL | 66.9M | yes | 135.5 ms | 216.7 ms | Weekday and hour profile, 20 car parks, 365 days: materialized view |
| 9 Nov 2026 | B-07 | MongoDB | 66.9M | yes | 42.8 s | 42.8 s | Weekday and hour profile, 20 car parks, 365 days: pipeline on raw readings |
| 9 Nov 2026 | B-07 | MongoDB | 66.9M | yes | 251.9 ms | 302.8 ms | Weekday and hour profile, 20 car parks, 365 days: pipeline on hourly summaries |
| 9 Nov 2026 | B-08 | PostgreSQL | 66.9M | yes | 2.8 s | 2.8 s | Latest reading, 70 car parks: distinct_on |
| 9 Nov 2026 | B-08 | PostgreSQL | 66.9M | yes | 2.1 ms | 3.1 ms | Latest reading, 70 car parks: lateral |
| 9 Nov 2026 | B-08 | MongoDB | 66.9M | yes | 1.0 ms | 1.1 ms | Latest reading, 70 car parks: LiveStore.latest (current app) |
| 9 Nov 2026 | B-08 | MongoDB | 66.9M | yes | 29.7 ms | 44.9 ms | Latest reading, 70 car parks: find_one per car park (app, 4 to 8 Nov) |
| 9 Nov 2026 | B-09 | PostgreSQL | 2,273 car parks | not used | 3.8 ms | 7.2 ms | Nearby search, 1.5 km: Python filter over all rows (app, destination by name) |
| 9 Nov 2026 | B-09 | PostgreSQL | 2,273 car parks | yes | 1.6 ms | 2.9 ms | Nearby search, 1.5 km: SQL box, then Python distance (app, destination by coordinates) |
| 9 Nov 2026 | B-09 | PostgreSQL | 2,273 car parks | yes | 1.7 ms | 2.9 ms | Nearby search, 1.5 km: SQL box and Haversine |
| 9 Nov 2026 | B-09 | PostgreSQL | 227,300 car parks | not used | 239.8 ms | 284.8 ms | Nearby search, 1.5 km: Python filter over all rows (app, destination by name) |
| 9 Nov 2026 | B-09 | PostgreSQL | 227,300 car parks | yes | 17.2 ms | 22.4 ms | Nearby search, 1.5 km: SQL box, then Python distance (app, destination by coordinates) |
| 9 Nov 2026 | B-09 | PostgreSQL | 227,300 car parks | yes | 10.2 ms | 17.1 ms | Nearby search, 1.5 km: SQL box and Haversine |
| 9 Nov 2026 | B-10 | PostgreSQL | 2,000 per batch | yes | 25.8 ms | 30.8 ms | executemany INSERT: 77,489 rows/s |
| 9 Nov 2026 | B-10 | PostgreSQL | 2,000 per batch | yes | 6.8 ms | 10.0 ms | COPY: 295,421 rows/s |
| 9 Nov 2026 | B-10 | PostgreSQL | 2,000 per batch | yes | 44.9 ms | 55.7 ms | INSERT ... ON CONFLICT DO UPDATE (upsert): 44,524 rows/s |
| 9 Nov 2026 | B-10 | MongoDB | 2,000 per batch | yes | 16.6 ms | 27.9 ms | insert_many: 120,337 rows/s |
| 9 Nov 2026 | B-10 | MongoDB | 2,000 per batch | yes | 62.6 ms | 80.5 ms | bulk_write UpdateOne upserts (collector path): 31,944 rows/s |
| 9 Nov 2026 | B-10 | Both | 2,203 per call | all app indexes | 67.6 ms | 81.7 ms | Capacity sync in a collector poll; whole call 214.0 ms, MongoDB upsert 65.5 ms |
| 9 Nov 2026 | B-10 | Both | 19,827 per call | all app indexes | 1.0 s | 1.2 s | Capacity sync in a backfill batch; whole call 1.2 s, MongoDB insert_many 147.2 ms |
| 9 Nov 2026 | B-11 | Both | 66.9M | yes | - | - | Storage: PostgreSQL 83.7 bytes per reading (5342.0 MB), MongoDB 51.1 (3262.2 MB) |
| 9 Nov 2026 | B-12 | PostgreSQL | 66.9M | yes | 19.7 ms | 30.9 ms | All car parks, one day: B-tree on ts |
| 9 Nov 2026 | B-12 | PostgreSQL | 66.9M | yes | 24.3 ms | 26.8 ms | All car parks, one day: BRIN on ts |
| 9 Nov 2026 | B-12 | MongoDB | 66.9M | yes | 151.4 ms | 201.2 ms | All car parks, one day: normal collection + timestamp index |
| 9 Nov 2026 | B-12 | MongoDB | 66.9M | yes | 353.6 ms | 369.7 ms | All car parks, one day: native time-series collection |
| 19 Nov 2026 | B-13 | Both | 66.9M | yes | 130.4 ms | 146.2 ms | Slowest search (Tampines Central, 365 days); one-second target met |
| 19 Nov 2026 | B-14 | Both | 66.9M | yes | 728.1 ms | 905.2 ms | 20 users, idle: 27.2 requests/s, 0 errors |
| 19 Nov 2026 | B-14 | Both | 66.9M | yes | 731.6 ms | 945.5 ms | 20 users, while writing: 26.6 requests/s, 0 errors |

The same table for the real readings of 27 and 28 November (full size 79.3M), from `BENCH_RESULTS=docs/benchmarks/results-real python -m scripts.bench.summary`; `--readme` replaces only the first table:

| Date | Task | Database | Data size | Index | Median | p95 | Notes |
|---|---|---|---|---|---|---|---|
| 27 Nov 2026 | B-05 | MongoDB | 5M | yes | 101.7 ms | 146.4 ms | Summaries, 70 car parks, 365-day forecast; raw strategy 10.7 s |
| 27 Nov 2026 | B-06 | PostgreSQL | 79.3M | yes | 56.5 ms | 69.2 ms | History, 1 car park, 365 days |
| 27 Nov 2026 | B-06 | MongoDB | 79.3M | yes | 2.9 s | 3.6 s | History, 1 car park, 365 days |
| 27 Nov 2026 | B-07 | PostgreSQL | 79.3M | yes | 9.4 s | 14.0 s | Weekday and hour profile, 20 car parks, 365 days: GROUP BY on raw readings |
| 27 Nov 2026 | B-07 | PostgreSQL | 79.3M | yes | 176.9 ms | 230.6 ms | Weekday and hour profile, 20 car parks, 365 days: materialized view |
| 27 Nov 2026 | B-07 | MongoDB | 79.3M | yes | 95.6 s | 95.6 s | Weekday and hour profile, 20 car parks, 365 days: pipeline on raw readings |
| 27 Nov 2026 | B-07 | MongoDB | 79.3M | yes | 285.4 ms | 326.0 ms | Weekday and hour profile, 20 car parks, 365 days: pipeline on hourly summaries |
| 27 Nov 2026 | B-08 | PostgreSQL | 79.3M | yes | 18.5 s | 19.7 s | Latest reading, 70 car parks: distinct_on |
| 27 Nov 2026 | B-08 | PostgreSQL | 79.3M | yes | 2.3 ms | 3.7 ms | Latest reading, 70 car parks: lateral |
| 27 Nov 2026 | B-08 | MongoDB | 79.3M | yes | 1.2 ms | 1.9 ms | Latest reading, 70 car parks: LiveStore.latest (current app) |
| 27 Nov 2026 | B-08 | MongoDB | 79.3M | yes | 36.9 ms | 53.9 ms | Latest reading, 70 car parks: find_one per car park (app, 4 to 8 Nov) |
| 27 Nov 2026 | B-09 | PostgreSQL | 2,273 car parks | not used | 7.7 ms | 11.2 ms | Nearby search, 1.5 km: Python filter over all rows (app, destination by name) |
| 27 Nov 2026 | B-09 | PostgreSQL | 2,273 car parks | yes | 2.5 ms | 3.5 ms | Nearby search, 1.5 km: SQL box, then Python distance (app, destination by coordinates) |
| 27 Nov 2026 | B-09 | PostgreSQL | 2,273 car parks | yes | 1.9 ms | 5.0 ms | Nearby search, 1.5 km: SQL box and Haversine |
| 27 Nov 2026 | B-09 | PostgreSQL | 227,300 car parks | not used | 275.1 ms | 281.5 ms | Nearby search, 1.5 km: Python filter over all rows (app, destination by name) |
| 27 Nov 2026 | B-09 | PostgreSQL | 227,300 car parks | yes | 19.4 ms | 27.8 ms | Nearby search, 1.5 km: SQL box, then Python distance (app, destination by coordinates) |
| 27 Nov 2026 | B-09 | PostgreSQL | 227,300 car parks | yes | 12.1 ms | 20.3 ms | Nearby search, 1.5 km: SQL box and Haversine |
| 27 Nov 2026 | B-10 | PostgreSQL | 2,000 per batch | yes | 36.0 ms | 48.8 ms | executemany INSERT: 55,494 rows/s |
| 27 Nov 2026 | B-10 | PostgreSQL | 2,000 per batch | yes | 6.5 ms | 12.4 ms | COPY: 307,220 rows/s |
| 27 Nov 2026 | B-10 | PostgreSQL | 2,000 per batch | yes | 57.0 ms | 72.9 ms | INSERT ... ON CONFLICT DO UPDATE (upsert): 35,057 rows/s |
| 27 Nov 2026 | B-10 | MongoDB | 2,000 per batch | yes | 15.4 ms | 26.3 ms | insert_many: 129,786 rows/s |
| 27 Nov 2026 | B-10 | MongoDB | 2,000 per batch | yes | 70.1 ms | 95.9 ms | bulk_write UpdateOne upserts (collector path): 28,523 rows/s |
| 28 Nov 2026 | B-10 | Both | 2,203 per call | all app indexes | 74.9 ms | 87.4 ms | Capacity sync in a collector poll; whole call 245.6 ms, MongoDB upsert 71.3 ms |
| 28 Nov 2026 | B-10 | Both | 19,827 per call | all app indexes | 1.1 s | 1.2 s | Capacity sync in a backfill batch; whole call 1.3 s, MongoDB insert_many 157.4 ms |
| 27 Nov 2026 | B-11 | Both | 79.3M | yes | - | - | Storage: PostgreSQL 83.7 bytes per reading (6333.7 MB), MongoDB 54.9 (4149.1 MB) |
| 27 Nov 2026 | B-12 | PostgreSQL | 79.3M | yes | 19.9 ms | 29.6 ms | All car parks, one day: B-tree on ts |
| 27 Nov 2026 | B-12 | PostgreSQL | 79.3M | yes | 26.4 ms | 37.0 ms | All car parks, one day: BRIN on ts |
| 27 Nov 2026 | B-12 | MongoDB | 79.3M | yes | 175.4 ms | 191.5 ms | All car parks, one day: normal collection + timestamp index |
| 27 Nov 2026 | B-12 | MongoDB | 79.3M | yes | 445.0 ms | 505.1 ms | All car parks, one day: native time-series collection |
| 28 Nov 2026 | B-13 | Both | 79.3M | yes | 169.0 ms | 176.9 ms | Slowest search (Tampines Central, 365 days); one-second target met |
| 28 Nov 2026 | B-14 | Both | 79.3M | yes | 927.2 ms | 1.3 s | 20 users, idle: 20.7 requests/s, 0 errors |
| 28 Nov 2026 | B-14 | Both | 79.3M | yes | 928.4 ms | 1.3 s | 20 users, while writing: 20.4 requests/s, 0 errors |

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
scripts/bench/      PostgreSQL vs MongoDB benchmark suite; run_all.py reruns every benchmark
docs/benchmarks/    Benchmark findings, environment, evidence index, results and charts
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
