# ParkSmart SG user manual

This manual gets ParkSmart SG running on a new machine and explains how to use it. The [README](README.md) gives the overview and design, and the [technical reference](docs/REFERENCE.md) has every feature's details.

## 1. What you need

- Docker Desktop (or Docker Engine with Compose), running.
- About 3 GB of free disk for a fresh install (the three images are about 2 GB). Loading the one-year history needs several GB more.
- Internet access for the first data import (data.gov.sg).
- Optional, only for the demo without Docker: Python 3.11 or later and [uv](https://docs.astral.sh/uv/).

Every command below is run from the project folder (the one that holds `compose.yaml`).

## 2. Quick look without databases (demo mode)

```sh
uv sync --frozen
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://localhost:8000. Demo mode uses labelled synthetic car parks, readings and tariffs, so search, cost, forecast and ranking all work. Accounts, favourites, saved data and the administrator pages need the full stack in section 3.

## 3. Full application with PostgreSQL and MongoDB (fresh install)

Start the databases, build the application image, create the schema and start the application:

```sh
docker compose up -d postgres mongo
docker compose build api ingestor
docker compose run --rm --no-deps api python -m app.schema apply
docker compose run --rm --no-deps api python -m app.schema check
docker compose up -d api ingestor
```

The final `check` must print `"status": "ready"`. Then load the reference data and take a first reading:

```sh
docker compose exec api python -m app.ingest reference-auto    # 2,000+ HDB car parks and HDB tariffs
docker compose exec api python -m app.ingest planning-areas    # planning area of every car park
docker compose exec api python -m app.ingest once              # one availability reading now
docker compose exec api python -m app.ingest tariffs           # links motorcycle tariffs, once lot counts are known
```

Run `tariffs` after the first reading: motorcycle tariffs are linked only to car parks whose motorcycle lots have been seen, so without it motorcycle searches can come back empty.

Open http://localhost:8765. The `ingestor` service then collects a new reading every 300 seconds for as long as it runs. Check the stack at any time with:

```sh
docker compose ps
curl http://localhost:8765/api/health
```

A fresh install has only the readings collected since it started, so forecasts show "unknown" or a recent-reading fallback until at least two days of the same weekday and hour exist. Section 6 loads a year of history instead.

### Optional: search near any address (OneMap) and URA car parks

Put these in a file named `.env` in the project folder (never commit it), then run
`docker compose up -d api ingestor` so the containers pick them up:

```sh
ONEMAP_EMAIL=you@example.com       # free OneMap account: search near any Singapore place
ONEMAP_PASSWORD=your-onemap-password
URA_ACCESS_KEY=your-ura-key        # URA Data Service: URA car parks, rates and availability
```

With a URA key, load URA's car parks once: `docker compose exec api python -m app.ingest ura`.

## 4. Accounts and the administrator

- **Create an account:** open the site, choose **Sign in**, then **Create an account**. New accounts are ordinary users.
- **Make an administrator:** registration never grants the administrator role. The database owner promotes an existing account once:

  ```sh
  docker compose exec postgres psql -U parksmart -d parksmart -c "UPDATE app_user SET role='admin' WHERE username='your_username';"
  ```

  Sign out and in again; an **Admin workspace** link then appears at the top (or open http://localhost:8765/admin).

## 5. Using the application

| Task | Where | How |
|---|---|---|
| Find parking | Home page | Enter a destination (preset, address, car park number or coordinates), arrival time, duration, vehicle (car or motorcycle), radius and priority, then **Find parking** |
| Read a result | Results list | Each car park shows expected free lots at arrival, the estimated cost with its breakdown, distance, current availability and why it ranked where it did; **Directions** opens Google Maps |
| See a car park's typical day | **View typical day** on a result | Choose 7, 30, 90 or 365 days of history |
| Keep favourite car parks | **Save favourite** on a result; **Favourites** at the top | Signed in only; **Find parking nearby** searches around a favourite |
| Save locations and plans | **Saved locations** and **Saved plans** at the top | Signed in only; create, edit, filter, delete and reuse in search |
| Manage your account | Your name at the top, then **Your profile** | Edit display name, sign out, or delete the account with your password (**Delete my account**) |
| Manage car parks and tariffs | `/admin` → **Car park records**, **Tariff schedules** | Administrators only; create, edit, deactivate or archive, assign tariffs, protect a car park from reference imports |
| Check data collection | `/admin` → **Ingestion monitoring** | Database checks, collector checkpoint, recent attempts and jobs |
| Review administrator changes | `/admin` → **Administrator change history** | Every administrator change with before and after values |

## 6. Loading the one-year history (optional)

Forecasts need several past dates for the same weekday and hour, so a fresh install starts with recent-reading fallbacks. data.gov.sg serves the availability snapshot for any past time, so the history can be rebuilt and loaded:

1. Download the snapshots into the `raw` folder of the project (about 1.1 GB and 1.5 hours for September 2025 to November 2026; run it again to resume after an interruption):

   ```sh
   uv sync --frozen
   uv run python -m scripts.fetch_history --start 2025-09-15T00:00 --end 2026-11-28T00:00 --out raw --workers 8
   ```

   To keep the folder elsewhere, put its location in `.env` as `RAW_DATA_DIR=/full/path/to/raw`.

2. Recreate the containers so they see the folder, check one day, then load everything:

   ```sh
   docker compose up -d --build api ingestor
   docker compose exec api python -m app.ingest backfill /data/raw/2026-03-02
   docker compose exec api python -m app.ingest backfill
   ```

Every reading goes through the same checks as live polling. The load skips readings already stored and rebuilds the hourly summaries at the end. The full period holds about 88 million readings, so loading takes several hours.

## 7. Updating an existing install after pulling new code

Pulling code never changes a database. When `check` reports `migration_required`, or the API refuses to start, back up and migrate:

```sh
docker compose stop api ingestor
docker compose exec -T postgres pg_dump -U parksmart -d parksmart -Fc > parksmart-backup.dump
docker compose exec -T mongo mongodump --archive > parksmart-mongo-backup.archive
docker compose build api ingestor
docker compose run --rm --no-deps api python -m app.schema migrate --dry-run
docker compose run --rm --no-deps api python -m app.schema migrate
docker compose run --rm --no-deps api python -m app.schema apply    # adds optional parts such as the forecast log; safe to repeat
docker compose run --rm --no-deps api python -m app.schema check
docker compose up -d api ingestor
```

Keep the backups outside the project folder. [docs/SCHEMA.md](docs/SCHEMA.md#existing-database-rollout) has the full procedure, including old MongoDB volumes that still carry the 90-day expiry index.

## 8. Running the tests

```sh
uv run pytest -q                 # Python tests; database tests are skipped unless test databases are configured
node --test tests/*.test.cjs     # frontend tests
npm ci && npx playwright install chromium && npm run test:browser   # headless browser tests
```

[docs/BROWSER_TESTING.md](docs/BROWSER_TESTING.md) explains how to run the database-backed tests against disposable PostgreSQL and MongoDB containers.

## 9. Stopping and troubleshooting

- `docker compose stop` stops everything and keeps the data. Never use `docker compose down -v`; it deletes both databases.
- **The API exits at start, or `/api/health` fails:** run `docker compose run --rm --no-deps api python -m app.schema check`. `missing` on a fresh install means `apply` was skipped; `migration_required` means section 7.
- **Health reports `summaries: build required`:** run `docker compose exec api python -m app.ingest summaries`.
- **Port 8765 already in use:** stop the other program, or change the first number in `ports` under `api` in `compose.yaml`.
- **An import fails with HTTP 429:** data.gov.sg is rate-limiting; wait a minute and run it again, or add a free `DATA_GOV_API_KEY` to `.env`.
- **No results for a search:** widen the radius, or check that `reference-auto` ran and printed a car park count.
