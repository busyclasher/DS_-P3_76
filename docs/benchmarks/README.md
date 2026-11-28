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
