# Architecture

```mermaid
flowchart TD
    Driver[Driver in browser] --> API[FastAPI REST API]
    API --> SQL[(PostgreSQL: reference data and tariff schedules)]
    API --> Mongo[(MongoDB: availability readings)]
    API --> Calculations[Distance, eligibility, cost, history and ranking]
    HDB[Official HDB availability API] --> Poller[60-second ingestor]
    Poller --> Mongo
    CSV[Official HDB reference CSV] --> Importer[SVY21 coordinate conversion and upsert]
    Importer --> SQL
    Calculations --> Driver
```

The API serves its own static frontend, avoiding a separate frontend toolchain and cross-origin configuration. Pure functions implement calculations independently of the database adapters. DemoStore is in-memory and explicitly synthetic. LiveStore requires both real databases and fails visibly if unavailable.

## Relational model

- `operator(id, name)` → `carpark.operator_id`
- `vehicle_category(id, name)` → `rate_schedule.vehicle_category_id`
- `rate_schedule(id, rules JSONB)` → `carpark.rate_id`
- `carpark(id, address, lat, lon, operator_id, rate_id, type, night_parking, short_term)`

The HDB carpark number is `carpark.id`, also stored as `carpark_id` in MongoDB. The tariff JSON supports extensibility without copying rules into every carpark. Structured coordinates, operators and carpark attributes remain relational. Saved locations and planning areas are deferred because they are not required for the baseline flow.

## MongoDB model

`availability_readings`: `carpark_id`, `lot_type`, `timestamp` (BSON date), `available`, `total`, `source`.

The unique `(carpark_id, lot_type, timestamp)` index makes repeated snapshots idempotent. A separate timestamp TTL index retains approximately 90 days. The API aggregates only the last 56 days to hourly buckets. Aggregates and predictions are derived on request; extra collections are deferred until caching or measured load justifies them.

## Data quality and forecast interpretation

Feed timestamps without offsets are interpreted as Singapore local time. Negative counts, over-capacity readings, zero capacities and excessive future timestamps are rejected. Only vehicle category C is imported. Latest reading age remains visible and becomes stale after 10 minutes.

Historical availability is not a probability of obtaining a space. The baseline averages capacity fractions for the requested weekday and hour, weights days equally, then scales to the latest known capacity. At least two observed matching dates are required. A fresh latest reading is an explicitly low-confidence fallback, including for distant arrival times. No future observations are used.

## Baseline operating envelope

Single API instance, small assignment-scale dataset, local trusted users. No user accounts, write endpoints or public deployment are included. PostgreSQL and MongoDB use local-development credentials inside the Docker network. Production deployment would require credential management, authentication where appropriate, HTTPS, backup/restore, monitoring, migrations and load testing.
