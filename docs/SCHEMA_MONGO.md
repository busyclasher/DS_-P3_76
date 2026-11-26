# MongoDB document dictionary

Database name: `MONGO_DATABASE`, default `parksmart`. There are six ordinary
collections. The current application has **no MongoDB schema validators**: required
fields below describe application writers/readers, not server-side enforcement.
Setup creates collections and indexes, not documents or synthetic production data.

Examples use MongoDB Extended JSON for BSON dates/ObjectIds. They are illustrative,
not captured observations. All dates represent UTC instants; weekday/hour grouping
uses `Asia/Singapore`. SQL and MongoDB do not enforce cross-database references.

## availability_readings — raw observations

| Field | BSON type | Presence and meaning |
|---|---|---|
| `_id` | ObjectId | Automatically generated identity. |
| `carpark_id` | String | Required; logical SQL `carpark.id`, not a foreign key. |
| `lot_type` | String | Required; `C` (car) or `M` (motorcycle: HDB lot type `Y` and URA motorcycle lots). Heavy-vehicle lots are not stored. |
| `timestamp` | Date | Required sensor update time, not ingestion arrival time. |
| `available`, `total` | Integer | Required; normalisation requires `total > 0` and `0 <= available <= total`. |
| `source` | String | Official ingestion writes `data.gov.sg` (HDB) or `ura`; legacy/test records can omit it. |

```json
{"_id":{"$oid":"690300000000000000000001"},"carpark_id":"A1","lot_type":"C","timestamp":{"$date":"2026-10-30T02:15:00Z"},"available":40,"total":100,"source":"data.gov.sg"}
```

Indexes: unique `(carpark_id ASC, lot_type ASC, timestamp DESC)` and `_id_`. Every
reading query filters on car park and lot type, so the unique index serves all of them,
including the latest-reading lookup (one `DISTINCT_SCAN`). A non-unique
`(carpark_id ASC, timestamp DESC)` index and a `location: 2dsphere` index were declared
from 4 to 8 November 2026; no query used them and no reading has a `location` field.
`check` reports an index as retired only when its historical default name, ordered
keys and effective options match the recognised definition. `apply` or `migrate`
drops only that exact definition. Custom names and partial, sparse, hidden or
collated variants are preserved as extra indexes. Any TTL still blocks setup.
Search uses SQL coordinates; there is no MongoDB proximity search.

Live polling upserts by the compound identity and refreshes affected summaries.
An upsert can replace values at an existing timestamp. An unchanged availability
value at a new timestamp still creates another observation. The unique index
prevents duplicate identities; it does not implement change-only recording or
immutable history.
Local backfill inserts new observations and skips existing identities without
overwriting them. Normalisation rejects readings over 30 minutes older than the
feed snapshot and timestamps more than five minutes in the future.

The PostgreSQL `carpark_capacity` table holds a current reference snapshot. It does
not replace or rewrite these historical `total` values. Capacity synchronisation
may fail after observations have been saved; retry/reconciliation repairs SQL
without deleting the MongoDB records.

**Retention:** no TTL index is desired. The old 90-day `timestamp` TTL must be
migrated separately after preservation/restore checks. Neither setup nor normal
startup removes it. Normal startup refuses any availability TTL index. Raw history
remains the source of truth; 365-day queries do not prove 365 days of coverage.

## hourly_summaries — derived hourly history

| Field | BSON type | Presence and meaning |
|---|---|---|
| `_id` | ObjectId | Generated when a summary is inserted. |
| `carpark_id` | String | Required logical car-park ID. |
| `hour_start` | Date | Required beginning of the Singapore hour. |
| `day` | Date | Required Singapore midnight, represented as a UTC instant. |
| `weekday`, `hour` | Integer | ISO weekday 1–7 and Singapore hour 0–23. The HTTP history API instead accepts weekday 0–6. |
| `fraction` | Double | Average `available / total` of valid observations in that hour, between 0 and 1. |
| `readings` | Integer (int32/int64) | Count of valid raw observations contributing to the hour. |

```json
{"carpark_id":"A1","hour_start":{"$date":"2026-10-30T02:00:00Z"},"day":{"$date":"2026-10-29T16:00:00Z"},"weekday":5,"hour":10,"fraction":0.4,"readings":4}
```

Indexes: unique `(carpark_id, hour_start)` and non-unique
`(carpark_id, weekday, hour, hour_start)`, all ascending, plus `_id_`.
Aggregation recomputes full affected hours and `$merge`s by car park/hour. Searches
average matching dates equally. Summary queries exclude the first partial hour of
the selected history window; they select by `hour_start`.

These are derived summary documents alongside retained raw observations, not
hourly buckets replacing the raw collection. There is no guaranteed twelvefold
reduction in total storage. The hourly fraction is an observation average, not a
duration-weighted average of change events.

`python -m app.ingest summaries` explicitly rebuilds from raw observations. Current
rebuilds merge matching rows; they do not remove obsolete summaries whose raw rows
were separately deleted. There is no automatic TTL or rebuild during schema setup.

## hourly_summaries_motorcycle — derived hourly motorcycle history

Same fields, indexes, pipelines and rebuild rules as `hourly_summaries`, built from
`lot_type: "M"` readings. `hourly_summaries` keeps car readings only, so existing car
forecasts are unchanged. `python -m app.ingest summaries --vehicle motorcycle`
rebuilds it alone.

## ingestion_status — latest collector checkpoint

