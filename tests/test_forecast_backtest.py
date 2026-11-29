"""Forecast backtest: no look-ahead, equal weighting of dates, truth selection, error metrics and the CLI."""
import json
from datetime import datetime, timedelta

import pytest

from app.backtest import Errors, ReplaySource, evaluate
from app.domain import SG
from scripts.backtest_forecast import MongoSource, main

ORIGIN = datetime(2026, 10, 26, 10, 0, tzinfo=SG)


def row(stamp, available=50, total=100, ident="A", lot_type="C"):
    """A reading for the replay source."""
    return {"carpark_id": ident, "lot_type": lot_type, "timestamp": stamp,
            "available": available, "total": total}


def run(rows, **kwargs):
    """Evaluate car park A at ORIGIN for one hour ahead, keeping each case."""
    return evaluate(ReplaySource(rows), ["A"], ORIGIN, ORIGIN + timedelta(minutes=1),
                    horizons=(60,), include_cases=True, **kwargs)


def training_rows():
    """Readings on the arrival's weekday and hour on three earlier dates."""
    arrival = ORIGIN + timedelta(hours=1)
    return [row(arrival - timedelta(days=14), 20), row(arrival - timedelta(days=7), 80),
            row(ORIGIN - timedelta(minutes=1), 10), row(arrival, 60)]


def test_known_errors_and_paired_persistence_comparison():
    report = run(training_rows())
    score = report["overall"]
    assert score["cases"] == score["scored"] == 1
    assert score["baseline"]["mae_lots"] == 10
    assert score["baseline"]["bias_lots"] == -10
    assert score["baseline"]["rmse_lots"] == 10
    assert score["baseline"]["mae_percentage_points"] == pytest.approx(10)
    comparison = score["paired_comparison"]
    assert comparison["fresh_reading_persistence"]["mae_lots"] == 50
    assert comparison["mae_lots_improvement"] == 40
    assert report["cases"][0]["prediction"]["sample_days"] == 2
    assert report["groups"]["window_horizon"]["30d/60m"] == score


def test_current_hour_training_is_clipped_and_future_mutations_cannot_change_prediction():
    origin = ORIGIN.replace(minute=15)
    arrival = origin + timedelta(minutes=30)
    rows = [row(origin - timedelta(days=7), 20), row(origin - timedelta(days=14), 20),
            row(origin - timedelta(minutes=1), 20), row(origin, 100),
            row(origin + timedelta(minutes=1), 100), row(arrival, 100)]

    def replay(values):
        return evaluate(ReplaySource(values), ["A"], origin, origin + timedelta(minutes=1),
                        horizons=(30,), include_cases=True)["cases"][0]
    first = replay(rows)
    second = replay([r if r["timestamp"] < origin else dict(r, available=0) for r in rows])
    assert first["prediction"] == second["prediction"]
    assert first["prediction"]["available"] == 20
    assert first["prediction"]["sample_days"] == 3
    assert first["capacity_timestamp"] == origin - timedelta(minutes=1)
    assert first["truth"]["available"] != second["truth"]["available"]


def test_dates_are_equally_weighted_despite_unequal_poll_counts():
    rows = training_rows()
    for minute in range(1, 30):
        rows.append(row(ORIGIN + timedelta(hours=1, minutes=minute) - timedelta(days=14), 20))
    prediction = run(rows)["cases"][0]["prediction"]
    assert prediction["fraction"] == .5 and prediction["sample_days"] == 2


def test_later_origins_can_use_observations_held_out_from_earlier_forecasts():
    rows = training_rows()[:-1] + [row(ORIGIN + timedelta(hours=1), 80),
                                row(ORIGIN + timedelta(minutes=121), 60)]
    report = evaluate(ReplaySource(rows), ["A"], ORIGIN, ORIGIN + timedelta(minutes=62),
                      horizons=(60,), step_minutes=61, include_cases=True)
    first, second = report["cases"]
    assert first["prediction"]["available"] == 50
    assert second["prediction"]["method"] == "latest-reading fallback"
    assert second["prediction"]["available"] == 80
    assert second["capacity_timestamp"] == first["truth"]["timestamp"]
    assert second["capacity_timestamp"] < second["issued_at"]


@pytest.mark.parametrize("age,method,paired", [(600, "latest-reading fallback", 1),
                                              (601, "insufficient history", 0)])
