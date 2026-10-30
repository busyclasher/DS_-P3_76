# B-01: Local stack on the latest main

Run on 30 October 2026 at commit `9c8ace5` (main synced at `638a10d`), on the existing local volumes.

| Step | Result |
|---|---|
| PostgreSQL backup (`pg_dump -Fc`) | 73 KB, restored into a throwaway PostgreSQL 16 container: 2,272 car parks, matching live |
| MongoDB backup (`mongodump --archive`) | 110 MB, restored into a throwaway MongoDB 7 container: 860,785 readings, matching live |
| TTL monitor | Disabled (`ttlMonitorEnabled: false`), so no reading could expire during the change |
| Old 90-day expiry index `timestamp_1` | Verified (`expireAfterSeconds: 7776000`) and dropped; unique compound index kept |
| `python -m app.schema check` | `missing`: 7 PostgreSQL and 4 MongoDB objects, nothing incompatible |
| `python -m app.schema apply` | `ready` |
| `python -m app.schema check` | `ready`, no missing objects, no warnings after the summary build |
| `python -m app.ingest summaries` | 2,005 car parks, 103,395 summary documents, 3 seconds |
| `/api/health` | Every component `ready` |

**Finding.** Rebuilding only the `api` image is not enough. The `ingestor` service has its own image, and the 5-week-old one still ran the old collector code, which recreated the 90-day expiry index on start. No readings were lost because the TTL monitor is disabled, but the index had to be dropped again. Rebuild both images before starting services:

```sh
docker compose build api ingestor
```

Backups are kept outside the repository in `~/Y2S1/parksmart-local-backups/`.
