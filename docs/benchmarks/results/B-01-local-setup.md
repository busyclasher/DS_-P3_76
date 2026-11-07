# B-01: Local stack on the latest code

Run on 8 November 2026 at 06:11 to 06:13 (Singapore time), followed by A-01 and A-06 on the same stack, at commit `2f47b32` on the schema branch (`codex/schema-completion`): the schema release with main merged, plus the bulk capacity write, the two retired reading indexes and the single-query latest reading. The app and collector were stopped from the counts until the schema had been checked, so nothing was written in between.

| Step | Result |
|---|---|
| Stop `api` and `ingestor` | Writers stopped; counts recorded: 2,272 car parks, 208 motorcycle tariff links, 4 tariffs, 2,272 planning-area links, 2,371,445 readings, 312,977 car and 20,158 motorcycle hourly summaries, 1,987 car and 207 motorcycle capacities |
| Reading indexes before | `_id_`, the unique `(carpark_id, lot_type, timestamp)` index (59.8 MB), `(carpark_id, timestamp)` (59.1 MB) and `location` 2dsphere (0.008 MB: no reading has a `location` field) |
| Backups | PostgreSQL `pg_dump -Fc` 777 KB and MongoDB `mongodump --archive` 346 MB. Not restore-tested this time: the change drops two indexes and no data, and the 7 November pair was restore-tested |
| Rebuild both images (`docker compose build api ingestor`) | Built from `2f47b32` |
| `python -m app.schema check` | `ready`, with two warnings: `retired index` for `carpark_id_1_timestamp_-1` and `location_2dsphere` |
| `python -m app.schema apply` | `ready`; dropped both retired indexes |
| `python -m app.schema check` | `ready`, no missing objects, no warnings |
| Counts after | Unchanged in every table and collection |
| Start `api` and `ingestor` | Started; reading indexes are now `_id_` and the unique compound index only, with no expiry index |
| First poll | 2,195 readings upserted; the capacity sync updated 1,803 capacities, found 383 unchanged and skipped 9 car parks not in the reference list (logged as a warning). About 0.5 s from the start of the poll to stored, against about 1.5 s on 7 November before the bulk write |
| `/api/health` | Every component `ready` |
| A-01 on this stack | Search identical to main's code (`fe203ed`): 2,272 car and 208 motorcycle rows, 20 of 20 API responses. Main's copy was given this branch's index declarations so that its startup would not rebuild the retired indexes; its queries were unchanged |
| A-06 on this stack | SQL pricing identical to the Python estimator on all 1,203 quotes |

**Not run.** `python -m app.ingest summaries` was not needed (the collector was stopped for about a minute). The motorcycle backfill needs the one-year archive, which is not on this machine (B-02), and the URA import needs a URA access key, which is not set.

**Earlier runs.** On 7 November (commit `cfc1641`, the schema release) the live database was recognised as `schema_thirteen` and `python -m app.schema migrate` upgraded it in 2 s with every count unchanged; that pair of backups (`postgres-20261107-2345.dump`, `mongo-20261107-2345.archive`) was restored into throwaway containers and matched live. On 5 November (commit `bc03d54`, after main's query optimisations) `apply` added the 4 indexes those changes declared and the summaries were rebuilt after 42 hours with the collector down. On 30 October (main at `638a10d`) rebuilding only the `api` image was not enough: the `ingestor` image still ran old collector code, which recreated the 90-day expiry index on start. Rebuild both images before starting services:

```sh
docker compose build api ingestor
```

Backups are kept outside the repository in `~/Y2S1/parksmart-local-backups/` (`postgres-20261108-0611.dump`, `mongo-20261108-0611.archive`, and the earlier pairs).
