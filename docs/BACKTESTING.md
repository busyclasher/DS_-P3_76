# Forecast backtesting

`python -m scripts.backtest_forecast` measures the weekday/hour baseline at
rolling forecast issue times. It is offline and read-only; online forecasts and
confidence labels are unchanged. No real-dataset accuracy result has been
obtained here: Docker is stopped and no historical export is available. Tests
use synthetic fixtures.

## Run against MongoDB

Use an already preserved/migrated database or test copy, following the legacy TTL
procedure in `ARCHITECTURE.md`. The tool never starts services, initializes
storage, creates indexes, rebuilds summaries or writes database data. It requires
neither PostgreSQL nor upstream downloads. A read-only MongoDB account suffices.
Choose known IDs, an issue-time period within your archive, preceding training
history, and subsequent target observations. Replace `ID_1 ID_2` below:

```sh
uv run python -m scripts.backtest_forecast \
  --mongo --ids ID_1 ID_2 \
  --start 2026-09-07T00:00:00+08:00 --end 2026-09-14T00:00:00+08:00 \
  --history-days 30 --horizons 30 60 120 --include-cases \
  > backtest-report.json
```

Connection settings are `MONGO_URL` and `MONGO_DATABASE`, defaulting to
localhost:27017 and `parksmart`. For an already running Compose deployment with
the updated `app/backtest.py`, copy and execute the script:

```sh
docker compose cp scripts/backtest_forecast.py api:/tmp/backtest_forecast.py
docker compose exec -T -e PYTHONPATH=/app api python /tmp/backtest_forecast.py \
  --mongo --ids ID_1 ID_2 \
  --start 2026-09-07T00:00:00+08:00 --end 2026-09-14T00:00:00+08:00 \
  --history-days 30 --include-cases > backtest-report.json
```

Do not commit credentials or raw exports. Keep reports with the dataset's
provenance and evaluation settings; the tool cannot authenticate provenance.

## Run against JSONL

Each nonempty line must contain one raw reading object:

```json
{"carpark_id":"A","lot_type":"C","timestamp":"2026-09-07T10:00:00+08:00","available":25,"total":100}
```

```sh
uv run python -m scripts.backtest_forecast \
  --input /path/to/history.jsonl --ids A \
  --start 2026-09-07T00:00:00+08:00 --end 2026-09-08T00:00:00+08:00 \
  --include-cases > backtest-report.json
```

Include training, capacity and target readings. Timestamps without offsets mean
Singapore time. Invalid readings and non-car lots are rejected and counted.
Identical duplicate carpark/timestamp readings count once; conflicting duplicates,
malformed JSON and non-object lines fail evaluation. The default input cap is
200,000 rows, configurable up to 1,000,000 via `--max-input-rows`. JSONL mode loads
the bounded export into memory; use MongoDB's server-side aggregation for archives.

## Replay rules

The issue-time grid includes `--start`, excludes `--end`, and steps by
`--step-minutes` (default 60). Every ID/window/horizon contributes one case per
issue time, including missing data. Defaults are a 30-day window and 30-, 60- and
120-minute horizons. Select any distinct windows from 7/30/90/365 with
`--history-days`; horizons support 1–10,080 minutes. Targets can fall after `--end`.

Training and capacity sensor timestamps are **strictly before** issue time. The
first partial training hour is excluded, matching live hour-start selection.
Current-hour training is rebuilt from raw readings before the cutoff. Completed
stored hourly summaries are never read: they could contain future observations.
The existing baseline weights matching Singapore dates equally and requires at
least two dates and valid capacity. Otherwise the existing fresh-reading fallback
is used. Valid stale capacity may scale a historical baseline.

Ground truth is the first valid car-lot reading **at or after arrival** within
`--truth-tolerance-minutes` (default 10, inclusive; range 0–60). Previous readings
are not substituted. Missing truth is unscored, while observed zero is scored.
The tolerance measures nearby observations rather than necessarily exact
arrival-time values; set it to zero for exact timestamps. `--include-cases`
records training boundaries, capacity timestamp, method, sample dates, forecast,
truth and truth delay for auditing.

The archive lacks historical ingestion arrival times. A late backfill can appear
in training even if the service did not yet have it. This is a retrospective
sensor-timestamp replay, not proof of exact historical online behavior. Use a
frozen copy for repeatability: no cross-query snapshot is taken, and concurrent
ingestion/backfill can change a run's inputs.

## Metrics and interpretation

`overall` and `groups` contain scheduled cases, forecast/truth/scored coverage,
missing truth and unavailable forecasts with observed truth. Groups cover window,
horizon, joint window/horizon, car park and forecast method. Empty metrics are
`null`, never misleading zero errors.

