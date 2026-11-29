"""Core behaviour in demo mode: cost, time zones, forecasts, ranking, restrictions, ingestion and accounts.

Also covers the history pipelines and window boundaries, and the schema and account invariants.
"""
from datetime import datetime, timedelta
import pytest
from fastapi.testclient import TestClient
from app.domain import SG, distance_m, estimate_cost, forecast, prediction_from_summary, rank
from app.ingest import normalize, load_reference
from app.history import (bounds, forecast_pipeline, forecast_summary, history_profile,
                         profile_pipeline, profile_points, summary_from_hourly, profile_from_hourly)
from app.main import app, permits
from app.store import DEFAULT_RATE, LiveStore
from app.accounts import ACCOUNT_SCHEMA, hash_password, verify_password, normalize_username, login as account_login


@pytest.fixture
def client(monkeypatch):
    """Demo-mode API client for the test."""
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as client:
        yield client


def test_cost_boundaries():
    assert estimate_cost(DEFAULT_RATE, '2026-09-21T10:00', 120)['amount'] == 2.4
    assert estimate_cost(DEFAULT_RATE, '2026-09-21T22:30', 510)['amount'] == 5
    assert estimate_cost(DEFAULT_RATE, '2026-09-21T22:00', 600)['amount'] == 6.8
    rate = dict(DEFAULT_RATE, central=True, free_sunday=True)
    assert estimate_cost(rate, '2026-09-21T16:30', 60)['amount'] == 1.8
    assert estimate_cost(rate, '2026-09-20T21:30', 120)['amount'] == 1.2
    assert estimate_cost(DEFAULT_RATE, '2026-09-21T12:00', 1440)['amount'] == 23.6


def test_timezone_and_duration():
    assert estimate_cost(DEFAULT_RATE, '2026-09-21T14:30:00Z', 510)['amount'] == 5
    with pytest.raises(ValueError):
        estimate_cost(DEFAULT_RATE, '2026-09-21', 0)


def reading(stamp, available=50, total=100):
    """A car reading at this time."""
    return {'timestamp': stamp, 'available': available, 'total': total}


def test_history_equal_day_weighting_and_fallback():
    now = datetime(2026, 9, 21, 12, tzinfo=SG)
    rows = [reading(now - timedelta(days=7, minutes=-m), 10) for m in range(20)]
    rows += [reading(now - timedelta(days=14), 90), reading(now, 30)]
    result = forecast(rows, now, now)
    assert result['available'] == 43
    assert result['sample_days'] == 3
    assert forecast([reading(now)], now, now)['method'] == 'latest-reading fallback'
    assert forecast([reading(now - timedelta(hours=1))], now, now)['available'] is None
    assert forecast([reading(now + timedelta(hours=1))], now, now)['available'] is None
    assert forecast([], now, now)['confidence'] == 'unknown'


def test_distance_and_ranking():
    assert distance_m(1.3, 103.8, 1.3, 103.8) == 0
    assert 110 < distance_m(1.3, 103.8, 1.301, 103.8) < 112
    options = [{'id': 'A', 'distance_m': 100, 'cost': {'amount': 5}, 'prediction': {'fraction': .9}},
             {'id': 'B', 'distance_m': 1000, 'cost': {'amount': 1}, 'prediction': {'fraction': .1}}]
    assert rank(options, 'availability')[0]['id'] == 'A'
    assert rank(options, 'cost')[0]['id'] == 'B'
    assert rank([]) == []


def test_parking_restrictions():
    p = {'short_term': '7AM-10.30PM', 'night_parking': 'NO'}
    assert permits(p, datetime(2026, 9, 21, 7, tzinfo=SG), 60)
    assert not permits(p, datetime(2026, 9, 21, 22, tzinfo=SG), 60)
    assert not permits(dict(p, short_term='NO'), datetime(2026, 9, 21, 12, tzinfo=SG), 60)
    assert not permits(dict(p, short_term='UNKNOWN'), datetime(2026, 9, 21, 12, tzinfo=SG), 60)