def test_fallback_freshness_boundary(age, method, paired):
    report = run([row(ORIGIN - timedelta(seconds=age), 0), row(ORIGIN + timedelta(hours=1), 0)])
    assert report["cases"][0]["prediction"]["method"] == method
    assert report["overall"]["paired_comparison"]["baseline"]["n"] == paired
    if paired:
        assert report["overall"]["baseline"]["mae_lots"] == 0
    else:
        assert report["overall"]["unavailable_forecast_with_truth"] == 1
        assert report["overall"]["baseline"]["mae_lots"] is None


def test_stale_capacity_can_support_baseline_but_not_paired_comparator():
    rows = training_rows()
    rows[2] = row(ORIGIN - timedelta(minutes=11), 10)
    score = run(rows)["overall"]
    assert score["baseline"]["n"] == 1
    assert score["paired_comparison"]["baseline"]["n"] == 0
    assert score["paired_comparison"]["mae_lots_improvement"] is None


@pytest.mark.parametrize("delay,scored", [(0, 1), (10, 1), (11, 0)])
def test_truth_forward_tolerance_is_inclusive_and_missing_is_not_zero(delay, scored):
    rows = training_rows()[:-1] + [row(ORIGIN + timedelta(hours=1, minutes=delay), 0)]
    report = run(rows)
    assert report["overall"]["scored"] == scored
    assert report["overall"]["missing_truth"] == 1 - scored
    assert report["cases"][0]["truth_delay_minutes"] == (delay if scored else None)


def test_truth_uses_first_valid_reading_after_arrival_not_previous_or_later():
    arrival = ORIGIN + timedelta(hours=1)
    report = run(training_rows()[:-1] + [row(arrival - timedelta(seconds=1), 1),
                 row(arrival, 10, lot_type="M"), row(arrival, -1),
                 row(arrival + timedelta(minutes=2), 30), row(arrival + timedelta(minutes=3), 90)])
    assert report["cases"][0]["truth"]["available"] == 30
    assert report["cases"][0]["truth_delay_minutes"] == 2


def test_capacity_changes_have_distinct_fraction_and_lot_errors():
    rows = training_rows()
    rows[-1] = row(ORIGIN + timedelta(hours=1), 100, 200)
    score = run(rows)["overall"]["baseline"]
    assert score["mae_lots"] == 50
    assert score["mae_percentage_points"] == 0


def test_origins_are_half_open_and_timezone_equivalent_with_joint_groups():
    source = ReplaySource(training_rows())
    start = "2026-10-26T02:00:00Z"
    end = ORIGIN + timedelta(hours=2)
    report = evaluate(source, ["A", "missing"], start, end,
                      history_days=(7, 30, 90, 365), horizons=(30, 60, 120), include_cases=True)
    assert report["overall"]["cases"] == 2 * 2 * 4 * 3
    assert len(report["groups"]["window_horizon"]) == 12
    assert all(case["issued_at"] < end for case in report["cases"])
    assert report["cases"][0]["issued_at"] == ORIGIN
    assert report["groups"]["carpark"]["missing"]["baseline"]["n"] == 0


def test_first_partial_hour_is_excluded_like_live_selection():
    origin = ORIGIN.replace(minute=30)
    source = ReplaySource([row(origin - timedelta(days=7), 90),
                           row(origin - timedelta(minutes=1), 10)])
    case = evaluate(source, ["A"], origin, origin + timedelta(minutes=1),
                    history_days=(7,), horizons=(1,), include_cases=True)["cases"][0]
    assert case["training_start"] == (origin - timedelta(days=7)).replace(hour=11, minute=0)
    assert case["prediction"]["sample_days"] == 1


def test_invalid_readings_and_conflicting_duplicates():
    good = row(ORIGIN - timedelta(minutes=1))
    source = ReplaySource([good, good, {}, dict(good, total=True), dict(good, total=float("inf")),
                           dict(good, available=float("nan")), dict(good, timestamp="bad"),
                           dict(good, available=101), dict(good, lot_type="M")])
    assert source.rejected == 7 and len(source.rows["A"]) == 1
    with pytest.raises(ValueError, match="Conflicting duplicate"):
        ReplaySource([good, dict(good, available=1)])


def test_error_metrics_have_known_rmse_bias_and_empty_nulls():
    errors = Errors()
    assert errors.report()["mae_lots"] is None
    errors.add({"available": 20, "fraction": .2}, row(ORIGIN, 10))
    errors.add({"available": 0, "fraction": 0}, row(ORIGIN, 20))
    result = errors.report()
    assert result["mae_lots"] == 15 and result["bias_lots"] == -5
    assert result["rmse_lots"] == pytest.approx(250**.5)
    assert result["mae_percentage_points"] == pytest.approx(15)


