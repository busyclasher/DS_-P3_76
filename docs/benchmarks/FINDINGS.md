# Benchmark findings (B-15)

PostgreSQL 16 and MongoDB 7 compared on the same parking readings, the same machine and the same resources. Recorded on 30 and 31 October 2026.

## How the tests were run

- **Data.** Synthetic readings shaped like the real dataset: the real HDB car parks and their real capacities, one reading every 15 minutes for 365 days, with a daily cycle and noise. The one-year archive is not in Git (B-02), so it is used as soon as it is available, with `python -m scripts.bench.run_all --source real --raw-dir <folder>`. Four sizes: 1M, 5M, 20M and 66.9M readings (the real archive's size). Both databases hold exactly the same rows, checked by row count and checksum at every size.
- **Fairness.** Each database runs in its own container with 4 CPUs, 3 GB of memory and a 1 GB engine cache ([environment](ENVIRONMENT.md)).
- **Correctness first.** Before anything is timed, every variant of a query must return the same answer as the others.
- **Timing.** 5 warm-up runs and 30 timed runs, reporting the median and the 95th percentile. Cases slower than 2 s use 1 warm-up and 5 runs, cases slower than 30 s a single run, and both engines stop a query at 120 s. The `runs` column in every CSV shows which rule applied.
- **No index.** To measure a query without its index, PostgreSQL's planner is told not to use indexes (`enable_indexscan`, `enable_bitmapscan` and `enable_indexonlyscan` off) and MongoDB is given `hint({$natural: 1})`. Both force a full scan without dropping an index on 67 million rows. PostgreSQL statements are planned fresh on every run, because a cached prepared plan would ignore those settings.
- **Evidence.** Every result has a CSV in [results](results), the query plans are in [results/plans](results/plans), and the charts are in [charts](charts).

## When to choose which

| Workload | Faster | Margin at 66.9M readings | Why |
|---|---|---|---|
| One car park's history, with an index | PostgreSQL | 50 ms against 1.8 s for a year | Explained below: MongoDB's cache is overrun when one car park's readings are scattered |
| Weekday and hour profile from raw readings | PostgreSQL | 457 ms against 45 s (20 car parks, a year) | Same cause |
| The same profile from precomputed hourly averages | Both, PostgreSQL slightly | Materialized view 134 ms, MongoDB summaries 270 ms | Both read about 52 rows per car park instead of 35,040 |
| Keeping those averages up to date | PostgreSQL | Full rebuild 92 s against 23 minutes | One set-based statement against one aggregation per car park |
| Latest reading per car park | MongoDB | 1.1 ms against 2.6 ms (`LATERAL`) or 2.3 s (`DISTINCT ON`) | MongoDB jumps to the newest entry per car park in its index; in SQL only `LATERAL` does the same |
| Every car park over a time slice | PostgreSQL | 18 ms against 133 ms for a day | Both need an index on time; PostgreSQL's rows are smaller to read |
| Storage | MongoDB | 51 against 84 bytes per reading | MongoDB compresses its data on disk |
| Writes | PostgreSQL | `COPY` 328,407 against `insert_many` 85,288 rows/s | Bulk copy has the least per-row overhead |
| Upserts, the collector's real path | PostgreSQL | 48,579 against 32,113 rows/s | |

Neither database wins everywhere. The application's split holds up: PostgreSQL for related reference data and transactions, MongoDB for append-only readings, provided the readings are read through precomputed summaries. Read raw at this scale, MongoDB is the slower store for per-car-park history.

## Results by benchmark

### B-05: the team's harness, with the new summary strategy (5M)

Forecast for 70 car parks over 365 days: raw readings 11.4 s, hourly pipeline 7.3 s, final pipeline 3.4 s, **stored summaries 104 ms**, 109 times faster than raw. The harness's own parity check passed for every strategy and window. The harness only completes up to 5M on this resource budget: it requires 30 runs of every strategy and a 60 s limit per MongoDB aggregation, and B-07's timings put its raw strategies above that limit from 20M (about 80 s for 70 car parks). [Results](results/B-05-benchmark-history.json)

**Conclusion.** The summaries are what make a one-year history affordable in MongoDB. This is the measured justification for the design change from the progress report's bucket pattern.

### B-06: history retrieval

| Median | 1M | 5M | 20M | 66.9M |
|---|---|---|---|---|
| PostgreSQL, 1 car park, 30 days | 2.8 ms | 7.3 ms | 9.5 ms | 9.1 ms |
| MongoDB, 1 car park, 30 days | 5.2 ms | 7.2 ms | 12.9 ms | 10.0 ms |
| PostgreSQL, 1 car park, 365 days | 26 ms | 47 ms | 48 ms | 50 ms |
| MongoDB, 1 car park, 365 days | 59 ms | 73 ms | 1,055 ms | 1,842 ms |
| PostgreSQL, index off, 30 days | 23 ms | 85 ms | 335 ms | 2,655 ms |
| MongoDB, index off, 30 days | 208 ms | 978 ms | 4,837 ms | 19,130 ms |

**Conclusion.** With an index, both databases keep short histories flat as data grows 66 times. For a full year MongoDB falls behind from 20M readings, for the reason below. Without an index both grow in proportion to the data, and PostgreSQL's parallel scan is about seven times faster than MongoDB's collection scan. [Results](results/B-06-history.csv), [chart](charts/B-06-history-scaling.png)

### Why MongoDB slows down on per-car-park reads

Readings arrive in time order, one poll of every car park at a time, so at full size the readings of one car park sit about 1,909 rows apart. The query plans show the effect directly: for one car park's year (35,037 readings), PostgreSQL reads 6,472 heap pages at 1M but **35,037 at full size**, one page per reading. Its 8 KB pages make that about 280 MB, which still fits its 1 GB cache, so the query stays at 50 ms. MongoDB examines the same 35,037 documents at every size, but WiredTiger caches data in much larger pages, so touching that many scattered documents needs more than its 1 GB cache and it keeps reading from disk. At 1M, where everything fits in the cache, the two are close.

This is an interpretation of the measurements, supported by the plans and by three checks: the slowdown starts once the data outgrows the cache; MongoDB's native time-series collection, which groups each car park's readings together, answers the same 30-day history faster than the normal collection (B-12); and the hourly summaries, which read 52 documents instead of 35,040, remove the problem entirely (B-05, B-07).

### B-07: weekday and hour profile, four ways, plus the cost of precomputing

| Median at 66.9M | 1 car park, 365 days | 20 car parks, 365 days |
|---|---|---|
| PostgreSQL `GROUP BY` on raw readings | 55 ms | 457 ms |
| PostgreSQL materialized view | 7.6 ms | 134 ms |
| MongoDB pipeline on raw readings | 2,343 ms | 44,954 ms |
| MongoDB pipeline on hourly summaries | 13.9 ms | 270 ms |

| Keeping them current | 1M | 5M | 20M | 66.9M |
|---|---|---|---|---|
| PostgreSQL materialized view, full build | 0.9 s | 6.0 s | 19.1 s | 92 s |
| PostgreSQL `REFRESH MATERIALIZED VIEW CONCURRENTLY` | 2.1 s | 11.7 s | 42.9 s | 217 s |
| MongoDB summaries, full rebuild (the application's command) | 2.8 s | 15.5 s | 223 s | 1,392 s |

All four versions return identical results at every size. **Conclusion.** Precomputing is essential in both databases at this scale. PostgreSQL's materialized view is both faster to query and much cheaper to rebuild; the concurrent refresh costs about twice a plain one in exchange for not blocking readers. The application avoids full MongoDB rebuilds in normal running by refreshing only the hours each live write touches. [Results](results/B-07-aggregation.csv), [build costs](results/B-07-precompute.csv), [charts](charts/B-07-aggregation.png)

### B-08: latest reading per car park

| Median at 66.9M, 70 car parks, indexed | |
|---|---|
| MongoDB `$sort` + `$group` with `$first` (the application's pipeline) | 1.1 ms |
| PostgreSQL `LATERAL ... LIMIT 1` | 2.6 ms |
| PostgreSQL `ROW_NUMBER()` | 2,313 ms |
| PostgreSQL `DISTINCT ON` | 2,347 ms |

**Conclusion.** How the SQL is written matters a thousand times more than which database runs it. `DISTINCT ON` and `ROW_NUMBER()` read and sort every reading of those car parks; `LATERAL` probes the index once per car park, as MongoDB does. The flip side: with the index forced off, `LATERAL` becomes the slowest, at 83 s for 20 car parks, because each probe turns into a full scan. [Results](results/B-08-latest.csv), [chart](charts/B-08-latest.png)

### B-09: nearby search

On the real 2,273 car parks, the application's Python filter takes 3.5 ms and SQL with the coordinate index 1.3 ms. On a 100 times copy (227,300 rows) Python takes 218 ms against 8.8 ms in SQL. **Conclusion.** At today's size the Python filter is fine; filtering inside PostgreSQL becomes worth it as the table grows. [Results](results/B-09-nearby.csv)

### B-10: write speed

| One poll of 2,000 readings | Indexed | No index |
|---|---|---|
| PostgreSQL `COPY` | 328,407 rows/s | 484,262 rows/s |
| PostgreSQL `executemany` INSERT | 87,604 rows/s | 109,951 rows/s |
| MongoDB `insert_many` | 85,288 rows/s | 202,020 rows/s |
| PostgreSQL upsert (`ON CONFLICT DO UPDATE`) | 48,579 rows/s | |
| MongoDB upsert (`bulk_write` of `UpdateOne`, the collector's path) | 32,113 rows/s | |

Loading 1M readings into an empty store takes 1.6 s in PostgreSQL and 5.5 s in MongoDB when the index is built afterwards, and 1.9 s and 7.4 s when it exists during the load. **Conclusion.** Indexes cost 20 to 58 per cent of write speed, and both databases handle a live poll in well under 0.1 s, so writes are not a constraint for this application. [Results](results/B-10-writes.csv), [chart](charts/B-10-writes.png)

### B-11: storage

PostgreSQL uses 83.7 bytes per reading including its primary key, MongoDB 51.1 bytes including both of its indexes, at every size. At full size that is 5.3 GB against 3.3 GB. MongoDB's data is 8.0 GB before compression. **Conclusion.** MongoDB stores the same readings in about 39 per cent less space because it compresses them. [Results](results/B-11-storage.csv), [chart](charts/B-11-storage.png)

### B-12: storage built for time-series data

| At 66.9M | One hour, all car parks | One day, all car parks | Size |
|---|---|---|---|
| PostgreSQL, no time index | 2,096 ms | 2,200 ms | |
| PostgreSQL, B-tree on time | 2.3 ms | 17.7 ms | 458 MB |
| PostgreSQL, BRIN on time | 2.7 ms | 24.0 ms | 0.125 MB |
| MongoDB, no time index | 24,267 ms | 24,752 ms | |
| MongoDB, timestamp index | 5.9 ms | 133 ms | 549 MB |
| MongoDB, native time-series collection | 328 ms | 343 ms | 112 MB for all the data |

For one car park's 30-day history, the time-series collection takes 4.8 ms against 8.3 ms for the normal collection. **Conclusion.** BRIN gives almost the speed of a B-tree at about 1/3,600 of its size, because the readings are stored in time order. MongoDB's time-series collection is about 29 times smaller than the normal collection and faster per car park, but slower for a slice across every car park, because it has to unpack around 1,900 buckets. [Results](results/B-12-timeseries.csv), [structures](results/B-12-structures.csv), [chart](charts/B-12-timeseries.png)

### B-13: end-to-end API latency at 66.9M readings

Search's 95th percentile is at most 83 ms across the five preset destinations and the 30, 90 and 365-day windows, and the history chart's at most 12 ms. **The one-second target is met with a wide margin**, and a longer window costs almost nothing because search reads summaries. [Results](results/B-13-api.csv), [chart](charts/B-13-api.png)

### B-14: concurrent users

| Users | Requests per second | 95th percentile |
|---|---|---|
| 1 | 20 | 67 ms |
| 5 | 27 | 232 ms |
| 10 | 27 | 483 ms |
| 20 | 28 | 867 ms |

Throughput levels off at about 28 requests per second from 5 users, and latency then grows with the queue: 20 users at 28 requests per second predicts 0.7 s, matching the measured 0.72 s median. Writing readings at 60 times the collector's real rate made no measurable difference, and there were no errors. **Conclusion.** The limit is the single application process, not either database, so scaling out means more application workers. [Results](results/B-14-concurrency.csv), [chart](charts/B-14-concurrency.png)

### Also measured

- **Cost estimate in SQL (A-06).** PostgreSQL priced 1,096 stays in one set-based query in 487 ms, against 1,355 ms for the application's Python estimator, with identical results to the cent.
- **Loading the full dataset (B-03).** PostgreSQL `COPY` took 76 s plus 52 s to build its primary key; MongoDB `insert_many` took 321 s plus 84 s for its indexes.

## Caveats

- **Synthetic data.** Real readings are noisier, with gaps and frozen sensors. Query plans and scaling behaviour should carry over, but compression ratios, especially the time-series collection's, are probably better here than on real data. Re-run with `--source real` once the archive is available; the real-data path was tested on a sample of real readings.
- **One laptop.** Results come from one Apple M3 Pro shared with other applications. Medians are stable; 95th percentiles vary more. One B-08 pass overlapped a system sleep and was discarded and re-run.
- **One memory budget.** Both engines had a 1 GB cache. More memory would narrow MongoDB's per-car-park gap at full size; the comparison is fair at this budget, not universal.
- **Application process.** The API ran as a single process, as it does in the team's Compose file.

## Reproduce

```sh
pip install -r scripts/bench/requirements.txt
python -m scripts.bench.run_all                                      # synthetic data, every benchmark
python -m scripts.bench.run_all --source real --raw-dir <raw folder> # the real one-year archive
python -m scripts.bench.charts                                       # redraw the charts
```
