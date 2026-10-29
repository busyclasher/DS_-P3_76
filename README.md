# Benchmark Branch Tracker

Branch `dev-hasif-benchmark`, from `main` at `08367d3`. Covers the purple Gantt rows: cost, ranking and occupancy aggregations, performance benchmarking, and optional TinyTimeMixer forecasting. The original README continues below.

**Status:** `TODO` · `IN PROGRESS` · `DONE` · `BLOCKED` · `OPTIONAL`. Update `main` on this branch with `git fetch origin && git merge origin/main`.

## Tasks

| ID | Gantt row | Task | What to do (done when) | Status |
|---|---|---|---|---|
| A-01 | Aggregations | SQL view for search and cost | One view joining `carpark`, `operator`, active `carpark_management` and `rate_schedule`, used by search. Agree the design with the schema owner first. | `TODO` |
| A-02 | Aggregations | Aggregate report | A `GROUP BY` and `HAVING` query, for example tariff usage by verification status. Result saved. | `TODO` |
| A-03 | Aggregations | Occupancy by weekday and hour in SQL | Same output as the MongoDB hourly summaries, on the same car parks and window. Results match. | `TODO` |
| A-04 | Aggregations | Latest reading per car park in SQL | Two versions, `DISTINCT ON` and `ROW_NUMBER()`. Both match the MongoDB result. | `TODO` |
| A-05 | Aggregations | Nearby search in SQL | Bounding box on the indexed `(lat, lon)` columns. Same car parks as the current Python filter for the five presets. | `TODO` |
| B-01 | Benchmarking | Load the full year | Get the raw archive from the data owner, run `python -m app.ingest backfill`, rebuild summaries. Counts recorded. | `TODO` |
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
| F-01 | Forecasting | Backtest the current forecast | Run `scripts/backtest_forecast.py` on the full year. Mean absolute error against the persistence baseline. | `TODO` |
| F-02 | Forecasting | TinyTimeMixer R2 | About 50 car parks from the summaries, output saved to a `predictions` collection, error compared with F-01. Only after all B tasks. | `OPTIONAL` |

Every B task uses the same machine and data, 5 warm-up runs and 30 timed runs, and records the median and 95th percentile. Save the query plans (`EXPLAIN ANALYZE` and `executionStats`) and the raw CSV in `docs/benchmarks/results/`.

## Results

| Date | Task | Database | Data size | Index | Median | p95 | Notes |
|---|---|---|---|---|---|---|---|
| | | | | | | | |

---

# Benchmark and Analytics Branch: Task Tracker

> **Branch:** `dev-hasif-benchmark`, created from `main` at commit `08367d3` on 29 October 2026.
> This section is the issue list for the performance benchmarking, analytics evaluation and final report work. Every task, its status and its evidence is tracked here.
> **The original ParkSmart SG README (user manual) continues below this section, unchanged from `main`.**

