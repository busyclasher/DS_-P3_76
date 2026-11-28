"""Read-only diagnostics, durable live checkpoint and recent attempt history."""
import logging
from contextlib import contextmanager
from time import perf_counter
from datetime import datetime, timezone

from bson import ObjectId
from pymongo import timeout

log = logging.getLogger(__name__)
STALE_SECONDS = 600
COLLECTION = 'ingestion_status'
ATTEMPTS = 'ingestion_attempts'
ATTEMPT_LIMIT = 25
JOBS = 'ingestion_jobs'
JOB_COUNTS = ('inserted', 'duplicates', 'rejected', 'unreadable_files',
              'files_processed', 'files_total', 'carparks_processed', 'carparks_total', 'reference_rows')


class Job:
    """Best-effort administrative job metadata, independent of live checkpoints."""
    def __init__(self, store, kind):
        """Start a job record of the given kind and save it."""
        if kind not in {'backfill', 'reference', 'reference_auto', 'summaries', 'ura', 'planning_areas', 'tariffs'}:
            raise ValueError('Unsupported ingestion job kind')
        self.store, self.ident, self.clock = store, ObjectId(), perf_counter()
        self.values = {'kind': kind, 'started_at': datetime.now(timezone.utc),
                       'result': 'running', 'stage': None, 'counts_complete': False}
        self.persist()

    def persist(self):
        """Save the job record; a failure is logged and never stops the job."""
        try:
            with timeout(5):
                self.store.db[JOBS].update_one({'_id': self.ident}, {'$set': dict(self.values)}, upsert=True)
        except Exception:
            log.warning('Could not persist administrative ingestion job history')

    def update(self, stage, **counts):
        """Record the current stage and any valid non-negative counts."""
        if stage not in {'load_files', 'read_reference', 'write_reference', 'summaries'}:
            raise ValueError('Unsupported ingestion job stage')
        self.values['stage'] = stage
        self.values.update({key: value for key, value in counts.items()
                            if key in JOB_COUNTS and type(value) is int and value >= 0})
        if type(counts.get('summaries_skipped')) is bool:
            self.values['summaries_skipped'] = counts['summaries_skipped']
        self.persist()

    def finish(self, failed=False):
        """Record the end time, duration and result of the job."""
        self.values.update(finished_at=datetime.now(timezone.utc),
            duration_ms=max(0, round((perf_counter() - self.clock) * 1000)),
            result='failed' if failed else 'completed_with_gaps' if self.values.get('unreadable_files', 0) else 'success',
            counts_complete=not failed)
        self.persist()


@contextmanager
def track_job(store, kind):
    """Context manager that records a job and marks it failed if the body raises."""
    job = Job(store, kind)
    try:
        yield job
    except Exception:
        job.finish(failed=True)
        raise
    else:
        job.finish()


def recent_jobs(store):
    """The latest import and rebuild jobs, newest first."""
    fields = ('kind', 'started_at', 'finished_at', 'result', 'stage', 'duration_ms',
              'counts_complete', 'summaries_skipped') + JOB_COUNTS
    with timeout(5):
        rows = store.db[JOBS].find({}, {key: 1 for key in fields}).sort('_id', -1).limit(ATTEMPT_LIMIT).max_time_ms(5000)
        return [{'id': str(row['_id']), **{key: row.get(key) for key in fields}} for row in rows]


def record_attempt(store, ident, values):
    """Best-effort metadata only; never store exception strings or raw payloads."""
    try:
        with timeout(5):
            store.db[ATTEMPTS].update_one({'_id': ident}, {'$set': values}, upsert=True)
    except Exception:
        log.warning('Could not persist collector attempt history')


def recent_attempts(store):
    """The latest collector polls, newest first."""
    fields = ('started_at', 'finished_at', 'result', 'failure_stage', 'duration_ms',
              'validated_rows', 'accepted_rows', 'rejected_rows', 'latest_observation')
    with timeout(5):
        rows = store.db[ATTEMPTS].find({}, {key: 1 for key in fields}).sort('_id', -1).limit(ATTEMPT_LIMIT).max_time_ms(5000)
        return [{'id': str(row['_id']), **{key: row.get(key) for key in fields}} for row in rows]


def checkpoint(store, values, failed=False):
    """Monitoring must never interrupt collection. Never persist exception text."""
    try:
        update = {'$set': values}
        if failed:
            update['$inc'] = {'consecutive_failures': 1}
        store.db[COLLECTION].update_one({'_id': 'live_collector'}, update, upsert=True)
    except Exception:
        log.warning('Could not persist collector monitoring checkpoint')


