from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from app import accounts, monitoring
from app.main import app

NOW = datetime(2026, 10, 24, tzinfo=timezone.utc)


class Collection:
    def __init__(self, count=10):
        self.count, self.row, self.unavailable = count, None, False

    def update_one(self, query, update, upsert):
        assert query == {'_id': 'live_collector'} and upsert
        if self.unavailable: raise RuntimeError('private database password')
        self.row = (self.row or {}) | update['$set']
        for key, value in update.get('$inc', {}).items():
            self.row[key] = self.row.get(key, 0) + value

    def find_one(self, query, **kwargs):
        if self.unavailable: raise RuntimeError('private database password')
        return self.row

    def estimated_document_count(self, **kwargs):
        if self.unavailable: raise RuntimeError('private database password')
        assert kwargs['maxTimeMS'] == 5000
        return self.count


class Connection:
    def __init__(self, count=3): self.count = count
    def __enter__(self): return self
    def __exit__(self, *_): pass
    def cursor(self): return self
    def execute(self, query): pass
    def fetchone(self): return (self.count,)


class Store:
    mode = 'live'
    def __init__(self):
        self.checkpoints, self.collection, self.summaries = Collection(), Collection(), Collection()
        self.db = self
        self.rows = []
    def __getitem__(self, key):
        assert key == 'ingestion_status'
        return self.checkpoints
    def command(self, command): assert command == 'ping'
    def connect(self): return Connection()
    def write_readings(self, rows): self.rows.extend(rows)
    def close(self): pass


@pytest.mark.parametrize('age,result,expected', [(0,'success','healthy'),(600,'success','healthy'),
    (601,'success','stale'), (10,'failed','failed'),(601,'running','stale')])
def test_freshness_and_failure_status(age, result, expected):
    row = {'last_success': NOW-timedelta(seconds=age), 'last_result': result, '_id': 'private', 'secret': 'never return'}
    actual = monitoring.collector_status(row, NOW)
    assert actual['status'] == expected and actual['age_seconds'] == age
    assert '_id' not in actual and 'secret' not in actual


def test_missing_checkpoint_and_first_attempt_are_unknown():
    assert monitoring.collector_status(None, NOW)['status'] == 'unknown'
    assert monitoring.collector_status({'last_result':'running'}, NOW)['status'] == 'unknown'


def test_success_failure_and_recovery_preserve_last_success():
    store = Store()
    rows = [{'timestamp': NOW}, {'timestamp': NOW-timedelta(minutes=1)}]
    assert monitoring.collect_once(store, lambda: 'payload', lambda _: (rows, 4)) == (rows, 4)
    previous = dict(store.checkpoints.row)
    assert store.rows == rows
    assert previous['latest_observation'] == NOW
    assert previous['accepted_rows'] == 2 and previous['rejected_rows'] == 4
    def fail(): raise ValueError('sensitive upstream error')
    for n in (1, 2):
        with pytest.raises(ValueError): monitoring.collect_once(store, fail, lambda _: None)
        assert store.checkpoints.row['consecutive_failures'] == n
        assert store.checkpoints.row['last_success'] == previous['last_success']
        assert store.checkpoints.row['last_result'] == 'failed'
    assert 'sensitive' not in str(store.checkpoints.row)
    monitoring.collect_once(store, lambda: None, lambda _: (rows, 0))
    assert store.checkpoints.row['consecutive_failures'] == 0


def test_summary_write_failure_is_not_success():
    store = Store()
    def fail(_): raise RuntimeError('summary failure')
    store.write_readings = fail
    with pytest.raises(RuntimeError):
        monitoring.collect_once(store, lambda: None, lambda _: ([{'timestamp': NOW}], 0))
    assert store.checkpoints.row['last_result'] == 'failed'
    assert 'last_success' not in store.checkpoints.row


def test_checkpoint_failure_does_not_stop_ingestion(caplog):
    store = Store(); store.checkpoints.unavailable = True
    monitoring.collect_once(store, lambda: None, lambda _: ([{'timestamp': NOW}], 0))
    assert len(store.rows) == 1
    assert 'password' not in caplog.text


def test_snapshot_degraded_components_are_independent():
    store = Store()
    store.checkpoints.row = {'last_success': NOW, 'last_result': 'success'}
    assert monitoring.snapshot(store, NOW)['status'] == 'healthy'
    store.collection.count = 100; store.summaries.count = 0
    assert monitoring.snapshot(store, NOW)['history']['status'] == 'build required'
    def fail(): raise RuntimeError('postgresql://password')
    store.connect = fail
    result = monitoring.snapshot(store, NOW)
    assert result['reference']['status'] == 'unavailable'
    assert result['collector']['status'] == 'healthy'
    store.checkpoints.unavailable = True
    result = monitoring.snapshot(store, NOW)
    assert result['history']['readings_estimate'] == 100
    assert result['collector']['status'] == 'unknown'
    store.collection.unavailable = True
    result = monitoring.snapshot(store, NOW)
    assert result['history']['status'] == 'unavailable'
    assert 'password' not in str(result)


def test_empty_data_is_explicit():
    store = Store(); store.connect = lambda: Connection(0)
    store.collection.count = store.summaries.count = 0
    result = monitoring.snapshot(store, NOW)
    assert result['reference']['status'] == 'empty'
    assert result['history']['status'] == 'ready'
    assert result['status'] == 'attention required'


def test_api_access_no_store_and_static_shell(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    identity = {'user': None}
    monkeypatch.setattr(accounts, 'current_user', lambda *_: identity['user'])
    with TestClient(app) as client:
        client.app.state.store = Store()
        assert client.get('/admin/monitoring').status_code == 200
        assert client.get('/api/admin/monitoring').status_code == 401
        identity['user'] = {'role': 'user'}
        assert client.get('/api/admin/monitoring').status_code == 403
        identity['user'] = {'role': 'admin'}
        response = client.get('/api/admin/monitoring')
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'private, no-store'
        assert response.json()['collector']['status'] == 'unknown'
        assert client.post('/api/admin/monitoring').status_code == 405


@pytest.mark.parametrize('historical', [False, True])
def test_ingest_once_only_live_requests_update_checkpoint(monkeypatch, historical):
    import sys
    from app import ingest
    store = Store()
    store.initialize = lambda: None
    monkeypatch.setattr(ingest, 'LiveStore', lambda: store)
    monkeypatch.setattr(ingest, 'fetch_availability', lambda at=None: {'at': at})
    monkeypatch.setattr(ingest, 'normalize', lambda _: ([{'timestamp': NOW}], 0))
    args = ['app.ingest', 'once'] + (['--at', '2026-10-01T10:00:00+08:00'] if historical else [])
    monkeypatch.setattr(sys, 'argv', args)
    ingest.main()
    assert len(store.rows) == 1
    assert (store.checkpoints.row is None) == historical
