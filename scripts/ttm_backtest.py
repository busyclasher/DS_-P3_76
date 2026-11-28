"""TinyTimeMixer against the weekday-and-hour baseline, scored on the same replayed cases.

Offline and read-only. At each issue time, every method sees only readings strictly before
that time (the replay rules of app/backtest.py):

- TinyTimeMixer (IBM Granite TTM-R2, zero-shot) gets the car park's free-lot share on a
  15-minute grid for the 512 points (about 5.3 days) up to the issue time, each point being
  the last reading before it, and forecasts the next 96 points (24 hours).
- The weekday-and-hour baseline is the application's own forecast (app/domain.py).
- Persistence repeats the latest reading if it is no more than ten minutes old.

A forecast share is turned into lots with the latest known capacity, as the application
does. Truth is the first reading within ten minutes after the target time. Methods are
compared on the same cases: TinyTimeMixer against the baseline wherever both forecast and
truth exists, and all three wherever persistence also has a fresh reading (with 15-minute
snapshots the latest reading is often older than ten minutes, so that subset is smaller).

The model needs PyTorch, so it runs in its own environment, not the application's:

  uv venv --python 3.12 ~/.cache/parksmart-ttm
  uv pip install --python ~/.cache/parksmart-ttm/bin/python -r scripts/ttm_requirements.txt
  MONGO_URL=... MONGO_DATABASE=parksmart ~/.cache/parksmart-ttm/bin/python -m scripts.ttm_backtest \\
      --ids TE9 TE23 --start 2026-09-07T00:00:00+08:00 --end 2026-09-14T00:00:00+08:00 > ttm-report.json
"""
import argparse
import json
import os
import sys
from bisect import bisect_left
from datetime import timedelta

from app.backtest import Errors, ReplaySource, validate_config
from app.domain import current_availability, parse_time, prediction_from_summary
from app.history import hour_start

MODEL = "ibm-granite/granite-timeseries-ttm-r2"
CONTEXT, PREDICTION = 512, 96
GRID = timedelta(minutes=15)
GAP = timedelta(minutes=30)          # a grid point with no reading in the 30 minutes before it is missing
MAX_MISSING = 0.10                   # skip a case whose context is more than 10 per cent missing
METHODS = ("tinytimemixer", "baseline", "persistence")


def context_series(source, ident, origin):
    """512 free-lot shares on a 15-minute grid ending at the issue time, or None if too sparse.

    Point k is the last reading strictly before origin - (511 - k) * 15 minutes. Missing
    points are filled forward (backward at the start); only readings before the issue time
    are ever used.
    """
    times, rows = source.times.get(ident, []), source.rows.get(ident, [])
    values, missing = [], 0
    for k in range(CONTEXT):
        point = origin - (CONTEXT - 1 - k) * GRID
        index = bisect_left(times, point) - 1
        if index >= 0 and point - times[index] <= GAP:
            values.append(rows[index]["available"] / rows[index]["total"])
        else:
            values.append(None)
            missing += 1
    if missing > MAX_MISSING * CONTEXT:
        return None
    first = next(v for v in values if v is not None)
    filled, last = [], first
    for value in values:
        last = value if value is not None else last
        filled.append(last)
    return filled


class TinyTimeMixer:
    """Zero-shot TTM-R2: 512 points in, 96 out. Imported lazily so tests need no PyTorch."""

    def __init__(self, model=MODEL, revision=None):
        """Load the pretrained TinyTimeMixer model in evaluation mode."""
        import torch
        from tsfm_public.toolkit.get_model import get_model
        self.torch = torch
        self.model = get_model(model, context_length=CONTEXT, prediction_length=PREDICTION,
                               **({"revision": revision} if revision else {}))
        self.model.eval()
        self.name = model

    def __call__(self, contexts):
        """Forecast the next PREDICTION steps for each context series."""
        with self.torch.no_grad():
            past = self.torch.tensor(contexts, dtype=self.torch.float32).unsqueeze(-1)
            return self.model(past_values=past).prediction_outputs[..., 0].tolist()


