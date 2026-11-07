# B-01: Local stack on the latest main

Run on 5 November 2026 at 14:40 to 14:45 (Singapore time), at commit `bc03d54`: the branch after merging main at `4959dc2` (query optimisations), with the fixes that merge needed. The app and collector were stopped from the backup until the schema was applied, so nothing was written in between. They had been stopped for about 42 hours before this: Docker had been shut down, the database containers stopped first, and the collector then exited because it could not reach PostgreSQL.

| Step | Result |
|---|---|
| Start only `postgres` and `mongo` | App and collector stay stopped, so the backups and the restore check see the same data |
| PostgreSQL backup (`pg_dump -Fc`) | 704 KB, restored into a throwaway PostgreSQL 16 container: 2,272 car parks and 208 motorcycle tariff links, matching live |
| MongoDB backup (`mongodump --archive`) | 294 MB, restored into a throwaway MongoDB 7 container: 2,034,179 readings, 251,174 car and 13,925 motorcycle hourly summaries, matching live |
| Rebuild both images (`docker compose build api ingestor`) | Built from the merged code |
| `python -m app.schema check` | `missing`: the 4 indexes the optimisations added (`carpark_operator_id_idx`, `carpark_rate_id_idx`, `carpark_id_1_timestamp_-1`, `location_2dsphere`); nothing incompatible |
| `python -m app.schema apply` | `ready` |
| `python -m app.schema check` | `ready`, no missing objects, no warnings |
| Start `api` and `ingestor` | Started; no expiry index on `availability_readings` (only `_id_`, the unique compound index and the two new ones) |
| `python -m app.ingest summaries` | Car summaries for 2,005 car parks and motorcycle summaries for 208, in under a minute; 253,156 and 14,132 documents, filling the hours missed while the collector was down |
| `/api/health` | Every component `ready` |

**Not run.** The motorcycle backfill needs the one-year archive, which is not on this machine (B-02), and the URA import needs a URA access key, which is not set.

**Earlier findings.** On 30 October (main at `638a10d`) rebuilding only the `api` image was not enough: the `ingestor` image still ran old collector code, which recreated the 90-day expiry index on start. Rebuild both images before starting services:

```sh
docker compose build api ingestor
```

Backups are kept outside the repository in `~/Y2S1/parksmart-local-backups/` (`postgres-20261105-1441.dump`, `mongo-20261105-1441.archive`, and the earlier pairs).