| Field | BSON type | Presence and meaning |
|---|---|---|
| `_id` | String | Fixed `live_collector`; one checkpoint document. |
| `last_attempt` | Date | Written when an attempt starts. |
| `last_finished`, `last_success` | Date | Optional until the relevant outcome occurs. |
| `last_result` | String | `running`, `success` or `failed`. |
| `consecutive_failures` | Integer | Optional initially; incremented on failure, reset to zero on success. |
| `accepted_rows`, `rejected_rows` | Integer | Last successful attempt's counts, optional before success. |
| `latest_observation` | Date | Latest sensor timestamp from the last successful write. |

```json
{"_id":"live_collector","last_attempt":{"$date":"2026-10-30T02:15:10Z"},"last_result":"running"}
```

Index: `_id_` only. Best-effort `$set` updates retain previous success fields while
an attempt runs/fails. Last successful counts must not be labelled as the current
failed attempt's counts. Checkpoints do not replace observation history.

## ingestion_attempts — individual live polls

| Field | BSON type | Presence and meaning |
|---|---|---|
| `_id` | ObjectId | Created at attempt start; newest 25 are read by descending `_id`. |
| `started_at` | Date | Initial write. |
| `result` | String | Initial `running`, terminal `success` or `failed`. |
| `finished_at` | Date | Present in terminal metadata. |
| `duration_ms` | Integer | Non-negative elapsed duration at completion. |
| `failure_stage` | String or null | `fetch`, `normalize`, `write`, or null on success. |
| `validated_rows` | Integer or null | Null if normalisation did not complete; otherwise row count. |
| `accepted_rows` | Integer or null | Null on failure: the write may have partially succeeded. |
| `rejected_rows` | Integer or null | Null if normalisation did not complete. |
| `latest_observation` | Date | Added for success. |

```json
{"_id":{"$oid":"690300000000000000000002"},"started_at":{"$date":"2026-10-30T02:15:10Z"},"finished_at":{"$date":"2026-10-30T02:15:12Z"},"result":"failed","duration_ms":2000,"failure_stage":"write","validated_rows":2000,"accepted_rows":null,"rejected_rows":3}
```

Index: `_id_` only. A running document can contain only `_id`, `started_at` and
`result`. Metadata writes are best effort, so crashes can leave running records
and failures can leave gaps. No raw payloads, credentials or exception strings are
stored. The latest-25 UI limit is **not a retention policy**; no automatic deletion.

## ingestion_jobs — administrative CLI jobs

| Field | BSON type | Presence and meaning |
|---|---|---|
| `_id` | ObjectId | Job identity; newest 25 read by descending `_id`. |
| `kind` | String | Administrative job type, including `backfill`, `reference`, `reference_auto`, `summaries`, `ura`, `planning_areas` and `tariffs`. |
| `started_at` | Date | Initial metadata. |
| `result` | String | `running`, `success`, `failed`, `completed_with_gaps`. |
| `stage` | String or null | Initial null, then `load_files`, `read_reference`, `write_reference` or `summaries`. |
| `counts_complete` | Boolean | False while running/on failure; true after successful completion. |
| `finished_at`, `duration_ms` | Date, integer | Added on terminal outcome; duration is non-negative. |
| `summaries_skipped` | Boolean | Optional backfill flag. |
| `inserted`, `duplicates`, `rejected`, `unreadable_files` | Integer | Optional non-negative backfill counters. |
| `files_processed`, `files_total` | Integer | Optional backfill progress. |
| `carparks_processed`, `carparks_total` | Integer | Optional summary rebuild progress. |
| `reference_rows` | Integer | Optional input row count from reference import, not a count of changed SQL rows. |

```json
{"_id":{"$oid":"690300000000000000000003"},"kind":"backfill","started_at":{"$date":"2026-10-30T02:00:00Z"},"result":"running","stage":"load_files","counts_complete":false,"files_processed":500,"files_total":1000,"inserted":80000,"duplicates":10000,"rejected":200,"unreadable_files":0,"summaries_skipped":false}
```

Index: `_id_` only. Counters may lag progress or be absent; missing is not zero.
`completed_with_gaps` means a completed job skipped unreadable files. It does not
assert full historical coverage. These metadata upserts are independent of live
collector checkpoints. No automatic expiry, raw payload storage or job-control
API is introduced.

## forecast_log — forecasts searches made (optional)

Created by `python -m app.schema apply`. A database without it is still `ready`: the
schema check only warns, the API starts, and searches are not logged until setup
creates it (`/api/health` reports `forecast_log: setup required`).

| Field | Type | Meaning |
|---|---|---|
| `carpark_id` | string | HDB car park number |
| `lot_type` | string | `C` or `M` |
| `target_time` | date (UTC) | The arrival the forecast was for |
| `history_days` | int | History window used: 7, 30, 90 or 365 |
| `issued_at` | date (UTC) | When the search was made |
| `horizon_minutes` | int | `target_time − issued_at`, at least 0 |
| `method` | string | `weekday-hour average` or `latest-reading fallback` |
| `available` | int | Forecast free lots |
| `fraction` | double | Forecast free share of capacity, 0 to 1 |
| `sample_days` | int | Dates behind the weekday-and-hour average |

Indexes: unique `(carpark_id, lot_type, target_time, history_days)` — a search after the
first leaves the first forecast in place (`$setOnInsert`) — and `(target_time)` for
scoring. Writes happen after the search response is sent and never fail a search.
`GET /api/admin/forecast-accuracy?days=7` joins each forecast whose target has passed to
the first reading within ten minutes after it (`$lookup` with `$expr` comparisons, served
by the readings' unique index) and groups the errors by method and horizon with `$group`.
Nothing is deleted automatically.
