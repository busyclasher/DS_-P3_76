"""Read-only ingestion diagnostics and a single durable live-collector checkpoint."""
import logging
from datetime import datetime, timezone

log = logging.getLogger(__name__)
STALE_SECONDS = 600
COLLECTION = 'ingestion_status'


def checkpoint(store, values, failed=False):
    """Monitoring must never interrupt collection. Never persist exception text."""
    try:
        update = {'$set': values}
        if failed:
            update['$inc'] = {'consecutive_failures': 1}
        store.db[COLLECTION].update_one({'_id': 'live_collector'}, update, upsert=True)
    except Exception:
        log.warning('Could not persist collector monitoring checkpoint')


def collect_once(store, fetch, normalize):
    started = datetime.now(timezone.utc)
    checkpoint(store, {'last_attempt': started, 'last_result': 'running'})
    try:
        rows, rejected = normalize(fetch())
        store.write_readings(rows)
    except Exception:
        checkpoint(store, {'last_result': 'failed', 'last_finished': datetime.now(timezone.utc)}, failed=True)
        raise
    checkpoint(store, {'last_result': 'success', 'last_finished': datetime.now(timezone.utc),
                       'last_success': datetime.now(timezone.utc), 'consecutive_failures': 0,
                       'accepted_rows': len(rows), 'rejected_rows': rejected,
                       'latest_observation': max(row['timestamp'] for row in rows)})
    return rows, rejected


def collector_status(row, now):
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
    now = now or datetime.now(timezone.utc)
    result = {'checked_at': now, 'stale_after_seconds': STALE_SECONDS,
              'reference': {'status': 'unavailable'}, 'history': {'status': 'unavailable'},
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
    result['status'] = 'healthy' if (result['reference']['status'] == 'ready' and
        result['history']['status'] == 'ready' and result['collector']['status'] == 'healthy') else 'attention required'
    return result
