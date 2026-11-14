"""Capacity/provenance/favourites against isolated PostgreSQL 16 and MongoDB 7."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest

from app import capacities, favourites, monitoring, ura
from app.ingest import LiveFeed
from app.accounts import ACCOUNT_SCHEMA
from app.carparks import MANAGEMENT_SCHEMA
from app.schema_indexes import ensure_indexes
from app.store import SCHEMA, LiveStore
from app.vehicle_tariffs import TARIFF_LINK_SCHEMA
from tests.test_capacity import NOW, snapshot
from tests.test_schema_integration import MONGO, PG, databases  # noqa: F401
from tests.test_vehicles import detail
from tests.test_vehicles import hdb_payload

pytestmark = pytest.mark.skipif(not PG or not MONGO, reason='Isolated schema database URLs not configured')


@pytest.fixture
def installed(databases):
    connect, db, _, _ = databases
    with connect() as conn:
        conn.execute(SCHEMA + ACCOUNT_SCHEMA + MANAGEMENT_SCHEMA + TARIFF_LINK_SCHEMA
                     + capacities.CAPACITY_SCHEMA + favourites.FAVOURITE_SCHEMA)
        conn.execute("INSERT INTO rate_schedule (id,vehicle_category_id,rules) VALUES ('standard','C','{}')")
        for ident, operator in [('A1','HDB'), ('A2','HDB'), ('URA-A1','URA')]:
            conn.execute("INSERT INTO carpark (id,address,lat,lon,operator_id,rate_id,type,night_parking,short_term) "
                         "VALUES (%s,%s,1.3,103.8,%s,'standard','SURFACE','YES','WHOLE DAY')", (ident, ident, operator))
    ensure_indexes(db.availability_readings)
    ensure_indexes(db.hourly_summaries)
    return databases


def stored(connect, ident='A1', vehicle='C'):
    with connect() as conn:
        return conn.execute('SELECT total_lots,observed_at,source FROM carpark_capacity '
                            'WHERE carpark_id=%s AND vehicle_category_id=%s', (ident, vehicle)).fetchone()


def live_store(installed):
    connect, db, _, _ = installed
    store = object.__new__(LiveStore)
    store.connect, store.db = connect, db
    store.collection, store.summaries = db.availability_readings, db.hourly_summaries
    return store


def test_capacity_temporal_guards_sources_zero_and_unknown_references(installed):
    connect = installed[0]
    with connect() as conn:
        assert capacities.upsert_capacities(conn, [snapshot(30)])['changed'] == 1
        assert capacities.upsert_capacities(conn, [snapshot(20, NOW-timedelta(days=1))])['stale'] == 1
        assert capacities.upsert_capacities(conn, [snapshot(31)])['conflicts'] == 1
        assert capacities.upsert_capacities(conn, [snapshot(30)])['unchanged'] == 1
        assert capacities.upsert_capacities(conn, [snapshot(0, vehicle='M')])['changed'] == 1
        assert capacities.upsert_capacities(conn, [snapshot(20, ident='missing')])['unknown_carparks'] == 1
        assert capacities.upsert_capacities(conn, [snapshot(20, ident='URA-A1')])['operator_mismatch'] == 1
        capacities.upsert_capacities(conn, [snapshot(10, NOW+timedelta(days=1), 'legacy_observation','URA-A1')])
        assert capacities.upsert_capacities(conn, [snapshot(40, NOW, 'ura_details','URA-A1')])['changed'] == 1
        assert capacities.upsert_capacities(conn, [snapshot(50, NOW+timedelta(days=2), 'legacy_observation','URA-A1')])['stale'] == 1
    assert stored(connect)[0] == 30 and stored(connect, vehicle='M')[0] == 0
    assert stored(connect,'URA-A1') == (40,NOW,'ura_details')
    with pytest.raises(psycopg.errors.CheckViolation), connect() as conn:
        conn.execute("UPDATE carpark_capacity SET total_lots=-1 WHERE carpark_id='A1'")
    with connect() as conn:
        conn.execute("DELETE FROM carpark WHERE id='A1'")
        assert conn.execute("SELECT count(*) FROM carpark_capacity WHERE carpark_id='A1'").fetchone()[0] == 0


def test_mongo_first_backfill_duplicates_and_failed_sql_leave_raw_data(installed):
    store = live_store(installed)
    row = dict(carpark_id='A1', lot_type='C', available=5,total=30,timestamp=NOW,source='data.gov.sg')
    store.write_readings([deepcopy(row)])
    assert stored(installed[0])[0] == 30
    old = row | {'timestamp':NOW-timedelta(days=1), 'total':20}
    assert store.insert_readings([old]) == (1,0)
    assert stored(installed[0])[0] == 30
    assert store.insert_readings([row | {'total':99}]) == (0,1)
    assert stored(installed[0])[0] == 30 and store.collection.find_one({'timestamp':NOW})['total'] == 30
    def unavailable():
        raise RuntimeError('isolated SQL failure')
    store.connect = unavailable
    newer = row | {'timestamp':NOW+timedelta(minutes=1), 'total':40}
    with pytest.raises(capacities.CapacitySyncError, match='MongoDB readings saved'):
        store.write_readings([newer])
    assert store.collection.count_documents({'timestamp':newer['timestamp']}) == 1
    assert stored(installed[0])[0] == 30
    store.connect = installed[0]
    assert store.insert_readings([deepcopy(newer)]) == (0,1)
    assert stored(installed[0])[0] == 40


def test_reconciliation_preview_does_not_write_and_ura_legacy_cannot_replace_details(installed):
    connect, db, _, commands = installed
    db.availability_readings.insert_many([
        dict(carpark_id='A1',lot_type='C',timestamp=NOW,total=30,source='data.gov.sg'),
        dict(carpark_id='A1',lot_type='C',timestamp=NOW-timedelta(days=1),total=20,source='data.gov.sg'),
        dict(carpark_id='URA-A1',lot_type='C',timestamp=NOW+timedelta(days=1),total=90,source='ura')])
    with connect() as conn:
        capacities.upsert_capacities(conn,[snapshot(40,NOW,'ura_details','URA-A1')])
    commands.names.clear()
    preview = capacities.reconcile(connect,db.availability_readings)
    assert preview['mode'] == 'preview' and preview['would_change'] == 1 and preview['stale'] == 1
    assert stored(connect) is None
    assert not set(commands.names) & {'insert','update','delete','create','createIndexes','drop','collMod'}
    applied = capacities.reconcile(connect,db.availability_readings,apply=True)
    assert applied['changed'] == 1 and applied['stale'] == 1
    assert stored(connect)[0] == 30 and stored(connect,'URA-A1')[0] == 40
    assert capacities.reconcile(connect,db.availability_readings,apply=True)['changed'] == 0


def test_favourites_are_private_idempotent_and_cascade(installed):
    connect = installed[0]
    alice, bob = uuid4(), uuid4()
    with connect() as conn:
        for ident, name in [(alice,'alice'),(bob,'bob')]:
            conn.execute('INSERT INTO app_user (id,username,password_hash,display_name) VALUES (%s,%s,%s,%s)',
                         (ident,name,'test-only',name))
    first = favourites.add_favourite(connect,alice,'A1')
    assert favourites.add_favourite(connect,alice,'A1') == first
    assert favourites.is_favourite(connect,alice,'A1') and not favourites.is_favourite(connect,bob,'A1')
    assert favourites.list_favourites(connect,bob) == []
    assert not favourites.remove_favourite(connect,bob,'A1')
    with connect() as conn:
        conn.execute("INSERT INTO carpark_management (carpark_id,active,created_by,updated_by) "
                     "VALUES ('A1',FALSE,'test','test')")
    assert favourites.list_favourites(connect,alice) == [first]
    details = favourites.favourite_details(connect, alice)
    assert len(details) == 1 and details[0]['carpark_id'] == 'A1'
    assert details[0]['active'] is False and details[0]['address'] == 'A1'
    assert details[0]['lat'] == 1.3 and details[0]['lon'] == 103.8
    assert favourites.favourite_details(connect, bob) == []
    with pytest.raises(favourites.FavouriteError,match='not found'):
        favourites.add_favourite(connect,alice,'missing')
    favourites.add_favourite(connect,bob,'A2')
    with connect() as conn:
        conn.execute('DELETE FROM app_user WHERE id=%s',(alice,))
        conn.execute("DELETE FROM carpark WHERE id='A2'")
        assert conn.execute('SELECT count(*) FROM favourite').fetchone()[0] == 0


def test_reference_provenance_preserves_locked_catalogue_but_refreshes_measured_capacity(installed):
    store, connect = live_store(installed), installed[0]
    park = dict(id='A1',source_code='A1',address='Imported',lat=1.3,lon=103.8,
                type='SURFACE',night_parking='YES',short_term='WHOLE DAY')
    store.upsert_parks([park])
    store.upsert_parks([{key:value for key,value in park.items() if key != 'source_code'}])
    with connect() as conn:
        assert conn.execute("SELECT source_code FROM carpark WHERE id='A1'").fetchone()[0] == 'A1'
        conn.execute("INSERT INTO carpark_management (carpark_id,reference_locked,created_by,updated_by) "
                     "VALUES ('A1',TRUE,'test','test')")
    store.upsert_parks([park | {'source_code':'CHANGED','address':'Changed'}])
    store.write_readings([dict(carpark_id='A1',lot_type='C',timestamp=NOW,total=30,available=5,source='data.gov.sg')])
    with connect() as conn:
        assert conn.execute("SELECT address,source_code FROM carpark WHERE id='A1'").fetchone() == ('Imported','A1')
    assert stored(connect)[0] == 30
    parks, tariffs, links, capacity, _ = ura.parse_details([detail('A1','08.30 AM','05.00 PM',capacity=25)])
    with connect() as conn:
        ura.import_details(conn,parks,tariffs,links,capacity=capacity,fetched_at=NOW)
        assert conn.execute("SELECT source_code FROM carpark WHERE id='URA-A1'").fetchone()[0] == 'A1'
    assert stored(connect,'URA-A1') == (25,NOW,'ura_details')
    with pytest.raises(psycopg.errors.UniqueViolation), connect() as conn:
        conn.execute("UPDATE carpark SET source_code='A1' WHERE id='A2'")


def test_ura_sql_failure_keeps_hdb_raw_readings_and_records_failed_write(installed, monkeypatch):
    store, connect = live_store(installed), installed[0]
    def service(name):
        return ([detail('A1','08.30 AM','05.00 PM',capacity=30)] if name == 'Car_Park_Details' else
                [{'carparkNo':'A1','lotType':'C','lotsAvailable':'10'}])
    def unavailable():
        raise RuntimeError('isolated URA SQL failure')
    live = object.__new__(LiveFeed)
    live.ura = ura.UraFeed(SimpleNamespace(service=service), connect=unavailable)
    monkeypatch.setattr('app.ingest.fetch_availability', lambda:hdb_payload('C'))
    with pytest.raises(capacities.CapacitySyncError,match='MongoDB readings saved'):
        monitoring.collect_once(store, live.fetch, live.normalize, after_write=live.persist_capacities)
    assert store.collection.count_documents({'carpark_id':'A1','source':'data.gov.sg'}) == 1
    assert store.collection.count_documents({'carpark_id':'URA-A1','source':'ura'}) == 1
    assert stored(connect)[0] == 20 and stored(connect,'URA-A1') is None
    attempt = store.db[monitoring.ATTEMPTS].find_one({})
    assert attempt['result'] == 'failed' and attempt['failure_stage'] == 'write'
    assert attempt['validated_rows'] == 2 and attempt['accepted_rows'] is None
    assert store.db[monitoring.COLLECTION].find_one({})['last_result'] == 'failed'
    fetched_at = live.ura.capacity_fetched_at
    live.ura.connect = connect
    monitoring.collect_once(store, live.fetch, live.normalize, after_write=live.persist_capacities)
    assert stored(connect,'URA-A1') == (30,fetched_at,'ura_details')
    assert store.db[monitoring.COLLECTION].find_one({})['last_result'] == 'success'


def test_favourites_http_routes_on_isolated_database(installed, monkeypatch):
    from fastapi.testclient import TestClient
    from app import accounts
    from app.main import app

    connect = installed[0]
    owner = uuid4()
    with connect() as conn:
        conn.execute('INSERT INTO app_user (id,username,password_hash,display_name) VALUES (%s,%s,%s,%s)',
                     (owner, 'favourite-api', 'test-only', 'Favourite API'))
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    monkeypatch.setattr(accounts, 'current_user', lambda *_: {'id': owner})
    monkeypatch.setattr(accounts, 'valid_csrf', lambda *_: True)
    with TestClient(app) as api:
        api.app.state.store = SimpleNamespace(mode='live', connect=connect, close=lambda: None)
        api.cookies.set('parksmart_csrf', 'fixture')
        headers = {'x-csrf-token': 'fixture'}
        assert api.get('/api/favourites').json() == []
        first = api.post('/api/favourites', json={'carpark_id': 'A1'}, headers=headers)
        assert first.status_code == 200
        assert api.post('/api/favourites', json={'carpark_id': 'A1'}, headers=headers).json() == first.json()
        listing = api.get('/api/favourites')
        assert listing.headers['cache-control'] == 'private, no-store'
        assert [row['carpark_id'] for row in listing.json()] == ['A1']
        assert listing.json()[0]['active'] is True
        assert api.post('/api/favourites', json={'carpark_id': 'missing'}, headers=headers).status_code == 404
        for _ in range(2):
            assert api.delete('/api/favourites/A1', headers=headers).status_code == 204
        assert favourites.list_favourites(connect, owner) == []


def test_concurrent_duplicate_favourite_additions_share_one_membership(installed):
    connect, owner = installed[0], uuid4()
    with connect() as conn:
        conn.execute('INSERT INTO app_user (id,username,password_hash,display_name) VALUES (%s,%s,%s,%s)',
                     (owner,'concurrent_owner','test-only','Owner'))
    start = Barrier(2)
    def add():
        start.wait(timeout=5)
        return favourites.add_favourite(connect,owner,'A1')
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(add), pool.submit(add)
        assert first.result(timeout=10) == second.result(timeout=10)
    assert len(favourites.list_favourites(connect,owner)) == 1
    assert favourites.remove_favourite(connect,owner,'A1')
