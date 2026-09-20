"""Real database smoke test. Removes only its own unique fixture records."""
import uuid
from datetime import datetime, timedelta
from app.store import LiveStore
from app.domain import SG

store = LiveStore()
ident = 'TEST-' + uuid.uuid4().hex
try:
    store.initialize()
    park = {'id':ident,'address':'Integration fixture','lat':1.3,'lon':103.8,'type':'SURFACE CAR PARK','night_parking':'YES','short_term':'WHOLE DAY'}
    store.upsert_parks([park])
    store.upsert_parks([park])
    assert sum(p['id']==ident for p in store.carparks()) == 1
    now = datetime.now(SG).replace(microsecond=0)
    rows = [{'carpark_id':ident,'lot_type':'C','timestamp':now-timedelta(days=7*n),'available':10+n,'total':100} for n in range(3)]
    store.write_readings(rows)
    store.write_readings(rows)
    assert store.collection.count_documents({'carpark_id':ident}) == 3
    assert store.latest({ident})[ident]['available'] == 10
    assert len(store.history({ident})) == 3
    assert store.health()['history'] == 'MongoDB'
    print('PASS: PostgreSQL upsert; MongoDB idempotency, latest lookup, hourly history and health checks')
finally:
    with store.connect() as conn: conn.execute('DELETE FROM carpark WHERE id=%s',(ident,))
    store.collection.delete_many({'carpark_id':ident})
    store.close()
