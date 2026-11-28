"""Typical-day analysis: single-date exclusion, window boundaries, coverage and the history endpoint."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.domain import SG
from app.history import analyze_profile, history_profile
from app.main import app


def empty_points():
    """A 24-hour profile with no data."""
    return [{'hour': hour, 'available_percent': None, 'sample_days': 0} for hour in range(24)]


def test_history_insights_exclude_single_date_and_preserve_ties_and_zero():
    points = empty_points()
    points[0].update(available_percent=0, sample_days=2)
    points[8].update(available_percent=70, sample_days=2)
    points[9].update(available_percent=70, sample_days=3)
    points[10].update(available_percent=100, sample_days=1)
    result = analyze_profile(points, 4, datetime(2026, 9, 25, tzinfo=SG), datetime(2026, 10, 23, tzinfo=SG))
    summary = result['summary']
    assert summary['status'] == 'limited'
    assert summary['hours_with_observations'] == 4
    assert summary['hours_with_two_or_more_days'] == 3
    assert summary['most_available_hours'] == [8, 9]
    assert summary['most_available_percent'] == 70
    assert summary['least_available_hours'] == [0]
    assert summary['least_available_percent'] == 0
    assert result['points'][1]['available_percent'] is None
    assert 'expected_sample_days' not in points[0]  # Input remains reusable.


def test_partial_rolling_window_counts_possible_singapore_hour_buckets():
    start = datetime(2026, 10, 16, 12, 30, tzinfo=SG)
    end = start + timedelta(days=7)
    points = empty_points()
    points[0].update(available_percent=0, sample_days=1)
    result = analyze_profile(points, 4, start, end)
    assert result['points'][12]['expected_sample_days'] == 2
    assert result['points'][0]['expected_sample_days'] == 1
    assert result['summary']['expected_day_hour_buckets'] == 25
    assert result['summary']['observed_day_hour_buckets'] == 1
    assert result['summary']['coverage_percent'] == 4
    assert result['summary']['most_available_hours'] == []


def test_midnight_window_boundary_is_exclusive_and_empty_is_not_zero():
    start = datetime(2026, 10, 15, 16).isoformat() + '+00:00'  # Friday midnight SGT.
    end = datetime(2026, 10, 22, 16).isoformat() + '+00:00'
    result = analyze_profile(empty_points(), 4, start, end)
    assert result['summary']['expected_day_hour_buckets'] == 24
    assert result['summary']['status'] == 'no_data'
    assert result['summary']['most_available_percent'] is None
    assert result['summary']['least_available_percent'] is None
    assert result['summary']['coverage_percent'] == 0


def test_analysis_uses_day_weighted_profile_and_filters_wrong_vehicle():
    rows = [{'carpark_id': 'A', 'lot_type': 'C', 'timestamp': f'2026-10-09T08:{minute:02d}:00+08:00',
             'available': 10, 'total': 100} for minute in range(30)]
    rows += [{'carpark_id': 'A', 'lot_type': 'C', 'timestamp': '2026-10-16T08:00:00+08:00', 'available': 90, 'total': 100},
             {'carpark_id': 'A', 'lot_type': 'M', 'timestamp': '2026-10-16T08:00:00+08:00', 'available': 0, 'total': 100}]
    start, end = datetime(2026, 10, 1, tzinfo=SG), datetime(2026, 10, 23, tzinfo=SG)
    result = analyze_profile(history_profile(rows, 'A', 4, start, end), 4, start, end)
    assert result['summary']['most_available_percent'] == 50
    assert result['summary']['observed_day_hour_buckets'] == 2
    assert result['points'][8]['sample_days'] == 2


@pytest.mark.parametrize('days', [7, 30, 90, 365])
def test_history_api_exposes_bounded_analysis_and_missing_data(monkeypatch, days):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as client:
        response = client.get('/api/carparks/DEMO-11/history', params={'history_days': days, 'weekday': 4})
        assert response.status_code == 200
        data = response.json()
        assert data['mode'] == 'demo'
        assert data['timezone'] == 'Asia/Singapore'
        assert data['method'] == 'Average within each Singapore date/hour, then weight matching dates equally.'
        assert len(data['points']) == 24
        assert datetime.fromisoformat(data['window_end']) - datetime.fromisoformat(data['window_start']) == timedelta(days=days)
        assert 0 <= data['summary']['coverage_percent'] <= 100
        assert all(point['sample_days'] <= point['expected_sample_days'] for point in data['points'])
        client.app.state.store.readings.clear()
        empty = client.get('/api/carparks/DEMO-11/history', params={'history_days': days}).json()
        assert empty['summary']['status'] == 'no_data'
        assert all(point['available_percent'] is None for point in empty['points'])


def test_complete_supported_profile_is_observed():
    points = [{'hour': hour, 'available_percent': 25, 'sample_days': 2} for hour in range(24)]
    result = analyze_profile(points, 4, datetime(2026, 10, 9, tzinfo=SG), datetime(2026, 10, 23, tzinfo=SG))
    assert result['summary']['status'] == 'observed'
    assert result['summary']['coverage_percent'] == 100
    assert result['summary']['most_available_hours'] == list(range(24))


def test_stored_summary_coverage_excludes_first_partial_hour():
    start = datetime(2026, 10, 16, 12, 30, tzinfo=SG)
    end = start + timedelta(days=7)
    points = [{'hour': hour, 'available_percent': 25, 'sample_days': 1} for hour in range(24)]
    raw = analyze_profile(points, 4, start, end)
    stored = analyze_profile(points, 4, start, end, hour_start_window=True)
    assert raw['points'][12]['expected_sample_days'] == 2
    assert stored['points'][12]['expected_sample_days'] == 1
    assert stored['summary']['expected_day_hour_buckets'] == 24
    assert stored['summary']['coverage_percent'] == 100
    assert stored['window_basis'] == 'hour_start'
    assert raw['window_basis'] == 'reading_timestamp'


def test_live_history_endpoint_selects_stored_summary_coverage(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')

    class FakeLive:
        mode = 'live'

        def has_carpark(self, ident):
            return ident == 'A'

        def history_profile(self, ident, weekday, start, end):
            return empty_points()

        def close(self):
            pass
    with TestClient(app) as client:
        client.app.state.store = FakeLive()
        data = client.get('/api/carparks/A/history', params={
            'history_days': 7, 'weekday': datetime.now(SG).weekday()}).json()
        assert data['window_basis'] == 'hour_start'
        assert data['summary']['expected_day_hour_buckets'] == 24
        assert data['summary']['status'] == 'no_data'
