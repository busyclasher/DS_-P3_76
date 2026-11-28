"""Offline, rolling-origin evaluation of the weekday/hour baseline.

Sources must restrict training and capacity to timestamps strictly before the
issue time. Stored hourly summaries are deliberately not used: a completed
summary could contain observations that were still in the future at issue time.
"""
from bisect import bisect_left
from collections import defaultdict
from datetime import timedelta
from math import ceil, isfinite, sqrt

from .domain import current_availability, parse_time, prediction_from_summary
from .history import WINDOWS, forecast_summary, hour_start


def valid_row(row):
    """Whether a reading is a well-formed car-lot reading with 0 <= available <= total."""
    try:
        return (isinstance(row.get("carpark_id"), str) and bool(row["carpark_id"])
                and row.get("lot_type") == "C"
                and all(isinstance(row.get(key), (int, float))
                        and not isinstance(row[key], bool) and isfinite(row[key])
                        for key in ("available", "total"))
                and row["total"] > 0 and 0 <= row["available"] <= row["total"]
                and parse_time(row["timestamp"]) is not None)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return False


class ReplaySource:
    """Small exported datasets/test fixtures; MongoDB evaluation stays server-side."""

    def __init__(self, rows):
        """Index valid readings by car park and time; identical duplicates are dropped, conflicting ones rejected."""
        self.rows = defaultdict(list)
        self.rejected = 0
        seen = {}
        for row in rows:
            if not valid_row(row):
                self.rejected += 1
                continue
            row = dict(row, timestamp=parse_time(row["timestamp"]))
            key = row["carpark_id"], row["timestamp"]
            if key in seen:
                if (row["available"], row["total"]) != seen[key]:
                    raise ValueError("Conflicting duplicate carpark/timestamp in input")
                continue
            seen[key] = row["available"], row["total"]
            self.rows[row["carpark_id"]].append(row)
        for rows in self.rows.values():
            rows.sort(key=lambda row: row["timestamp"])
        self.times = {ident: [row["timestamp"] for row in rows]
                      for ident, rows in self.rows.items()}

    def latest(self, ids, origin):
        """The last reading strictly before the issue time for each car park."""
        result = {}
        for ident in ids:
            index = bisect_left(self.times.get(ident, []), origin) - 1
            if index >= 0:
                result[ident] = self.rows[ident][index]
        return result

    def summary(self, ids, arrival, start, origin):
        """Weekday and hour summary built only from readings between the training start and the issue time."""
        rows = []
        for ident in ids:
            stamps = self.times.get(ident, [])
            rows.extend(self.rows[ident][bisect_left(stamps, start):bisect_left(stamps, origin)])
        return forecast_summary(rows, set(ids), arrival, start, origin)

    def truth(self, ids, arrival, tolerance):
        """The first reading at or after arrival, within the tolerance, for each car park."""
        result = {}
        for ident in ids:
            index = bisect_left(self.times.get(ident, []), arrival)
            if index < len(self.rows[ident]):
                row = self.rows[ident][index]
                if row["timestamp"] <= arrival + tolerance:
                    result[ident] = row
        return result


def validate_config(ids, start, end, history_days, horizons, step_minutes,
                    tolerance_minutes, max_cases):
    """Reject an evaluation with bad car park IDs, windows, horizons, steps or too many cases."""
    if not ids or len(ids) > 100 or len(set(ids)) != len(ids) or any(
            not isinstance(ident, str) or not ident.strip() or len(ident) > 100 for ident in ids):
        raise ValueError("Choose 1–100 distinct nonempty car park IDs (at most 100 characters each)")
    if start >= end:
        raise ValueError("Start must be earlier than end")
    if not history_days or any(day not in WINDOWS for day in history_days) or len(set(history_days)) != len(history_days):
        raise ValueError("Choose distinct history windows from 7, 30, 90, 365 days")
    if not horizons or len(set(horizons)) != len(horizons) or any(
            type(value) is not int or not 1 <= value <= 10080 for value in horizons):
        raise ValueError("Choose distinct horizons from 1 to 10080 minutes")
    if type(step_minutes) is not int or step_minutes < 1:
        raise ValueError("Step must be a positive integer number of minutes")
    if type(tolerance_minutes) is not int or not 0 <= tolerance_minutes <= 60:
        raise ValueError("Truth tolerance must be between 0 and 60 minutes")
    if type(max_cases) is not int or not 1 <= max_cases <= 1000000:
        raise ValueError("Maximum cases must be between 1 and 1000000")
    origins = ceil((end - start).total_seconds() / (step_minutes * 60))
    if origins * len(ids) * len(history_days) * len(horizons) > max_cases:
        raise ValueError("Requested evaluation exceeds --max-cases; narrow the range or increase the step")


