# Benchmark task tracker

Tracks the **cost, ranking and occupancy aggregations** and **performance
benchmarking** work from `dev-hasif-benchmark`. Task IDs below are benchmark
work items, not application FR identifiers.

Source snapshot: `origin/dev-hasif-benchmark` at `9c8ace5b37b4e87055079c32c0ce333c12fa8f95`,
reviewed on 30 October 2026. The source reports a sync with `main` at
`638a10d`; this checkout is at `08367d3`. This is a local planning copy,
not a claim that upstream implementation or schema tooling has been merged.

**Status:** `TODO` · `IN PROGRESS` · `DONE` · `BLOCKED`

The source task statuses are retained. No benchmark task is completed by adding
this tracker. B-02 remains blocked on the archive; its availability has not been
checked here. `app/schema.py` is absent in this checkout, so A-01 and B-01 also
have an unresolved upstream tooling dependency. Do not run upstream schema
commands until their implementation and contract have been reviewed locally.

Keep shared setup and feature guidance in the [project README](../../README.md).
Follow the [preservation procedures](../ARCHITECTURE.md) before any database
work. This tracker does not authorize starting services, installing schemas,
changing live indexes or loading data.

## Tasks

| ID | Task | What to do (done when) | Needs | Status |
|---|---|---|---|---|
| A-01 | SQL view for search and cost | One view joining `carpark`, `operator`, active `carpark_management` and `rate_schedule`, used by search. Integrate with explicit additive schema setup once the upstream schema tooling and contract are available in this checkout. | Upstream schema tooling and team review of shared search/setup changes | `TODO` |
| A-02 | Aggregate query | A `GROUP BY` and `HAVING` query, for example tariff usage by verification status. Result saved. | None | `TODO` |
| A-03 | Occupancy by weekday and hour in SQL | Same output as the MongoDB hourly summaries, on the same car parks and window. Results match. | B-03 | `TODO` |
| A-04 | Latest reading per car park in SQL | Two versions, `DISTINCT ON` and `ROW_NUMBER()`. Both match the MongoDB result. | B-03 | `TODO` |
| A-05 | Nearby search in SQL | Bounding box on the indexed `(lat, lon)` columns. Same car parks as the current Python filter for the five presets. | None | `TODO` |
| A-06 | Cost estimate as a SQL function | Expand the stay per minute with `generate_series`, classify normal, peak and night minutes, cap each night with `GROUP BY` and `LEAST`, then sum. Matches the Python estimator on 1,000 random stays. If the app calls it, add it to the schema setup like A-01. | None | `TODO` |
| A-07 | Hourly occupancy materialized view | PostgreSQL materialized view, refreshed with `REFRESH MATERIALIZED VIEW CONCURRENTLY`. Matches the MongoDB summaries. | B-03 | `TODO` |
| B-01 | Run the latest `main` locally | Inspect service availability and follow the documented backup, restore-check and legacy TTL migration procedure. Once upstream schema tooling is available, use its reviewed setup contract, rebuild summaries explicitly and record health readiness. | None | `TODO` |
| B-02 | Load the full year | Load the one-year archive with `python -m app.ingest backfill` and rebuild the summaries. Counts recorded. | The raw archive (about 870 MB, not in Git), B-01 | `BLOCKED` |
| B-03 | Mirror readings into PostgreSQL | Same readings at 1M, 5M, 20M and full size in a separate `bench` PostgreSQL schema and a separate MongoDB database. Row counts match. | B-02 | `TODO` |
| B-04 | Fair configuration | Give both databases the same memory budget (PostgreSQL `shared_buffers` and `work_mem`, MongoDB cache size). Settings and machine specs written down before any timing. | B-01 | `TODO` |
| B-05 | Re-run `benchmark_history.py` | Run it against hourly summaries on the full year, with `--api-base`. Results saved. | B-02 | `TODO` |
| B-06 | History retrieval | SQL against MongoDB, every size, with and without index. | B-03, B-04 | `TODO` |
| B-07 | Weekday and hour aggregation | SQL `GROUP BY`, SQL materialized view, MongoDB raw and MongoDB summaries, every size. | A-03, A-07, B-04 | `TODO` |
| B-08 | Latest reading per car park | SQL (both versions) against MongoDB, every size. | A-04, B-04 | `TODO` |
| B-09 | Nearby search | Python filter against SQL with and without the index. | A-05 | `TODO` |
| B-10 | Write speed | Bulk inserts of 2,000-reading batches and a 1M load in both databases, with and without indexes. Rows per second. | B-03, B-04 | `TODO` |
| B-11 | Storage size | Table plus index size against collection plus index size, every size. | B-03 | `TODO` |
| B-12 | Time-series storage options | BRIN against B-tree index on time in PostgreSQL, and a native time-series collection against a normal collection in MongoDB. Speed and storage. | B-03, B-04 | `TODO` |
| B-13 | API latency | `/api/search` and the history chart at 30, 90 and 365 days. Is the 95th percentile under one second? | B-02 | `TODO` |
| B-14 | Concurrent users | 1, 5, 10 and 20 users on `/api/search`, idle and while the collector is inserting. Requests per second and 95th percentile. | B-13 | `TODO` |
| B-15 | Findings | Latency against data size charts, and for each benchmark which database wins, by how much, why (query plan evidence) and when to choose which. Written in `docs/benchmarks/FINDINGS.md`. | All B tasks | `TODO` |
| B-16 | One-command rerun | One script that runs every benchmark and regenerates all CSVs and charts, so anyone can reproduce the results. | All B tasks | `TODO` |

