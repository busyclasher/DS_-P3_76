"""Current availability states, unknown readings and the 60-second availability refresh endpoint."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.domain import SG, current_availability
from app.main import app


@pytest.mark.parametrize('available,age,status', [
    (12, 0, 'available'), (0, 0, 'full'), (12, 600, 'available'),
    (0, 601, 'stale'), (12, 601, 'stale'),
])
def test_availability_states(available, age, status):
    now = datetime(2026, 10, 23, 12, tzinfo=SG)
    result = current_availability({'available': available, 'total': 100,
        'timestamp': now - timedelta(seconds=age)}, now)
    assert result['status'] == status
    assert result['age_seconds'] == age
    assert result['available_percent'] == available
    assert result['stale'] == (status == 'stale')


@pytest.mark.parametrize('reading', [None,
    {'available': 0, 'total': 0, 'timestamp': '2026-10-23T12:00:00+08:00'},
    {'available': 101, 'total': 100, 'timestamp': '2026-10-23T12:00:00+08:00'},
    {'available': 10, 'total': 100, 'timestamp': '2026-10-23T12:01:00+08:00'},
])
def test_missing_invalid_and_future_readings_are_unknown(reading):
    result = current_availability(reading, datetime(2026, 10, 23, 12, tzinfo=SG))
    assert result['status'] == 'unknown'
    assert result['available'] is None
    assert result['total'] is None
    assert result['available_percent'] is None


def test_availability_refresh_batches_latest_readings_and_keeps_missing_unknown(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as client:
        store = client.app.state.store
        calls = []

        def latest(ids, now):
            calls.append(ids)
            return {'DEMO-11': {'available': len(calls), 'total': 100,
                               'timestamp': now - timedelta(seconds=30)}}
        monkeypatch.setattr(store, 'latest', latest)
        for count in (1, 2):
            response = client.get('/api/availability', params={'ids': 'DEMO-11,DEMO-12,DEMO-11'})
            assert response.status_code == 200
            data = response.json()
            assert data['mode'] == 'demo'
            assert data['availability']['DEMO-11']['available'] == count
            assert data['availability']['DEMO-11']['status'] == 'available'
            assert data['availability']['DEMO-12']['status'] == 'unknown'
        assert calls == [{'DEMO-11', 'DEMO-12'}] * 2
        assert client.get('/api/availability?ids=missing').status_code == 404
        assert client.get('/api/availability?ids=,').status_code == 422
        assert client.get('/api/availability').status_code == 422
        assert client.get('/api/availability', params={'ids': ','.join(str(i) for i in range(101))}).status_code == 422


def test_search_and_refresh_share_availability_contract(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as client:
        data = client.get('/api/search', params={'destination': 'Tiong Bahru Market',
            'arrival': (datetime.now(SG) + timedelta(hours=1)).isoformat()}).json()
        park = data['results'][0]
        refreshed = client.get('/api/availability', params={'ids': park['id']}).json()
        for field in ('available', 'total', 'updated_at', 'status', 'available_percent', 'stale'):
            assert park['availability'][field] == refreshed['availability'][park['id']][field]
