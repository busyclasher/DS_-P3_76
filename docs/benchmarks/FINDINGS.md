# Benchmark findings (B-15)

PostgreSQL 16 and MongoDB 7 compared on the same parking readings, the same machine and the same resources. Recorded on 31 October 2026, in one run of `python -m scripts.bench.run_all` on the branch after merging main's motorcycle and URA work.

## How the tests were run

- **Data.** Synthetic readings shaped like the real dataset: the real HDB car parks and their real capacities, one reading every 15 minutes for 365 days, with a daily cycle and noise. The one-year archive is not in Git (B-02), so it is used as soon as it is available, with `python -m scripts.bench.run_all --source real --raw-dir <folder>`. Four sizes: 1M, 5M, 20M and 66.9M readings (the real archive's size). Both databases hold exactly the same rows, checked by row count, checksum and the first and last timestamp read back from each, at every size.
- **Fairness.** Each database runs in its own container with 4 CPUs, 3 GB of memory and a 1 GB engine cache ([environment](ENVIRONMENT.md)).
- **Correctness first.** Before anything is timed, every variant of a query must return the same answer as the others.
- **Application code.** Every result comes from the branch after merging main's motorcycle, URA, tariff and planning-area work. Search therefore runs its current query, including the planning-area join and HDB's published tariffs (16 Central Area car parks, the rest standard), which the benchmark setup loads exactly as the application's own setup does.
- **Timing.** 5 warm-up runs and 30 timed runs, reporting the median and the 95th percentile. Cases slower than 2 s use 1 warm-up and 5 runs, cases slower than 30 s a single run, and both engines stop a query at 120 s. The `runs` column in every CSV shows which rule applied.
- **No index.** To measure a query without its index, PostgreSQL's planner is told not to use indexes (`enable_indexscan`, `enable_bitmapscan` and `enable_indexonlyscan` off) and MongoDB is given `hint({$natural: 1})`. Both force a full scan without dropping an index on 67 million rows. PostgreSQL statements are planned fresh on every run, because a cached prepared plan would ignore those settings.
- **Evidence.** Every result has a CSV in [results](results), with every individual timed run in [results/timings](results/timings), the query plans in [results/plans](results/plans) and the charts in [charts](charts). The run's [manifest](results/manifest.json) records the commit, machine, container limits, the memory settings read back from both servers, the datasets with their observed time span, the car parks and windows used, and every index definition. Inventories of the application schema taken [before](results/inventory-before.json) and [after](results/inventory-after.json) the run, on the benchmark databases and on the local live stack, show the run changed nothing in the application's schema.

## When to choose which

| Workload | Faster | Margin at 66.9M readings | Why |
|---|---|---|---|
| One car park's history, with an index | PostgreSQL | 51 ms against 2.3 s for a year | Explained below: MongoDB's cache is overrun when one car park's readings are scattered |
| Weekday and hour profile from raw readings | PostgreSQL | 400 ms against 46 s (20 car parks, a year) | Same cause |
| The same profile from precomputed hourly averages | Both, PostgreSQL slightly | Materialized view 118 ms, MongoDB summaries 236 ms | Both read about 52 rows per car park instead of 35,040 |
| Keeping those averages up to date | PostgreSQL | Full rebuild 87 s against 23 minutes | One set-based statement against one aggregation per car park |
| Latest reading per car park | MongoDB | 1.0 ms against 2.1 ms (`LATERAL`) or 2.3 s (`DISTINCT ON`) | MongoDB jumps to the newest entry per car park in its index; in SQL only `LATERAL` does the same |
| Every car park over a time slice | PostgreSQL | 19 ms against 132 ms for a day | Both need an index on time; PostgreSQL's rows are smaller to read |
| Storage | MongoDB | 51 against 84 bytes per reading | MongoDB compresses its data on disk |
| Writes | PostgreSQL | `COPY` 330,579 against `insert_many` 130,976 rows/s | Bulk copy has the least per-row overhead |
| Upserts, the collector's real path | PostgreSQL | 49,480 against 35,430 rows/s | |

Neither database wins everywhere. The application's split holds up: PostgreSQL for related reference data and transactions, MongoDB for append-only readings, provided the readings are read through precomputed summaries. Read raw at this scale, MongoDB is the slower store for per-car-park history.

## Results by benchmark

### B-05: the team's harness, with the new summary strategy (5M)

Forecast for 70 car parks over 365 days: raw readings 11.1 s, hourly pipeline 7.6 s, final pipeline 3.3 s, **stored summaries 99 ms**, 112 times faster than raw. The harness's API check put search's 95th percentile at most 79 ms. The harness's own parity check passed for every strategy and window. The harness only completes up to 5M on this resource budget: it requires 30 runs of every strategy and a 60 s limit per MongoDB aggregation, and B-07's timings put its raw strategies above that limit from 20M (about 80 s for 70 car parks). [Results](results/B-05-benchmark-history.json)

**Conclusion.** The summaries are what make a one-year history affordable in MongoDB. This is the measured justification for the design change from the progress report's bucket pattern.

### B-06: history retrieval

| Median | 1M | 5M | 20M | 66.9M |
|---|---|---|---|---|
| PostgreSQL, 1 car park, 30 days | 3.6 ms | 5.1 ms | 4.3 ms | 7.0 ms |
| MongoDB, 1 car park, 30 days | 6.1 ms | 7.3 ms | 7.8 ms | 9.9 ms |
| PostgreSQL, 1 car park, 365 days | 28 ms | 44 ms | 49 ms | 51 ms |
| MongoDB, 1 car park, 365 days | 69 ms | 69 ms | 1,026 ms | 2,314 ms |
| PostgreSQL, index off, 30 days | 25 ms | 96 ms | 325 ms | 2,468 ms |
| MongoDB, index off, 30 days | 217 ms | 1,075 ms | 4,923 ms | 19,807 ms |

**Conclusion.** With an index, both databases keep short histories flat as data grows 66 times. For a full year MongoDB falls behind from 20M readings, for the reason below. Without an index both grow in proportion to the data, and PostgreSQL's parallel scan is about eight times faster than MongoDB's collection scan. [Results](results/B-06-history.csv), [chart](charts/B-06-history-scaling.png)

### Why MongoDB slows down on per-car-park reads

Readings arrive in time order, one poll of every car park at a time, so at full size the readings of one car park sit about 1,909 rows apart. The query plans show the effect directly: for one car park's year (35,040 readings), PostgreSQL reads 6,473 heap pages at 1M but **35,040 at full size**, one page per reading. Its 8 KB pages make that about 280 MB, which still fits its 1 GB cache (the plan shows every page as a cache hit), so the query stays at 51 ms. MongoDB examines the same 35,040 documents at every size, but WiredTiger caches data in much larger pages, so touching that many scattered documents needs more than its 1 GB cache and it keeps reading from disk. At 1M, where everything fits in the cache, the two are close.

This is an interpretation of the measurements, supported by the plans and by four checks: neither engine spilled any operation to disk at any size, so working memory is not the cause (PostgreSQL's largest hash aggregate used 30 MB in one batch, and MongoDB reported no spill); the slowdown starts once the data outgrows the cache; MongoDB's native time-series collection, which groups each car park's readings together, answers the same 30-day history faster than the normal collection (B-12); and the hourly summaries, which read 52 documents instead of 35,040, remove the problem entirely (B-05, B-07).

### B-07: weekday and hour profile, four ways, plus the cost of precomputing

| Median at 66.9M | 1 car park, 365 days | 20 car parks, 365 days |
|---|---|---|
| PostgreSQL `GROUP BY` on raw readings | 50 ms | 400 ms |
| PostgreSQL materialized view | 7.3 ms | 118 ms |
| MongoDB pipeline on raw readings | 1,924 ms | 46,151 ms |
| MongoDB pipeline on hourly summaries | 12.7 ms | 236 ms |

| Keeping them current | 1M | 5M | 20M | 66.9M |
|---|---|---|---|---|
| PostgreSQL materialized view, full build | 1.1 s | 7.1 s | 19.9 s | 87 s |
| PostgreSQL `REFRESH MATERIALIZED VIEW CONCURRENTLY` | 2.3 s | 12.4 s | 42.8 s | 204 s |
| MongoDB summaries, full rebuild (the application's command) | 3.1 s | 15.7 s | 230 s | 1,369 s |

All four versions return identical results at every size. **Conclusion.** Precomputing is essential in both databases at this scale. PostgreSQL's materialized view is both faster to query and much cheaper to rebuild; the concurrent refresh costs about twice a plain one in exchange for not blocking readers. The application avoids full MongoDB rebuilds in normal running by refreshing only the hours each live write touches. [Results](results/B-07-aggregation.csv), [build costs](results/B-07-precompute.csv), [charts](charts/B-07-aggregation.png)

### B-08: latest reading per car park

| Median at 66.9M, 70 car parks, indexed | |
|---|---|
| MongoDB `$sort` + `$group` with `$first` (the application's pipeline) | 1.0 ms |
| PostgreSQL `LATERAL ... LIMIT 1` | 2.1 ms |
| PostgreSQL `ROW_NUMBER()` | 2,359 ms |
| PostgreSQL `DISTINCT ON` | 2,340 ms |

**Conclusion.** How the SQL is written matters a thousand times more than which database runs it. `DISTINCT ON` and `ROW_NUMBER()` read and sort every reading of those car parks; `LATERAL` probes the index once per car park, as MongoDB does. The flip side: with the index forced off, `LATERAL` becomes the slowest, at 87 s for 20 car parks, because each probe turns into a full scan. [Results](results/B-08-latest.csv), [chart](charts/B-08-latest.png)

### B-09: nearby search

On the real 2,273 HDB car parks, the application's Python filter takes 3.5 ms and SQL with the coordinate index 1.6 ms. On a 100 times copy (227,300 rows) Python takes 223 ms against 9.3 ms in SQL. **Conclusion.** At today's size the Python filter is fine; filtering inside PostgreSQL becomes worth it as the table grows. [Results](results/B-09-nearby.csv)

### B-10: write speed

| One poll of 2,000 readings | Indexed | No index |
|---|---|---|
| PostgreSQL `COPY` | 330,579 rows/s | 484,262 rows/s |
| PostgreSQL `executemany` INSERT | 74,184 rows/s | 105,820 rows/s |
| MongoDB `insert_many` | 130,976 rows/s | 192,123 rows/s |
| PostgreSQL upsert (`ON CONFLICT DO UPDATE`) | 49,480 rows/s | |
| MongoDB upsert (`bulk_write` of `UpdateOne`, the collector's path) | 35,430 rows/s | |

Loading 1M readings into an empty store takes 1.8 s in PostgreSQL and 5.6 s in MongoDB when the index is built afterwards, and 2.1 s and 7.6 s when it exists during the load. The batch timings vary between runs (MongoDB's indexed `insert_many` measured 85,288 rows/s in the previous run), so the ranking is reliable and the exact rates less so. **Conclusion.** Indexes cost about 30 per cent of write speed in both databases, and both databases handle a live poll in well under 0.1 s, so writes are not a constraint for this application. [Results](results/B-10-writes.csv), [chart](charts/B-10-writes.png)

### B-11: storage

PostgreSQL uses 83.7 bytes per reading including its primary key, MongoDB 51.1 bytes including both of its indexes, at every size. At full size that is 5.3 GB against 3.3 GB. MongoDB's data is 8.0 GB before compression. **Conclusion.** MongoDB stores the same readings in about 39 per cent less space because it compresses them. [Results](results/B-11-storage.csv), [chart](charts/B-11-storage.png)

### B-12: storage built for time-series data

| At 66.9M | One hour, all car parks | One day, all car parks | Size |
|---|---|---|---|
| PostgreSQL, no time index | 2,085 ms | 2,221 ms | |
| PostgreSQL, B-tree on time | 2.2 ms | 19.2 ms | 458 MB |
| PostgreSQL, BRIN on time | 3.1 ms | 23.0 ms | 0.125 MB |
| MongoDB, no time index | 24,242 ms | 24,868 ms | |
| MongoDB, timestamp index | 6.8 ms | 132 ms | 549 MB |
| MongoDB, native time-series collection | 327 ms | 344 ms | 109 MB for all the data |

For one car park's 30-day history, the time-series collection takes 5.0 ms against 8.3 ms for the normal collection. **Conclusion.** BRIN gives almost the speed of a B-tree at about 1/3,700 of its size, because the readings are stored in time order. MongoDB's time-series collection is about 30 times smaller than the normal collection and faster per car park, but slower for a slice across every car park, because it has to unpack around 1,900 buckets. [Results](results/B-12-timeseries.csv), [structures](results/B-12-structures.csv), [chart](charts/B-12-timeseries.png)

### B-13: end-to-end API latency at 66.9M readings

Search's 95th percentile is at most 124 ms across the five preset destinations and the 30, 90 and 365-day windows, and the history chart's at most 13 ms. **The one-second target is met with a wide margin**, and a longer window costs almost nothing because search reads summaries. Search lists only car parks that allow parking at the arrival time, which the benchmark sets one hour after the run starts. This run's arrival was at about 07:15, so up to 104 car parks were returned and priced; the previous run, on the code before main's merge, had a night-time arrival, returned at most 86 and peaked at 83 ms. Search cost grows with the number of car parks it returns, not with the history window. [Results](results/B-13-api.csv), [chart](charts/B-13-api.png)

### B-14: concurrent users

| Users | Requests per second | Median | 95th percentile |
|---|---|---|---|
| 1 | 16 | 64 ms | 79 ms |
| 5 | 21 | 236 ms | 290 ms |
| 10 | 22 | 458 ms | 558 ms |
| 20 | 21 | 944 ms | 1,157 ms |

Throughput levels off at about 21 requests per second from 5 users, and latency then grows with the queue: 20 users at 21 requests per second predicts 0.95 s, matching the measured 0.94 s median. Writing readings at 60 times the collector's real rate made no measurable difference, and there were no errors. **Conclusion.** The limit is the single application process, not either database, so scaling out means more application workers. Up to 10 simultaneous searches stay under one second at the 95th percentile; at 20 they do not (1.16 s). The previous run, with a night-time arrival and fewer car parks per search, reached 28 requests per second and stayed under one second at 20 users, which shows the ceiling depends on how much work each search does. [Results](results/B-14-concurrency.csv), [chart](charts/B-14-concurrency.png)

### Also measured

- **Cost estimate in SQL (A-06).** The SQL function now prices every tariff kind the application has: HDB's per-minute rates, motorcycle sessions and URA's time bands. One set-based query priced 3,548 stays in 4.8 s against 10.5 s for the application's Python estimator, with identical results to the cent, including the 436 stays whose cost is unknown because part of the stay has no published rate.
- **Loading the full dataset (B-03).** PostgreSQL `COPY` took 80 s plus 55 s to build its primary key; MongoDB `insert_many` took 323 s plus 93 s for its indexes. Both databases hold 66,891,360 readings for 1,909 car parks from the same first to the same last timestamp, read back from each.

## Caveats

- **Synthetic data.** Real readings are noisier, with gaps and frozen sensors. Query plans and scaling behaviour should carry over, but compression ratios, especially the time-series collection's, are probably better here than on real data. Re-run with `--source real` once the archive is available; the real-data path was tested on a sample of real readings.
- **One laptop.** Results come from one Apple M3 Pro shared with other applications, with the team's local stack running its usual five-minute collector. Sleep was blocked for the whole run (`caffeinate`). Medians are stable between runs; 95th percentiles and write rates vary more.
- **One memory budget.** Both engines had a 1 GB cache. More memory would narrow MongoDB's per-car-park gap at full size; the comparison is fair at this budget, not universal.
- **Application process.** The API ran as a single process, as it does in the team's Compose file.
- **Time of day.** B-13 and B-14 set the arrival one hour after the run, and search lists only car parks that allow parking then, so a daytime run prices more car parks per search than a night-time one. Compare those results between runs at a similar time of day.
- **Cars only.** The datasets hold car lots. Motorcycle readings use the same collection and query path with their own summary collection and identical indexes; on the local live stack 208 car parks report motorcycle lots against 2,005 with car lots, so motorcycle latency is bounded by the car results. URA car parks are not loaded, because their import needs a URA access key; search and B-09 cover the 2,273 HDB car parks.
- **Equal settings, not equal memory.** Both engines have the same container and the same 1 GB cache, but PostgreSQL's `work_mem` applies per sort or hash operation and per worker, and MongoDB has its own per-stage limits, so working memory is not identical. The [environment](ENVIRONMENT.md) explains this, and the plans record whether any operation spilled to disk; in this run none did.

## Reproduce

```sh
pip install -r scripts/bench/requirements.txt
python -m scripts.bench.run_all                                      # synthetic data, every benchmark
python -m scripts.bench.run_all --source real --raw-dir <raw folder> # the real one-year archive
python -m scripts.bench.charts                                       # redraw the charts
```