def collect_once(store, fetch, normalize, *, after_write=None):
    """Run one collector poll: fetch, validate and store readings, recording the attempt.

    The attempt and the collector checkpoint are updated whether the poll succeeds or fails, so
    the monitoring page shows each failure and the stage it happened in.
    """
    started = datetime.now(timezone.utc)
    clock = perf_counter()
    ident = ObjectId()
    record_attempt(store, ident, {'started_at': started, 'result': 'running'})
    checkpoint(store, {'last_attempt': started, 'last_result': 'running'})
    stage, rows, rejected = 'fetch', None, None
    try:
        payload = fetch()
        stage = 'normalize'
        rows, rejected = normalize(payload)
        stage = 'write'
        store.write_readings(rows)
        if after_write is not None:
            after_write()
    except Exception:
        finished = datetime.now(timezone.utc)
        record_attempt(store, ident, {'started_at': started, 'finished_at': finished, 'result': 'failed',
            'failure_stage': stage, 'duration_ms': max(0, round((perf_counter() - clock) * 1000)),
            'validated_rows': len(rows) if rows is not None else None,
            'accepted_rows': None, 'rejected_rows': rejected})
        checkpoint(store, {'last_result': 'failed', 'last_finished': finished}, failed=True)
        raise
    finished = datetime.now(timezone.utc)
    newest = max(row['timestamp'] for row in rows)
    record_attempt(store, ident, {'started_at': started, 'finished_at': finished, 'result': 'success',
        'failure_stage': None, 'duration_ms': max(0, round((perf_counter() - clock) * 1000)),
        'validated_rows': len(rows), 'accepted_rows': len(rows), 'rejected_rows': rejected,
        'latest_observation': newest})
    checkpoint(store, {'last_result': 'success', 'last_finished': finished,
                       'last_success': finished, 'consecutive_failures': 0,
                       'accepted_rows': len(rows), 'rejected_rows': rejected,
                       'latest_observation': newest})
    return rows, rejected


def collector_status(row, now):
    """Collector health from its checkpoint: healthy, stale, failed or unknown."""
    if not row:
        return {'status': 'unknown', 'last_result': 'unknown', 'age_seconds': None}
    # Whitelist fields so neither internal Mongo identifiers nor future secrets leak.
    fields = ('last_attempt', 'last_finished', 'last_success', 'last_result',
              'consecutive_failures', 'accepted_rows', 'rejected_rows', 'latest_observation')
    result = {key: row.get(key) for key in fields}
    stamp = row.get('last_success')
    age = None if stamp is None else max(0, int((now - stamp.replace(tzinfo=stamp.tzinfo or timezone.utc)).total_seconds()))
    status = 'failed' if row.get('last_result') == 'failed' else 'unknown' if age is None else 'stale' if age > STALE_SECONDS else 'healthy'
    result.update(status=status, age_seconds=age)
    return result


def snapshot(store, now=None):
    """Everything the monitoring page shows; each check that fails is reported as unavailable."""
    now = now or datetime.now(timezone.utc)
    result = {'checked_at': now, 'stale_after_seconds': STALE_SECONDS,
              'reference': {'status': 'unavailable'}, 'history': {'status': 'unavailable'},
              'attempts': {'status': 'unavailable', 'items': [], 'limit': ATTEMPT_LIMIT},
              'jobs': {'status': 'unavailable', 'items': [], 'limit': ATTEMPT_LIMIT},
              'collector': {'status': 'unknown', 'last_result': 'unknown', 'age_seconds': None}}
    try:
        with store.connect() as conn:
            with conn.cursor() as cur:
                cur.execute('SET LOCAL statement_timeout = 5000')
                cur.execute('SELECT COUNT(*) FROM carpark')
                count = cur.fetchone()[0]
        result['reference'] = {'status': 'ready' if count else 'empty', 'carparks': count}
    except Exception:
        log.warning('Reference monitoring check failed')
    try:
        store.db.command('ping')
        # Metadata estimates avoid scanning a full year of raw readings.
        raw = store.collection.estimated_document_count(maxTimeMS=5000)
        summaries = store.summaries.estimated_document_count(maxTimeMS=5000)
        result['history'] = {'status': 'ready' if summaries or not raw else 'build required',
                             'readings_estimate': raw, 'summaries_estimate': summaries}
    except Exception:
        log.warning('History monitoring check failed')
    try:
        row = store.db[COLLECTION].find_one({'_id': 'live_collector'}, max_time_ms=5000)
        result['collector'] = collector_status(row, now)
    except Exception:
        log.warning('Collector monitoring check failed')
    try:
        result['attempts'] = {'status': 'ready', 'items': recent_attempts(store), 'limit': ATTEMPT_LIMIT}
    except Exception:
        log.warning('Collector attempt history check failed')
    try:
        result['jobs'] = {'status': 'ready', 'items': recent_jobs(store), 'limit': ATTEMPT_LIMIT}
    except Exception:
        log.warning('Administrative ingestion job history check failed')
    result['status'] = 'healthy' if (result['reference']['status'] == 'ready' and
        result['history']['status'] == 'ready' and result['collector']['status'] == 'healthy' and
        result['attempts']['status'] == 'ready' and result['jobs']['status'] == 'ready') else 'attention required'
    return result
