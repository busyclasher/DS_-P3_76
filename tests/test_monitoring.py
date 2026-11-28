"""Collector monitoring: checkpoint status, attempt and job history, and failures that never stop collection."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from app import accounts, monitoring
from app.main import app

NOW = datetime(2026, 10, 24, tzinfo=timezone.utc)


class Collection:
    """Fake MongoDB collection holding one checkpoint row, which can be made unavailable."""
    def __init__(self, count=10):
        self.count, self.row, self.unavailable = count, None, False

    def update_one(self, query, update, upsert):
        assert query == {'_id': 'live_collector'} and upsert
        if self.unavailable:
            raise RuntimeError('private database password')
        self.row = (self.row or {}) | update['$set']
        for key, value in update.get('$inc', {}).items():
            self.row[key] = self.row.get(key, 0) + value

    def find_one(self, query, **kwargs):
        if self.unavailable:
            raise RuntimeError('private database password')
        return self.row

    def estimated_document_count(self, **kwargs):
        if self.unavailable:
            raise RuntimeError('private database password')
        assert kwargs['maxTimeMS'] == 5000
        return self.count


class Connection:
    """Fake PostgreSQL connection that answers the car park count."""
    def __init__(self, count=3):
        self.count = count

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def cursor(self):
        return self

    def execute(self, query):
        pass

    def fetchone(self):
        return (self.count,)


class Attempts:
    """Fake collection of attempt or job records, which can be made unavailable."""
    def __init__(self):
        self.rows, self.unavailable, self.writes = {}, False, 0

    def update_one(self, query, update, upsert):
        if self.unavailable:
            raise RuntimeError('private history secret')
        self.writes += 1
        ident = query['_id']
        self.rows[ident] = self.rows.get(ident, {'_id': ident}) | update['$set']

    def find(self, query, projection):
        if self.unavailable:
            raise RuntimeError('private history secret')
        assert query == {} and 'started_at' in projection and 'secret' not in projection
        self.selected = list(self.rows.values())
        return self

    def sort(self, key, direction):
        assert (key, direction) == ('_id', -1)
        self.selected.sort(key=lambda row: row['_id'], reverse=True)
        return self

    def limit(self, size):
        assert size == 25
        self.selected = self.selected[:size]
        return self

    def max_time_ms(self, milliseconds):
        assert milliseconds == 5000
        return self.selected


class Store:
    """Fake live store wiring the fake collections and connection together."""
    mode = 'live'

    def __init__(self):
        self.checkpoints, self.collection, self.summaries = Collection(), Collection(), Collection()
        self.attempts = Attempts()
        self.jobs = Attempts()
        self.db = self
        self.rows = []

    def __getitem__(self, key):
        if key == monitoring.ATTEMPTS:
            return self.attempts
        if key == monitoring.JOBS:
            return self.jobs
        assert key == 'ingestion_status'
        return self.checkpoints

    def command(self, command):
        assert command == 'ping'

    def connect(self):
        return Connection()

    def write_readings(self, rows):
        self.rows.extend(rows)

    def close(self):
        pass


@pytest.mark.parametrize('age,result,expected', [(0, 'success', 'healthy'), (600, 'success', 'healthy'),
    (601, 'success', 'stale'), (10, 'failed', 'failed'), (601, 'running', 'stale')])
def test_freshness_and_failure_status(age, result, expected):
    row = {'last_success': NOW - timedelta(seconds=age), 'last_result': result, '_id': 'private', 'secret': 'never return'}
    actual = monitoring.collector_status(row, NOW)
    assert actual['status'] == expected and actual['age_seconds'] == age
    assert '_id' not in actual and 'secret' not in actual


def test_missing_checkpoint_and_first_attempt_are_unknown():
    assert monitoring.collector_status(None, NOW)['status'] == 'unknown'
    assert monitoring.collector_status({'last_result': 'running'}, NOW)['status'] == 'unknown'


def test_success_failure_and_recovery_preserve_last_success():
    store = Store()
    rows = [{'timestamp': NOW}, {'timestamp': NOW - timedelta(minutes=1)}]
    assert monitoring.collect_once(store, lambda: 'payload', lambda _: (rows, 4)) == (rows, 4)
    previous = dict(store.checkpoints.row)
    assert store.rows == rows
    assert previous['latest_observation'] == NOW
    assert previous['accepted_rows'] == 2 and previous['rejected_rows'] == 4

    def fail():
        raise ValueError('sensitive upstream error')
    for n in (1, 2):
        with pytest.raises(ValueError):
            monitoring.collect_once(store, fail, lambda _: None)
        assert store.checkpoints.row['consecutive_failures'] == n
        assert store.checkpoints.row['last_success'] == previous['last_success']
        assert store.checkpoints.row['last_result'] == 'failed'
    assert 'sensitive' not in str(store.checkpoints.row)
    monitoring.collect_once(store, lambda: None, lambda _: (rows, 0))
    assert store.checkpoints.row['consecutive_failures'] == 0


def test_summary_write_failure_is_not_success():
    store = Store()

    def fail(_):
        raise RuntimeError('summary failure')
    store.write_readings = fail
    with pytest.raises(RuntimeError):
        monitoring.collect_once(store, lambda: None, lambda _: ([{'timestamp': NOW}], 0))
    assert store.checkpoints.row['last_result'] == 'failed'
    assert 'last_success' not in store.checkpoints.row


def test_checkpoint_failure_does_not_stop_ingestion(caplog):
    store = Store()
    store.checkpoints.unavailable = True
    monitoring.collect_once(store, lambda: None, lambda _: ([{'timestamp': NOW}], 0))
    assert len(store.rows) == 1
    assert 'password' not in caplog.text


def test_attempt_success_records_running_then_finished_metadata(monkeypatch):
    store = Store()
    ticks = iter([10.0, 12.0])
    monkeypatch.setattr(monitoring, 'perf_counter', lambda: next(ticks))

    def fetch():
        assert len(store.attempts.rows) == 1
        assert next(iter(store.attempts.rows.values()))['result'] == 'running'
        return 'sensitive raw payload'
    rows = [{'timestamp': NOW}, {'timestamp': NOW - timedelta(minutes=1)}]
    monitoring.collect_once(store, fetch, lambda _: (rows, 3))
    attempt = next(iter(store.attempts.rows.values()))
    assert attempt['result'] == 'success' and attempt['failure_stage'] is None
    assert attempt['validated_rows'] == attempt['accepted_rows'] == 2
    assert attempt['rejected_rows'] == 3 and attempt['duration_ms'] == 2000
    assert attempt['latest_observation'] == NOW
    assert attempt['started_at'] <= attempt['finished_at']
    assert store.attempts.writes == 2
    assert 'payload' not in str(attempt)


@pytest.mark.parametrize('stage', ['fetch', 'normalize', 'write'])
def test_attempt_failures_record_only_sanitized_stage_and_known_counts(stage, caplog):
    store = Store()
    rows = [{'timestamp': NOW}, {'timestamp': NOW}]

    def fail(*args):
        raise ValueError('credentials: private secret')
    fetch = fail if stage == 'fetch' else lambda: 'raw'
    normalize = fail if stage == 'normalize' else lambda _: (rows, 4)
    if stage == 'write':
        def partial_write(values):
            store.rows.append(values[0])
            fail()
        store.write_readings = partial_write
    with pytest.raises(ValueError):
        monitoring.collect_once(store, fetch, normalize)
    attempt = next(iter(store.attempts.rows.values()))
    assert attempt['result'] == 'failed' and attempt['failure_stage'] == stage
    assert attempt['accepted_rows'] is None
    assert attempt['validated_rows'] == (2 if stage == 'write' else None)
    assert attempt['rejected_rows'] == (4 if stage == 'write' else None)
    assert attempt['duration_ms'] >= 0 and attempt['finished_at']
    assert 'private secret' not in str(attempt) and 'private secret' not in caplog.text


def test_history_outage_does_not_change_ingestion_outcome_or_hide_other_diagnostics(caplog):
    store = Store()
    store.attempts.unavailable = True
    rows = [{'timestamp': NOW}]
    assert monitoring.collect_once(store, lambda: None, lambda _: (rows, 0)) == (rows, 0)
    assert store.rows == rows and store.checkpoints.row['last_result'] == 'success'
    result = monitoring.snapshot(store, store.checkpoints.row['last_success'])
    assert result['attempts']['status'] == 'unavailable'
    assert result['reference']['status'] == result['history']['status'] == 'ready'
    assert result['collector']['status'] == 'healthy'
    assert result['status'] == 'attention required'
    assert 'private history secret' not in caplog.text and 'private history secret' not in str(result)


def test_lost_start_write_recovers_terminal_metadata_and_lost_finish_remains_running():
    store = Store()
    original = store.attempts.update_one

    def fail_start(query, update, upsert):
        if update['$set']['result'] == 'running':
            raise RuntimeError('unavailable')
        original(query, update, upsert)
    store.attempts.update_one = fail_start
    monitoring.collect_once(store, lambda: None, lambda _: ([{'timestamp': NOW}], 0))
    first = next(iter(store.attempts.rows.values()))
    assert first['result'] == 'success' and first['started_at'] and first['finished_at']

    def fail_finish(query, update, upsert):
        if update['$set']['result'] != 'running':
            raise RuntimeError('unavailable')
        original(query, update, upsert)
    store.attempts.update_one = fail_finish
    monitoring.collect_once(store, lambda: None, lambda _: ([{'timestamp': NOW}], 0))
    assert len(store.attempts.rows) == 2
    assert monitoring.recent_attempts(store)[0]['result'] == 'running'
    assert store.checkpoints.row['last_result'] == 'success'


def test_history_is_bounded_sorted_and_whitelisted_without_changing_rows():
    from bson import ObjectId
    store = Store()
    for number in range(30):
        ident = ObjectId.from_datetime(NOW + timedelta(seconds=number))
        store.attempts.rows[ident] = {'_id': ident, 'started_at': NOW,
            'result': 'failed', 'secret': 'do not expose', 'raw_exception': 'never return'}
    before = dict(store.attempts.rows)
    items = monitoring.recent_attempts(store)
    assert len(items) == 25
    assert [item['id'] for item in items] == [str(ident) for ident in sorted(before, reverse=True)[:25]]
    assert all('_id' not in item and 'secret' not in item and 'raw_exception' not in item for item in items)
    assert store.attempts.rows == before


def test_empty_attempt_history_is_ready_and_never_changes_checkpoint():
    store = Store()
    result = monitoring.snapshot(store, NOW)
    assert result['attempts'] == {'status': 'ready', 'items': [], 'limit': 25}
    assert store.checkpoints.row is None and not store.attempts.rows


def test_administrative_job_records_stages_counts_and_never_changes_live_metadata():
    store = Store()
    store.checkpoints.row = {'last_result': 'success', 'last_success': NOW}
    previous = dict(store.checkpoints.row)
    with monitoring.track_job(store, 'backfill') as job:
        job.update('load_files', files_processed=500, files_total=600,
                   inserted=12000, summaries_skipped=True, secret='never store', duplicates=True)
        assert next(iter(store.jobs.rows.values()))['result'] == 'running'
    row = next(iter(store.jobs.rows.values()))
    assert row['result'] == 'success' and row['counts_complete']
    assert row['inserted'] == 12000 and row['files_processed'] == 500
    assert row['summaries_skipped'] is True and row['duration_ms'] >= 0
    assert 'secret' not in row and 'duplicates' not in row
    assert store.checkpoints.row == previous and not store.attempts.rows


def test_jobs_with_skipped_files_are_explicit_and_failed_jobs_keep_checkpoint_counts(caplog):
    store = Store()
    with monitoring.track_job(store, 'backfill') as job:
        job.update('load_files', unreadable_files=2, inserted=10)
    assert monitoring.recent_jobs(store)[0]['result'] == 'completed_with_gaps'
    with pytest.raises(RuntimeError, match='private path'):
        with monitoring.track_job(store, 'backfill') as job:
            job.update('load_files', inserted=10)
            job.update('summaries', carparks_processed=100, carparks_total=200)
            raise RuntimeError('private path and credentials')
    latest = monitoring.recent_jobs(store)[0]
    assert latest['result'] == 'failed' and latest['stage'] == 'summaries'
    assert not latest['counts_complete'] and latest['inserted'] == 10
    assert latest['carparks_processed'] == 100
    assert 'private path' not in str(store.jobs.rows) and 'credentials' not in caplog.text


def test_job_metadata_outages_preserve_actions_and_original_failures(caplog):
    store = Store()
    store.jobs.unavailable = True
    actions = []
    with monitoring.track_job(store, 'reference') as job:
        job.update('write_reference', reference_rows=10)
        actions.append('imported')
    assert actions == ['imported']
    with pytest.raises(ValueError, match='original error'):
        with monitoring.track_job(store, 'summaries'):
            raise ValueError('original error')
    snapshot = monitoring.snapshot(store, NOW)
    assert snapshot['jobs']['status'] == 'unavailable'
    assert snapshot['attempts']['status'] == 'ready'
    assert snapshot['reference']['status'] == 'ready'
    assert 'private history secret' not in caplog.text


def test_job_history_is_bounded_whitelisted_and_does_not_remove_older_jobs():
    from bson import ObjectId
    store = Store()
    for number in range(30):
        ident = ObjectId.from_datetime(NOW + timedelta(seconds=number))
        store.jobs.rows[ident] = {'_id': ident, 'kind': 'reference', 'result': 'success',
                                 'secret': 'hidden', 'file_path': '/private/input.csv'}
    rows = monitoring.recent_jobs(store)
    assert len(rows) == 25 and len(store.jobs.rows) == 30
    assert rows[0]['id'] == str(max(store.jobs.rows))
    assert all('secret' not in row and 'file_path' not in row and '_id' not in row for row in rows)


@pytest.mark.parametrize('command', ['reference', 'reference-auto'])
def test_managed_reference_commands_record_counts_without_paths_or_live_checkpoint(monkeypatch, command):
    from app import ingest
    store = Store()
    received = []
    store.upsert_parks = received.extend
    monkeypatch.setattr(ingest, 'download_reference', lambda: 'secret download payload')
    monkeypatch.setattr(ingest, 'load_reference', lambda *args, **kwargs: [{'id': 'A'}])
    # Reference imports also apply HDB tariffs and planning areas (tested in test_vehicles.py).
    follow_ups = []
    monkeypatch.setattr(ingest, 'apply_tariffs', follow_ups.append)
    monkeypatch.setattr(ingest, 'place_new_carparks', follow_ups.append)
    ingest.run_managed_job(store, SimpleNamespace(command=command, file='/private/reference.csv'))
    assert follow_ups == [store, store]
    row = monitoring.recent_jobs(store)[0]
    assert row['result'] == 'success' and row['reference_rows'] == 1
    assert row['kind'] == command.replace('-', '_') and received == [{'id': 'A'}]
    assert '/private' not in str(store.jobs.rows) and 'payload' not in str(store.jobs.rows)
    assert store.checkpoints.row is None and not store.attempts.rows


@pytest.mark.parametrize('skip', [True, False])
def test_managed_backfill_combines_load_and_optional_summary_rebuild(monkeypatch, skip):
    from app import ingest
    store = Store()
    rebuilt = []
    totals = dict(inserted=10, duplicates=4, rejected=2, unreadable_files=1)

    def backfill(store, root, progress):
        progress(dict(totals, files_processed=5, files_total=5))
        return totals

    def summaries(store, report_progress):
        rebuilt.append(True)
        report_progress(3, 3)
        return 3
    monkeypatch.setattr(ingest, 'load_backfill', backfill)
    monkeypatch.setattr(ingest, 'rebuild_summaries', summaries)
    monkeypatch.setattr(ingest, 'apply_tariffs', lambda store: None)   # Motorcycle links; see test_vehicles.py.
    ingest.run_managed_job(store, SimpleNamespace(command='backfill', file='/private/raw', no_summaries=skip))
    row = monitoring.recent_jobs(store)[0]
    assert row['result'] == 'completed_with_gaps' and row['inserted'] == 10
    assert row['files_processed'] == 5 and row['summaries_skipped'] == skip
    assert bool(rebuilt) == (not skip)
    assert row['stage'] == ('load_files' if skip else 'summaries')
    assert store.checkpoints.row is None and not store.attempts.rows


def test_standalone_summary_job_failure_is_recorded_and_propagated(monkeypatch):
    from app import ingest
    store = Store()

    def summaries(store, report_progress):
        report_progress(100, 200)
        raise RuntimeError('secret MongoDB exception')
    monkeypatch.setattr(ingest, 'rebuild_summaries', summaries)
    with pytest.raises(RuntimeError):
        ingest.run_managed_job(store, SimpleNamespace(command='summaries'))
    row = monitoring.recent_jobs(store)[0]
    assert row['kind'] == 'summaries' and row['result'] == 'failed'
    assert row['carparks_processed'] == 100 and not row['counts_complete']
    assert store.checkpoints.row is None


def test_cli_routes_managed_jobs_and_closes_store(monkeypatch):
    from app import ingest
    import sys
    store = Store()
    calls = []
    store.initialize = lambda: calls.append('initialize')
    store.close = lambda: calls.append('close')
    monkeypatch.setattr(ingest, 'LiveStore', lambda: store)
    monkeypatch.setattr(ingest, 'run_managed_job', lambda current, args: calls.append(args.command))
    monkeypatch.setattr(sys, 'argv', ['app.ingest', 'summaries'])
    ingest.main()
    assert calls == ['initialize', 'summaries', 'close']


def test_snapshot_degraded_components_are_independent():
    store = Store()
    store.checkpoints.row = {'last_success': NOW, 'last_result': 'success'}
    assert monitoring.snapshot(store, NOW)['status'] == 'healthy'
    store.collection.count = 100
    store.summaries.count = 0
    assert monitoring.snapshot(store, NOW)['history']['status'] == 'build required'

    def fail():
        raise RuntimeError('postgresql://password')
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
    store = Store()
    store.connect = lambda: Connection(0)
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
        assert response.json()['attempts'] == {'status': 'ready', 'items': [], 'limit': 25}
        assert response.json()['jobs'] == {'status': 'ready', 'items': [], 'limit': 25}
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
    assert (not store.attempts.rows) == historical
    assert not store.jobs.rows