| Metric | Meaning |
| --- | --- |
| `mae_lots` | Mean absolute error in available lots |
| `rmse_lots` | Root mean squared lot error; emphasizes larger misses |
| `bias_lots` | Mean prediction minus observation; positive means overprediction |
| `mae_percentage_points` | Mean absolute capacity-fraction error × 100 |
| `rmse_percentage_points` | Root mean squared fraction error × 100 |
| `bias_percentage_points` | Mean signed fraction error × 100 |
| `n` | Cases actually scored for those metrics |

Lot estimates use issue-time capacity. Fraction errors use target capacity. A
50% forecast scaled to 100 known lots predicts 50 lots; if target capacity becomes
200 with 100 available, lot error is −50 but fraction error is zero. There is no
division by observed available lots, so observed zero does not break metrics.

`paired_comparison` evaluates the baseline and fresh-reading persistence on the
**same cases**, requiring baseline, truth and a valid issue-time reading no older
than ten minutes. Persistence repeats that reading's count/fraction. Positive
`mae_lots_improvement` means the baseline beats persistence on this subset;
negative means worse. Compare the paired metrics, rather than broader baseline
metrics with a smaller comparator sample. Historical cases with stale capacity
can be scored overall without a comparator. Fallback cases match persistence.
Inspect method and joint window/horizon groups before interpreting pooled results.

Cases have equal weight; car parks with more coverage contribute more scored
cases. Targets across windows/horizons can overlap and are not independent
samples. No calibrated confidence intervals, acceptance thresholds, nationwide
accuracy or probability of obtaining a space are inferred. Choose representative
IDs/dates and review missingness before drawing practical conclusions.

## Limits and exit status

The default cap is 100,000 scheduled cases, configurable up to 1,000,000 using
`--max-cases`; oversized requests fail before database access. MongoDB queries
have a 15-second timeout (`--max-time-ms`, maximum 60,000). Raw aggregation can
still be expensive: begin with a few IDs, one window and a short period. These
limits bound work units, not the complete run's elapsed time.

Exit 0 means at least one case was scored, **not an accuracy pass**. Exit 2 with
a JSON report means no scored cases; command-line validation also uses exit 2
but emits no JSON. Exit 1 means input/database failure without a partial report.
An empty redirected output file after failure is not an evaluation result.

## TinyTimeMixer against the baseline

`scripts/ttm_backtest.py` scores IBM's Granite TinyTimeMixer (TTM-R2, zero-shot) against
the weekday-and-hour baseline and fresh-reading persistence on the same replayed cases.
At each issue time the model gets the car park's free-lot share on a 15-minute grid for
the 512 points (about 5.3 days) up to that time, each point being the last reading before
it, and forecasts the next 96 points (24 hours); a context more than 10 per cent empty is
skipped. Forecast shares become lots with the latest known capacity, as in the
application. The model and the baseline are compared wherever both forecast and truth
exists; persistence joins where a reading at most ten minutes old existed (with 15-minute
snapshots that subset is often empty, which is why it is reported separately).

The model needs PyTorch, so it runs in its own environment, never in the application:

```sh
uv venv --python 3.12 ~/.cache/parksmart-ttm
uv pip install --python ~/.cache/parksmart-ttm/bin/python -r scripts/ttm_requirements.txt
MONGO_URL=mongodb://localhost:27017/ MONGO_DATABASE=parksmart PYTHONPATH=. \
  ~/.cache/parksmart-ttm/bin/python -m scripts.ttm_backtest \
  --ids TE9 TE23 BTM --start 2026-09-07T00:00:00+08:00 --end 2026-09-14T00:00:00+08:00 \
  > ttm-report.json
```

The report has `paired` (model against baseline, overall and per horizon) and
`paired_with_persistence`, each with MAE, RMSE and bias in lots and percentage points.
The replay logic is tested without PyTorch (`tests/test_ttm_backtest.py`). A run of the
real model on synthetic benchmark readings, ten car parks hourly over two days, scored
1,440 cases in 7.5 seconds ([evidence](evidence/ttm-synthetic-smoke-20261126.json)); being
synthetic data built from a weekday-and-hour pattern, it checks the pipeline, not
accuracy. On real data, rebuilt from data.gov.sg's historical snapshots, the model was the most
accurate at every horizon: 10.8 lots against the baseline's 18.1 over 6,252 paired cases
in the week of 2 March 2026 ([evidence](evidence/README.md#real-accuracy-on-the-rebuilt-history--27-november-2026)).
With 15-minute snapshots use `--truth-tolerance-minutes 15` (in this script and in
`scripts/backtest_forecast.py`); `--input` reads JSON lines of readings instead of MongoDB.
