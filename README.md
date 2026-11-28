# ParkSmart SG

ParkSmart SG helps drivers in Singapore decide where to park. Given a destination, an arrival time and how long they will stay, it lists the car parks nearby. Each one is ranked by how many free lots it is likely to have on arrival, what the stay will cost and how far it is from the destination. It uses live availability from HDB and URA car parks and more than a year of recorded history.

The project was built for INF2003 Database Systems by group P3_76. It uses two databases on purpose. PostgreSQL 16 holds the structured, related data: car parks, tariffs, accounts, saved data and the administrator audit trail. MongoDB 7 holds the high-volume time series of availability readings and the summaries derived from them.

![Search results near Tampines Central](docs/images/results.png)

## Contents

1. [Features](#features)
2. [How it works](#how-it-works)
3. [Getting started](#getting-started)
4. [Testing](#testing)
5. [Results](#results)
6. [Repository layout](#repository-layout)
7. [Documentation](#documentation)
8. [Data sources](#data-sources)

## Features

| Area | What it provides |
|---|---|
| Destination search (FR-01) | Five preset destinations, any imported car park address or number, `latitude, longitude`, saved locations, and any Singapore place through OneMap when an account is configured |
| Nearby car parks (FR-02) | Radius from 100 m to 5 km. Only car parks that allow short-term and, where needed, night parking for the whole stay are included. Car or motorcycle |
| Current availability (FR-03) | Free lots and capacity with the reading time, labelled Available, Full, Stale or Unknown, refreshed every 60 seconds |
| Cost estimate (FR-04) | Priced in PostgreSQL from HDB's and URA's published rates: minute rates, the Central Area peak, night caps, motorcycle sessions and URA time bands, with a breakdown |
| History (FR-05) | Typical day for any car park over a 7, 30, 90 or 365-day window |
| Arrival forecast (FR-06) | Average free share for the arrival weekday and hour across past dates. Falls back to a recent reading when history is too thin, and shows the evidence |
| Ranking (FR-07) | Weighted score of availability, cost and distance, adjustable by priority, with a per-factor explanation |
| Directions (FR-08) | Google Maps directions to the chosen car park |
| Accounts (FR-09) | Register, sign in, edit profile, delete with password confirmation |
| Saved locations and plans (FR-10, FR-11) | Create, edit, filter, sort, delete and reuse in search |
| Favourite car parks | Save, list, filter and remove favourites, and search around one |
| Administrator workspace (FR-12) | Role-checked area for the pages below |
| Car park and tariff management (FR-13, FR-14) | Create, edit, deactivate or archive, assign tariffs, verify rates and protect records from reference imports |
| Ingestion monitoring (FR-15) | Database checks, collector checkpoint, recent polls and import jobs |
| Change history (FR-16) | Append-only audit of every administrator change with before and after values |
| Insights and forecast accuracy | Busiest planning areas and regions for any weekday and hour, and logged forecasts scored against what actually happened |

## How it works

### Architecture

```mermaid
flowchart TB
    user([Browser])
    subgraph api_box["api container: FastAPI"]
        direction LR
        ui["Web interface<br/>app/static"] --> api["REST API<br/>app/main.py"]
    end
    onemap["OneMap<br/>place search"]
    pg[("PostgreSQL 16<br/>car parks, tariffs, accounts,<br/>saved data, audit trail")]
    mongo[("MongoDB 7<br/>availability readings,<br/>hourly summaries, forecast log")]
    subgraph ingest_box["ingestor container"]
        collector["Collector<br/>app/ingest.py"]
    end
    dgs["data.gov.sg<br/>HDB availability"]
    ura["URA Data Service<br/>URA availability and rates"]

    user --> ui
    api -. "unknown places" .-> onemap
    api -- "search view, pricing, CRUD" --> pg
    api -- "latest readings, summaries" --> mongo
    collector -- "current capacities" --> pg
    collector -- "readings, summaries" --> mongo
    dgs -- "polled every 5 minutes" --> collector
    ura --> collector
```

Docker Compose runs four containers: PostgreSQL, MongoDB, the API, which also serves the web interface, and the collector. The databases are reachable only on the Compose network, and the application listens only on `localhost`. Demo mode runs the same API with built-in synthetic data and no databases.

### Why two databases

| Data | Store | Reason |
|---|---|---|
| Car parks, operators, planning areas, tariffs and their prices | PostgreSQL | Related records that must stay consistent. Foreign keys, CHECK constraints and deferred triggers stop a car park from being left without a complete tariff, and pricing runs as SQL next to the data |
| Accounts, sessions, saved locations, plans and favourites | PostgreSQL | Owned by a user. Transactions and cascading deletes keep them correct when an account is removed |
| Administrator changes | PostgreSQL | Each change and its audit event commit in the same transaction |
| Availability readings (91.8 million) | MongoDB | Append-only time series written every five minutes. A unique index on car park, lot type and time makes reloading safe, and storage is compressed |
| Hourly summaries and the forecast log | MongoDB | Derived documents, rebuilt or added without touching the readings. Over a year of history, a search reads about 52 summaries per car park, where averaging the raw readings needed about two million documents per search |

The [benchmarks](#results) test this split by running the same queries on both engines.

### What happens in a search

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as FastAPI
    participant O as OneMap
    participant P as PostgreSQL
    participant M as MongoDB
    B->>A: GET /api/search (destination, arrival, stay, vehicle, radius)
    A->>P: Car parks from the carpark_search view
    A->>A: Resolve the destination (preset, car park, address or coordinates)
    opt Not found locally and OneMap configured
        A->>O: Place search
        O-->>A: Coordinates
    end
    A->>A: Keep car parks inside the radius that allow parking for the whole stay
    A->>P: Price every candidate in one statement (tariff_quote)
    A->>M: Hourly summaries for the arrival weekday and hour
    A->>M: Latest reading per car park
    A->>A: Forecast lots at arrival, score and rank
    A-->>B: Ranked results with costs, forecasts and explanations
    A--)M: Log the forecasts (after the response is sent)
```

### Data model

PostgreSQL has 19 tables: 18 for the application and one for migration history. The diagram shows how they relate. Two tables stand alone on purpose: `admin_event` keeps the actor's ID and name rather than a foreign key, so the audit trail survives account deletion, and `schema_migration` records applied migrations. The [full diagram](docs/schema.svg) and the [SQL dictionary](docs/SCHEMA_SQL.md) cover every column and constraint.

```mermaid
erDiagram
    operator |o--o{ carpark : runs
    carpark ||--o| carpark_area : "lies in"
    planning_area ||--o{ carpark_area : contains
    carpark ||--o{ carpark_capacity : "has lots"
    vehicle_category ||--o{ carpark_capacity : "of type"
    carpark ||--o{ carpark_tariff : "priced by"
    vehicle_category ||--o{ carpark_tariff : "for"
    rate_schedule ||--o{ carpark_tariff : "assigned as"
    vehicle_category |o--o{ rate_schedule : "applies to"
    rate_schedule ||--|| tariff_pricing : "priced as"
    tariff_pricing ||--o{ tariff_band : "has"
    tariff_band ||--|{ tariff_band_price : "has"
    carpark ||--o| carpark_management : "managed by"
    app_user ||--o{ auth_session : "signs in with"
    app_user ||--o{ saved_location : saves
    app_user ||--o{ parking_plan : plans
    app_user ||--o{ favourite : keeps
    carpark ||--o{ favourite : "kept in"
```

MongoDB has six collections, plus the optional forecast log:

| Collection | Holds |
|---|---|
| `availability_readings` | One document per car park, lot type and reading time. Unique on those three fields |
| `hourly_summaries`, `hourly_summaries_motorcycle` | Average free share per car park and hour, kept current by the collector |
| `ingestion_status`, `ingestion_attempts`, `ingestion_jobs` | Collector checkpoint, recent polls and import jobs, for the monitoring page |
| `forecast_log` (optional) | Every forecast a search returned, scored later against the actual reading |

The [MongoDB dictionary](docs/SCHEMA_MONGO.md) lists every field and index.

### Data collection

```mermaid
flowchart LR
    hist["data.gov.sg snapshots<br/>since 15 Sep 2025"] -- "scripts/fetch_history.py" --> raw["raw/ folder<br/>41,667 snapshots"]
    raw -- "ingest backfill" --> validate
    live["data.gov.sg and URA<br/>live availability"] -- "collector, every 5 minutes" --> validate
    validate{"Validate:<br/>stale sensors,<br/>impossible counts"} -- "valid" --> readings[("availability_readings")]
    validate -- "rejected" --> skipped["counted and skipped"]
    readings --> summaries[("hourly summaries")]
    readings -- "capacity" --> capacity[("carpark_capacity<br/>PostgreSQL")]
```

Reference data comes from the official datasets: HDB car park information (coordinates converted from SVY21), URA car parks and rates, HDB's published charges and the 2019 Master Plan planning areas. Readings are never expired automatically.

## Getting started

### Requirements

| For | You need |
|---|---|
| Demo mode | Python 3.11 or later and [uv](https://docs.astral.sh/uv/) |
| Full application | Docker Desktop, or Docker Engine with Compose, and about 3 GB of disk |
| A year of history | About 1.1 GB more for the snapshots and several GB for the database |

### Demo mode (no databases)

```sh
uv sync --frozen
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://localhost:8000. Search, cost, forecast and ranking all work on labelled synthetic car parks and readings. Accounts and the administrator pages need the full application.

### Full application

```sh
docker compose up -d postgres mongo
docker compose build api ingestor
docker compose run --rm --no-deps api python -m app.schema apply
docker compose run --rm --no-deps api python -m app.schema check     # must report "ready"
docker compose up -d api ingestor

docker compose exec api python -m app.ingest reference-auto          # HDB car parks and tariffs
docker compose exec api python -m app.ingest planning-areas          # planning area of every car park
docker compose exec api python -m app.ingest once                    # a first availability reading
docker compose exec api python -m app.ingest tariffs                 # motorcycle tariffs, once lot counts are known
```

Open http://localhost:8765. The collector then stores a new reading every five minutes. `curl http://localhost:8765/api/health` reports each part of the schema as ready, and the interactive API documentation is at http://localhost:8765/docs. `docker compose stop` stops the stack and keeps the data.

### Configuration

Optional settings go in a `.env` file next to `compose.yaml`. It is ignored by Git, and `.env.example` lists every setting. Run `docker compose up -d api ingestor` after changing it.

| Setting | Enables |
|---|---|
| `ONEMAP_EMAIL`, `ONEMAP_PASSWORD` | Search near any Singapore place (free [OneMap](https://www.onemap.gov.sg) account) |
| `URA_ACCESS_KEY` | URA car parks, rates and live availability. Load them once with `docker compose exec api python -m app.ingest ura` |
| `DATA_GOV_API_KEY` | Higher data.gov.sg rate limits |
| `RAW_DATA_DIR` | Folder of saved snapshots for the history load (default `./raw`) |

### Loading a year of history

Forecasts need several past dates for the same weekday and hour, so a fresh install starts with recent-reading fallbacks. data.gov.sg serves the snapshot for any past time, so the history can be rebuilt and loaded through the same validation as live readings:

```sh
uv run python -m scripts.fetch_history --start 2025-09-15T00:00 --end 2026-11-28T00:00 --out raw --workers 8
docker compose up -d api ingestor
docker compose exec api python -m app.ingest backfill
```

The download takes about 1.5 hours and is resumable. The load skips readings already stored and rebuilds the hourly summaries when it finishes.

### Accounts and the administrator

Create an account from **Sign in** on the home page. Registration only ever creates ordinary users. To make an administrator, the database owner promotes an existing account once:

```sh
docker compose exec postgres psql -U parksmart -d parksmart -c "UPDATE app_user SET role='admin' WHERE username='your_username';"
```

After signing in again, the **Admin workspace** link appears, or open http://localhost:8765/admin.

The [user manual](USER_MANUAL.md) covers each task in the interface, upgrading an existing install with backups and migrations, and troubleshooting.

## Testing

| Suite | Command | Tests |
|---|---|---|
| Python unit and API tests | `uv run pytest -q` | 744 |
| Frontend logic | `node --test tests/*.test.cjs` | 145 |
| Browser, desktop and mobile | `npm ci && npx playwright install chromium && npm run test:browser` | 28 |
| Real sessions against real databases | `npm run test:browser:real` | 21 |

Without test databases, `pytest` skips the 172 database tests. `docker compose -f compose.test.yaml up -d --wait` starts disposable PostgreSQL and MongoDB instances in memory, and [docs/BROWSER_TESTING.md](docs/BROWSER_TESTING.md) shows how to point the Python and real-session suites at them. The real-session suite exercises real accounts, cookies, CSRF tokens, role changes, saved data and administrator edits.

## Results

### Forecast accuracy

The forecasts were replayed for 2 to 9 March 2026 at 20 car parks, the four nearest each preset destination, comparing each with the reading that followed. Mean absolute error in lots:

| Ahead | Weekday and hour average (the app) | Latest reading repeated | TinyTimeMixer, zero-shot (offline) |
|---|---|---|---|
| 30 minutes | 17.7 | 11.4 | 8.0 |
| 1 hour | 18.3 | 17.7 | 10.5 |
| 2 hours | 18.2 | 29.5 | 13.9 |

The application's average is off by 7.9 percentage points of capacity overall. It is a stable baseline that improves with longer windows, but it reacts to nothing that happens on the day. IBM's TinyTimeMixer, given the last five days of each car park, more than halves the application's error 30 minutes ahead and beats both alternatives at every horizon. It is evaluated offline in [`scripts/ttm_backtest.py`](scripts/ttm_backtest.py) and is not served by the application. One week and 20 car parks show a direction, not a settled ranking. Details are in [docs/evidence](docs/evidence/README.md) and [docs/BACKTESTING.md](docs/BACKTESTING.md).

### PostgreSQL against MongoDB

Every query was run on both engines with the same data, the same container limits (4 CPUs, 3 GB, 1 GB cache), a parity check before timing, 5 warm-up runs and 30 timed runs. Full size is the real history: 79.3 million car-lot readings from 1,909 car parks. Medians:

| Workload | PostgreSQL | MongoDB |
|---|---|---|
| One car park's history over a year | **56 ms** | 2.9 s |
| Weekday and hour profile, 20 car parks, from raw readings | **9.4 s** | 96 s |
| The same profile from precomputed hourly data | **177 ms** (materialized view) | 285 ms (summaries) |
| Latest reading for 70 car parks | 2.3 ms (`LATERAL`) | **1.2 ms** |
| Every car park over one day | **20 ms** (B-tree) | 175 ms |
| Storage per reading, with indexes | 83.7 bytes | **54.9 bytes** |
| Bulk insert, 2,000 readings | **307,220 rows/s** (`COPY`) | 129,786 rows/s |

Neither engine wins everywhere, which is why the application uses both. Raw readings are expensive to read on real data, because each car park reports at its own times and its readings spread across many pages. The precomputed summaries make that cost irrelevant to search. The slowest search has a 95th percentile of 177 ms, well inside the one-second target. A single API process serves about 21 searches a second, and with 20 simultaneous users the 95th percentile reaches 1.31 s. The [findings](docs/benchmarks/FINDINGS.md) explain every result with query plans, and `python -m scripts.bench.run_all` reruns the suite.

## Repository layout

```text
app/
  main.py              REST API, search, eligibility and ranking entry points
  domain.py            Distance, pricing rules, forecasts and scoring
  store.py             PostgreSQL and MongoDB access (live) and synthetic data (demo)
  ingest.py            Reference imports, the collector, history backfill, summary rebuilds
  schema.py            Schema check, apply, migrate and export (with schema_* modules)
  tariff_pricing.py    Tariff storage and the SQL pricing functions
  accounts.py, locations.py, plans.py, favourites.py      Signed-in user features
  admin.py, carparks.py, tariffs.py, audit.py, monitoring.py, insights.py   Administrator features
  ura.py, onemap.py, areas.py    URA, OneMap and planning areas
  forecast_log.py      Forecast logging and accuracy scoring
  static/              Web interface (HTML, CSS, JavaScript)
scripts/
  fetch_history.py     Download historical snapshots from data.gov.sg
  backtest_forecast.py, ttm_backtest.py    Forecast accuracy replays
  bench/               PostgreSQL against MongoDB benchmark suite
  verify_*.py          Smoke checks against a running stack
tests/                 Python tests, frontend tests and browser suites
docs/                  Design, schema, verification, benchmarks and evidence
compose.yaml           Four-container local deployment
compose.test.yaml      Disposable databases for the database tests
Dockerfile             Application image
USER_MANUAL.md         Step-by-step setup and use
```

## Documentation

| Document | Contents |
|---|---|
| [User manual](USER_MANUAL.md) | Installation, everyday use, upgrades and troubleshooting |
| [Technical reference](docs/REFERENCE.md) | Every feature's behaviour and API, setup variants and the benchmark task records |
| [Architecture](docs/ARCHITECTURE.md) | Design decisions, data flows and limits |
| [Schema guide](docs/SCHEMA.md) | Schema commands, rollout and migrations, with the [SQL](docs/SCHEMA_SQL.md) and [MongoDB](docs/SCHEMA_MONGO.md) dictionaries |
| [Query coverage](docs/QUERY_COVERAGE.md) | Where each SQL and MongoDB technique is used |
| [Benchmarks](docs/benchmarks/README.md) | Evidence index, [findings](docs/benchmarks/FINDINGS.md) and [environment](docs/benchmarks/ENVIRONMENT.md) |
| [Backtesting](docs/BACKTESTING.md) and [evidence](docs/evidence/README.md) | Forecast accuracy method and results |
| [Verification](docs/VERIFICATION.md) | Dated record of what was checked on real data |
| [Browser testing](docs/BROWSER_TESTING.md) | Browser suites and disposable test databases |

## Data sources

- [HDB Carpark Availability](https://data.gov.sg/datasets/d_ca933a644e55d34fe21f28b8052fac63/view) and [HDB Carpark Information](https://data.gov.sg/datasets/d_23f946fa557947f93a8043bbef41dd09/view), data.gov.sg
- [HDB short-term parking charges](https://www.hdb.gov.sg/parking/other-parking-matters/shortterm-parking/shortterm-parking-charges) and [URA parking coupons](https://www.ura.gov.sg/car-parks/short-term-parking/parking-coupons/)
- [URA Data Service](https://eservice.ura.gov.sg/maps/api/): car park details, rates and availability
- [OneMap](https://www.onemap.gov.sg/apidocs/): place search
- [Master Plan 2019 Planning Area Boundary](https://data.gov.sg/datasets/d_4765db0e87b9c86336792efe8a1f7a66/view), data.gov.sg

Public data is used under the [Singapore Open Data Licence](https://data.gov.sg/open-data-licence) and remains attributed to its source. Demo data is synthetic, generated locally and kept apart from the live databases.
