# Benchmarks

Evidence for the **cost, ranking and occupancy aggregations** and **performance benchmarking** work. Task IDs are benchmark work items, not application FR identifiers. The [findings](FINDINGS.md) explain the results; the [environment](ENVIRONMENT.md) records the machine and the memory budget.

Results come from synthetic readings shaped like the real data (real HDB car parks and capacities, one reading every 15 minutes for a year) at 1M, 5M, 20M and 66.9M readings, because the one-year archive is not in Git (B-02). The application checks A-01 and B-01, and A-06's comparison of the schema release's SQL pricing with the Python estimator, ran on the real local stack. Every benchmark copy lives in a separate `bench` PostgreSQL schema and a separate MongoDB database; the application's own tables, collections and indexes are never changed, and the inventories below show it.

**Status:** `TODO` · `IN PROGRESS` · `DONE` · `BLOCKED`

The table below retains its original evidence. The 16 November relational tariff
cutover has [separate synthetic smoke results](results/schema-cutover-20261116/README.md)
and [schema verification](../SCHEMA_VERIFICATION.md); these are not new full-size
benchmark runs on the team's archive.

## Tasks and evidence

| ID | Task | Status | Evidence |
|---|---|---|---|
| A-01 | SQL view for search and cost | `DONE` | [search parity on live data](results/A-01-search-parity.json), view in [`app/store.py`](../../app/store.py), [schema note](../SCHEMA.md) |
| A-02 | Aggregate query with `GROUP BY` and `HAVING` | `DONE` | [tariff usage](results/A-02-carpark-mix.csv), [planning areas with `ROLLUP`](results/A-02-planning-areas.csv) |
| A-03 | Occupancy by weekday and hour in SQL | `DONE` | [parity with MongoDB](results/A-03-occupancy-parity.json) |
| A-04 | Latest reading per car park in SQL | `DONE` | [parity with MongoDB](results/A-04-latest-parity.json) |
| A-05 | Nearby search in SQL | `DONE` | [parity with the Python filter](results/A-05-nearby-parity.json) |
| A-06 | Cost estimate as a SQL function | `DONE` | [parity with the Python estimator, every tariff kind](results/A-06-cost-parity.json), [the schema release's SQL pricing against the Python estimator, live data](results/A-06-managed-pricing.json) |
| A-07 | Hourly occupancy materialized view | `DONE` | [parity with MongoDB summaries](results/A-07-matview-parity.json) |
| B-01 | Run the latest `main` locally | `DONE` | [setup record](results/B-01-local-setup.md) |
| B-02 | Load the full year | `BLOCKED` | Needs the raw archive (about 870 MB, not in Git, not on the benchmark machine) |
| B-03 | Mirror readings into PostgreSQL | `DONE` | [datasets](results/datasets.jsonl) |
| B-04 | Fair configuration | `DONE` | [environment](ENVIRONMENT.md), [settings as reported by the servers](results/manifest.json) |
| B-05 | Re-run `benchmark_history.py` | `DONE` | [results](results/B-05-benchmark-history.json) |
| B-06 | History retrieval | `DONE` | [results](results/B-06-history.csv), [plans](results/plans), [chart](charts/B-06-history-scaling.png) |
| B-07 | Weekday and hour aggregation | `DONE` | [results](results/B-07-aggregation.csv), [build costs](results/B-07-precompute.csv), [chart](charts/B-07-aggregation.png) |
| B-08 | Latest reading per car park | `DONE` | [results](results/B-08-latest.csv), [chart](charts/B-08-latest.png) |
| B-09 | Nearby search | `DONE` | [results](results/B-09-nearby.csv) |
| B-10 | Write speed | `DONE` | [results](results/B-10-writes.csv), [chart](charts/B-10-writes.png), [capacity sync on writes (bulk write since 8 November)](results/B-10-capacity-sync.csv) |
| B-11 | Storage size | `DONE` | [results](results/B-11-storage.csv), [chart](charts/B-11-storage.png) |
| B-12 | Time-series storage options | `DONE` | [results](results/B-12-timeseries.csv), [structures](results/B-12-structures.csv), [chart](charts/B-12-timeseries.png) |
| B-13 | API latency | `DONE` | [results](results/B-13-api.csv) (rerun on 9 Nov with search priced in SQL), [control with Python pricing](results/B-13-api-python-pricing.csv), [chart](charts/B-13-api.png) |
| B-14 | Concurrent users | `DONE` | [results](results/B-14-concurrency.csv) (rerun on 9 Nov with search priced in SQL), [control with Python pricing](results/B-14-concurrency-python-pricing.csv), [chart](charts/B-14-concurrency.png) |
| B-15 | Findings | `DONE` | [findings](FINDINGS.md) |
| B-16 | One-command rerun | `DONE` | [`scripts/bench/run_all.py`](../../scripts/bench/run_all.py), [run log](results/B-16-run-log.json) |

## Evidence rules and where they are met

| Rule | Where |
|---|---|
| A manifest for the run: commit, machine and database versions, actual memory settings, dataset provenance, counts and time span, selected IDs and windows, index definitions, run parameters | [`results/manifest.json`](results/manifest.json), written by every run. Memory settings are read back from the servers (`SHOW`, `serverStatus`, `getParameter`), not copied from the configuration |
| Raw per-run timings | [`results/timings/`](results/timings): one line per timed run behind every summary row (the folder is not called `raw`, which `.gitignore` reserves for the reading archive) |
| Query plans and parity | [`results/plans/`](results/plans) (`EXPLAIN (ANALYZE, BUFFERS)` and MongoDB `executionStats`), and the A parity files; every B task also checks both databases return the same answer before it times them |
| Application schema and index inventories before and after | [`results/inventory-before.json`](results/inventory-before.json) and [`results/inventory-after.json`](results/inventory-after.json), for the benchmark databases and the local live stack, with the comparison and `app.schema check` status in the second file |
| Observed coverage as well as row counts | Each [dataset](results/datasets.jsonl) records the first and last timestamp and the car parks actually present, read back from both databases |
| Synthetic, real and historical results kept apart | Every dataset row has its `source`; the findings state that the timings are on synthetic readings and that the application checks ran on real data |
| Memory settings documented explicitly | [Environment](ENVIRONMENT.md): `work_mem` and `hash_mem_multiplier` are per operation and per worker, so equal settings do not mean equal total memory |
| Fixed data and windows; failures and missing cases reported | Windows end at the hour after each dataset's last reading; cases that hit the 120-second limit are recorded as timeouts, and B-02 is reported as blocked |
| No credentials, dumps or raw readings in Git | Results hold only timings, counts, plans and definitions; backups stay outside the repository |

## Rerun

```sh
pip install -r scripts/bench/requirements.txt
python -m scripts.bench.run_all --arrival 11:00    # every size, every benchmark, charts and README results table
python -m scripts.bench.run_all --sizes 1M 5M      # quicker partial run
python -m scripts.bench.run_all --source real --raw-dir /path/to/raw   # once the archive is available
```

A full run takes about three hours on the benchmark machine; keep it on mains power with sleep blocked. `--arrival` fixes the search arrival for B-13 and B-14, which otherwise is one hour after they start and lists fewer car parks at night. A-01, B-01 and A-06's managed-pricing comparison run against the live local stack and are described in their evidence files; a full run keeps their results. B-13 and B-14 were last run on 9 November at commit `2e212cb` (search priced in SQL), with main's code at `0851239` as a Python-priced control written to the `-python-pricing` files; a full run clears the control files with the other results, so keep a copy if it is still needed.
