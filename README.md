# ParkSmart SG

A working parking decision-support baseline for Singapore: destination search, current availability, estimated cost, historical patterns, arrival-time estimates and adjustable ranking.

## Run the demo

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync --frozen
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://localhost:8000. The demo starts immediately with **synthetic** car parks, 35 days of hourly availability and illustrative tariffs. No accounts or database services are required. The UI explicitly labels demo data. It does not silently switch a failed live connection to demo data.

## Run PostgreSQL + MongoDB + live ingestion

Requires Docker Desktop/Engine with Compose. Start Docker first. From this repository:

```sh
docker compose up -d --build
docker compose exec api python -m app.ingest reference-auto
docker compose exec api python -m app.ingest once
```

Open http://localhost:8765. Live mode uses a separate port from the demo. The app binds only to localhost. Databases are isolated on the Compose network and use named persistent volumes; they are not published to the host. The included credentials are local-development defaults. `docker compose down` stops the services without deleting stored data.

The reference command downloads the official HDB CSV, converts SVY21 / EPSG:3414 to WGS84 / EPSG:4326, and upserts 2,000+ reference carparks. If the download service is unavailable, download the CSV from the official dataset page, then:

```sh
docker compose cp HDBCarparkInformation.csv api:/tmp/reference.csv
docker compose exec api python -m app.ingest reference /tmp/reference.csv
```

The ingestor polls availability every 60 seconds with exponential backoff, retaining old readings during upstream outages. `DATA_GOV_API_KEY` is optional; place it in `.env` to request higher API rate limits. Never commit `.env`.

```sh
docker compose ps
docker compose logs --tail=30 ingestor
curl http://localhost:8765/api/health
```

A healthy API confirms both databases are reachable; it does **not** mean reference data has been imported or readings are fresh. Check result timestamps and importer logs too.

## What is implemented

- Responsive browser UI with destination suggestions, arrival time, duration, radius, preference controls, ranking, history chart, freshness labels and Google Maps directions.
- Search five destination presets, imported carpark addresses/IDs, or `latitude, longitude`. This baseline does not geocode arbitrary landmarks or postal codes. The reference addresses provide broader coverage without a geocoding API key.
- Haversine distance filtering up to 5 km; these are straight-line distances, not pedestrian routes.
- Short-term and night-parking eligibility across the requested interval; unknown schedule strings are conservatively excluded.
- Configurable minute-based pricing, central peak intervals, overnight caps and Sunday daytime exemptions.
- Latest availability and 56-day historical weekday/hour averages. Forecasts need at least two matching dates; otherwise a reading no older than 10 minutes is a low-confidence fallback. Otherwise availability remains unknown.
- Each historical day contributes equally. Rankings use available-capacity fraction (45%), relative cost (30%) and relative distance (25%), with alternative weights for each preference. Missing availability scores zero. Scores are comparative, not probabilities.
- Idempotent MongoDB upserts, car-only filtering, invalid-row rejection, unique compound index and 90-day retention. Hourly aggregation bounds query output.
- PostgreSQL tables: `operator`, `vehicle_category`, `rate_schedule`, `carpark`. Reference imports preserve any custom rate assignments.
- FastAPI validation and interactive API documentation at `/docs`.

## Pricing and forecast limits

**All imported carparks start with an unverified standard tariff assumption**: S$0.02/minute and a S$5 overnight cap (22:30–07:00). This is not a verified per-carpark quotation. Rates differ for central areas, special facilities and payment systems. Configure the appropriate rate record and assign it to the relevant carparks before using prices for real travel decisions. The `verified` field is never automatically set by an import.

Rate rules are JSON in `rate_schedule.rules`: `cents_per_minute`, `peak_cents_per_minute`, `central`, `night_cap_cents`, `free_sunday`, `verified`, `label`. Supported central peak hours are Monday–Saturday 07:00–17:00. Sunday exemptions are optional and must be enabled only for eligible sites. Grace periods, public holidays, daily caps and special tariffs are not implemented. Arrival minutes are charged starting at the selected minute. No prediction guarantees a space, and the baseline has not been accuracy-backtested.

Live history starts empty. To add an individual historical snapshot (official API coverage permitting):

```sh
docker compose exec api python -m app.ingest once --at 2026-09-13T18:00:00
```

Do not perform uncontrolled bulk backfills. The default retention is 90 days; old snapshots beyond retention will expire. TinyTimeMixer is explicitly deferred and is not required to run the application.

## Tests

```sh
uv run pytest -q
```

The suite covers tariff boundaries, timezones, data normalization, coordinate conversion, ranking, parking eligibility, forecasts, API validation and empty results. To test actual database persistence inside the running Compose application:

```sh
docker compose cp tests/integration_check.py api:/tmp/integration_check.py
docker compose exec -e PYTHONPATH=/app api python /tmp/integration_check.py
```

This creates and removes only uniquely named integration fixtures. See `docs/VERIFICATION.md` for the checks performed during implementation and `docs/PLAN.md` for scope and next steps.

## Project layout

```text
app/domain.py       Pricing, distance, forecasts and ranking
app/store.py        PostgreSQL / MongoDB and synthetic demo adapters
app/ingest.py       Reference import and availability polling
app/main.py         REST API and eligibility checks
app/static/         Browser interface
compose.yaml        Local two-database deployment
Dockerfile          Reproducible application image
uv.lock             Locked Python dependencies
```

## Sources

- [HDB Carpark Availability, data.gov.sg](https://data.gov.sg/datasets/d_ca933a644e55d34fe21f28b8052fac63/view), live endpoint `https://api.data.gov.sg/v1/transport/carpark-availability`.
- [HDB Carpark Information, data.gov.sg](https://data.gov.sg/datasets/d_23f946fa557947f93a8043bbef41dd09/view).
- [HDB Short-Term Parking](https://www.hdb.gov.sg/parking/other-parking-matters/shortterm-parking).
- [URA Parking Coupons](https://www.ura.gov.sg/car-parks/short-term-parking/parking-coupons/).
- [Singapore Open Data Licence](https://data.gov.sg/open-data-licence).

Public data remains attributed to its source. Synthetic demo data is generated locally and is kept separate from the live databases.
