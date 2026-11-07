# B-01: Local stack on the latest main

Run on 7 November 2026 at 23:44 to 23:48 (Singapore time), at commit `cfc1641`: the schema branch (`codex/schema-completion`) after merging main at `fe203ed`, following the branch's existing-database rollout (`docs/SCHEMA.md`). The app and collector were stopped from the backup until the migration had been checked, so nothing was written in between.

| Step | Result |
|---|---|
| `python -m app.schema check` on the old images | `ready`, no warnings (main's 13-table schema) |
| Stop `api` and `ingestor` | Writers stopped; counts recorded: 2,272 car parks, 208 motorcycle tariff links, 4 tariffs, 2,272 planning-area links, 2,219,168 readings, 299,385 car and 18,810 motorcycle hourly summaries |
| PostgreSQL backup (`pg_dump -Fc`) | 722 KB, restored into a throwaway PostgreSQL 16 container: 2,272 car parks and 208 motorcycle tariff links, matching live |
| MongoDB backup (`mongodump --archive`) | 325 MB, restored into a throwaway MongoDB 7 container: 2,219,168 readings, 299,385 car and 18,810 motorcycle hourly summaries, matching live |
| Rebuild both images (`docker compose build api ingestor`) | Built from the merged code |
| `python -m app.schema check` | `blocked` (exit 1): 22 missing objects (the capacity, favourite, migration and three tariff-projection tables, the `source_code` constraints, the pricing trigger, 10 functions and an aggregate) and `carpark` columns incompatible (no `source_code`), as expected before migrating |
| `python -m app.schema migrate --dry-run` | Recognised the live database as `schema_thirteen`; planned `20261106_schema_bridge`; nothing committed |
| `python -m app.schema migrate` | `ready` in 2 s; recorded in `schema_migration` |
| `python -m app.schema check` | `ready`, no missing objects, no warnings |
| Counts after migrating | Unchanged in every table and collection; 19 PostgreSQL tables (13 before); `tariff_pricing` holds the 4 existing tariffs, `carpark_capacity` and `favourite` are empty, and `source_code` is empty until the next reference import |
| Start `api` and `ingestor` | Started; MongoDB indexes unchanged (`_id_`, the unique compound index, `(carpark_id, timestamp)` and `location` 2dsphere), no expiry index |
| First poll | 2,197 readings upserted; the capacity sync filled `carpark_capacity` with 1,981 car and 207 motorcycle capacities and skipped 9 car parks not in the reference list, logged as a warning |
| `/api/health` | Every component `ready` |

**Not run.** `python -m app.ingest summaries` was not needed: the collector was stopped for about two minutes and the summaries were current. The motorcycle backfill needs the one-year archive, which is not on this machine (B-02), and the URA import needs a URA access key, which is not set.

**Earlier runs.** On 5 November (commit `bc03d54`, after main's query optimisations) `apply` added the 4 indexes those changes declared and the summaries were rebuilt after 42 hours with the collector down. On 30 October (main at `638a10d`) rebuilding only the `api` image was not enough: the `ingestor` image still ran old collector code, which recreated the 90-day expiry index on start. Rebuild both images before starting services:

```sh
docker compose build api ingestor
```

Backups are kept outside the repository in `~/Y2S1/parksmart-local-backups/` (`postgres-20261107-2345.dump`, `mongo-20261107-2345.archive`, and the earlier pairs).
