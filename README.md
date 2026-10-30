# Benchmark Branch Tracker

Branch `dev-hasif-benchmark`. Covers two Gantt rows: **cost, ranking and occupancy aggregations** and **performance benchmarking**. Last synced with `main` at `638a10d` (30 Oct 2026).

**Status:** `TODO` · `IN PROGRESS` · `DONE` · `BLOCKED`

**Pull the latest main:** `git fetch origin && git merge origin/main`. If `README.md` conflicts, keep this version with `git checkout --ours README.md && git add README.md`.

## Tasks

| ID | Task | What to do (done when) | Needs | Status |
|---|---|---|---|---|
| A-01 | SQL view for search and cost | One view joining `carpark`, `operator`, active `carpark_management` and `rate_schedule`, used by search. Added to the schema setup (`app/schema.py` and its contract) so `python -m app.schema apply` creates it on every database. Done as `carpark_search`: contract regenerated on PostgreSQL 16, all tests pass with real databases, and search returns identical car parks, distances and costs for all five presets on live data. | Team review, as it changes shared search and setup code | `DONE` |
| A-02 | Aggregate query | A `GROUP BY` and `HAVING` query, for example tariff usage by verification status. Result saved. Done: car parks by type and tariff verification from the `carpark_search` view, `HAVING count(*) >= 10` (removes 2 groups of 3 car parks) and `FILTER` counts. [Result](docs/benchmarks/results/A-02-carpark-mix.csv) | None | `DONE` |
| A-03 | Occupancy by weekday and hour in SQL | Same output as the MongoDB hourly summaries, on the same car parks and window. Results match. Done: two-level `GROUP BY` with equal day weighting; identical keys and sample-day counts against MongoDB raw readings and summaries, largest difference 6.7e-16. [Parity](docs/benchmarks/results/A-03-occupancy-parity.json) | B-03 | `DONE` |
| A-04 | Latest reading per car park in SQL | Two versions, `DISTINCT ON` and `ROW_NUMBER()`. Both match the MongoDB result. Done, plus a third version (`LATERAL ... LIMIT 1`); all three match MongoDB for 1, 20 and 29 car parks. [Parity](docs/benchmarks/results/A-04-latest-parity.json) | B-03 | `DONE` |
| A-05 | Nearby search in SQL | Bounding box on the indexed `(lat, lon)` columns. Same car parks as the current Python filter for the five presets. Done: identical car parks for all 5 presets at 500 m, 1.5 km and 5 km; the bounding box reaches the `carpark_coordinates` index through the view. [Parity](docs/benchmarks/results/A-05-nearby-parity.json) | None | `DONE` |
| A-06 | Cost estimate as a SQL function | Expand the stay per minute with `generate_series`, classify normal, peak and night minutes, cap each night with `GROUP BY` and `LEAST`, then sum. Matches the Python estimator on 1,000 random stays. If the app calls it, add it to the schema setup like A-01. Done as `bench.estimate_cost_cents`: 0 mismatches over 1,096 stays (1,000 random plus 96 boundary cases); one set-based query priced all of them in 487 ms against 1,355 ms in Python. Not called by the app, so it stays in `bench`. [Parity](docs/benchmarks/results/A-06-cost-parity.json) | None | `DONE` |
| A-07 | Hourly occupancy materialized view | PostgreSQL materialized view, refreshed with `REFRESH MATERIALIZED VIEW CONCURRENTLY`. Matches the MongoDB summaries. Done as `bench.hourly_occupancy`: identical to MongoDB `hourly_summaries` row for row (254,040 rows at 1M, largest difference 1.1e-16). [Parity and timings](docs/benchmarks/results/A-07-matview-parity.json) | B-03 | `DONE` |
| B-01 | Run the latest `main` locally | Back up both databases, drop the old 90-day expiry index, stop the app and collector, rebuild **both** images (`docker compose build api ingestor`), run `python -m app.schema check`, `apply`, `check`, restart, then `python -m app.ingest summaries`. `/api/health` reports everything ready. [Evidence](docs/benchmarks/results/B-01-local-setup.md) | None | `DONE` |
| B-02 | Load the full year | Load the one-year archive with `python -m app.ingest backfill` and rebuild the summaries. Counts recorded. | The raw archive (about 870 MB, not in Git), B-01 | `BLOCKED` |
| B-03 | Mirror readings into PostgreSQL | Same readings at 1M, 5M, 20M and full size in a separate `bench` PostgreSQL schema and a separate MongoDB database. Row counts match. Done with **synthetic** readings shaped like the real data (real HDB car parks and capacities, every 15 minutes for 365 days) until B-02 is unblocked; `--source real` loads the archive the same way. Full size is 66,891,360 readings, identical in both databases (row counts and checksums). [Datasets](docs/benchmarks/results/datasets.jsonl) | B-02 for real data | `DONE` |
| B-04 | Fair configuration | Give both databases the same memory budget (PostgreSQL `shared_buffers` and `work_mem`, MongoDB cache size). Settings and machine specs written down before any timing. [Environment](docs/benchmarks/ENVIRONMENT.md) | B-01 | `DONE` |
| B-05 | Re-run `benchmark_history.py` | Run it against hourly summaries on the full year, with `--api-base`. Results saved. | B-02 | `TODO` |
| B-06 | History retrieval | SQL against MongoDB, every size, with and without index. Done. With an index, history stays flat as data grows 66 times: 1 car park over 30 days takes 9 ms in PostgreSQL and 10 ms in MongoDB at full size. Over 365 days MongoDB slows to 1.8 s at full size while PostgreSQL stays at 50 ms (explained in the findings). [Results](docs/benchmarks/results/B-06-history.csv), [chart](docs/benchmarks/charts/B-06-history-scaling.png) | B-03, B-04 | `DONE` |
| B-07 | Weekday and hour aggregation | SQL `GROUP BY`, SQL materialized view, MongoDB raw and MongoDB summaries, every size. Done. Full size, 20 car parks over a year: PostgreSQL `GROUP BY` 457 ms, materialized view 134 ms, MongoDB raw pipeline 45 s, MongoDB summaries 270 ms, all four identical. Keeping them current: the materialized view builds in 92 s, the app's MongoDB summary rebuild takes 23 minutes. [Results](docs/benchmarks/results/B-07-aggregation.csv), [build costs](docs/benchmarks/results/B-07-precompute.csv), [charts](docs/benchmarks/charts/B-07-aggregation.png) | A-03, A-07, B-04 | `DONE` |
| B-08 | Latest reading per car park | SQL (both versions) against MongoDB, every size. Done. Latest reading for 70 car parks at full size: MongoDB 1.1 ms, PostgreSQL `LATERAL` 2.6 ms, `DISTINCT ON` and `ROW_NUMBER()` 2.3 s. With the index forced off, `LATERAL` becomes the slowest (83 s for 20 car parks). [Results](docs/benchmarks/results/B-08-latest.csv), [chart](docs/benchmarks/charts/B-08-latest.png) | A-04, B-04 | `DONE` |
| B-09 | Nearby search | Python filter against SQL with and without the index. Done. Real 2,273 car parks: the Python filter takes 3.5 ms, SQL with the index 1.3 ms. On a 100 times copy (227,300 rows): Python 218 ms, SQL 8.8 ms. [Results](docs/benchmarks/results/B-09-nearby.csv) | A-05 | `DONE` |
| B-10 | Write speed | Bulk inserts of 2,000-reading batches and a 1M load in both databases, with and without indexes. Rows per second. | B-03, B-04 | `TODO` |
| B-11 | Storage size | Table plus index size against collection plus index size, every size. | B-03 | `TODO` |
| B-12 | Time-series storage options | BRIN against B-tree index on time in PostgreSQL, and a native time-series collection against a normal collection in MongoDB. Speed and storage. | B-03, B-04 | `TODO` |
| B-13 | API latency | `/api/search` and the history chart at 30, 90 and 365 days. Is the 95th percentile under one second? | B-02 | `TODO` |
| B-14 | Concurrent users | 1, 5, 10 and 20 users on `/api/search`, idle and while the collector is inserting. Requests per second and 95th percentile. | B-13 | `TODO` |
| B-15 | Findings | Latency against data size charts, and for each benchmark which database wins, by how much, why (query plan evidence) and when to choose which. Written in `docs/benchmarks/FINDINGS.md`. | All B tasks | `TODO` |
| B-16 | One-command rerun | One script that runs every benchmark and regenerates all CSVs and charts, so anyone can reproduce the results. | All B tasks | `TODO` |

Benchmark copies (A-03, A-04, A-07 and every B task) live only in the `bench` schema and the separate MongoDB database. Never add or drop indexes on the app's own tables or collections, and run `python -m app.schema check` after benchmark work to confirm the app schema is untouched.

Every B task uses the same machine, data and memory budget, checks both databases return the same result before timing, does 5 warm-up runs and 30 timed runs, and records the median and 95th percentile. Save the query plans (`EXPLAIN ANALYZE` and `executionStats`) and the raw CSV in `docs/benchmarks/results/`.

## Results

| Date | Task | Database | Data size | Index | Median | p95 | Notes |
|---|---|---|---|---|---|---|---|
| | | | | | | | |