@pytest.mark.parametrize("overrides", [
    {"ids": []}, {"ids": ["A", "A"]}, {"start": ORIGIN + timedelta(days=1)},
    {"history_days": (14,)}, {"history_days": (30, 30)}, {"horizons": (0,)},
    {"horizons": (60, 60)}, {"step_minutes": 0}, {"tolerance_minutes": 61}, {"max_cases": 1},
])
def test_invalid_or_excessive_configs_fail_before_source_reads(overrides):
    config = dict(ids=["A"], start=ORIGIN, end=ORIGIN + timedelta(hours=1))
    config.update(overrides)
    with pytest.raises(ValueError):
        evaluate(object(), **config)


def test_mongo_source_uses_only_bounded_raw_reads_and_strict_issue_cutoff():
    class Collection:
        def __init__(self):
            self.queries = []
            self.pipelines = []

        def find_one(self, query, projection, **options):
            self.queries.append((query, options))

        def aggregate(self, pipeline, **options):
            self.pipelines.append((pipeline, options))
            return []
    collection = Collection()
    source = MongoSource(collection, max_time_ms=1234)
    source.latest(["A"], ORIGIN)
    source.truth(["A"], ORIGIN + timedelta(hours=1), timedelta(minutes=10))
    source.summary(["A"], ORIGIN + timedelta(hours=1), ORIGIN - timedelta(days=30), ORIGIN)
    query, options = collection.queries[0]
    assert query["timestamp"] == {"$lt": ORIGIN}
    assert options["sort"] == [("timestamp", -1)] and options["max_time_ms"] == 1234
    assert collection.queries[1][0]["timestamp"] == {
        "$gte": ORIGIN + timedelta(hours=1), "$lte": ORIGIN + timedelta(minutes=70)}
    assert collection.queries[1][1]["sort"] == [("timestamp", 1)]
    pipeline, options = collection.pipelines[0]
    assert pipeline[0]["$match"]["timestamp"]["$lt"] == ORIGIN
    assert pipeline[0]["$match"]["total"]["$type"] == "number"
    assert options == {"maxTimeMS": 1234}
    assert not any(set(stage) & {"$merge", "$out"} for stage in pipeline)


def cli_args(path):
    """Command-line arguments for a JSONL backtest of car park A at ORIGIN."""
    return ["--input", str(path), "--ids", "A", "--start", ORIGIN.isoformat(),
            "--end", (ORIGIN + timedelta(minutes=1)).isoformat(), "--horizons", "60"]


def test_jsonl_cli_reports_actual_fixture_errors_and_no_evidence_exit(tmp_path, capsys):
    path = tmp_path / "history.jsonl"
    path.write_text("\n".join(json.dumps(value, default=lambda d: d.isoformat()) for value in training_rows()))
    assert main(cli_args(path) + ["--include-cases"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["source"]["provenance_verified"] is False
    assert report["overall"]["baseline"]["mae_lots"] == 10
    assert report["cases"][0]["prediction"]["method"] == "weekday-hour average"
    path.write_text("")
    assert main(cli_args(path)) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["overall"]["scored"] == 0
    assert report["overall"]["baseline"]["mae_lots"] is None


def test_cli_rejects_bad_json_and_excess_rows_without_partial_report(tmp_path, capsys):
    path = tmp_path / "history.jsonl"
    path.write_text("not json")
    assert main(cli_args(path)) == 1
    captured = capsys.readouterr()
    assert not captured.out and "Invalid JSON" in captured.err
    path.write_text('{}\n{}\n')
    assert main(cli_args(path) + ["--max-input-rows", "1"]) == 1
    captured = capsys.readouterr()
    assert not captured.out and "exceeds" in captured.err


def test_database_failure_does_not_emit_partial_report_or_connection_details(monkeypatch, capsys):
    from pymongo.errors import ServerSelectionTimeoutError
    from scripts import backtest_forecast
    clients = []

    class Client:
        def __init__(self, *args, **kwargs):
            self.closed = False
            clients.append(self)

        def __getitem__(self, key):
            return self

        @property
        def availability_readings(self):
            raise ServerSelectionTimeoutError("mongodb://user:secret@private-host")

        def close(self):
            self.closed = True
    monkeypatch.setattr(backtest_forecast, "MongoClient", Client)
    args = ["--mongo", "--ids", "A", "--start", ORIGIN.isoformat(),
            "--end", (ORIGIN + timedelta(minutes=1)).isoformat()]
    assert main(args) == 1
    captured = capsys.readouterr()
    assert not captured.out and "ServerSelectionTimeoutError" in captured.err
    assert "secret" not in captured.err and "private-host" not in captured.err
    assert clients[0].closed