def test_ingestion_normalizes_rejects_invalid_and_other_vehicles():
    payload = {'items': [{'carpark_data': [{'carpark_number': 'A1', 'update_datetime': '2026-01-01T12:00:00', 'carpark_info': [
        {'lot_type': 'C', 'lots_available': '5', 'total_lots': '10'},
        {'lot_type': 'M', 'lots_available': '9', 'total_lots': '10'},
        {'lot_type': 'C', 'lots_available': '-1', 'total_lots': '10'}]}]}]}
    rows, bad = normalize(payload)
    assert len(rows) == 1 and bad == 1
    assert rows[0]['timestamp'].utcoffset() == timedelta(hours=8)
    with pytest.raises(ValueError):
        normalize({'items': []})


def test_reference_coordinate_conversion(tmp_path):
    path = tmp_path / 'reference.csv'
    path.write_text('car_park_no,address,x_coord,y_coord,car_park_type,night_parking,short_term_parking\nA1,TEST,28001.642,38744.572,SURFACE CAR PARK,YES,WHOLE DAY\n')
    row = load_reference(path)[0]
    assert 1.3 < row['lat'] < 1.5 and 103.7 < row['lon'] < 103.9


def params(**kwargs):
    """Search parameters for Tiong Bahru Market an hour from now, with overrides."""
    return {'destination': 'Tiong Bahru Market', 'arrival': (datetime.now(SG) + timedelta(hours=1)).isoformat(), **kwargs}


def test_search_and_history(client):
    assert client.get('/').status_code == 200
    assert client.get('/api/health').json()['mode'] == 'demo'
    result = client.get('/api/search', params=params()).json()
    assert result['mode'] == 'demo' and len(result['results']) >= 5
    assert all(p['cost']['amount'] > 0 for p in result['results'])
    assert result['results'][0]['score'] >= result['results'][-1]['score']
    ident = result['results'][0]['id']
    history = client.get(f'/api/carparks/{ident}/history').json()
    assert len(history['points']) == 24
    assert all(p['sample_days'] >= 4 for p in history['points'])


@pytest.mark.parametrize('overrides,status', [({'duration': 0}, 422), ({'duration': 1441}, 422), ({'radius': 0}, 422), ({'arrival': 'bad'}, 422), ({'arrival': '2000-01-01T12:00'}, 422), ({'preference': 'other'}, 422), ({'destination': 'missing'}, 404), ({'destination': 'NaN, NaN'}, 422), ({'lat': 1.3}, 422)])
def test_invalid_search(client, overrides, status):
    assert client.get('/api/search', params=params(**overrides)).status_code == status


def test_empty_results_and_coordinate_search(client):
    response = client.get('/api/search', params=params(destination='1.45, 104.1', radius=100))
    assert response.status_code == 200 and response.json()['results'] == []
    assert client.get('/api/destinations', params={'q': 'Tiong'}).json()
    assert client.get('/api/carparks/missing/history').status_code == 404
    assert client.get('/api/carparks/DEMO-11/history?weekday=9').status_code == 422


@pytest.mark.parametrize('days', [7, 30, 90, 365])
def test_history_window_api_and_batching(client, days):
    store = client.app.state.store
    calls = {'carparks': 0, 'forecast': 0, 'latest': 0}
    park_queries, batch_ids = [], {}
    for name, key in [('carparks', 'carparks'), ('forecast_summary', 'forecast'), ('latest', 'latest')]:
        original = getattr(store, name)

        def counted(*args, _original=original, _key=key, **kwargs):
            calls[_key] += 1
            if _key == 'carparks':
                park_queries.append(kwargs)
            else:
                batch_ids[_key] = set(args[0])
            return _original(*args, **kwargs)
        setattr(store, name, counted)
    result = client.get('/api/search', params=params(history_days=days)).json()
    assert result['history_days'] == days
    assert len(result['results']) >= 5
    # Named destinations read the car parks once; the same rows are pruned to the search box.
    assert calls == {'carparks': 1, 'forecast': 1, 'latest': 1}
    assert park_queries == [{}]
    assert batch_ids['forecast'] == batch_ids['latest'] == {row['id'] for row in result['results']}
    ident = result['results'][0]['id']
    chart = client.get(f'/api/carparks/{ident}/history', params={'history_days': days}).json()
    assert chart['history_days'] == days and len(chart['points']) == 24
    assert not any(p['sample_days'] > days for p in chart['points'])