def evaluate(source, ids, start, end, forecaster, history_days=30, horizons=(30, 60, 120),
             step_minutes=60, tolerance_minutes=10, max_cases=100000):
    """Score TinyTimeMixer, the weekday and hour baseline and persistence on the same replayed cases.

    Each method sees only readings from before the issue time and is compared with the first
    reading after arrival, as in app.backtest.
    """
    start, end = parse_time(start), parse_time(end)
    validate_config(ids, start, end, (history_days,), horizons, step_minutes, tolerance_minutes, max_cases)
    if any(h % 15 or h // 15 > PREDICTION for h in horizons):
        raise ValueError("Horizons must be multiples of 15 minutes, up to 24 hours")
    coverage = {method: 0 for method in METHODS}
    cases = truths = 0
    groups = ["overall", *(f"{h} minutes" for h in horizons)]
    paired = {group: {m: Errors() for m in METHODS[:2]} for group in groups}
    with_persistence = {group: {m: Errors() for m in METHODS} for group in groups}
    skipped_context = 0
    origin = start
    while origin < end:
        latest = source.latest(ids, origin)
        contexts = {}
        for ident in ids:
            series = context_series(source, ident, origin)
            if series is None:
                skipped_context += 1
            else:
                contexts[ident] = series
        order = sorted(contexts)
        outputs = dict(zip(order, forecaster([contexts[i] for i in order]))) if order else {}
        training_start = origin - timedelta(days=history_days)
        aligned = hour_start(training_start)
        if aligned < training_start:
            aligned += timedelta(hours=1)
        for horizon in horizons:
            arrival = origin + timedelta(minutes=horizon)
            truth = source.truth(ids, arrival, timedelta(minutes=tolerance_minutes))
            summaries = source.summary(ids, arrival, aligned, origin)
            for ident in ids:
                cases += 1
                observed = truth.get(ident)
                truths += observed is not None
                capacity = current_availability(latest.get(ident), origin)
                baseline = prediction_from_summary(summaries.get(ident), latest.get(ident), origin)
                forecasts = {"baseline": baseline if baseline["method"] == "weekday-hour average" else None}
                if capacity["total"] is not None and not capacity["stale"]:
                    forecasts["persistence"] = {"available": capacity["available"],
                                                "fraction": capacity["available"] / capacity["total"]}
                if ident in outputs and capacity["total"] is not None:
                    share = min(1.0, max(0.0, float(outputs[ident][horizon // 15 - 1])))
                    forecasts["tinytimemixer"] = {"available": round(share * capacity["total"]), "fraction": share}
                for method in METHODS:
                    coverage[method] += forecasts.get(method) is not None
                if observed is None or forecasts.get("tinytimemixer") is None or forecasts.get("baseline") is None:
                    continue
                for group in ("overall", f"{horizon} minutes"):
                    for method in METHODS[:2]:
                        paired[group][method].add(forecasts[method], observed)
                    if forecasts.get("persistence") is not None:
                        for method in METHODS:
                            with_persistence[group][method].add(forecasts[method], observed)
        origin += timedelta(minutes=step_minutes)

    def summarise(table):
        """Error reports for every method in each group."""
        return {group: {method: errors.report() for method, errors in methods.items()} for group, methods in table.items()}
    return {
        "evaluation": "tinytimemixer_against_baseline_replay",
        "model": getattr(forecaster, "name", "custom"),
        "config": {"carpark_ids": list(ids), "start": start, "end_exclusive": end, "history_days": history_days,
                   "horizons_minutes": list(horizons), "step_minutes": step_minutes,
                   "truth_tolerance_minutes": tolerance_minutes, "context_points": CONTEXT,
                   "grid_minutes": 15, "max_missing_context_percent": 100 * MAX_MISSING},
        "cases": cases, "truth_available": truths, "forecast_available": coverage,
        "cases_without_enough_context": skipped_context,
        "paired": summarise(paired),
        "paired_with_persistence": summarise(with_persistence),
        "limitations": [
            "Zero-shot: the model was not fine-tuned on car park data.",
            "TinyTimeMixer and the baseline are compared only where both forecast and truth exists, so the sample is "
            "the subset with a weekday-and-hour baseline (two or more earlier dates); persistence joins only where a "
            "reading at most ten minutes old existed at issue time.",
            "Context points are the last reading before each 15-minute grid point; gaps up to 10 per cent are filled forward.",
            "Pooled cases overlap across horizons; these are descriptive errors, not calibrated confidence intervals.",
        ],
    }


def mongo_source(ids, start, end, history_days, horizons, tolerance_minutes):
    """A replay source holding the readings needed for the period, read from MongoDB."""
    from pymongo import MongoClient
    first = parse_time(start) - max(timedelta(days=history_days), CONTEXT * GRID) - GAP
    last = parse_time(end) + timedelta(minutes=max(horizons) + tolerance_minutes)
    client = MongoClient(os.environ.get("MONGO_URL", "mongodb://localhost:27017"), tz_aware=True,
                         serverSelectionTimeoutMS=5000)
    try:
        rows = client[os.environ.get("MONGO_DATABASE", "parksmart")].availability_readings.find(
            {"carpark_id": {"$in": list(ids)}, "lot_type": "C", "timestamp": {"$gte": first, "$lte": last}},
            {"_id": 0, "carpark_id": 1, "lot_type": 1, "timestamp": 1, "available": 1, "total": 1},
            max_time_ms=60000)
        return ReplaySource(list(rows))
    finally:
        client.close()


def file_source(path):
    """JSON lines of readings (carpark_id, lot_type, timestamp, available, total), as backtest --input."""
    with open(path, encoding="utf-8") as lines:
        return ReplaySource(json.loads(line) for line in lines if line.strip())


def main(argv=None):
    """Command line: run the comparison from MongoDB or a JSONL file and print the report."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", help="JSON lines of readings instead of MongoDB (MONGO_URL, MONGO_DATABASE)")
    parser.add_argument("--ids", nargs="+", required=True)
    parser.add_argument("--start", required=True, help="First issue time, ISO 8601")
    parser.add_argument("--end", required=True, help="Exclusive last issue time, ISO 8601")
    parser.add_argument("--history-days", type=int, default=30)
    parser.add_argument("--horizons", type=int, nargs="+", default=[30, 60, 120])
    parser.add_argument("--step-minutes", type=int, default=60)
    parser.add_argument("--truth-tolerance-minutes", type=int, default=10,
                        help="Truth is the first reading this many minutes after the target (15 for 15-minute snapshots)")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--revision", help="Model revision on Hugging Face (default: the 512-96 model)")
    args = parser.parse_args(argv)
    source = (file_source(args.input) if args.input else
              mongo_source(args.ids, args.start, args.end, args.history_days, args.horizons,
                           args.truth_tolerance_minutes))
    report = evaluate(source, args.ids, args.start, args.end, TinyTimeMixer(args.model, args.revision),
                      args.history_days, tuple(args.horizons), args.step_minutes, args.truth_tolerance_minutes)
    report["source"] = {"kind": "jsonl" if args.input else "stored_mongodb", "readings_loaded": sum(len(r) for r in source.rows.values()),
                        "rejected_rows": source.rejected}
    json.dump(report, sys.stdout, indent=1, default=str)
    print()
    return 0 if report["paired"]["overall"]["baseline"]["n"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
