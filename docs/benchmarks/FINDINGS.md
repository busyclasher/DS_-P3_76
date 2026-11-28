# Benchmark findings (B-15)

PostgreSQL 16 and MongoDB 7 compared on the same parking readings, the same machine and the same resources. Recorded on 9 November 2026, in one run of `python -m scripts.bench.run_all` (00:18 to 03:12, Singapore time) at commit `bd65b65` on the schema release branch (`codex/schema-completion`), which includes main. That code carries three changes made on 8 November: the capacity sync writes a whole poll in one statement, the two unused MongoDB reading indexes are retired, and the latest reading is one query again. Their effect is measured against the runs of 5 November (after main's query optimisations of 4 November) and 7 November (the schema release), whose figures are quoted where they are compared. B-13 and B-14 were repeated after the run with a daytime arrival, because the run reached them at 02:44, when search lists fewer car parks (see Caveats). They were then run again on the evening of 9 November at commit `2e212cb`, where search and the cost route price through PostgreSQL (`quote_carparks`) instead of the Python estimator, with main's code (`0851239`, Python pricing) run alongside as a control; the B-13 and B-14 figures reported are from that evening. The checks on the local live stack (B-01, A-01 and A-06's managed pricing) are from 8 November, plus a check of the SQL-priced routes on live data on 9 November. B-13 and B-14, and the live A-01 and A-06 checks, were rerun on 19 November after the relational tariff cutover; that section gives the effect, and the B-13 and B-14 sections below give the new figures.

## Real data (measured 27 and 28 November)

The whole suite was run again on the real readings: `run_all --source real --arrival 11:00`, with results in [results-real](results-real) and charts in [charts-real](charts-real). The history from 15 September 2025 to 27 November 2026 was rebuilt from data.gov.sg's historical snapshots (B-02) and copied into the benchmark archive; the full size is every car-lot reading of the same 1,909 car parks, 79,309,386 readings over 14.5 months, identical in both databases (row counts and the first and last timestamp read back from each). The run started at 21:25 on 27 November at commit `18fc0c4` with this branch's loader change (the archive is read in time order, see below). The laptop slept at 23:48, during B-07 at full size, when its battery ran out with the lid closed; the remaining steps were run from 07:34 on 28 November on mains power against the same loaded data (the full size was still in both databases, row counts checked). B-07 was timed again from the start, so every figure comes from mains power, and the [run log](results-real/B-16-run-log.json) records both parts. The application code is that of main: the later commits change only the browser theme and two standalone scripts. All parity checks pass (A-02 to A-07) and the application schema inventories before and after are unchanged.

| Benchmark (full size unless stated) | Synthetic, 66.9M (9 to 19 Nov) | Real, 79.3M (27 and 28 Nov) |
|---|---|---|
| B-06 history, 1 car park, 365 days: PostgreSQL / MongoDB | 49 ms / 3.0 s | 57 ms / 2.9 s |
| B-07 weekday and hour profile, 20 car parks, 365 days: `GROUP BY` on raw readings | 427 ms | 9.4 s |
| B-07 the same: materialized view / MongoDB summaries | 135 / 252 ms | 177 / 285 ms |
| B-07 the same: MongoDB pipeline on raw readings | 43 s | 96 s |
| B-07 rebuilding the averages: materialized view / MongoDB summaries | 109 s / 34 min | 101 s / 41 min |
| B-08 latest reading, 70 car parks: MongoDB / `LATERAL` / `DISTINCT ON` | 1.0 ms / 2.1 ms / 2.8 s | 1.2 ms / 2.3 ms / 18.5 s |
| B-11 storage per reading: PostgreSQL / MongoDB | 83.7 / 51.1 bytes | 83.7 / 54.9 bytes |
| B-12 every car park, one day: B-tree / BRIN / MongoDB timestamp index / time-series collection | 20 / 24 / 151 / 354 ms | 20 / 26 / 175 / 445 ms |
| B-12 index size: B-tree / BRIN on time; MongoDB time-series collection | 458 / 0.125 MB; 106 MB | 862 / 0.141 MB; 229 MB |
| B-13 slowest search (Tampines Central, 365 days), 95th percentile | 146 ms | 177 ms |
| B-14 throughput at 20 users; 95th percentile at 20 users | 27 requests/s; 0.91 s | 21 requests/s; 1.31 s |
| B-05 the team's harness at 5M: summaries / raw strategy | 109 ms / 10.2 s | 102 ms / 10.7 s |

**Every winner is the same.** PostgreSQL is still faster for raw history, raw profiles, time slices, writes and rebuilding the averages; MongoDB still finds the latest reading fastest and stores readings in less space; and both precomputed versions answer the profile about 50 times faster than the raw readings. The one-second target for a single search (B-13) is met with a wide margin.

**What changed is the layout of the readings on disk.** In the synthetic data every car park has a reading at the same 15-minute marks, so a page of the table holds the readings of neighbouring car parks for the same moment. Real car parks report at their own times, so sorting by time interleaves them: the 20 car parks' 705,324 readings for a year sit on 257,135 table pages, against 39,279 pages for 700,780 readings in the synthetic data (the `Heap Blocks` of the two [plans](results-real/plans/B-07-full.json)). Reading 6.5 times as many pages makes PostgreSQL's raw profile 22 times slower and MongoDB's raw pipeline twice as slow, and makes `DISTINCT ON`, which reads every reading of the 70 car parks (381,711 pages, almost all from disk, against 50,438 already in memory), 6.6 times slower. Queries that read the newest entry per car park or the precomputed averages barely move. The same spread doubles the B-tree on time (each reading has its own timestamp instead of sharing one of 35,040) and gives MongoDB's time-series collection more buckets (80,337 against 68,724). This is the strongest evidence for the application's design: raw readings are expensive to read on real data, and the summaries make that cost irrelevant to search.

**Concurrent users.** Search medians are 89 to 169 ms across the five destinations and three windows (74 to 130 ms on synthetic data), and throughput levels off at about 21 requests per second instead of 27, so 20 simultaneous users now wait 1.31 s at the 95th percentile (0.58 s for 10 users), with 0 errors and the same result while writing. The data is larger (79.3M readings and 4.1 GB in MongoDB, against 66.9M and 3.3 GB) under the same 1 GB cache. The API runs as a single process (see Caveats), so more processes, not a different database, are the way to serve more users at once.

**Loading the archive.** Reading the archive one car park at a time through its unique index read the readings in random order, about 2,000 a second (11 hours for the full size). The loader now reads them through an index on lot type, time and car park (`archive_time_order`, built once in 113 s), close to sequential, and writes each size in time order as the synthetic loader does. The full size then loaded in 23 minutes: PostgreSQL `COPY` 321 s plus 65 s for its key, MongoDB `insert_many` 605 s plus 102 s for its indexes, including the time to read the archive. B-12's BRIN index depends on that order.

The sections below describe the synthetic run in detail; the same CSVs, plans and timings for the real run are in [results-real](results-real).

## How the tests were run

- **Data.** Synthetic readings shaped like the real dataset: the real HDB car parks and their real capacities, one reading every 15 minutes for 365 days, with a daily cycle and noise. The one-year archive is not in Git (B-02), so it is used as soon as it is available, with `python -m scripts.bench.run_all --source real --raw-dir <folder>`. Four sizes: 1M, 5M, 20M and 66.9M readings (the real archive's size). Both databases hold exactly the same rows, checked by row count, checksum and the first and last timestamp read back from each, at every size.
- **Fairness.** Each database runs in its own container with 4 CPUs, 3 GB of memory and a 1 GB engine cache ([environment](ENVIRONMENT.md)).
- **Correctness first.** Before anything is timed, every variant of a query must return the same answer as the others.
- **Application code.** Every result comes from the schema release branch with main merged (B-13 and B-14 from main after the relational tariff cutover, commit `c0bed57`), so search runs its current query, including the `carpark_search` view, the planning-area join and HDB's published tariffs (16 Central Area car parks, the rest standard), which the benchmark setup loads exactly as the application's own setup does. The setup installs the schema with `python -m app.schema migrate`.
- **Timing.** 5 warm-up runs and 30 timed runs, reporting the median and the 95th percentile. Cases slower than 2 s use 1 warm-up and 5 runs, cases slower than 30 s a single run, and both engines stop a query at 120 s. The `runs` column in every CSV shows which rule applied.
- **No index.** To measure a query without its index, PostgreSQL's planner is told not to use indexes (`enable_indexscan`, `enable_bitmapscan` and `enable_indexonlyscan` off) and MongoDB is given `hint({$natural: 1})`. Both force a full scan without dropping an index on 67 million rows. PostgreSQL statements are planned fresh on every run, because a cached prepared plan would ignore those settings.
- **Evidence.** Every result has a CSV in [results](results), with every individual timed run in [results/timings](results/timings), the query plans in [results/plans](results/plans) and the charts in [charts](charts). The run's [manifest](results/manifest.json) records the commit, machine, container limits, the memory settings read back from both servers, the datasets with their observed time span, the car parks and windows used, and every index definition. Inventories of the application schema taken [before](results/inventory-before.json) and [after](results/inventory-after.json) the run, on the benchmark databases and on the local live stack, show the run changed nothing in the application's schema.

## Effect of main's query optimisations (4 November, measured on 5 November)

The optimisations changed five things the benchmarks touch. The merge also restored what they broke (history API fields, a second read of every car park for named destinations, a schema contract that no longer matched) and, so that the team harness could run, the raw forecast pipeline's filter before grouping: grouping every reading first made it exceed the harness's 60-second limit at 5M.

| Change | Measured effect on 5 November | Evidence |
|---|---|---|
| Latest reading: one `find_one` per car park instead of one `$sort` + `$group` pipeline | Same readings, 28 times slower: 31.9 ms against 1.1 ms for 70 car parks at full size | B-08 |
| The same change, end to end | Search medians 24 to 39 ms higher, in step with the car parks returned; throughput 16 instead of 21 requests per second; 10 users at 0.98 s and 20 users at 1.85 s at the 95th percentile | B-13, B-14 |
| Bounding box before the distance check | Coordinate searches 2 times faster on today's 2,273 car parks (1.9 against 3.8 ms) and 15 times faster on a 100 times copy (17 against 250 ms); searches by name gain nothing, because resolving the name reads every car park | B-09 |
| Two more MongoDB indexes on readings (`carpark_id, timestamp` and a `2dsphere` on `location`, a field no reading has) | 0.8 GB more storage at full size (63.6 instead of 51.1 bytes per reading); building the full year's indexes takes 553 s instead of 93 s; no write slowdown measurable at one poll's size | B-11, B-03, B-10 |
| Summary rebuild computing the date fields from every reading | The full MongoDB rebuild took 40 minutes instead of 23; unchanged up to 20M | B-07 |

**Conclusion.** For what users do, the changes were a net slowdown at this data size: the latest-reading rewrite cost more than the bounding box saved, because the search benchmarks (like the app's preset destinations) resolve a name and read every car park anyway. The bounding box pays off for coordinate searches and would matter more with many more car parks. The extra indexes cost storage and build time without a query that uses them. The latest reading's single query and the retirement of the two indexes were adopted on 8 November; the last of these sections measures the result.

## Effect of the schema release (measured on 7 November)

The schema release adds migrations, current capacities, favourites and typed tariff tables with SQL pricing. Four things it changes were measured.

| Change | Measured effect on 7 November | Evidence |
|---|---|---|
| Migrating an existing database | 2 s on the local stack (`migrate --dry-run`, then `migrate`), after backups were restore-checked; every table and collection count unchanged, schema check `ready` with no warnings | B-01 |
| Search | The same results as main's code for all 20 preset searches, and the same car park rows for cars and motorcycles | A-01 |
| Capacity sync on every collector poll | 1.67 s per poll of 2,203 readings, against 75 ms for the MongoDB upsert and 81 ms for the summary refresh, so a poll's write took 1.8 s instead of about 0.16 s. The sync ran two statements per car park (a read, then an upsert), about 4,400 per poll | B-10 |
| Capacity sync on the backfill | 2.79 s per batch of 19,827 readings against 171 ms for `insert_many`; over the one-year archive (about 3,370 batches) roughly 2.6 hours on top of about 10 minutes of inserting | B-10 |
| SQL pricing (`quote_carparks`, used by search from 9 November) | The same quote, field for field, as the Python estimator for all 1,203 car parks priced (five destinations, cars and motorcycles, three stays). For a 2-hour stay it is slower (Tampines Central, 109 car parks: 37.7 against 16.5 ms on 8 November); for a 10-hour overnight stay it is faster (55.2 against 95.7 ms), because the Python estimator steps through every minute | A-06 |

**Conclusion.** The release costs nothing on the read side and migrates safely. Its one measurable cost was the capacity sync, negligible for live polling but hours when reloading the year. The set-based write suggested here was adopted on 8 November (next section). SQL pricing gives the same quotes; adopting it was expected to add 6 to 21 ms to a search for typical stays and save time on long ones, well inside the one-second target. Search adopted it on 9 November; the last of these sections measures the result.

## Effect of the 8 November changes

| Change | Before | 9 November | Evidence |
|---|---|---|---|
| Latest reading: one `$sort` + `$group` query again, instead of one `find_one` per car park | 29.7 ms for 70 car parks at full size, 9.3 ms for 20 | 1.0 ms and 0.67 ms, 30 and 14 times faster, with the same readings | B-08 |
| The same change, end to end | Search medians 59 to 117 ms on 5 November (30-day window); 16 requests per second | Search medians 54 to 87 ms with the same car parks, 5 to 30 ms lower; 18 requests per second | B-13, B-14 at commit `0f024ba`, reproduced by the control run in the next section |
| Two unused MongoDB reading indexes retired | 63.6 bytes per reading, 4.1 GB at full size; index build 553 s | 51.1 bytes, 3.3 GB; 105 s | B-11, B-03 |
| Capacity sync: one read and one multi-row upsert per poll, instead of a read and an upsert per car park | 1,667 ms per collector poll (whole write 1,817 ms) | 67.6 ms (whole write 214 ms), 25 times faster | B-10 |
| The same on the backfill | 2,789 ms per 19,827-reading batch, about 2.6 hours over the year | 1,007 ms, about an hour | B-10 |

On the local stack, the first poll after the change took about 0.5 s from fetch to stored, against 1.5 s on 7 November, and search still returns exactly main's results for all 20 preset searches (B-01, A-01). The retired indexes are no longer declared: `python -m app.schema check` reports them where they still exist, `apply` and `migrate` drop them, and normal startup leaves them alone.

**Conclusion.** The costs measured on 5 and 7 November are gone. Search is 5 to 30 ms faster per request than on 5 November and close to its 31 October speed, and throughput rose from 16 to 18 requests per second (21 on 31 October; this run does not show where the rest went). MongoDB's storage and index build are back to their figures before 4 November, and the capacity sync now takes about 70 ms of each five-minute poll interval. What remains on the backfill is reading each car park's latest reading back from MongoDB, one `find_one` per car park. Two 4 November changes stay: the bounding box, which speeds coordinate searches (B-09), and the summary rebuild's date computation for every reading; the full MongoDB rebuild took 34 minutes, against 40 on 5 November and 23 on 31 October (B-07).

## Effect of SQL pricing in search (measured on 9 November)

From commit `2e212cb`, `/api/search` prices every eligible car park in one PostgreSQL statement (`quote_carparks`) and `/api/carparks/{id}/cost` uses the same call, where both used the Python estimator before. Both versions were run back to back on the same full-size data with an 11:00 arrival: main's code at `0851239` as the control ([B-13](results/B-13-api-python-pricing.csv), [B-14](results/B-14-concurrency-python-pricing.csv)), then the SQL-priced code ([B-13](results/B-13-api-20261109.csv), [B-14](results/B-14-concurrency-20261109.csv)).

| Measure | Python pricing (control) | SQL pricing | Evidence |
|---|---|---|---|
| Search median, 30-day window | 52 to 85 ms | 74 to 116 ms, 20 to 35 ms higher (Tiong Bahru Market 71 against 99 ms, Tampines Central 85 against 116 ms) | B-13 |
| Search, all windows | Medians 52 to 95 ms, 95th percentile at most 130 ms | Medians 71 to 134 ms, 95th percentile at most 283 ms | B-13 |
| History chart | 95th percentile at most 17 ms | At most 45 ms; it does not price, so the difference is noise | B-13 |
| One user | 15.2 requests per second, median 65 ms | 10.5 requests per second, median 97 ms | B-14 |
| 10 users | 20.7 requests per second, 95th percentile 588 ms | 27.1 requests per second, 448 ms | B-14 |
| 20 users | 20.0 requests per second, 95th percentile 1,312 ms (1,241 ms while writing) | 26.8 requests per second, 948 ms (982 ms while writing) | B-14 |
| Same quotes on live data | | 30 searches (five destinations, cars and motorcycles, 2-hour, 3-hour and 10-hour overnight stays): 1,086 quotes identical to the running Python-priced API, the cost route equal to search's quote for all 42 car parks checked, no errors | Live stack |

On the live stack every one of the 2,272 car parks has a car tariff and every car park with motorcycle lots has a motorcycle tariff, so the new rule that a missing tariff fails the whole search (there is no Python fallback) is not triggered by today's data.

**Conclusion.** SQL pricing makes a single search slower and the application faster under load. One search costs 20 to 35 ms more, more than the 6 to 21 ms A-06 measured for the pricing query alone, and still far inside the one-second target. With several users the effect reverses: throughput rises from about 20 to 27 requests per second, and 20 simultaneous searches stay under one second at the 95th percentile (0.95 s against 1.31 s). This fits B-14's finding that the single application process is the limit: the Python estimator steps through every minute of every stay inside that process, one request at a time, while PostgreSQL prices concurrent searches on its own CPUs.

## Effect of the relational tariff cutover (measured on 19 November)

The cutover (pull request 9, merged as `c0bed57`) makes the three typed tariff tables the only price store, moves car assignments into `carpark_tariff` beside motorcycles, rebuilds each tariff's JSON with `tariff_rules()`, and adds a completeness check (`tariff_assert_complete`) to every `tariff_quote` call. The previous code cannot run on the new schema, so the control ran first: main's code at `79dbbb7` on the full-size benchmark data ([B-13](results/B-13-api-before-cutover.csv), [B-14](results/B-14-concurrency-before-cutover.csv)); the benchmark database was then migrated with `python -m app.schema migrate` and the new code ran on the same data ([B-13](results/B-13-api.csv), [B-14](results/B-14-concurrency.csv)), all between 05:43 and 05:54 Singapore time with an 11:00 arrival. The control's B-13 was repeated with nothing else running on the machine and the repeat is the one kept. Both kept B-13 runs saw identical data; the B-14 control's writer added about 20,000 readings (0.03 per cent) before the new code's B-14 ran.

| Measure | Previous code (control) | After the cutover | Evidence |
|---|---|---|---|
| Search medians, all windows | 64 to 113 ms | 74 to 130 ms, 8 to 19 ms (12 to 22 per cent) higher | B-13 |
| Search 95th percentile | At most 130 ms | At most 146 ms | B-13 |
| History chart, 95th percentile | At most 20 ms | At most 14 ms; it does not price, so the difference is noise | B-13 |
| One user | 11.4 requests per second, median 89 ms | 9.7 requests per second, median 103 ms | B-14 |
| 20 users | 27.7 requests per second, 95th percentile 884 ms (907 ms while writing) | 27.2 requests per second, 905 ms (946 ms while writing) | B-14 |
| SQL pricing alone, live data | 15 to 55 ms per car search (8 November) | 17 to 65 ms, 8 to 29 per cent more; all 1,203 quotes identical | A-06 |
| Search query on live data | | Store query identical to the direct junction join for 2,272 car rows and 208 motorcycle rows | A-01 |

**Conclusion.** The cutover costs about 14 ms per search (median of the 15 cases), most of it in pricing: each quote now also runs the completeness check, which reads the tariff's rows again, and A-06 measures the pricing query alone 8 to 29 per cent slower (11 ms more for the largest search). The rest is the car-park read, which now rebuilds each distinct tariff's JSON once per query; rebuilding it once per car park had doubled search time before the merge (found and fixed, recorded in `docs/VERIFICATION.md`). Under load the single application process stays the limit, so throughput barely moves (27.2 against 27.7 requests per second) and 20 users stay under one second at the 95th percentile.

## When to choose which

| Workload | Faster | Margin at 66.9M readings | Why |
|---|---|---|---|
| One car park's history, with an index | PostgreSQL | 49 ms against 3.0 s for a year | Explained below: MongoDB's cache is overrun when one car park's readings are scattered |
| Weekday and hour profile from raw readings | PostgreSQL | 427 ms against 43 s (20 car parks, a year) | Same cause |
| The same profile from precomputed hourly averages | Both, PostgreSQL slightly | Materialized view 135 ms, MongoDB summaries 252 ms | Both read about 52 rows per car park instead of 35,040 |
| Keeping those averages up to date | PostgreSQL | Full rebuild 109 s against 34 minutes | One set-based statement against one aggregation per car park |
| Latest reading per car park | MongoDB | 1.0 ms against 2.1 ms (`LATERAL`) or 2.8 s (`DISTINCT ON`) | MongoDB jumps to the newest entry per car park in its index; in SQL only `LATERAL` does the same. The application uses this query again since 8 November (one `find_one` per car park took 30 ms) |
| Every car park over a time slice | PostgreSQL | 20 ms against 151 ms for a day | Both need an index on time; PostgreSQL's rows are smaller to read |
| Storage | MongoDB | 51 against 84 bytes per reading | MongoDB compresses its data on disk |
| Writes | PostgreSQL | `COPY` 295,421 against `insert_many` 120,337 rows/s, with the unique key | Bulk copy has the least per-row overhead |
| Upserts, the collector's real path | PostgreSQL | 44,524 against 31,944 rows/s | |

Neither database wins everywhere. The application's split holds up: PostgreSQL for related reference data and transactions, MongoDB for append-only readings, provided the readings are read through precomputed summaries. Read raw at this scale, MongoDB is the slower store for per-car-park history.

## Results by benchmark

### B-05: the team's harness, with the new summary strategy (5M)

Forecast for 70 car parks over 365 days: raw readings 10.2 s, hourly pipeline 8.1 s, final pipeline 3.6 s, **stored summaries 109 ms**, 94 times faster than raw. The harness's API check put search's 95th percentile at most 149 ms (76 ms or less for every window but the 7-day one). The final pipeline only completes because its filter before grouping was restored after main's 4 November changes; with every reading grouped first it exceeded the 60-second limit. The harness's own parity check passed for every strategy and window. The harness only completes up to 5M on this resource budget: it requires 30 runs of every strategy and a 60 s limit per MongoDB aggregation, and B-07's timings put its raw strategies above that limit from 20M (about 80 s for 70 car parks). [Results](results/B-05-benchmark-history.json)

**Conclusion.** The summaries are what make a one-year history affordable in MongoDB. This is the measured justification for the design change from the progress report's bucket pattern.

### B-06: history retrieval

| Median | 1M | 5M | 20M | 66.9M |
|---|---|---|---|---|
| PostgreSQL, 1 car park, 30 days | 2.8 ms | 7.8 ms | 4.5 ms | 4.7 ms |
| MongoDB, 1 car park, 30 days | 5.0 ms | 7.4 ms | 7.8 ms | 9.0 ms |
| PostgreSQL, 1 car park, 365 days | 29 ms | 49 ms | 53 ms | 49 ms |
| MongoDB, 1 car park, 365 days | 63 ms | 77 ms | 1,138 ms | 2,972 ms |
| PostgreSQL, index off, 30 days | 34 ms | 91 ms | 351 ms | 2,909 ms |
| MongoDB, index off, 30 days | 185 ms | 898 ms | 6,001 ms | 26,568 ms |

**Conclusion.** With an index, both databases keep short histories flat as data grows 66 times. For a full year MongoDB falls behind from 20M readings, for the reason below. Without an index both grow in proportion to the data, and PostgreSQL's parallel scan is about nine times faster than MongoDB's collection scan at full size. [Results](results/B-06-history.csv), [chart](charts/B-06-history-scaling.png)

### Why MongoDB slows down on per-car-park reads

Readings arrive in time order, one poll of every car park at a time, so at full size the readings of one car park sit about 1,909 rows apart. The query plans show the effect directly: for one car park's year (35,039 readings), PostgreSQL reads 6,472 heap pages at 1M but **35,039 at full size**, one page per reading. Its 8 KB pages make that about 280 MB, which still fits its 1 GB cache (the plan shows every page as a cache hit), so the query stays at 49 ms. MongoDB examines the same 35,039 documents at every size, but WiredTiger caches data in much larger pages, so touching that many scattered documents needs more than its 1 GB cache and it keeps reading from disk. At 1M, where everything fits in the cache, the two are close.

This is an interpretation of the measurements, supported by the plans and by four checks: neither engine spilled any history or profile operation to disk at any size, so working memory is not the cause; the slowdown starts once the data outgrows the cache; MongoDB's native time-series collection, which groups each car park's readings together, answers the same 30-day history faster than the normal collection (B-12); and the hourly summaries, which read 52 documents instead of 35,040, remove the problem entirely (B-05, B-07).

### B-07: weekday and hour profile, four ways, plus the cost of precomputing

| Median at 66.9M | 1 car park, 365 days | 20 car parks, 365 days |
|---|---|---|
| PostgreSQL `GROUP BY` on raw readings | 59 ms | 427 ms |
| PostgreSQL materialized view | 7.4 ms | 135 ms |
| MongoDB pipeline on raw readings | 2,455 ms | 42,784 ms |
| MongoDB pipeline on hourly summaries | 12.8 ms | 252 ms |

| Keeping them current | 1M | 5M | 20M | 66.9M |
|---|---|---|---|---|
| PostgreSQL materialized view, full build | 1.0 s | 5.5 s | 23.5 s | 109 s |
| PostgreSQL `REFRESH MATERIALIZED VIEW CONCURRENTLY` | 2.3 s | 14.1 s | 49.8 s | 240 s |
| MongoDB summaries, full rebuild (the application's command) | 3.6 s | 18.4 s | 275 s | 2,024 s |

All four versions return identical results at every size. **Conclusion.** Precomputing is essential in both databases at this scale. PostgreSQL's materialized view is both faster to query and much cheaper to rebuild; the concurrent refresh costs about twice a plain one in exchange for not blocking readers. The application avoids full MongoDB rebuilds in normal running by refreshing only the hours each live write touches. The full MongoDB rebuild took 34 minutes, against 40 on 5 November and 23 on 31 October (a second rebuild after the run, for the B-13 repeat, took 30 minutes); up to 20M the runs are within about 20 per cent of each other, so the extra cost appears once the data outgrows the cache. Retiring the two reading indexes on 8 November coincides with part of the 5 November increase going away; the rest is consistent with the rebuild pipeline evaluating three date expressions for every reading rather than once per hour, a 4 November change that stays. This run cannot separate the two. [Results](results/B-07-aggregation.csv), [build costs](results/B-07-precompute.csv), [charts](charts/B-07-aggregation.png)

### B-08: latest reading per car park

| Median at 66.9M, 70 car parks, indexed | |
|---|---|
| MongoDB `$sort` + `$group` with `$first` | 1.0 ms |
| The application's `LiveStore.latest` (this query, since 8 November) | 1.0 ms |
| MongoDB `find_one` per car park (the application's method from 4 to 8 November) | 29.7 ms |
| PostgreSQL `LATERAL ... LIMIT 1` | 2.1 ms |
| PostgreSQL `ROW_NUMBER()` | 2,829 ms |
| PostgreSQL `DISTINCT ON` | 2,767 ms |

**Conclusion.** How the query is written matters a thousand times more than which database runs it. `DISTINCT ON` and `ROW_NUMBER()` read and sort every reading of those car parks (2.5 million rows for 70 car parks at full size, a sort that spills 80 MB to disk); `LATERAL` probes the index once per car park, and MongoDB's pipeline jumps to the newest index entry per car park (`DISTINCT_SCAN` in its plan). The flip side: with the index forced off, `LATERAL` becomes the slowest, at 89 s for 20 car parks, because each probe turns into a full scan. The same lesson applies within MongoDB: one `find_one` per car park returns exactly the pipeline's readings but pays a round trip for each car park, 30 times slower for 70 car parks and 14 times for 20 (9.3 against 0.67 ms). The benchmark times the application's own method directly, so it always measures what the application runs. [Results](results/B-08-latest.csv), [chart](charts/B-08-latest.png)

### B-09: nearby search

Since 4 November the application takes two paths. A destination given by name reads every car park to resolve the name and filters that list in Python: 3.8 ms on the real 2,273 HDB car parks, 240 ms on a 100 times copy (227,300 rows). A destination given by coordinates selects a bounding box on the indexed coordinates in SQL and checks the exact distance in Python: 1.7 ms and 17 ms. Doing both in SQL takes 1.7 ms and 10 ms. **Conclusion.** At today's size every method is fast; the bounding box is what keeps coordinate searches fast as the table grows, and name searches would need the box applied after resolving the name to gain the same. [Results](results/B-09-nearby.csv)

### B-10: write speed

| One poll of 2,000 readings | Indexed | No index |
|---|---|---|
| PostgreSQL `COPY` | 295,421 rows/s | 490,196 rows/s |
| PostgreSQL `executemany` INSERT | 77,489 rows/s | 82,203 rows/s |
| MongoDB `insert_many` | 120,337 rows/s | 199,005 rows/s |
| PostgreSQL upsert (`ON CONFLICT DO UPDATE`) | 44,524 rows/s | |
| MongoDB upsert (`bulk_write` of `UpdateOne`, the collector's path) | 31,944 rows/s | |

Loading 1M readings into an empty store takes 1.7 s in PostgreSQL and 6.0 s in MongoDB when the index is built afterwards, and 2.5 s and 8.0 s when it exists during the load. Batch rates vary between runs: MongoDB's `insert_many` with the unique key measured 69,085 rows/s on 5 November, in a run where the first MongoDB case was slow whatever its indexes, and 130,976 rows/s on 31 October. The ranking is reliable and the exact rates less so. Since 8 November the application declares only the unique index on readings, so the earlier test of its full index set no longer applies. **Conclusion.** Indexes cost PostgreSQL 6 to 40 per cent of its write speed and MongoDB about 40 per cent, and both databases handle a live poll in well under 0.1 s, so writes are not a constraint for this application. [Results](results/B-10-writes.csv), [chart](charts/B-10-writes.png)

**Capacity sync.** The application's own write methods were timed against the benchmark containers, with the schema release's DDL in a temporary schema and a copy of the HDB car parks. A poll is one reading per car park (2,203: 1,995 car parks for cars, 208 for motorcycles), at 5-minute steps; a backfill batch is the loader's 20,000-reading batch (19,827, nine polls).

| Median per call (95th percentile) | MongoDB write | Summary refresh | Capacity sync | Whole call |
|---|---|---|---|---|
| Collector poll (`write_readings`), 30 polls | 65.5 ms (105) | 80.3 ms (109) | 67.6 ms (81.7) | 214 ms (314) |
| Backfill batch (`insert_readings`), 10 batches | 147 ms (160) | not run | 1,007 ms (1,156) | 1,154 ms (1,293) |

On 7 November, with a read and an upsert per car park, the sync took 1,667 ms per poll and 2,789 ms per batch. Since 8 November it reads the stored capacities in one statement and writes every changed one in a single `INSERT ... ON CONFLICT` over `unnest` arrays, sorted by key so that concurrent writers lock rows in the same order. Most of the backfill's remaining second is reading each car park's latest reading back from MongoDB, one `find_one` per car park; over the archive's roughly 3,370 batches the sync now adds about an hour instead of 2.6 hours. The first call, which fills an empty capacity table, is reported separately in the CSV and is in line with the rest. [Results](results/B-10-capacity-sync.csv)

### B-11: storage

PostgreSQL uses 83.7 bytes per reading including its primary key, MongoDB 51.1 bytes including its two indexes (`_id` and the unique key), at every size. At full size that is 5.3 GB against 3.3 GB. MongoDB's data is 8.0 GB before compression. From 4 to 8 November the application declared two more indexes on readings, which raised MongoDB to 63.6 bytes per reading (4.1 GB); retiring them brought it back. **Conclusion.** MongoDB stores the same readings in about 39 per cent less space because it compresses them; its two indexes are 46 per cent of what it stores, 0.7 GB of that for `_id` alone. [Results](results/B-11-storage.csv), [chart](charts/B-11-storage.png)

### B-12: storage built for time-series data

| At 66.9M | One hour, all car parks | One day, all car parks | Size |
|---|---|---|---|
| PostgreSQL, no time index | 3,083 ms | 3,663 ms | |
| PostgreSQL, B-tree on time | 2.1 ms | 19.7 ms | 458 MB |
| PostgreSQL, BRIN on time | 2.8 ms | 24.3 ms | 0.125 MB |
| MongoDB, no time index | 25,890 ms | 27,951 ms | |
| MongoDB, timestamp index | 5.9 ms | 151 ms | 549 MB |
| MongoDB, native time-series collection | 337 ms | 354 ms | 106 MB for all the data |

For one car park's 30-day history, the time-series collection takes 6.9 ms against 11.1 ms for the normal collection. **Conclusion.** BRIN gives almost the speed of a B-tree at about 1/3,700 of its size, because the readings are stored in time order. MongoDB's time-series collection is about 31 times smaller than the normal collection with its indexes (106 MB against 3.3 GB) and faster per car park, but slower for a slice across every car park, because it has to unpack around 1,900 buckets. [Results](results/B-12-timeseries.csv), [structures](results/B-12-structures.csv), [chart](charts/B-12-timeseries.png)

### B-13: end-to-end API latency at 66.9M readings

After the relational tariff cutover (19 November), search's 95th percentile is at most 146 ms across the five preset destinations and the 30, 90 and 365-day windows (medians 74 to 130 ms), and the history chart's at most 14 ms. On 9 November, with search first priced in SQL, the figures were at most 283 ms (medians 71 to 134 ms) and 45 ms. **The one-second target is met with a wide margin**, and a longer window costs little because search reads summaries. The arrival is 11:00, so search returns the same car parks as on 5 November (up to 104 per search). Against the Python-priced control run the same evening, search medians are 18 to 52 ms higher (previous section). The 8 November code, measured that morning with Python pricing, had search medians 5 to 30 ms lower than on 5 November in the 30-day window, in step with the car parks returned: 73 against 91 ms for 71 results at Tiong Bahru Market, 87 against 117 ms for 104 at Tampines Central. That is about 0.3 ms per car park, close to what B-08 measures for the per-car-park method the application used from 4 to 8 November. On 31 October, before that method, the same two searches took 67 and 78 ms. [Results](results/B-13-api.csv), [control before the cutover](results/B-13-api-before-cutover.csv), [9 November results](results/B-13-api-20261109.csv), [control with Python pricing](results/B-13-api-python-pricing.csv), [chart](charts/B-13-api.png)

### B-14: concurrent users

| Users | Requests per second | Median | 95th percentile |
|---|---|---|---|
| 1 | 9.7 | 103 ms | 132 ms |
| 5 | 22.4 | 222 ms | 292 ms |
| 10 | 27.0 | 367 ms | 447 ms |
| 20 | 27.2 | 728 ms | 905 ms |

Measured on 19 November, after the relational tariff cutover, with no requests failing; at 20 users the 9 November figures were 26.8 requests per second and 948 ms. With search priced in SQL, throughput levels off at about 27 requests per second from 10 users, and latency then grows with the queue: 20 users at 27 requests per second predicts 0.74 s, the measured median. Writing readings at 60 times the collector's real rate made little difference (26.6 against 27.2 requests per second at 20 users), and there were no errors. **Conclusion.** The limit is the single application process, not either database, so scaling out means more application workers. 20 simultaneous searches stay under one second at the 95th percentile (0.91 s, 0.95 s while writing). With Python pricing, throughput levelled off at about 20 requests per second in the control run that evening and 18 that morning, and 20 users reached 1.3 s; moving the pricing into PostgreSQL takes that work out of the application process. Throughput was 16 requests per second on 5 November, with the per-car-park latest reading, and 21 on 31 October. [Results](results/B-14-concurrency.csv), [control before the cutover](results/B-14-concurrency-before-cutover.csv), [9 November results](results/B-14-concurrency-20261109.csv), [control with Python pricing](results/B-14-concurrency-python-pricing.csv), [chart](charts/B-14-concurrency.png)

### Also measured

- **Cost estimate in SQL (A-06).** The SQL function prices every tariff kind the application has: HDB's per-minute rates, motorcycle sessions and URA's time bands. One set-based query priced 3,548 stays in 4.2 s against 9.3 s for the application's Python estimator, with identical results to the cent, including the 436 stays whose cost is unknown because part of the stay has no published rate. Since the schema release the application also has its own SQL pricing over typed tariff tables. On the local stack on 8 November it gave the same quote as the Python estimator for every car park in every preset search (1,203 quotes), taking, for cars, 15.6 to 37.7 ms per search for 2-hour stays against 5.7 to 16.5 ms in Python, and 22.5 to 55.2 ms against 32.7 to 95.7 ms for a 10-hour overnight stay ([results](results/A-06-managed-pricing-20261108.json); after the relational tariff cutover on 19 November the quotes were identical again and the SQL times 8 to 29 per cent higher, [results](results/A-06-managed-pricing.json)). Search and the cost route use it from 9 November; its effect end to end is in the section on SQL pricing above.
- **Loading the full dataset (B-03).** PostgreSQL `COPY` took 91 s plus 64 s to build its primary key; MongoDB `insert_many` took 345 s plus 105 s for its indexes (553 s from 4 to 8 November, with the two retired indexes; 93 s on 31 October). Both databases hold 66,891,360 readings for 1,909 car parks from the same first to the same last timestamp, read back from each.

## Caveats

- **Synthetic data.** The detailed sections use synthetic readings. The real-data run (above) confirms every winner, but real readings are spread across more pages, so raw reads are slower and MongoDB compresses them less (54.9 against 51.1 bytes per reading); the time-series collection is twice the size.
- **One laptop.** Results come from one Apple M3 Pro shared with other applications, with the team's local stack running its usual five-minute collector. Sleep was blocked for the whole run (`caffeinate`) and the laptop was on mains power; an attempt on 8 November on battery stopped at B-07's full size when the battery ran out. The evening rerun of B-13 and B-14 (about 8 minutes for both versions) ran on battery with Low Power Mode off; its control run on main's code matched the morning's mains-power search medians within 2 ms (Tiong Bahru Market 71 against 73 ms). Medians are stable between runs; 95th percentiles and write rates vary more.
- **One memory budget.** Both engines had a 1 GB cache. More memory would narrow MongoDB's per-car-park gap at full size; the comparison is fair at this budget, not universal.
- **Application process.** The API ran as a single process, as it does in the team's Compose file.
- **Run-to-run variance.** Some results the 8 November changes cannot affect moved between runs: PostgreSQL's concurrent refresh went from 231 to 240 s and its no-index 30-day history from 2.4 to 2.9 s at full size, and MongoDB's raw weekday profile from 50 to 43 s. The same code's B-14 throughput was 18 requests per second in the morning and 20 in the evening control run. Differences of that size (up to about 20 per cent, more for single slow scans) are not attributed to code changes here; the effects in the sections on code changes are either far larger than that or confirmed by a direct measurement (B-08 for the latest reading, B-10 for the capacity sync, the catalogue sizes for storage).
- **Time of day.** Search lists only car parks that allow parking at the arrival, so a night-time arrival prices fewer car parks per search than a daytime one. The run reached B-13 and B-14 at 02:44, when search returned up to 86 car parks instead of 104 (medians 48 to 82 ms, 21 requests per second). Both were repeated at 03:56 with `--arrival 11:00`, after reloading the full dataset (its second entry in the datasets file) and rebuilding its summaries, and those are the 8 November code's figures; the SQL pricing rerun that evening used the same arrival and the same loaded data. Both scripts and `run_all` take `--arrival HH:MM` to fix the arrival for runs at any hour.
- **Cars only.** The datasets hold car lots. Motorcycle readings use the same collection and query path with their own summary collection and identical indexes; on the local live stack 208 car parks report motorcycle lots against about 2,000 with car lots, so motorcycle latency is bounded by the car results. URA car parks are not loaded, because their import needs a URA access key; search and B-09 cover the 2,273 HDB car parks.
- **Equal settings, not equal memory.** Both engines have the same container and the same 1 GB cache, but PostgreSQL's `work_mem` applies per sort or hash operation and per worker, and MongoDB has its own per-stage limits, so working memory is not identical. The [environment](ENVIRONMENT.md) explains this, and the plans record whether any operation spilled to disk. Only one kind did: PostgreSQL's sort for `DISTINCT ON` and `ROW_NUMBER()` in B-08 (34 MB at 1M, 80 MB from 20M), which is part of why those two are slow. No MongoDB stage spilled, and no history, profile or time-slice query in either engine.

## Reproduce

```sh
pip install -r scripts/bench/requirements.txt
python -m scripts.bench.run_all --arrival 11:00                      # synthetic data, every benchmark
python -m scripts.bench.run_all --source real --raw-dir <raw folder> # the real one-year archive
BENCH_RESULTS=docs/benchmarks/results-real BENCH_CHARTS=docs/benchmarks/charts-real \
  python -m scripts.bench.run_all --source real --arrival 11:00     # the real run, into its own folders
python -m scripts.bench.charts                                       # redraw the charts
```
