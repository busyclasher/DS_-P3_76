"""Real database smoke test. Removes only its own unique fixture records."""
import uuid
from datetime import datetime, timedelta, timezone
from app.store import LiveStore
from app.domain import SG
from app.history import bounds

store = LiveStore()
ident = 'TEST-' + uuid.uuid4().hex
try:
    store.initialize()
    park = {'id': ident, 'address': 'Integration fixture', 'lat': 1.3, 'lon': 103.8, 'type': 'SURFACE CAR PARK', 'night_parking': 'YES', 'short_term': 'WHOLE DAY'}
    store.upsert_parks([park])
    store.upsert_parks([park])
    assert sum(p['id'] == ident for p in store.carparks()) == 1
    now = datetime.now(SG).replace(microsecond=0)
    rows = [{'carpark_id': ident, 'lot_type': 'C', 'timestamp': now - timedelta(days=7 * n), 'available': 10 + n, 'total': 100} for n in range(3)]
    store.write_readings(rows)
    store.write_readings(rows)
    assert store.collection.count_documents({'carpark_id': ident}) == 3
    assert store.latest({ident}, datetime.now(timezone.utc))[ident]['available'] == 10
    start, end = bounds(datetime.now(timezone.utc), 30)
    summary = store.forecast_summary({ident}, now, start, end)[ident]
    assert summary['sample_days'] == 3
    points = store.history_profile(ident, now.weekday(), start, end)
    assert len(points) == 24 and points[now.hour]['sample_days'] == 3
    assert store.has_carpark(ident)
    # Backfill bulk insert: new readings are added, existing ones skipped, never overwritten.
    old = [{'carpark_id': ident, 'lot_type': 'C', 'timestamp': now - timedelta(days=200), 'available': 50, 'total': 100}]
    assert store.insert_readings(old) == (1, 0)
    assert store.insert_readings([dict(old[0], available=99)]) == (0, 1)
    assert store.collection.find_one({'carpark_id': ident, 'timestamp': old[0]['timestamp']})['available'] == 50
    # Hourly summaries: live writes refresh them, a rebuild picks up bulk inserts,
    # and a later reading in the same hour replaces that hour's summary.
    assert store.summaries.count_documents({'carpark_id': ident}) == 3
    store.rebuild_summaries([ident])
    assert store.summaries.count_documents({'carpark_id': ident}) == 4
    store.write_readings([dict(rows[0], timestamp=rows[0]['timestamp'] + timedelta(seconds=1), available=30)])
    latest_hour = store.summaries.find_one({'carpark_id': ident}, sort=[('hour_start', -1)])
    assert latest_hour['readings'] == 2 and abs(latest_hour['fraction'] - 0.20) < 1e-9
    assert store.health()['summaries'] == 'ready'
    assert store.health()['history'] == 'MongoDB'
    print('PASS: PostgreSQL upsert; MongoDB idempotency, latest lookup, forecast summary, history profile, backfill insert, hourly summaries and health checks')
finally:
    with store.connect() as conn:
        conn.execute('DELETE FROM carpark WHERE id=%s', (ident,))
    store.collection.delete_many({'carpark_id': ident})
    store.summaries.delete_many({'carpark_id': ident})
    store.close()
