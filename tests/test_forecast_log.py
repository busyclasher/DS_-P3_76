"""The forecast log records what search predicted and scores it against later readings."""
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pymongo import MongoClient

from app import forecast_log, schema
from app.domain import SG
from app.schema_indexes import MONGO_INDEXES, ensure_indexes

MONGO = os.environ.get('PARKSMART_SCHEMA_TEST_MONGO_URL')


def result(ident, available, fraction, method='weekday-hour average', sample_days=4):
    """A search result carrying only its forecast."""
    return {'id': ident, 'prediction': {'available': available, 'fraction': fraction, 'method': method,
                                        'sample_days': sample_days}}


def test_entries_keep_numeric_forecasts_in_utc_with_their_horizon():
    now = datetime(2026, 11, 26, 10, 0, tzinfo=SG)
    arrival = datetime(2026, 11, 26, 11, 30, tzinfo=SG)
    docs = forecast_log.entries([result('A1', 40, 0.4), result('B2', None, None, 'insufficient history', 0)],
                                arrival, now, 30, 'C')
    assert len(docs) == 1
    doc = docs[0]
    assert doc['target_time'] == arrival.astimezone(timezone.utc) and doc['target_time'].tzinfo == timezone.utc
    assert (doc['carpark_id'], doc['lot_type'], doc['history_days'], doc['horizon_minutes']) == ('A1', 'C', 30, 90)
    assert (doc['available'], doc['fraction'], doc['method'], doc['sample_days']) == (40, 0.4, 'weekday-hour average', 4)


def test_record_never_raises():
    class Broken:
        def __getitem__(self, name):
            raise RuntimeError('database down')
    forecast_log.record(Broken(), [{'carpark_id': 'A1', 'lot_type': 'C', 'target_time': 1, 'history_days': 30}])


@pytest.fixture
def db():
    """A temporary MongoDB database, dropped after the test; skipped without a test URL."""
    if not MONGO:
        pytest.skip('Isolated MongoDB URL not configured')
    client = MongoClient(MONGO, tz_aware=True, serverSelectionTimeoutMS=5000)
    name = 'forecast_log_test_' + uuid4().hex[:12]
    try:
        yield client[name]
    finally:
        client.drop_database(name)
        client.close()


def test_missing_collection_only_warns_and_apply_creates_it(db):
    for name in MONGO_INDEXES:
        db.create_collection(name)
        ensure_indexes(db[name])
    result = schema.inspect_mongo(db)
    assert result['missing'] == [] and result['incompatible'] == []
    assert any('optional collection:forecast_log' in warning for warning in result['warnings'])
    assert schema.result_status({'mongo': result}) == 'ready'
    assert forecast_log.ready(db) is False
    schema.install_mongo(db, {})
    assert not any('forecast_log' in warning for warning in schema.inspect_mongo(db)['warnings'])
    assert forecast_log.ready(db) is True


def test_first_issue_is_kept_and_scoring_uses_the_first_reading_within_ten_minutes(db):
    schema.install_mongo(db, {})
    now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
    target = now - timedelta(hours=2)
    first = forecast_log.entries([result('A1', 40, 0.40), result('B2', 10, 0.10, 'latest-reading fallback', 1),
                                  result('C3', 5, 0.05)], target, target - timedelta(minutes=30), 30, 'C')
    forecast_log.record(db, first)
    forecast_log.record(db, forecast_log.entries([result('A1', 99, 0.99)], target, target - timedelta(minutes=10), 30, 'C'))
    assert db.forecast_log.count_documents({}) == 3
    assert db.forecast_log.find_one({'carpark_id': 'A1'})['available'] == 40    # first issue kept

    db.availability_readings.create_index([('carpark_id', 1), ('lot_type', 1), ('timestamp', -1)], unique=True)
    db.availability_readings.insert_many([
        {'carpark_id': 'A1', 'lot_type': 'C', 'timestamp': target + timedelta(minutes=4), 'available': 30, 'total': 100},
        {'carpark_id': 'A1', 'lot_type': 'C', 'timestamp': target + timedelta(minutes=9), 'available': 90, 'total': 100},
        {'carpark_id': 'B2', 'lot_type': 'C', 'timestamp': target + timedelta(minutes=2), 'available': 16, 'total': 100},
        {'carpark_id': 'B2', 'lot_type': 'M', 'timestamp': target + timedelta(minutes=1), 'available': 0, 'total': 10},
        {'carpark_id': 'C3', 'lot_type': 'C', 'timestamp': target + timedelta(minutes=11), 'available': 50, 'total': 100},
    ])
    report = forecast_log.accuracy(db, 1, now=now)
    assert (report['logged'], report['scored']) == (3, 2)   # C3's only reading is outside the ten minutes
    groups = {(g['method'], g['horizon']): g for g in report['groups']}
    baseline = groups['weekday-hour average', 'up to 1 hour']
    assert (baseline['scored'], baseline['mae_lots'], baseline['bias_lots']) == (1, 10, 10)   # 40 against 30
    assert baseline['mae_percentage_points'] == 10
    fallback = groups['latest-reading fallback', 'up to 1 hour']
    assert (fallback['scored'], fallback['mae_lots'], fallback['bias_lots']) == (1, 6, -6)    # car lots only


def test_search_hands_its_forecasts_to_the_log_only_when_it_is_set_up(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    from app.store import DemoStore
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    recorded = []
    monkeypatch.setattr(forecast_log, 'record', lambda db, docs: recorded.append((db, docs)))
    arrival = (datetime.now(SG) + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0).isoformat()
    with TestClient(main.app) as client:
        store = DemoStore()
        client.app.state.store = store
        response = client.get('/api/search', params={'destination': 'Chinatown', 'arrival': arrival})
        assert response.status_code == 200 and recorded == []          # not set up: nothing logged
        store.forecast_log_ready, store.db = True, object()
        response = client.get('/api/search', params={'destination': 'Chinatown', 'arrival': arrival})
        assert response.status_code == 200
    assert len(recorded) == 1 and recorded[0][0] is store.db
    logged = {doc['carpark_id'] for doc in recorded[0][1]}
    with_forecast = {r['id'] for r in response.json()['results'] if r['prediction']['available'] is not None}
    assert logged == with_forecast and logged
    assert all(doc['target_time'] == datetime.fromisoformat(arrival).astimezone(timezone.utc) for doc in recorded[0][1])
