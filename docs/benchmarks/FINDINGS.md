# Benchmark findings (B-15)

PostgreSQL 16 and MongoDB 7 compared on the same parking readings, the same machine and the same resources. Recorded on 5 November 2026, in one run of `python -m scripts.bench.run_all` on the branch after merging main's query optimisations of 4 November (and, before them, its motorcycle and URA work). The previous run, on 31 October, measured the code before those optimisations; comparing the two shows what they changed. Four results were added on 7 November, after main was merged into the schema release branch (`codex/schema-completion`): the local stack's migration (B-01), search parity (A-01), the release's capacity synchronisation on writes (B-10) and its SQL pricing (A-06). They are marked where they appear. Everything else stands from the 5 November run: the release changes no query that search or the benchmarks time, and A-01 shows search returns the same results.

## How the tests were run

- **Data.** Synthetic readings shaped like the real dataset: the real HDB car parks and their real capacities, one reading every 15 minutes for 365 days, with a daily cycle and noise. The one-year archive is not in Git (B-02), so it is used as soon as it is available, with `python -m scripts.bench.run_all --source real --raw-dir <folder>`. Four sizes: 1M, 5M, 20M and 66.9M readings (the real archive's size). Both databases hold exactly the same rows, checked by row count, checksum and the first and last timestamp read back from each, at every size.
- **Fairness.** Each database runs in its own container with 4 CPUs, 3 GB of memory and a 1 GB engine cache ([environment](ENVIRONMENT.md)).
- **Correctness first.** Before anything is timed, every variant of a query must return the same answer as the others.
- **Application code.** Every result comes from the branch after merging main's motorcycle, URA, tariff and planning-area work and its 4 November query optimisations, with the fixes that merge needed (see the next section). Search therefore runs its current query, including the planning-area join and HDB's published tariffs (16 Central Area car parks, the rest standard), which the benchmark setup loads exactly as the application's own setup does.
- **Timing.** 5 warm-up runs and 30 timed runs, reporting the median and the 95th percentile. Cases slower than 2 s use 1 warm-up and 5 runs, cases slower than 30 s a single run, and both engines stop a query at 120 s. The `runs` column in every CSV shows which rule applied.
- **No index.** To measure a query without its index, PostgreSQL's planner is told not to use indexes (`enable_indexscan`, `enable_bitmapscan` and `enable_indexonlyscan` off) and MongoDB is given `hint({$natural: 1})`. Both force a full scan without dropping an index on 67 million rows. PostgreSQL statements are planned fresh on every run, because a cached prepared plan would ignore those settings.
- **Evidence.** Every result has a CSV in [results](results), with every individual timed run in [results/timings](results/timings), the query plans in [results/plans](results/plans) and the charts in [charts](charts). The run's [manifest](results/manifest.json) records the commit, machine, container limits, the memory settings read back from both servers, the datasets with their observed time span, the car parks and windows used, and every index definition. Inventories of the application schema taken [before](results/inventory-before.json) and [after](results/inventory-after.json) the run, on the benchmark databases and on the local live stack, show the run changed nothing in the application's schema.

## Effect of main's query optimisations (4 November)

The optimisations changed five things the benchmarks touch. The merge also restored what they broke (history API fields, a second read of every car park for named destinations, a schema contract that no longer matched) and, so that the team harness could run, the raw forecast pipeline's filter before grouping: grouping every reading first made it exceed the harness's 60-second limit at 5M.

| Change | Measured effect | Evidence |
|---|---|---|
| Latest reading: one `find_one` per car park instead of one `$sort` + `$group` pipeline | Same readings, 28 times slower: 31.9 ms against 1.1 ms for 70 car parks at full size | B-08 |
| The same change, end to end | Search medians 24 to 39 ms higher, in step with the car parks returned; throughput 16 instead of 21 requests per second; 10 users at 0.98 s and 20 users at 1.85 s at the 95th percentile | B-13, B-14 |
| Bounding box before the distance check | Coordinate searches 2 times faster on today's 2,273 car parks (1.9 against 3.8 ms) and 15 times faster on a 100 times copy (17 against 250 ms); searches by name gain nothing, because resolving the name reads every car park | B-09 |
| Two more MongoDB indexes on readings (`carpark_id, timestamp` and a `2dsphere` on `location`, a field no reading has) | 0.8 GB more storage at full size (63.6 instead of 51.1 bytes per reading); building the full year's indexes takes 553 s instead of 93 s; no write slowdown measurable at one poll's size | B-11, B-03, B-10 |
| Summary rebuild computing the date fields from every reading | The full MongoDB rebuild took 40 minutes instead of 23; unchanged up to 20M | B-07 |

**Conclusion.** For what users do, the changes are a net slowdown at this data size: the latest-reading rewrite costs more than the bounding box saves, because the search benchmarks (like the app's preset destinations) resolve a name and read every car park anyway. The bounding box pays off for coordinate searches and would matter more with many more car parks. The extra indexes cost storage and build time without a query that uses them here. Restoring the single pipeline for the latest reading would recover the lost search time and keep everything else.

## Effect of the schema release (7 November)

The schema release adds migrations, current capacities, favourites and typed tariff tables with SQL pricing. Four things it changes were measured.

| Change | Measured effect | Evidence |
|---|---|---|
| Migrating an existing database | 2 s on the local stack (`migrate --dry-run`, then `migrate`), after backups were restore-checked; every table and collection count unchanged, schema check `ready` with no warnings | B-01 |
| Search | The same results as main's code for all 20 preset searches, and the same car park rows for cars and motorcycles | A-01 |
| Capacity sync on every collector poll | 1.67 s per poll of 2,203 readings, against 75 ms for the MongoDB upsert and 81 ms for the summary refresh, so a poll's write takes 1.8 s instead of about 0.16 s. The sync runs two statements per car park (a read, then an upsert), about 4,400 per poll. At one poll every 5 minutes that is 0.6 per cent of the interval | B-10 |
| Capacity sync on the backfill | 2.79 s per batch of 19,827 readings against 171 ms for `insert_many`: it also reads each car park's latest reading back from MongoDB. Over the one-year archive (about 3,370 batches) that adds roughly 2.6 hours to about 10 minutes of inserting | B-10 |
| SQL pricing (`quote_carparks`, not yet used by search) | The same quote, field for field, as the Python estimator for all 1,203 car parks priced (five destinations, cars and motorcycles, three stays). For a 2-hour stay it is slower (Tampines Central, 109 car parks: 37.7 against 16.6 ms); for a 10-hour overnight stay it is faster (54.9 against 96.2 ms), because the Python estimator steps through every minute | A-06 |

**Conclusion.** The release costs nothing on the read side and migrates safely. Its one measurable cost is the capacity sync: negligible for live polling, but it would add hours to reloading the year. A single set-based upsert per poll or batch would remove most of the per-car-park round trips if that matters. SQL pricing gives the same quotes; adopting it would add 6 to 21 ms to a search for typical stays and save time on long ones, well inside the one-second target.

## When to choose which

| Workload | Faster | Margin at 66.9M readings | Why |
|---|---|---|---|
| One car park's history, with an index | PostgreSQL | 49 ms against 2.7 s for a year | Explained below: MongoDB's cache is overrun when one car park's readings are scattered |
| Weekday and hour profile from raw readings | PostgreSQL | 437 ms against 50 s (20 car parks, a year) | Same cause |
| The same profile from precomputed hourly averages | Both, PostgreSQL slightly | Materialized view 134 ms, MongoDB summaries 263 ms | Both read about 52 rows per car park instead of 35,040 |
| Keeping those averages up to date | PostgreSQL | Full rebuild 105 s against 40 minutes | One set-based statement against one aggregation per car park |
| Latest reading per car park | MongoDB | 1.1 ms against 2.4 ms (`LATERAL`) or 2.8 s (`DISTINCT ON`), if MongoDB uses one pipeline; the app's current `find_one` per car park takes 32 ms | MongoDB jumps to the newest entry per car park in its index; in SQL only `LATERAL` does the same |
| Every car park over a time slice | PostgreSQL | 21 ms against 156 ms for a day | Both need an index on time; PostgreSQL's rows are smaller to read |
| Storage | MongoDB | 64 against 84 bytes per reading (51 before the two extra indexes) | MongoDB compresses its data on disk |
| Writes | PostgreSQL | `COPY` 298,954 against `insert_many` 69,085 to 167,645 rows/s, depending on indexes and test order | Bulk copy has the least per-row overhead |
| Upserts, the collector's real path | PostgreSQL | 42,808 against 28,596 rows/s | |

Neither database wins everywhere. The application's split holds up: PostgreSQL for related reference data and transactions, MongoDB for append-only readings, provided the readings are read through precomputed summaries. Read raw at this scale, MongoDB is the slower store for per-car-park history.

## Results by benchmark

### B-05: the team's harness, with the new summary strategy (5M)

Forecast for 70 car parks over 365 days: raw readings 9.8 s, hourly pipeline 7.7 s, final pipeline 3.3 s, **stored summaries 99 ms**, 98 times faster than raw. The harness's API check put search's 95th percentile at most 98 ms. The final pipeline only completes because its filter before grouping was restored after main's 4 November changes; with every reading grouped first it exceeded the 60-second limit. The harness's own parity check passed for every strategy and window. The harness only completes up to 5M on this resource budget: it requires 30 runs of every strategy and a 60 s limit per MongoDB aggregation, and B-07's timings put its raw strategies above that limit from 20M (about 80 s for 70 car parks). [Results](results/B-05-benchmark-history.json)

**Conclusion.** The summaries are what make a one-year history affordable in MongoDB. This is the measured justification for the design change from the progress report's bucket pattern.

### B-06: history retrieval

| Median | 1M | 5M | 20M | 66.9M |
|---|---|---|---|---|
| PostgreSQL, 1 car park, 30 days | 3.0 ms | 3.9 ms | 5.3 ms | 8.7 ms |
| MongoDB, 1 car park, 30 days | 5.2 ms | 9.4 ms | 10.0 ms | 10.4 ms |
| PostgreSQL, 1 car park, 365 days | 26 ms | 43 ms | 45 ms | 49 ms |
| MongoDB, 1 car park, 365 days | 62 ms | 74 ms | 988 ms | 2,734 ms |
| PostgreSQL, index off, 30 days | 22 ms | 84 ms | 384 ms | 2,380 ms |
| MongoDB, index off, 30 days | 206 ms | 1,056 ms | 5,520 ms | 25,092 ms |

**Conclusion.** With an index, both databases keep short histories flat as data grows 66 times. For a full year MongoDB falls behind from 20M readings, for the reason below. Without an index both grow in proportion to the data, and PostgreSQL's parallel scan is about ten times faster than MongoDB's collection scan. [Results](results/B-06-history.csv), [chart](charts/B-06-history-scaling.png)

### Why MongoDB slows down on per-car-park reads

Readings arrive in time order, one poll of every car park at a time, so at full size the readings of one car park sit about 1,909 rows apart. The query plans show the effect directly: for one car park's year (35,038 readings), PostgreSQL reads 6,472 heap pages at 1M but **35,038 at full size**, one page per reading. Its 8 KB pages make that about 280 MB, which still fits its 1 GB cache (the plan shows every page as a cache hit), so the query stays at 49 ms. MongoDB examines the same 35,038 documents at every size, but WiredTiger caches data in much larger pages, so touching that many scattered documents needs more than its 1 GB cache and it keeps reading from disk. At 1M, where everything fits in the cache, the two are close.

This is an interpretation of the measurements, supported by the plans and by four checks: neither engine spilled any operation to disk at any size, so working memory is not the cause (PostgreSQL's largest hash aggregate used 30 MB in one batch, and MongoDB reported no spill); the slowdown starts once the data outgrows the cache; MongoDB's native time-series collection, which groups each car park's readings together, answers the same 30-day history faster than the normal collection (B-12); and the hourly summaries, which read 52 documents instead of 35,040, remove the problem entirely (B-05, B-07).

### B-07: weekday and hour profile, four ways, plus the cost of precomputing

| Median at 66.9M | 1 car park, 365 days | 20 car parks, 365 days |
|---|---|---|
| PostgreSQL `GROUP BY` on raw readings | 57 ms | 437 ms |
| PostgreSQL materialized view | 8.8 ms | 134 ms |
| MongoDB pipeline on raw readings | 2,919 ms | 49,812 ms |
| MongoDB pipeline on hourly summaries | 17.2 ms | 263 ms |

| Keeping them current | 1M | 5M | 20M | 66.9M |
|---|---|---|---|---|
| PostgreSQL materialized view, full build | 0.9 s | 5.0 s | 19.7 s | 105 s |
| PostgreSQL `REFRESH MATERIALIZED VIEW CONCURRENTLY` | 2.0 s | 11.9 s | 43.6 s | 231 s |
| MongoDB summaries, full rebuild (the application's command) | 2.9 s | 16.2 s | 234 s | 2,379 s |

All four versions return identical results at every size. **Conclusion.** Precomputing is essential in both databases at this scale. PostgreSQL's materialized view is both faster to query and much cheaper to rebuild; the concurrent refresh costs about twice a plain one in exchange for not blocking readers. The application avoids full MongoDB rebuilds in normal running by refreshing only the hours each live write touches. The full MongoDB rebuild took 40 minutes, against 23 in the previous run; up to 20M it is unchanged, so the extra cost appears once the data outgrows the cache. Main's 4 November changes add two possible causes this run cannot separate: the rebuild pipeline now evaluates three date expressions for every reading rather than once per hour, and two more indexes share the 1 GB cache. [Results](results/B-07-aggregation.csv), [build costs](results/B-07-precompute.csv), [charts](charts/B-07-aggregation.png)

### B-08: latest reading per car park

| Median at 66.9M, 70 car parks, indexed | |
|---|---|
| MongoDB `$sort` + `$group` with `$first` (the application's pipeline until 4 November) | 1.1 ms |
| MongoDB `find_one` per car park (the application's method since 4 November) | 31.9 ms |
| PostgreSQL `LATERAL ... LIMIT 1` | 2.4 ms |
| PostgreSQL `ROW_NUMBER()` | 2,798 ms |
| PostgreSQL `DISTINCT ON` | 2,764 ms |

**Conclusion.** How the SQL is written matters a thousand times more than which database runs it. `DISTINCT ON` and `ROW_NUMBER()` read and sort every reading of those car parks; `LATERAL` probes the index once per car park, as MongoDB does. The flip side: with the index forced off, `LATERAL` becomes the slowest, at 85 s for 20 car parks, because each probe turns into a full scan. The same lesson applies to MongoDB: one `find_one` per car park returns exactly the pipeline's readings but pays a round trip for each car park, 28 times slower for 70 car parks (8.0 against 0.8 ms for 20). [Results](results/B-08-latest.csv), [chart](charts/B-08-latest.png)

### B-09: nearby search

Since 4 November the application takes two paths. A destination given by name reads every car park to resolve the name and filters that list in Python: 3.8 ms on the real 2,273 HDB car parks, 250 ms on a 100 times copy (227,300 rows). A destination given by coordinates selects a bounding box on the indexed coordinates in SQL and checks the exact distance in Python: 1.9 ms and 17 ms. Doing both in SQL takes 1.7 ms and 10 ms. **Conclusion.** At today's size every method is fast; the bounding box is what keeps coordinate searches fast as the table grows, and name searches would need the box applied after resolving the name to gain the same. [Results](results/B-09-nearby.csv)

### B-10: write speed

| One poll of 2,000 readings | Indexed | No index |
|---|---|---|
| PostgreSQL `COPY` | 298,954 rows/s | 471,698 rows/s |
| PostgreSQL `executemany` INSERT | 69,541 rows/s | 97,847 rows/s |
| MongoDB `insert_many` | 69,085 rows/s (unique key), 105,485 rows/s (all three application indexes) | 167,645 rows/s |
| PostgreSQL upsert (`ON CONFLICT DO UPDATE`) | 42,808 rows/s | |
| MongoDB upsert (`bulk_write` of `UpdateOne`, the collector's path) | 28,596 rows/s (unique key), 29,573 rows/s (all three) | |

Loading 1M readings into an empty store takes 2.0 s in PostgreSQL and 7.0 s in MongoDB when the index is built afterwards, and 3.3 s and 10.0 s when it exists during the load. The batch figures were measured on an idle machine after the run; the in-run measurement, which followed the full-size tests, showed the same pattern and is kept in [B-10-writes-in-run.csv](results/B-10-writes-in-run.csv). In both, the first MongoDB case runs slower whatever its indexes, and on the collector's upsert path one index and three perform the same, so this test cannot isolate the two extra indexes' write cost at one poll's size; their cost shows in storage (B-11) and index build time (B-03) instead. Batch rates also vary between runs (MongoDB's `insert_many` with the unique key measured 130,976 rows/s on 31 October), so the ranking is reliable and the exact rates less so. **Conclusion.** Indexes cost PostgreSQL 29 to 37 per cent of its write speed and MongoDB 37 to 59 per cent, and both databases handle a live poll in well under 0.1 s, so writes are not a constraint for this application. [Results](results/B-10-writes.csv), [chart](charts/B-10-writes.png)

**Capacity sync (7 November, schema release).** The application's own write methods were timed against the benchmark containers, with the release's DDL in a temporary schema and a copy of the HDB car parks. A poll is one reading per car park (2,203: 1,995 car parks for cars, 208 for motorcycles), at 5-minute steps; a backfill batch is the loader's 20,000-reading batch (19,827, nine polls).

| Median per call (95th percentile) | MongoDB write | Summary refresh | Capacity sync | Whole call |
|---|---|---|---|---|
| Collector poll (`write_readings`), 30 polls | 74.9 ms (95.7) | 80.6 ms (106) | 1,667 ms (1,847) | 1,817 ms (1,991) |
| Backfill batch (`insert_readings`), 10 batches | 170.7 ms (192) | not run | 2,789 ms (2,826) | 2,952 ms (3,011) |

The first call, which fills an empty capacity table, is reported separately in the CSV and is in line with the rest. A repeat of the same test measured the poll's sync at 1,502 ms, so the figure varies by about 10 per cent between runs. The local stack's first poll after migrating logged the same pattern (about 1.5 s from fetch to stored). [Results](results/B-10-capacity-sync.csv)

### B-11: storage

PostgreSQL uses 83.7 bytes per reading including its primary key, MongoDB 63.6 bytes including its four indexes, at every size. At full size that is 5.3 GB against 4.1 GB. MongoDB's data is 8.0 GB before compression. Before main's two extra indexes on 4 November, MongoDB used 51.1 bytes per reading (3.3 GB); the `carpark_id, timestamp` index accounts for the 0.8 GB difference, and the `2dsphere` index stays empty because no reading has a `location` field. **Conclusion.** MongoDB stores the same readings in about 24 per cent less space because it compresses them; its indexes are now more than half of what it stores. [Results](results/B-11-storage.csv), [chart](charts/B-11-storage.png)

### B-12: storage built for time-series data

| At 66.9M | One hour, all car parks | One day, all car parks | Size |
|---|---|---|---|
| PostgreSQL, no time index | 3,967 ms | 2,874 ms | |
| PostgreSQL, B-tree on time | 2.5 ms | 20.6 ms | 458 MB |
| PostgreSQL, BRIN on time | 2.6 ms | 27.8 ms | 0.125 MB |
| MongoDB, no time index | 30,698 ms | 30,914 ms | |
| MongoDB, timestamp index | 5.8 ms | 156 ms | 549 MB |
| MongoDB, native time-series collection | 345 ms | 388 ms | 113 MB for all the data |

For one car park's 30-day history, the time-series collection takes 5.5 ms against 10.8 ms for the normal collection. **Conclusion.** BRIN gives almost the speed of a B-tree at about 1/3,700 of its size, because the readings are stored in time order. MongoDB's time-series collection is about 36 times smaller than the normal collection with its indexes and faster per car park, but slower for a slice across every car park, because it has to unpack around 1,900 buckets. [Results](results/B-12-timeseries.csv), [structures](results/B-12-structures.csv), [chart](charts/B-12-timeseries.png)

### B-13: end-to-end API latency at 66.9M readings

Search's 95th percentile is at most 202 ms across the five preset destinations and the 30, 90 and 365-day windows, and the history chart's at most 22 ms. **The one-second target is met with a wide margin**, and a longer window costs little because search reads summaries. Search lists only car parks that allow parking at the arrival time, which the benchmark sets one hour after the run starts; this run and the previous one both had a daytime arrival and returned nearly the same car parks (up to 104). Against the previous run, search medians are 24 to 39 ms higher and the increase grows with the car parks returned: 91 against 67 ms for 70 results at Tiong Bahru Market, 117 against 78 ms for 104 at Tampines Central. That is the cost B-08 measures for the latest-reading method introduced on 4 November, about 0.4 ms per car park; the bounding box does not apply, because these searches use destination names. [Results](results/B-13-api.csv), [chart](charts/B-13-api.png)

### B-14: concurrent users

| Users | Requests per second | Median | 95th percentile |
|---|---|---|---|
| 1 | 10 | 102 ms | 155 ms |
| 5 | 14 | 377 ms | 537 ms |
| 10 | 15 | 640 ms | 976 ms |
| 20 | 16 | 1,189 ms | 1,854 ms |

Throughput levels off at about 16 requests per second from 5 users, and latency then grows with the queue: 20 users at 16 requests per second predicts 1.25 s, close to the measured 1.19 s median. Writing readings at 60 times the collector's real rate made no measurable difference, and there were no errors. **Conclusion.** The limit is the single application process, not either database, so scaling out means more application workers. Up to 10 simultaneous searches stay just under one second at the 95th percentile (0.98 s); at 20 they do not (1.85 s). Before main's 4 November changes the same test reached 21 requests per second (20 users at 1.16 s), so the slower latest-reading method costs about a quarter of the throughput. [Results](results/B-14-concurrency.csv), [chart](charts/B-14-concurrency.png)

### Also measured

- **Cost estimate in SQL (A-06).** The SQL function now prices every tariff kind the application has: HDB's per-minute rates, motorcycle sessions and URA's time bands. One set-based query priced 3,548 stays in 4.1 s against 9.6 s for the application's Python estimator, with identical results to the cent, including the 436 stays whose cost is unknown because part of the stay has no published rate. Since the schema release (7 November) the application also has its own SQL pricing over typed tariff tables. On the local stack it gave the same quote as the Python estimator for every car park in every preset search (1,203 quotes), taking, for cars, 14 to 41 ms per search for 2- and 3-hour stays against 6 to 26 ms in Python, and 25 to 55 ms against 31 to 96 ms for a 10-hour overnight stay ([results](results/A-06-managed-pricing.json)).
- **Loading the full dataset (B-03).** PostgreSQL `COPY` took 82 s plus 59 s to build its primary key; MongoDB `insert_many` took 325 s plus 553 s for its indexes (93 s before the two extra indexes of 4 November). Both databases hold 66,891,360 readings for 1,909 car parks from the same first to the same last timestamp, read back from each.

## Caveats

- **Synthetic data.** Real readings are noisier, with gaps and frozen sensors. Query plans and scaling behaviour should carry over, but compression ratios, especially the time-series collection's, are probably better here than on real data. Re-run with `--source real` once the archive is available; the real-data path was tested on a sample of real readings.
- **One laptop.** Results come from one Apple M3 Pro shared with other applications, with the team's local stack running its usual five-minute collector. Sleep was blocked for the whole run (`caffeinate`). Medians are stable between runs; 95th percentiles and write rates vary more.
- **One memory budget.** Both engines had a 1 GB cache. More memory would narrow MongoDB's per-car-park gap at full size; the comparison is fair at this budget, not universal.
- **Application process.** The API ran as a single process, as it does in the team's Compose file.
- **Run-to-run variance.** Some results that main's changes cannot affect moved between the two runs: PostgreSQL's materialized view build went from 87 to 105 s and its no-index time slice from 2.1 to 4.0 s. Differences of that size (up to about 20 per cent, more for single slow scans) are not attributed to code changes here; the effects in the section on main's optimisations are either far larger than that or confirmed by a direct measurement (B-08 for search, the catalogue sizes for storage).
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
