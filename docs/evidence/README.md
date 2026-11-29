# Evidence from the local live data and the rebuilt history

The 26 November reports were taken read-only from the local live stack (PostgreSQL 16 and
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
  but not for weekday-and-hour forecasts; the history rebuilt on 27 November
  ([below](#real-accuracy-on-the-rebuilt-history--27-november-2026)) supplies them.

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

The same command was then run on the rebuilt history, where the baseline could be
scored; see [real accuracy on the rebuilt history](#real-accuracy-on-the-rebuilt-history--27-november-2026).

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

## Real accuracy on the rebuilt history — 27 November 2026

The history from 15 September 2025 was rebuilt from data.gov.sg's historical snapshots
(`scripts/fetch_history.py`, one snapshot per 15 minutes) and loaded with the backfill
command. Both tools then ran on the week of 2 to 9 March 2026 for 20 HDB car parks, the
four nearest each preset destination, with hourly issue times and forecasts 30, 60 and
120 minutes ahead. The snapshots are 15 minutes apart, so truth is the first reading
within **15** minutes after the target (`--truth-tolerance-minutes 15`); with 10 minutes,
most targets fall between snapshots.

[`backtest-real-20260302.json`](backtest-real-20260302.json) — the application's
weekday-and-hour forecast (`scripts/backtest_forecast.py`): 12,504 forecasts scored, all
by the weekday-and-hour average. Mean absolute error 17.7 lots (7.9 percentage points of
capacity), bias +3.6 lots. The 90-day window (16.9 to 17.6 lots, 7.5 to 7.6 points) is a
little better than the 30-day window (17.7 to 18.3 lots, 8.1 to 8.2 points). On the
11,952 cases with a fresh reading at issue time, repeating that reading was off by 19.5
lots against the forecast's 18.0.

[`ttm-real-20260302.json`](ttm-real-20260302.json) — TinyTimeMixer (TTM-R2, zero-shot)
against the same baseline on the same cases (`scripts/ttm_backtest.py`, 30-day window):

| Ahead | TinyTimeMixer | Weekday-and-hour baseline | Latest reading repeated |
|---|---|---|---|
| 30 minutes | 8.0 lots (5.4 points) | 17.7 lots (8.1 points) | 11.4 lots |
| 1 hour | 10.5 lots (6.0 points) | 18.3 lots (8.2 points) | 17.7 lots |
| 2 hours | 13.9 lots (7.1 points) | 18.2 lots (8.2 points) | 29.5 lots |
| All (6,252 paired cases) | 10.8 lots (6.2 points) | 18.1 lots (8.2 points) | — |

TinyTimeMixer, given the last 5.3 days of each car park, is the most accurate at every
horizon; the weekday-and-hour average only beats repeating the latest reading two hours
ahead. This is one week and 20 car parks, zero-shot, so it shows a direction rather than
a settled ranking; 1,227 cases were skipped because the model's 5.3-day context was more
than 10 per cent empty.
