# Benchmarks

Evidence for the **cost, ranking and occupancy aggregations** and **performance benchmarking** work. Task IDs are benchmark work items, not application FR identifiers. The [findings](FINDINGS.md) explain the results; the [environment](ENVIRONMENT.md) records the machine and the memory budget.

Results come from synthetic readings shaped like the real data (real HDB car parks and capacities, one reading every 15 minutes for a year) at 1M, 5M, 20M and 66.9M readings, and, since 28 November, from the real readings at 1M, 5M, 20M and 79.3M (15 September 2025 to 27 November 2026, rebuilt from data.gov.sg for B-02). The real run's files are in [results-real](results-real) and [charts-real](charts-real), with the same names as the synthetic ones; the [findings](FINDINGS.md) compare the two. The application checks A-01 and B-01, and A-06's comparison of the schema release's SQL pricing with the Python estimator, ran on the real local stack. Every benchmark copy lives in a separate `bench` PostgreSQL schema and a separate MongoDB database; the application's own tables, collections and indexes are never changed, and the inventories below show it.

**Status:** `TODO` · `IN PROGRESS` · `DONE` · `BLOCKED`

The 16 November relational tariff cutover has
[separate synthetic smoke results](results/schema-cutover-20261116/README.md) and
[schema verification](../SCHEMA_VERIFICATION.md). After it merged, the benchmarks it
affects were rerun on 19 November: A-01 and A-06 on the migrated local stack, and B-13
and B-14 at full size with the previous code (main at `79dbbb7`) as a same-day control
on the same data. The other benchmarks do not touch tariffs and keep their 9 November
results. Earlier A-01 and A-06 files are kept under dated names.

## Tasks and evidence