class Errors:
    """Running error totals in lots and in percentage points of capacity."""
    def __init__(self):
        """Start with no cases."""
        self.n = 0
        self.signed = self.absolute = self.squared = 0.0
        self.pp_signed = self.pp_absolute = self.pp_squared = 0.0

    def add(self, prediction, truth):
        """Add one forecast compared with what was observed."""
        error = prediction["available"] - truth["available"]
        pp = 100 * (prediction["fraction"] - truth["available"] / truth["total"])
        self.n += 1
        self.signed += error
        self.absolute += abs(error)
        self.squared += error * error
        self.pp_signed += pp
        self.pp_absolute += abs(pp)
        self.pp_squared += pp * pp

    def report(self):
        """Mean absolute error, root mean square error and bias, or None when nothing was scored."""
        return {"n": self.n, "mae_lots": self.absolute / self.n if self.n else None,
                "rmse_lots": sqrt(self.squared / self.n) if self.n else None,
                "bias_lots": self.signed / self.n if self.n else None,
                "mae_percentage_points": self.pp_absolute / self.n if self.n else None,
                "rmse_percentage_points": sqrt(self.pp_squared / self.n) if self.n else None,
                "bias_percentage_points": self.pp_signed / self.n if self.n else None}


class Scores:
    """Coverage counts and errors for one group of cases, with the paired persistence comparison."""
    def __init__(self):
        """Start with no cases."""
        self.cases = self.forecasts = self.truths = self.scored = 0
        self.all = Errors()
        self.paired_baseline, self.persistence = Errors(), Errors()

    def add(self, prediction, truth, persistence):
        """Add one case; it is scored only when both a forecast and a truth reading exist."""
        self.cases += 1
        known = prediction["available"] is not None
        self.forecasts += known
        self.truths += truth is not None
        if known and truth is not None:
            self.scored += 1
            self.all.add(prediction, truth)
            if persistence is not None:
                self.paired_baseline.add(prediction, truth)
                self.persistence.add(persistence, truth)

    def report(self):
        """Coverage percentages, baseline errors and the paired comparison with persistence."""
        paired, persistence = self.paired_baseline.report(), self.persistence.report()
        return {"cases": self.cases, "forecast_available": self.forecasts,
                "truth_available": self.truths, "scored": self.scored,
                "forecast_coverage_percent": 100 * self.forecasts / self.cases if self.cases else None,
                "truth_coverage_percent": 100 * self.truths / self.cases if self.cases else None,
                "scored_coverage_percent": 100 * self.scored / self.cases if self.cases else None,
                "missing_truth": self.cases - self.truths,
                "unavailable_forecast_with_truth": self.truths - self.scored,
                "baseline": self.all.report(),
                "paired_comparison": {"baseline": paired, "fresh_reading_persistence": persistence,
                    "mae_lots_improvement": persistence["mae_lots"] - paired["mae_lots"] if paired["n"] else None}}


