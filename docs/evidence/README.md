# Evidence on the team's local live data — 26 November 2026

Both reports were taken read-only from the local live stack (PostgreSQL 16 and
MongoDB 7, migrated to the relational tariff schema), with the collector running.

## Dataset audit (NFR-04)

[`dataset-audit-20261126.json`](dataset-audit-20261126.json), from
`scripts/audit_dataset.py`:

- PostgreSQL: 2,272 car parks, every one with an operator and a verified tariff;
  4 tariffs.
- MongoDB: 3,527,422 readings (127 bytes each on average), no expiry index.
- Collection ran only while a laptop was on: readings exist for about 15 days
  (23–24 September, 21–22 October, 30 October to 10 November, and from 26 November).
- Within 1.5 km of the five preset destinations, 24 to 100 car parks have readings
  in the last 30 days, but in a 20-car-park sample the median car park has 6 days of
  readings in that window, and none has two dates for the current weekday and hour.
- The audit's own verdict is `REVIEW REQUIRED`: a 365-day window has dates with no
  readings. The live history is enough for current availability, cost and ranking,
  but not for weekday-and-hour forecasts; the one-year archive (66.9 million
  readings, held outside Git) is needed for those.

## Forecast backtest on the live history

[`backtest-live-20261126.json`](backtest-live-20261126.json), from
`scripts/backtest_forecast.py` (see [BACKTESTING.md](../BACKTESTING.md)): ten car
parks near Tiong Bahru Market, forecasts issued hourly from 7 to 10 November with 7
and 30-day windows, 30, 60 and 120 minutes ahead.

- 5,760 scheduled cases; 1,000 scored (the rest had no reading at the target time).
- All 1,000 used the latest-reading fallback: no case had two earlier dates for its
  weekday and hour, so the weekday-and-hour baseline could not be scored at all.
- The fallback was off by 5.3 lots on average (3.9 percentage points of capacity),
  with a bias of +0.3 lots.

The baseline's accuracy can only be measured on the one-year archive; the same
command runs on it unchanged.

## TinyTimeMixer pipeline check (synthetic)

[`ttm-synthetic-smoke-20261126.json`](ttm-synthetic-smoke-20261126.json): the real TTM-R2
model through `scripts/ttm_backtest.py` on **synthetic** benchmark readings, ten car parks,
hourly issue times on 5 and 6 November, 30, 60 and 120 minutes ahead: 1,440 paired cases
in 7.5 seconds. The errors (model 3.98 lots, baseline 3.90) say nothing about real
accuracy: the synthetic readings follow a weekday-and-hour pattern, which favours the
baseline by construction.

## Isolated database CRUD demonstration, 27 November 2026

The [CRUD run](query-crud-20261127.json) follows one saved location in PostgreSQL
and one derived hourly summary in MongoDB through creation, readback, update and
deletion. Each engine retained its control record. The MongoDB fixture also retained
all three source readings. See the [query coverage map](../QUERY_COVERAGE.md) for the
assessment criteria and the command to repeat the demonstration.