| ID | Task | Status | Evidence |
|---|---|---|---|
| A-01 | SQL view for search and cost | `DONE` | [query parity on live data after the cutover (19 Nov)](results/A-01-search-parity.json), [query and API parity against main's code (8 Nov)](results/A-01-search-parity-20261108.json), view in [`app/store.py`](../../app/store.py), [schema note](../SCHEMA.md) |
| A-02 | Aggregate query with `GROUP BY` and `HAVING` | `DONE` | [tariff usage](results/A-02-carpark-mix.csv), [planning areas with `ROLLUP`](results/A-02-planning-areas.csv) |
| A-03 | Occupancy by weekday and hour in SQL | `DONE` | [parity with MongoDB](results/A-03-occupancy-parity.json) |
| A-04 | Latest reading per car park in SQL | `DONE` | [parity with MongoDB](results/A-04-latest-parity.json) |
| A-05 | Nearby search in SQL | `DONE` | [parity with the Python filter](results/A-05-nearby-parity.json) |
| A-06 | Cost estimate as a SQL function | `DONE` | [parity with the Python estimator, every tariff kind](results/A-06-cost-parity.json), [the schema release's SQL pricing against the Python estimator, live data, after the cutover (19 Nov)](results/A-06-managed-pricing.json), [the same on 8 Nov](results/A-06-managed-pricing-20261108.json) |
| A-07 | Hourly occupancy materialized view | `DONE` | [parity with MongoDB summaries](results/A-07-matview-parity.json) |
| B-01 | Run the latest `main` locally | `DONE` | [setup record](results/B-01-local-setup.md) |
| B-02 | Load the full year | `DONE` | [history rebuilt from data.gov.sg and loaded (27 Nov)](results-real/B-02-history-load.md) |
| B-03 | Mirror readings into PostgreSQL | `DONE` | [datasets](results/datasets.jsonl), [real datasets](results-real/datasets.jsonl) |
| B-04 | Fair configuration | `DONE` | [environment](ENVIRONMENT.md), [settings as reported by the servers](results/manifest.json) |
| B-05 | Re-run `benchmark_history.py` | `DONE` | [results](results/B-05-benchmark-history.json) |
| B-06 | History retrieval | `DONE` | [results](results/B-06-history.csv), [plans](results/plans), [chart](charts/B-06-history-scaling.png) |
| B-07 | Weekday and hour aggregation | `DONE` | [results](results/B-07-aggregation.csv), [build costs](results/B-07-precompute.csv), [chart](charts/B-07-aggregation.png) |
| B-08 | Latest reading per car park | `DONE` | [results](results/B-08-latest.csv), [chart](charts/B-08-latest.png) |
| B-09 | Nearby search | `DONE` | [results](results/B-09-nearby.csv) |
| B-10 | Write speed | `DONE` | [results](results/B-10-writes.csv), [chart](charts/B-10-writes.png), [capacity sync on writes (bulk write since 8 November)](results/B-10-capacity-sync.csv) |
| B-11 | Storage size | `DONE` | [results](results/B-11-storage.csv), [chart](charts/B-11-storage.png) |
| B-12 | Time-series storage options | `DONE` | [results](results/B-12-timeseries.csv), [structures](results/B-12-structures.csv), [chart](charts/B-12-timeseries.png) |
| B-13 | API latency | `DONE` | [results](results/B-13-api.csv) (rerun on 19 Nov after the tariff cutover), [control: previous code, same data and morning](results/B-13-api-before-cutover.csv), [control with Python pricing](results/B-13-api-python-pricing.csv), [chart](charts/B-13-api.png) |
| B-14 | Concurrent users | `DONE` | [results](results/B-14-concurrency.csv) (rerun on 19 Nov after the tariff cutover), [control: previous code, same data and morning](results/B-14-concurrency-before-cutover.csv), [control with Python pricing](results/B-14-concurrency-python-pricing.csv), [chart](charts/B-14-concurrency.png) |
| B-15 | Findings | `DONE` | [findings](FINDINGS.md) |
| B-16 | One-command rerun | `DONE` | [`scripts/bench/run_all.py`](../../scripts/bench/run_all.py), [run log](results/B-16-run-log.json), [real run log](results-real/B-16-run-log.json) |

## Headline results

Generated from the result CSVs by `python -m scripts.bench.summary --readme`, which rewrites the first table below. Synthetic readings (9 to 19 November, full size 66.9M):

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

The same table for the real readings of 27 and 28 November (full size 79.3M), from `BENCH_RESULTS=docs/benchmarks/results-real python -m scripts.bench.summary`:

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

## Evidence rules and where they are met

| Rule | Where |
|---|---|
| A manifest for the run: commit, machine and database versions, actual memory settings, dataset provenance, counts and time span, selected IDs and windows, index definitions, run parameters | [`results/manifest.json`](results/manifest.json), written by every run. Memory settings are read back from the servers (`SHOW`, `serverStatus`, `getParameter`), not copied from the configuration |
| Raw per-run timings | [`results/timings/`](results/timings): one line per timed run behind every summary row (the folder is not called `raw`, which `.gitignore` reserves for the reading archive) |
| Query plans and parity | [`results/plans/`](results/plans) (`EXPLAIN (ANALYZE, BUFFERS)` and MongoDB `executionStats`), and the A parity files; every B task also checks both databases return the same answer before it times them |
| Application schema and index inventories before and after | [`results/inventory-before.json`](results/inventory-before.json) and [`results/inventory-after.json`](results/inventory-after.json), for the benchmark databases and the local live stack, with the comparison and `app.schema check` status in the second file |
| Observed coverage as well as row counts | Each [dataset](results/datasets.jsonl) records the first and last timestamp and the car parks actually present, read back from both databases |
| Synthetic, real and historical results kept apart | Every dataset row has its `source`; synthetic results are in `results` and `charts`, real ones in `results-real` and `charts-real`, and the findings say which run each figure comes from |
| Memory settings documented explicitly | [Environment](ENVIRONMENT.md): `work_mem` and `hash_mem_multiplier` are per operation and per worker, so equal settings do not mean equal total memory |
| Fixed data and windows; failures and missing cases reported | Windows end at the hour after each dataset's last reading; cases that hit the 120-second limit are recorded as timeouts; the real run's interruption is recorded in its run log |
| No credentials, dumps or raw readings in Git | Results hold only timings, counts, plans and definitions; backups stay outside the repository |

## Rerun

```sh
pip install -r scripts/bench/requirements.txt
python -m scripts.bench.run_all --arrival 11:00    # every size, every benchmark, charts and README results table
python -m scripts.bench.run_all --sizes 1M 5M      # quicker partial run
python -m scripts.bench.run_all --source real --raw-dir /path/to/raw   # import a snapshot folder, then run on real readings
BENCH_RESULTS=docs/benchmarks/results-real BENCH_CHARTS=docs/benchmarks/charts-real \
  python -m scripts.bench.run_all --source real --arrival 11:00        # the 28 November real run, into its own folders
```

A full run takes about three hours on the benchmark machine (3.7 hours on the real readings); keep it on mains power with sleep blocked and the lid open. `--arrival` fixes the search arrival for B-13 and B-14, which otherwise is one hour after they start and lists fewer car parks at night. A-01, B-01 and A-06's managed-pricing comparison run against the live local stack and are described in their evidence files; a full run keeps their results. B-13 and B-14 were last run on 19 November at commit `c0bed57` (after the relational tariff cutover), with main's previous code at `79dbbb7` as a control written to the `-before-cutover` files; the `-python-pricing` files are the Python-priced control of 9 November (`2e212cb` against `0851239`). A full run clears the control files with the other results, so keep a copy if it is still needed. B-13 and B-14 append to their result files, so a rerun outside `run_all` needs the old rows removed first.