def evaluate(source, ids, start, end, history_days=(30,), horizons=(30, 60, 120),
             step_minutes=60, tolerance_minutes=10, max_cases=100000, include_cases=False):
    """Replay the weekday and hour forecast over a period and score it against later readings.

    At each issue time from start to end, every car park is forecast for every horizon and history
    window using only readings from before the issue time, then compared with the first reading
    after arrival. Results are reported overall and grouped by window, horizon, car park and method.
    """
    start, end = parse_time(start), parse_time(end)
    validate_config(ids, start, end, history_days, horizons, step_minutes,
                    tolerance_minutes, max_cases)
    overall = Scores()
    groups = {name: defaultdict(Scores) for name in ("history_days", "horizon_minutes", "window_horizon", "carpark", "method")}
    cases = []
    origin = start
    while origin < end:
        latest = source.latest(ids, origin)
        persistence = {}
        for ident in ids:
            reading = current_availability(latest.get(ident), origin)
            if reading["total"] is not None and not reading["stale"]:
                persistence[ident] = {"available": reading["available"],
                                      "fraction": reading["available"] / reading["total"]}
        for horizon in horizons:
            arrival = origin + timedelta(minutes=horizon)
            truth = source.truth(ids, arrival, timedelta(minutes=tolerance_minutes))
            for days in history_days:
                # Match live hour-start window selection, but clip raw training
                # at issue time so completed current-hour summaries cannot leak.
                training_start = origin - timedelta(days=days)
                aligned = hour_start(training_start)
                if aligned < training_start:
                    aligned += timedelta(hours=1)
                summaries = source.summary(ids, arrival, aligned, origin)
                for ident in ids:
                    prediction = prediction_from_summary(summaries.get(ident), latest.get(ident), origin)
                    observed = truth.get(ident)
                    comparator = persistence.get(ident)
                    overall.add(prediction, observed, comparator)
                    for name, key in (("history_days", str(days)), ("horizon_minutes", str(horizon)),
                                      ("window_horizon", f"{days}d/{horizon}m"),
                                      ("carpark", ident), ("method", prediction["method"])):
                        groups[name][key].add(prediction, observed, comparator)
                    if include_cases:
                        cases.append({"carpark_id": ident, "issued_at": origin, "arrival": arrival,
                                      "history_days": days, "horizon_minutes": horizon,
                                      "training_start": aligned, "training_end_exclusive": origin,
                                      "capacity_timestamp": latest[ident]["timestamp"] if ident in latest else None,
                                      "prediction": prediction,
                                      "truth": {key: observed[key] for key in ("timestamp", "available", "total")} if observed else None,
                                      "truth_delay_minutes": (parse_time(observed["timestamp"]) - arrival).total_seconds() / 60 if observed else None,
                                      "persistence": comparator})
        origin += timedelta(minutes=step_minutes)
    report = {"schema_version": 1, "evaluation": "retrospective_sensor_timestamp_replay",
              "config": {"carpark_ids": list(ids), "start": start, "end_exclusive": end,
                         "history_days": list(history_days), "horizons_minutes": list(horizons),
                         "step_minutes": step_minutes, "truth_tolerance_minutes": tolerance_minutes,
                         "timezone": "Asia/Singapore"},
              "overall": overall.report(),
              "groups": {name: {key: value.report() for key, value in sorted(values.items())}
                         for name, values in groups.items()},
              "limitations": [
                  "Training and capacity use sensor timestamps strictly before issue time; ingestion arrival times are unavailable, so this is not an exact replay of what the service knew.",
                  "Raw date/hour means reproduce the baseline with live hour-start window selection; current-hour training is truncated at issue time. Stored completed summaries are never read.",
                  "Truth is the first valid reading at or after arrival within the inclusive tolerance; missing truth is not zero lots.",
                  "Errors are prediction minus observation. Capacity changes affect lot errors; fraction errors use percentage points.",
                  "Paired comparisons use only cases with a baseline, truth and a persistence reading no older than ten minutes at issue time.",
                  "Pooled cases have equal weight and can overlap across horizons/windows; these are descriptive errors, not independent samples or calibrated confidence intervals.",
                  "Requested IDs and dates determine the sample; results do not establish nationwide accuracy or a probability of obtaining a space.",
              ]}
    if include_cases:
        report["cases"] = cases
    return report