Benchmark copies (A-03, A-04, A-07 and every B task) live only in the `bench` schema and the separate MongoDB database. Never add or drop indexes on the app's own tables or collections. Record application schema/index inventories before and after benchmark work; use the upstream schema checker once it is available here. The separately approved legacy TTL migration follows the architecture preservation runbook.

Every B task uses the same machine, data and memory budget, checks both databases return the same result before timing, does 5 warm-up runs and 30 timed runs, and records the median and 95th percentile. Save the query plans (`EXPLAIN ANALYZE` and `executionStats`) and the raw CSV in `docs/benchmarks/results/`.

## Existing groundwork and evidence gaps

- The backfill loader, hourly summaries, coordinate index and MongoDB latest
  reading queries already exist. They do not complete the SQL parity tasks.
- The existing `scripts/benchmark_history.py` provides five warmups, 30 timed
  runs, parity checks, median/p95, MongoDB query statistics and optional sequential
  API measurements. Its raw/hourly/final candidates all query raw readings;
  direct stored-summary timing, PostgreSQL candidates, dataset/index variants,
  raw CSV output, write throughput and concurrent-user measurements remain work.
- [Verification history](../VERIFICATION.md) records an earlier full-year load
  and smaller-dataset summary timings. These are historical evidence, not a fresh
  full-year benchmark or a verified sub-second p95 result.

## Evidence layout and completion rules

Save sanitized benchmark outputs under `docs/benchmarks/results/`, grouped by
run identifier. Each run should include a manifest (commit, machine/database
versions, actual memory settings, dataset provenance/counts/time span, selected
IDs/windows, index definitions and run parameters), raw per-run CSV timings,
query plans and parity results. Exclude credentials, connection strings, database
dumps and raw readings. Record observed date coverage as well as row counts.

Write charts and interpretation in `docs/benchmarks/FINDINGS.md` when measured
results exist. No findings or result files are supplied by this planning change.
Mark a task `DONE` only when its deliverable and linked acceptance evidence exist;
distinguish synthetic checks, real database execution and historical reports.
Use fixed data/windows for comparisons and report failures or missing cases.
Memory settings must be documented explicitly: PostgreSQL work memory is per
operation, so matching a single setting does not establish equal total memory.

## Results

No new benchmark run has been performed for this tracker.

| Date | Task | Database | Data size | Index | Median | p95 | Evidence |
| --- | --- | --- | --- | --- | --- | --- | --- |