**Contents:** [1. Scope](#1-scope) · [2. How to use this tracker](#2-how-to-use-this-tracker) · [3. Task board](#3-task-board) · [4. Task details](#4-task-details) · [5. Benchmark design](#5-benchmark-design) · [6. Results log](#6-results-log) · [7. Baseline facts](#7-baseline-facts-at-commit-08367d3) · [8. Done log](#8-done-log) · [9. Main sync log](#9-main-sync-log) · [10. A+ checklist](#10-a-checklist) · [11. Planned file layout](#11-planned-file-layout)

---

## 1. Scope

This branch covers the purple rows of the project Gantt chart, plus drafting the final report:

- **Cost, ranking and occupancy aggregations**, expressed at database level in both PostgreSQL and MongoDB so they can be compared.
- **Performance benchmarking**, meaning the rigorous SQL versus NoSQL comparison and the performance analysis.
- **Optional TinyTimeMixer forecasting**, attempted only after the benchmark and the backtest are complete.
- **Final report drafting**, which keeps the report in step with `main` and fills in the evidence.

What this work must deliver for the rubric:

- Presentation part iii, a "rigorous comparison between the SQL and NoSQL implementations".
- Presentation part iv, the performance analysis (speed and throughput).
- Final report template item 5, "different implementation for the same function and compare their pros and cons in terms of cost, speed".
- Extra credit for "advanced SQL/NoSQL and DBMS features" (views, aggregates, nested queries) and "data analytics algorithms".
- The "accurate" criterion, through a measured forecast error.

What this branch will **not** change: application features owned by other team members. Anything this work needs from them is listed as an **X** task in the task board.

---

## 2. How to use this tracker

**Status values**

| Status | Meaning |
|---|---|
| `TODO` | Not started |
| `IN PROGRESS` | Being worked on |
| `DONE` | Finished, with its evidence saved in the repo |
| `BLOCKED` | Waiting on a dependency, named in the task |
| `OPTIONAL` | Attempt only after every required task is done |
| `DROPPED` | Decided not to do; the reason goes in the Done log |

**Rules**

- Each task has an ID. Put it at the start of commit messages, for example `B-03: add weekday and hour aggregation benchmark`.
- Update the task's **Status**, tick its checklist and add a line to the [Done log](#8-done-log) in the same commit as the work.
- A task is only `DONE` when its **Done when** condition in [Section 4](#4-task-details) is met and its output file exists.
- Benchmark numbers go in the [Results log](#6-results-log) and as raw files under `docs/benchmarks/results/`. A screenshot alone is never enough.

**Keeping this branch up to date with `main`**

```sh
git checkout dev-hasif-benchmark
git fetch origin
git merge origin/main
```

After every merge, add a row to the [Main sync log](#9-main-sync-log) and check whether teammates' changes affect any task. Schema changes affect D-05, Q-01 and R-05. Changes to search or summaries affect B-08. This tracker sits above the original README so merges from `main` stay clean. Before this branch is merged back into `main`, move this section to `docs/BENCHMARK_TRACKER.md` unless the team wants it kept here.

---

## 3. Task board

### Setup

| ID | Task | Depends on | Status | Output | Report |
|---|---|---|---|---|---|
| S-01 | Run current `main` on the existing local database | none | `TODO` | Healthy `/api/health` | none |
| S-02 | Record the machine and Docker environment | S-01 | `TODO` | `docs/benchmarks/ENVIRONMENT.md` | Appendix G |
| S-03 | Write and share the benchmark plan | none | `TODO` | `docs/benchmarks/PLAN.md` | 3.3 |

### Data

| ID | Task | Depends on | Status | Output | Report |
|---|---|---|---|---|---|
| D-01 | Obtain the one-year raw snapshot archive | data owner | `TODO` | `RAW_DATA_DIR` set in `.env` | 2.2 |
| D-02 | Load the full year and rebuild the hourly summaries | S-01, D-01 | `TODO` | Load log with counts and duration | 2.2 |
| D-03 | Run the NFR-04 dataset audit | D-02 | `TODO` | `docs/benchmarks/results/dataset-audit.json` | Appendix E |
| D-04 | Define the benchmark data sizes | D-02 | `TODO` | Size definitions in `PLAN.md` | 3.3 |
| D-05 | Mirror the same readings into a PostgreSQL `bench` schema | D-04 | `TODO` | Row counts matching MongoDB per size | 3.3 |

### SQL features

| ID | Task | Depends on | Status | Output | Report |
|---|---|---|---|---|---|
| Q-01 | SQL view for the search and cost inputs | X-06 | `TODO` | View definition and test | 3.1.3 |
| Q-02 | Aggregate report using `GROUP BY` and `HAVING` | none | `TODO` | Query and where it is exposed | 3.1.3 |
| Q-03 | Weekday and hour occupancy aggregation in SQL | D-05 | `TODO` | Benchmark query | 3.3 |
| Q-04 | Latest reading per car park in SQL, two variants | D-05 | `TODO` | `DISTINCT ON` and `ROW_NUMBER()` queries | 3.1.3, 3.3 |
| Q-05 | Nearby search in SQL using the coordinate index | none | `TODO` | Bounding-box query, optional PostGIS | 3.1.5 |

### NoSQL features

| ID | Task | Depends on | Status | Output | Report |
|---|---|---|---|---|---|
| N-01 | MongoDB equivalent for every benchmark query | D-02 | `TODO` | Benchmark pipelines | 3.3 |
| N-02 | Geospatial nearby search with `2dsphere` and `$geoNear` | none | `OPTIONAL` | Benchmark collection and index | 3.3 |
| N-03 | Occupancy analytics pipeline using `$setWindowFields` | D-02 | `OPTIONAL` | Pipeline and sample output | 3.2.3 |

### Benchmarks

| ID | Task | Depends on | Status | Output | Report |
|---|---|---|---|---|---|
| B-01 | Re-run `benchmark_history.py` against hourly summaries | D-02 | `TODO` | Results JSON | 3.3, Appendix G |
| B-02 | History retrieval: SQL against MongoDB | D-05, N-01 | `TODO` | Results CSV and chart | 3.3 |
| B-03 | Weekday and hour aggregation: SQL, MongoDB raw, MongoDB summaries | Q-03, N-01 | `TODO` | Results CSV and chart | 3.3 |
| B-04 | Latest reading per car park: SQL against MongoDB | Q-04, N-01 | `TODO` | Results CSV | 3.3 |
| B-05 | Nearby search: Python filter, SQL index, optional geospatial | Q-05 | `TODO` | Results CSV | 3.1.5, 3.3 |
| B-06 | Write throughput: bulk inserts in both databases | D-05 | `TODO` | Results CSV | 3.3 |
| B-07 | Storage size: tables and indexes against collections and indexes | D-05 | `TODO` | Results CSV | 3.3 |
| B-08 | End-to-end API latency and the one-second p95 target | D-02 | `TODO` | Results CSV and chart | 2.3, 3.3 |
| B-09 | Throughput under concurrent users | B-08 | `TODO` | Results CSV and chart | 4.1 |
| B-10 | Cold-cache against warm-cache runs | B-02 | `TODO` | Results CSV and notes | 3.3 |

### Forecast evaluation

| ID | Task | Depends on | Status | Output | Report |
|---|---|---|---|---|---|
| F-01 | Backtest the forecast on the full year | D-02 | `TODO` | Backtest JSONL and summary | 3.2.3 |
| F-02 | Error table and chart by forecast horizon | F-01 | `TODO` | Table and figure | 3.2.3 |
| F-03 | TinyTimeMixer R2 comparison | F-01 and all required B tasks | `OPTIONAL` | `predictions` collection and error table | 3.2.3, 4.4 |

### Report and presentation

| ID | Task | Depends on | Status | Output | Report |
|---|---|---|---|---|---|
| R-01 | Keep the final report draft in step with `main` | every main merge | `IN PROGRESS` | Report draft `.docx` | All |
| R-02 | Write the SQL against NoSQL results | B-02 to B-07 | `TODO` | Section text, tables, charts | 3.3 |
| R-03 | Write the performance evidence appendix | B tasks | `TODO` | Appendix text and tables | Appendix G |
| R-04 | Write the backtest results | F-02 | `TODO` | Table and short text | 3.2.3 |
| R-05 | Regenerate report figures after schema or data changes | X-01 | `TODO` | Updated PNGs | Figures 3 and 5 |
| R-06 | Slides and video segment for presentation parts iii and iv | R-02 | `TODO` | Slides | Presentation |
| R-07 | Final submission checks | all | `TODO` | Checked report | All |

### Dependencies on other team members

These are tracked here because this work needs them. They are not done on this branch.

| ID | Needed | Owner | Status | Blocks |
|---|---|---|---|---|
| X-01 | At least one many-to-many junction table, for example `favourite` | schema owner | `TODO` | R-05, report 3.1 |
| X-02 | URA data sources, or an explicit scope statement | data owner | `TODO` | Report 1 and 2.2 |
| X-03 | The raw archive, plus why the loader saw 34,861 files against 34,671 snapshots | data owner | `TODO` | D-01, report 2.2 |
| X-04 | Live smoke checks for the CRUD features (`scripts/verify_*.py`) | backend owner | `TODO` | Report 4.2, Appendix E |
| X-05 | Live-mode screenshots of every main page | frontend owner | `TODO` | Appendix F |
| X-06 | Agreement on the SQL view design for Q-01 | schema owner | `TODO` | Q-01 |

---

## 4. Task details

### Setup

**S-01. Run current `main` on the existing local database**
- [ ] Back up MongoDB: `docker compose exec -T mongo mongodump --db parksmart --archive > mongo-backup.archive`
- [ ] Remove the legacy 90-day TTL index after the backup (`dropIndex("timestamp_1")`), then restart `api` and `ingestor`
- [ ] Run the setup commands: `app.accounts`, `app.locations`, `app.plans`, `app.carparks`, `app.audit`
- [ ] Build the summaries: `python -m app.ingest summaries`
- **Done when:** `/api/health` reports both databases reachable, the account setup ready and the summaries built.

**S-02. Record the machine and Docker environment**
- [ ] CPU model and core count, RAM, disk type and free space, macOS version
- [ ] Docker Desktop CPU and memory limits
- [ ] PostgreSQL and MongoDB server versions, and the repo commit
- **Done when:** `docs/benchmarks/ENVIRONMENT.md` exists. Every result in the Results log refers to it.

**S-03. Write and share the benchmark plan**
- [ ] List every benchmark (B-01 to B-10), with its SQL and MongoDB variant from [Section 5](#5-benchmark-design)
- [ ] Fix the data sizes, index states, run counts and metrics
- [ ] Share it with the team before running anything
- **Done when:** `docs/benchmarks/PLAN.md` is committed and the team has seen it.

### Data

**D-01. Obtain the one-year raw snapshot archive**
- [ ] Get the `raw/` folder from the data owner (about 870 MB, not in Git)
- [ ] Set `RAW_DATA_DIR` in `.env` and recreate the containers
- **Done when:** the archive is readable at `/data/raw` inside the `api` container.

**D-02. Load the full year and rebuild the hourly summaries**
- [ ] Load one day first, then the full year: `python -m app.ingest backfill`
- [ ] Record the inserted, skipped and rejected counts and the duration
- [ ] Compare them with the team record of 66,880,898 inserted, 525,122 skipped and 2,138,150 rejected
- [ ] Confirm the summaries rebuilt and `/api/health` reports them ready
- **Done when:** the load log is saved and any difference from the team record is explained.

**D-03. Run the NFR-04 dataset audit**
- [ ] Run `scripts/audit_dataset.py` on the loaded stack and save the JSON
- **Done when:** `docs/benchmarks/results/dataset-audit.json` exists.

**D-04. Define the benchmark data sizes**
- [ ] Use four sizes: about 1 million, 5 million and 20 million readings, plus the full 66.9 million
- [ ] Decide how each subset is cut (by time window or by a fixed sample of car parks) and keep it identical across both databases
- **Done when:** the size definitions are in `PLAN.md`.

**D-05. Mirror the same readings into a PostgreSQL `bench` schema**
- [ ] Create a separate `bench` schema with a readings table of the same fields (`carpark_id`, `lot_type`, `timestamp`, `available`, `total`). Never touch the application's own tables
- [ ] Export from MongoDB and bulk-load the readings with `COPY`
- [ ] Add and remove the composite index between the indexed and unindexed runs
- **Done when:** row counts match MongoDB exactly for every size.

### SQL features

**Q-01. SQL view for the search and cost inputs**
- [ ] Agree the design with the schema owner (X-06)
- [ ] Join `carpark`, `operator`, `carpark_management` (active rows only) and `rate_schedule`, so the search reads one view
- [ ] Add a test and note where the application uses it
- **Done when:** the view exists, a test covers it and the progress report's promise of a SQL view is met.

**Q-02. Aggregate report using `GROUP BY` and `HAVING`**
- [ ] For example, tariff usage by verification status, or car parks per operator and type, with a `HAVING` filter
- **Done when:** the query runs on live data and its result is saved.

**Q-03. Weekday and hour occupancy aggregation in SQL**
- [ ] The same result as the MongoDB summary pipeline, using `GROUP BY` on weekday and hour in Singapore time
- [ ] Check parity with the MongoDB result on the same car parks and window
- **Done when:** the results match and the query is in the benchmark scripts.

**Q-04. Latest reading per car park in SQL, two variants**
- [ ] One variant with `DISTINCT ON`, one with the `ROW_NUMBER()` window function
- **Done when:** both return the same rows as the MongoDB `$sort` and `$group` pipeline.

**Q-05. Nearby search in SQL using the coordinate index**
- [ ] A bounding-box `WHERE` on `(lat, lon)` using the existing `carpark_coordinates` index
- [ ] Optional PostGIS variant
- **Done when:** the query returns the same car parks as the current Python distance filter for the five preset destinations.

### NoSQL features

**N-01. MongoDB equivalent for every benchmark query**
- [ ] History range read, weekday and hour on raw readings, weekday and hour on summaries, latest per car park
- **Done when:** each has a parity check against its SQL twin.

**N-02. Geospatial nearby search (optional)**
- [ ] A benchmark copy of the car parks as GeoJSON points with a `2dsphere` index, queried with `$geoNear`
- **Done when:** its results match Q-05.

**N-03. Occupancy analytics with `$setWindowFields` (optional)**
- [ ] For example, a rolling weekday average or a ranking of each car park's busiest hours
- **Done when:** the pipeline runs on the full year and a sample output is saved.

### Benchmarks

Every benchmark follows the method rules in [Section 5](#5-benchmark-design).

**B-01. Re-run `benchmark_history.py` against hourly summaries**
- [ ] The repo records this as outstanding. Run it on the full year, including `--api-base`
- **Done when:** results are saved and compared with the recorded development timings in [Section 7](#7-baseline-facts-at-commit-08367d3).

**B-02 to B-07. SQL against MongoDB comparisons**
- [ ] Run each one at every data size, with and without indexes where that applies
- [ ] Save the query plans for every case
- **Done when:** each benchmark has a results CSV, a chart where useful and a two-line conclusion saying which database wins, by how much and why.

**B-08. End-to-end API latency**
- [ ] Time `/api/search` and `/api/carparks/{ident}/history` for the 30, 90 and 365-day windows across the five preset destinations
- **Done when:** the median and 95th percentile are recorded and the one-second target is confirmed or refuted.

**B-09. Throughput under concurrent users**
- [ ] Run 1, 5, 10 and 20 concurrent users against `/api/search`
- **Done when:** requests per second and the 95th percentile are recorded for each level.

**B-10. Cold-cache against warm-cache runs**
- [ ] Repeat B-02 and B-03 straight after restarting both databases
- **Done when:** the first-run against steady-state difference is recorded.

### Forecast evaluation

**F-01. Backtest the forecast on the full year**
- [ ] Run `scripts/backtest_forecast.py` on the full year
- [ ] Keep mean absolute error, coverage and the persistence baseline comparison
- **Done when:** the output file and a summary are saved.

**F-02. Error table and chart by forecast horizon**
- **Done when:** the report has a table of mean absolute error by horizon for the historical method against persistence.

**F-03. TinyTimeMixer R2 comparison (optional)**
- [ ] Start only after F-01 and all required B tasks are `DONE`
- [ ] Read hourly summaries for about 50 car parks from MongoDB, run the model, and store the output in a `predictions` collection
- [ ] Compare its error with the historical method and persistence on the same cases
- **Done when:** the error table exists, or the task is marked `DROPPED` with the reason.

### Report and presentation

**R-01. Keep the final report draft in step with `main`**
- [ ] After each main merge, update the facts that changed: tables, counts, test numbers, commit hash
- **Done when:** this is ongoing until submission.

**R-02 to R-04. Fill the report evidence**
- [ ] R-02 replaces the Section 3.3 team note with the benchmark results
- [ ] R-03 fills Appendix G with the environment, sizes, procedure, raw timings and plans
- [ ] R-04 fills the Section 3.2.3 team note with the backtest table
- **Done when:** the matching team notes are deleted.

**R-05. Regenerate report figures**
- [ ] Redraw Figure 3 (ER diagram) once X-01 lands, and Figure 5 once the formal benchmark is done
- **Done when:** the figures match the code at the submission commit.

**R-06. Slides and video segment**
- [ ] Prepare the slides for presentation parts iii (SQL against NoSQL) and iv (performance), with the presenter's name on screen
- **Done when:** the slides are in the team deck.

**R-07. Final submission checks**
- [ ] Delete every team note and update the commit hash and date
- [ ] Check in Word that the body fits within 10 pages
- [ ] Check every number against the repo at the submission commit
- **Done when:** the report is ready to submit.

---

## 5. Benchmark design

**Method rules (apply to every B task)**

- Use the same machine, the same Docker limits and identical data in both databases.
- Do 5 warm-up runs and 30 timed runs per case, rotating the order between cases.
- Record the minimum, median, 95th percentile, maximum, mean and standard deviation.
- Check that both databases return the same result before timing anything.
- Save the query plans: `EXPLAIN (ANALYZE, BUFFERS)` for PostgreSQL and `explain("executionStats")` for MongoDB.
- Record the commit hash, data size, index state and cache state with every result.
- Save raw results as CSV under `docs/benchmarks/results/`.

**Test matrix**

| Task | What is compared | PostgreSQL variant | MongoDB variant | Sizes | Index states | Metrics |
|---|---|---|---|---|---|---|
| B-02 | History retrieval | Select by car park and time range | `find` by car park and time range | 1M, 5M, 20M, full | With and without composite index | Median, p95, rows and bytes returned |
| B-03 | Weekday and hour aggregation | `GROUP BY` weekday and hour | `$group` on raw; summary pipeline | 1M, 5M, 20M, full | With and without index | Median, p95, rows or documents examined |
| B-04 | Latest reading per car park | `DISTINCT ON`; `ROW_NUMBER()` | `$sort` then `$group` with `$first` | 1M, 5M, 20M, full | With and without index | Median, p95 |
| B-05 | Nearby search | Bounding box on `(lat, lon)`; optional PostGIS | Current Python filter; optional `$geoNear` | 2,272 car parks | With and without index | Median, p95 |
| B-06 | Write throughput | `COPY`; batched inserts of 2,000 | `insert_many` or `bulk_write` of 2,000 | Batches and a 1M bulk load | Production indexes | Rows per second |
| B-07 | Storage | Table plus index size | Collection storage plus index size | 1M, 5M, 20M, full | Production indexes | MB and bytes per reading |
| B-08 | API latency | Search and chart endpoints | Same | Full | Production indexes | Median and p95 for 30, 90 and 365 days |
| B-09 | Concurrency | Search endpoint | Same | Full | Production indexes | Requests per second and p95 at 1, 5, 10 and 20 users |
| B-10 | Cache effect | Repeat B-02 and B-03 after a restart | Same | Full | Production indexes | First run against steady state |

---

## 6. Results log

Add one row per completed benchmark case. The raw files hold the full detail.

| Date | Commit | Task | Database | Data size | Index | Median | p95 | Throughput | Raw file | Notes |
|---|---|---|---|---|---|---|---|---|---|---|
| | | | | | | | | | | No runs yet |

---

## 7. Baseline facts at commit `08367d3`

Recorded on 29 October 2026, so later results can be compared with them.

**Tests**
- 389 Python tests and 74 UI workflow tests pass. They use an in-memory store and test doubles, not live databases.

**Data**
- 2,272 HDB car parks in the reference import.
- The one-year archive holds 34,671 snapshots at 15-minute intervals, from 15 September 2025 to 14 September 2026 (98.95 per cent of expected slots).
- The team's full load inserted 66,880,898 readings, skipped 525,122 and rejected 2,138,150 (`docs/VERIFICATION.md`).

**Hourly summaries**
- A rebuild over 6.6 million readings produced 1,657,896 documents in 2 minutes 27 seconds.
- Summary results matched the raw pipelines exactly in 3,544 comparisons.

**Recorded timings**
- These come from the team's two-core test machine with 2.8 million synthetic readings. They are not a controlled benchmark.

| Window | Search, raw | Search, summaries | Chart, raw | Chart, summaries |
|---|---|---|---|---|
| 30 days | 0.65 to 0.79 s | 0.07 to 0.29 s | 0.09 s | 0.02 to 0.03 s |
| 90 days | 1.66 to 1.82 s | 0.09 to 0.11 s | 0.22 s | 0.03 s |
| 365 days | 6.80 to 7.16 s | 0.13 to 0.18 s | 0.74 s | 0.04 to 0.05 s |

- On the real one-year data, a raw 365-day search failed with `MaxTimeMSExpired` after 15 seconds. The full year has not yet been timed with summaries.

**Existing tools on `main`**
- `scripts/benchmark_history.py`: MongoDB only. It compares raw, hourly and server-side strategies for 1, 20 and 70 car parks, with 5 warm-ups and 30 runs. It never touches PostgreSQL and has no index switch.
- `scripts/backtest_forecast.py`: rolling-origin backtest reporting mean absolute error and coverage against persistence. It has not been run on the real data.
- `scripts/audit_dataset.py` and `scripts/verify_core_live.py`: read-only evidence checks. They have not been run live.

**SQL features present**
- One trigger (the append-only audit log), 20 CHECK constraints, one `GROUP BY` with `COUNT`, five `EXISTS` subqueries including a correlated `NOT EXISTS` inside an upsert, and four `FOR UPDATE` row locks.
- No views, no window functions, no `HAVING` and no many-to-many tables.

**Local machine**
- 11 CPU cores, 18 GB RAM, about 64 GB free disk.
- Estimated space for the full year in both databases: 15 to 20 GB.

---

## 8. Done log

Add a dated bullet for every task completed, dropped or materially changed.

- **29 Oct 2026:** Branch created from `main` at `08367d3`.
- **29 Oct 2026:** Both test suites verified at `08367d3`: 389 Python and 74 UI tests pass.
- **29 Oct 2026:** Gap analysis of the code against the submitted progress report and the project brief completed. The findings are the X tasks and the SQL and benchmark tasks above.
- **29 Oct 2026:** Final report draft v0.1 built on the xSite template. The body is 10 pages, with five figures drawn from the code and yellow team notes marking the A+ gaps. It is kept outside the repo for now, together with its figure and build scripts.

---

## 9. Main sync log

| Date | `main` commit merged | Notable changes from teammates | Effect on tasks |
|---|---|---|---|
| 29 Oct 2026 | `08367d3` | Branch point | None |

---

## 10. A+ checklist

| Rubric wording | Met by | Status |
|---|---|---|
| "Rigorous comparison between the SQL and NoSQL implementations" | B-02 to B-07 on identical data, sizes and machine | `TODO` |
| Performance analysis of "speed and throughput" | B-08, B-09, B-10 | `TODO` |
| "Different implementation for the same function and compare their pros and cons in terms of cost, speed" | Q-03 to Q-05 against N-01, with B-07 for storage cost | `TODO` |
| "Methods, analysis, results, conclusions are clearly stated" and "implications discussed" | A two-line conclusion per benchmark in R-02 | `TODO` |
| "Accurate" application | F-01 and F-02 measured error against a baseline | `TODO` |
| Extra credit: views, aggregates, nested queries | Q-01, Q-02, Q-04 | `TODO` |
| Extra credit: data analytics algorithms | F-01 to F-03, N-03 | `TODO` |
| "Well tested and working" | Parity checks in every benchmark, plus X-04 | `TODO` |
| Reproducible by the marker | Scripts and raw results committed; `PLAN.md` explains how to rerun | `TODO` |

---

## 11. Planned file layout

None of these exist yet. Each is created by the task shown.

| Path | Created by |
|---|---|
| `docs/benchmarks/PLAN.md` | S-03, D-04 |
| `docs/benchmarks/ENVIRONMENT.md` | S-02 |
| `docs/benchmarks/results/*.csv`, `*.json` | D-03, B tasks, F-01 |
| `docs/benchmarks/charts/*.png` | B tasks, F-02 |
| `scripts/bench/` | Q-03 to Q-05, N-01, B tasks |

---

<!-- END OF BENCHMARK TRACKER. The original README follows, unchanged from main. -->

# ParkSmart SG

A working parking decision-support baseline for Singapore: destination search, current availability, estimated cost, historical patterns, arrival-time estimates and adjustable ranking.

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
docker compose up -d --build
docker compose exec api python -m app.ingest reference-auto
docker compose exec api python -m app.ingest once
```

Open http://localhost:8765. Live mode uses a separate port from the demo. The app binds only to localhost. Databases are isolated on the Compose network and use named persistent volumes; they are not published to the host. The included credentials are local-development defaults. `docker compose down` stops the services without deleting stored data.

To enable live registration and sign-in, take a PostgreSQL backup, then install the additive account tables explicitly:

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
- Idempotent MongoDB upserts, car-only filtering, invalid-row rejection, and a unique compound index. Raw readings are retained without automatic expiry. Searches and charts read the `hourly_summaries` collection (one average per car park and hour), which live polling keeps current; see **Hourly summaries** below.
- PostgreSQL reference tables: `operator`, `vehicle_category`, `rate_schedule`, `carpark`. Reference imports preserve any custom rate assignments.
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

## Project layout

```text
app/domain.py       Pricing, distance, forecasts and ranking
app/store.py        PostgreSQL / MongoDB and synthetic demo adapters
app/accounts.py     PostgreSQL accounts, password and session operations
app/ingest.py       Reference import, availability polling, backfill loading and summary rebuilds
app/history.py      History windows, raw reference pipelines and hourly summary pipelines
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
- [Singapore Open Data Licence](https://data.gov.sg/open-data-licence).

Public data remains attributed to its source. Synthetic demo data is generated locally and is kept separate from the live databases.
