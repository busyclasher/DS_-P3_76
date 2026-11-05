# B-01: Local stack on the latest main

Run on 31 October 2026 at 03:46 to 03:50 (Singapore time), at commit `6789f22` after merging main at `bb4d1b5` (motorcycles, URA car parks, HDB tariffs and planning areas), on the existing local volumes. The app and collector were stopped from the backup until the schema was applied, so nothing was written in between.

| Step | Result |
|---|---|
| Stop `api` and `ingestor` | Stopped, so the backups and the restore check see the same data |
| PostgreSQL backup (`pg_dump -Fc`) | 86 KB, restored into a throwaway PostgreSQL 16 container: 2,272 car parks, 1 tariff and the `carpark_search` view, matching live |
| MongoDB backup (`mongodump --archive`) | 139 MB, restored into a throwaway MongoDB 7 container: 967,837 readings and 119,256 hourly summaries, matching live |
| Expiry index and TTL monitor | No expiry index on `availability_readings` (only `_id_` and the unique compound index); TTL monitor still disabled |
| Rebuild both images (`docker compose build api ingestor`) | Built from the merged code |
| `python -m app.schema check` | `missing`: 5 PostgreSQL objects (`carpark_tariff`, `planning_area`, `carpark_area`, and the `rate_schedule (id, vehicle_category_id)` unique constraint with its index) and 1 MongoDB collection (`hourly_summaries_motorcycle`); nothing incompatible |
| `python -m app.schema apply` | `ready` |
| `python -m app.schema check` | `ready`, no missing objects, no warnings |
| Start `api` and `ingestor` | The new collector stores motorcycle lots as well (144 motorcycle readings in its first poll) and did not recreate the expiry index |
| `python -m app.ingest tariffs` | HDB's published tariffs installed: 2,272 car parks moved from the unverified default to HDB's verified tariffs, 208 motorcycle links added |
| `python -m app.ingest planning-areas` | 55 planning areas; all 2,272 car parks placed, none outside every boundary |
| `python -m app.ingest summaries` | Car summaries for 2,005 car parks and motorcycle summaries for 208, in under a minute |
| `/api/health` | Every component `ready`, including `vehicle_tariffs` and `planning_areas` |

**Not run.** The motorcycle backfill (`backfill --vehicle motorcycle`) needs the one-year archive, which is not on this machine (B-02), and the URA import needs a URA access key, which is not set. Motorcycle history therefore builds up from live polling only.

**Finding from the first run (30 October, main at `638a10d`).** Rebuilding only the `api` image is not enough. The `ingestor` service has its own image, and the old one still ran the old collector code, which recreated the 90-day expiry index on start. No readings were lost because the TTL monitor is disabled, but the index had to be dropped again. Rebuild both images before starting services:

```sh
docker compose build api ingestor
```

Backups are kept outside the repository in `~/Y2S1/parksmart-local-backups/` (`postgres-20261031-0346.dump`, `mongo-20261031-0346.archive`, and the previous pair from 30 October).
