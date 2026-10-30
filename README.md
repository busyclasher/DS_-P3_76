# Benchmark Branch Tracker

Branch `dev-hasif-benchmark`. Covers two Gantt rows: **cost, ranking and occupancy aggregations** and **performance benchmarking**.

**Status:** `TODO` · `IN PROGRESS` · `DONE` · `BLOCKED`

**Pull the latest main:** `git fetch origin && git merge origin/main`. If `README.md` conflicts, keep this version with `git checkout --ours README.md && git add README.md`.

## Tasks

| ID | Gantt row | Task | What to do (done when) | Status |
|---|---|---|---|---|
| A-01 | Aggregations | SQL view for search and cost | One view joining `carpark`, `operator`, active `carpark_management` and `rate_schedule`, used by search. | `TODO` |
| A-02 | Aggregations | Aggregate query | A `GROUP BY` and `HAVING` query, for example tariff usage by verification status. Result saved. | `TODO` |
| A-03 | Aggregations | Occupancy by weekday and hour in SQL | Same output as the MongoDB hourly summaries, on the same car parks and window. Results match. | `TODO` |
| A-04 | Aggregations | Latest reading per car park in SQL | Two versions, `DISTINCT ON` and `ROW_NUMBER()`. Both match the MongoDB result. | `TODO` |
| A-05 | Aggregations | Nearby search in SQL | Bounding box on the indexed `(lat, lon)` columns. Same car parks as the current Python filter for the five presets. | `TODO` |
| B-01 | Benchmarking | Load the full year | Load the one-year archive with `python -m app.ingest backfill` and rebuild the summaries. Counts recorded. | `TODO` |
| B-02 | Benchmarking | Mirror readings into PostgreSQL | Separate `bench` table with the same readings at 1M, 5M, 20M and full size. Row counts match MongoDB. | `TODO` |
| B-03 | Benchmarking | Re-run `benchmark_history.py` | Run it against hourly summaries on the full year, with `--api-base`. Results saved. | `TODO` |
| B-04 | Benchmarking | History retrieval | SQL against MongoDB, every size, with and without index. | `TODO` |
| B-05 | Benchmarking | Weekday and hour aggregation | SQL `GROUP BY` against MongoDB raw against MongoDB summaries, every size. | `TODO` |
| B-06 | Benchmarking | Latest reading per car park | SQL (both versions) against MongoDB, every size. | `TODO` |
| B-07 | Benchmarking | Nearby search | Python filter against SQL with and without the index. | `TODO` |
| B-08 | Benchmarking | Write speed | Bulk inserts of 2,000-reading batches and a 1M load in both databases. Rows per second. | `TODO` |
| B-09 | Benchmarking | Storage size | Table plus index size against collection plus index size, every size. | `TODO` |
| B-10 | Benchmarking | API latency | `/api/search` and the history chart at 30, 90 and 365 days. Is the 95th percentile under one second? | `TODO` |
| B-11 | Benchmarking | Concurrent users | 1, 5, 10 and 20 users on `/api/search`. Requests per second and 95th percentile. | `TODO` |

Every B task uses the same machine and data, 5 warm-up runs and 30 timed runs, and records the median and 95th percentile. Save the query plans (`EXPLAIN ANALYZE` and `executionStats`) and the raw CSV in `docs/benchmarks/results/`.

## Results

| Date | Task | Database | Data size | Index | Median | p95 | Notes |
|---|---|---|---|---|---|---|---|
| | | | | | | | |