def test_invalid_history_windows(client):
    for days in (0, 8, 366):
        assert client.get('/api/search', params=params(history_days=days)).status_code == 422
        assert client.get('/api/carparks/DEMO-11/history', params={'history_days': days}).status_code == 422


def test_history_boundaries_timezone_and_equal_days():
    end = datetime(2026, 10, 21, 12, tzinfo=SG)
    start, end = bounds(end, 30)
    arrival = datetime(2026, 10, 2, 0, tzinfo=SG)
    rows = [
        {'carpark_id': 'A', 'lot_type': 'C', 'timestamp': start, 'available': 20, 'total': 100},
        {'carpark_id': 'A', 'lot_type': 'C', 'timestamp': end, 'available': 100, 'total': 100},
        {'carpark_id': 'A', 'lot_type': 'C', 'timestamp': '2026-10-01T16:10:00Z', 'available': 10, 'total': 100},
        {'carpark_id': 'A', 'lot_type': 'C', 'timestamp': '2026-10-01T16:20:00Z', 'available': 30, 'total': 100},
        {'carpark_id': 'A', 'lot_type': 'C', 'timestamp': '2026-10-08T16:10:00Z', 'available': 80, 'total': 100},
        {'carpark_id': 'A', 'lot_type': 'C', 'timestamp': '2026-10-08T16:10:00Z', 'available': 90, 'total': 0},
        {'carpark_id': 'A', 'lot_type': 'M', 'timestamp': '2026-10-08T16:10:00Z', 'available': 90, 'total': 100},
    ]
    summary = forecast_summary(rows, {'A'}, arrival, start, end)['A']
    assert summary['sample_days'] == 2
    assert summary['fraction'] == pytest.approx(.5)
    profile = history_profile(rows, 'A', 4, start, end)
    assert profile[0] == {'hour': 0, 'available_percent': 50.0, 'sample_days': 2}
    assert profile[1]['available_percent'] is None


def test_mongo_pipelines_use_bounded_compound_key_and_local_time():
    end = datetime(2026, 10, 21, 12, tzinfo=SG)
    start, end = bounds(end, 365)
    forecast_query = forecast_pipeline({'B', 'A'}, end, start, end)
    chart_query = profile_pipeline('A', 2, start, end)
    assert forecast_query[0]['$match']['carpark_id'] == {'$in': ['A', 'B']}
    assert forecast_query[0]['$match']['timestamp'] == {'$gte': start, '$lt': end}
    assert chart_query[0]['$match']['lot_type'] == 'C'
    assert chart_query[2]['$group']['_id']['day']['$dateTrunc']['timezone'] == 'Asia/Singapore'
    assert profile_points([{'_id': 0, 'fraction': .5, 'sample_days': 2}])[0]['available_percent'] == 50.0


def test_hourly_candidate_parity_and_sparse_fallback():
    rows = [
        {'_id': {'carpark_id': 'A', 'day': datetime(2026, 10, 2, 0, tzinfo=SG), 'hour': 0}, 'fraction': .2},
        {'_id': {'carpark_id': 'A', 'day': datetime(2026, 10, 9, 0, tzinfo=SG), 'hour': 0}, 'fraction': .8},
    ]
    arrival = datetime(2026, 10, 2, 0, tzinfo=SG)
    summary = summary_from_hourly(rows, arrival)['A']
    assert summary['fraction'] == .5 and summary['sample_days'] == 2
    assert profile_from_hourly(rows, 4)[0]['available_percent'] == 50.0
    latest = reading(arrival, 20, 100)
    assert prediction_from_summary(summary, latest, arrival)['available'] == 50
    assert prediction_from_summary(None, latest, arrival)['method'] == 'latest-reading fallback'
    assert prediction_from_summary(None, latest, arrival + timedelta(hours=1))['available'] is None


