"""TinyTimeMixer replay: context strictly before the issue time, horizon alignment, paired scoring.

A recording stand-in replaces the model, so these run without PyTorch.
"""
from datetime import datetime, timedelta

import pytest

from app.backtest import ReplaySource
from app.domain import SG
from scripts import ttm_backtest as ttm

ORIGIN = datetime(2026, 9, 21, 9, 0, tzinfo=SG)


def readings(ident, days=21, total=100, skip=None, value=lambda t: 50):
    """Readings for a car park every 15 minutes from days before ORIGIN to four hours after it."""
    rows, t = [], ORIGIN - timedelta(days=days)
    while t <= ORIGIN + timedelta(hours=4):
        if not (skip and skip[0] <= t < skip[1]):
            rows.append({'carpark_id': ident, 'lot_type': 'C', 'timestamp': t, 'available': value(t), 'total': total})
        t += timedelta(minutes=5)
    return rows


class Recorder:
    """Returns step j as share (j + 1) / 100 and keeps the contexts it was given."""
    name = 'stand-in'

    def __init__(self):
        self.contexts = []

    def __call__(self, contexts):
        self.contexts.extend(contexts)
        return [[(j + 1) / 100 for j in range(ttm.PREDICTION)] for _ in contexts]


def test_context_uses_only_readings_before_the_issue_time():
    rows = readings('A1', value=lambda t: 70 if t >= ORIGIN else 20)
    series = ttm.context_series(ReplaySource(rows), 'A1', ORIGIN)
    assert len(series) == ttm.CONTEXT and set(series) == {0.2}     # the 70s at and after the origin never leak in


def test_a_sparse_context_is_skipped_and_small_gaps_are_filled_forward():
    gap = (ORIGIN - timedelta(hours=24), ORIGIN - timedelta(hours=10))   # 14 hours: over 10 per cent of 128 hours
    assert ttm.context_series(ReplaySource(readings('A1', skip=gap)), 'A1', ORIGIN) is None
    small = (ORIGIN - timedelta(hours=3), ORIGIN - timedelta(hours=2))
    rows = readings('A1', skip=small, value=lambda t: 30 if t < small[0] else 60)
    series = ttm.context_series(ReplaySource(rows), 'A1', ORIGIN)
    assert series is not None and series[-1] == 0.6
    assert series[-12] == 0.3          # 2 h 45 min before the origin: inside the gap, filled forward from 0.3


def test_horizons_map_to_the_right_forecast_step_and_only_paired_cases_count():
    source = ReplaySource(readings('A1') + readings('B2', total=200, days=6))   # B2: too little history for a baseline
    recorder = Recorder()
    report = ttm.evaluate(source, ['A1', 'B2'], ORIGIN, ORIGIN + timedelta(hours=1), recorder,
                          history_days=30, horizons=(30, 60, 120), step_minutes=60)
    assert len(recorder.contexts) == 2
    assert report['cases'] == 6 and report['truth_available'] == 6
    assert report['forecast_available'] == {'tinytimemixer': 6, 'baseline': 3, 'persistence': 6}
    for horizon, step in ((30, 2), (60, 4), (120, 8)):
        group = report['paired'][f'{horizon} minutes']
        assert group['tinytimemixer']['n'] == 1                     # A1 only: B2 has no baseline
        # A1 always has 50 of 100 free; the stand-in forecasts step/100 of capacity.
        assert group['tinytimemixer']['mae_lots'] == pytest.approx(50 - step)
        assert group['baseline']['mae_lots'] == 0 and 'persistence' not in group
        three = report['paired_with_persistence'][f'{horizon} minutes']
        assert three['persistence']['n'] == 1 and three['persistence']['mae_lots'] == 0
    assert report['paired']['overall']['baseline']['n'] == 3


def test_stale_latest_readings_do_not_stop_the_model_and_baseline_comparison():
    # 15-minute snapshots: at an hourly issue time the latest reading is 15 minutes old.
    rows = [r for r in readings('A1') if r['timestamp'].minute % 15 == 0]
    report = ttm.evaluate(ReplaySource(rows), ['A1'], ORIGIN, ORIGIN + timedelta(hours=1), Recorder(),
                          history_days=30, horizons=(30,), step_minutes=60)
    assert report['forecast_available']['persistence'] == 0
    assert report['paired']['overall']['tinytimemixer']['n'] == 1
    assert report['paired_with_persistence']['overall']['persistence']['n'] == 0


def test_horizons_must_fit_the_forecast():
    with pytest.raises(ValueError):
        ttm.evaluate(ReplaySource([]), ['A1'], ORIGIN, ORIGIN + timedelta(hours=1), Recorder(), horizons=(20,))
    with pytest.raises(ValueError):
        ttm.evaluate(ReplaySource([]), ['A1'], ORIGIN, ORIGIN + timedelta(hours=1), Recorder(), horizons=(1500,))


def test_readings_can_come_from_a_json_lines_file(tmp_path):
    import json
    rows = readings('A1', days=2)
    path = tmp_path / 'readings.jsonl'
    path.write_text(''.join(json.dumps(dict(r, timestamp=r['timestamp'].isoformat())) + '\n' for r in rows))
    source = ttm.file_source(path)
    assert len(source.rows['A1']) == len(rows) and source.rejected == 0