def test_live_store_refuses_legacy_ttl_without_recreating_it(monkeypatch):
    from app import schema
    queries = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, query):
            queries.append(query)
            return self

        def fetchone(self):
            return ('public',)

    class Collection:
        created = []

        def list_indexes(self):
            return [{'name': 'timestamp_1', 'expireAfterSeconds': 7776000}]

        def create_index(self, *args, **kwargs):
            self.created.append((args, kwargs))
    store = object.__new__(LiveStore)
    store.connect = Connection
    store.db = object()
    store.collection = Collection()
    checks = []

    def inspect(connect, database, expected, namespace):
        checks.append((connect, database, namespace))
        return {'postgres': schema.report(), 'mongo': schema.report() | {
            'incompatible': ['TTL:availability_readings:timestamp_1']}}
    monkeypatch.setattr(schema, 'check', inspect)
    with pytest.raises(RuntimeError, match='Schema setup or migration required'):
        store.initialize()
    assert checks == [(Connection, store.db, 'public')]
    assert queries == ['SELECT current_schema()']
    assert store.collection.created == []


def test_account_password_and_schema_invariants():
    encoded = hash_password('some-long-password')
    assert 'some-long-password' not in encoded
    assert verify_password('some-long-password', encoded)
    assert not verify_password('wrong-password', encoded)
    assert normalize_username(' Alice_7 ') == 'alice_7'
    assert 'UNIQUE' in ACCOUNT_SCHEMA and 'ON DELETE CASCADE' in ACCOUNT_SCHEMA
    assert 'DROP ' not in ACCOUNT_SCHEMA and 'DELETE FROM' not in ACCOUNT_SCHEMA


def test_account_login_locks_after_five_failures():
    class Connection:
        def __init__(self):
            self.password_hash = hash_password('correct-password')
            self.failures = 0
            self.locked_until = None
            self.result = None

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, sql, params):
            if sql.startswith('SELECT'):
                self.result = ('user-id', 'alice', 'Alice', 'user', self.password_hash, self.failures, self.locked_until)
            elif sql.startswith('UPDATE'):
                self.failures, self.locked_until = params[:2]
            else:
                raise AssertionError('A session should not be created after invalid credentials')
            return self

        def fetchone(self):
            return self.result
    conn = Connection()
    for _ in range(5):
        assert account_login(lambda: conn, 'alice', 'wrong-password') is None
    assert conn.locked_until is not None
    assert account_login(lambda: conn, 'alice', 'correct-password') is None


def test_account_api_cookie_csrf_and_ownership(client, monkeypatch):
    from app import accounts

    class FakeLive:
        mode = 'live'
        connect = object()

        def close(self):
            pass
    client.app.state.store = FakeLive()
    user = {'id': 'user-1', 'username': 'alice', 'display_name': 'Alice', 'role': 'user'}
    active = {'value': False}
    monkeypatch.setattr(accounts, 'register', lambda *_: (user, 'session-token', 'csrf-token'))
    monkeypatch.setattr(accounts, 'current_user', lambda _connect, token: user if active['value'] and token == 'session-token' else None)
    monkeypatch.setattr(accounts, 'valid_csrf', lambda _connect, token, csrf: token == 'session-token' and csrf == 'csrf-token')
    monkeypatch.setattr(accounts, 'update_profile', lambda _connect, ident, name: dict(user, display_name=name) if ident == user['id'] else None)
    monkeypatch.setattr(accounts, 'logout', lambda _connect, token: active.update(value=False))
    assert client.get('/api/account/me').status_code == 401
    payload = {'username': 'alice', 'password': 'some-long-password', 'display_name': 'Alice'}
    assert client.post('/api/account/register', json=payload, headers={'Origin': 'https://attacker.example'}).status_code == 403
    registered = client.post('/api/account/register', json=payload, headers={'Origin': 'http://testserver'})
    assert registered.status_code == 201
    assert 'httponly' in registered.headers['set-cookie'].lower()
    active['value'] = True
    assert client.get('/api/account/me').json() == user
    assert client.patch('/api/account/me', json={'display_name': 'New name'}).status_code == 403
    assert client.patch('/api/account/me', json={'display_name': 'New name'}, headers={'x-csrf-token': 'csrf-token'}).json()['display_name'] == 'New name'
    assert client.post('/api/account/logout', headers={'x-csrf-token': 'csrf-token'}).status_code == 204
    assert 'parksmart_session' not in client.cookies
    assert client.get('/api/account/me').status_code == 401


def test_accounts_disabled_in_demo(client):
    assert client.get('/api/account/me').status_code == 503
