"""Real PG16/Mongo7 tests. Opt in with PARKSMART_SCHEMA_TEST_PG_URL/MONGO_URL.

Each test owns a random PostgreSQL schema and MongoDB database, removed finally.
Never use production credentials: tests intentionally create incompatible fixtures.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from pymongo import MongoClient, monitoring
from pymongo.errors import DuplicateKeyError
import pytest

from app import schema, tariff_pricing
from app.store import SCHEMA, LiveStore

PG = os.environ.get('PARKSMART_SCHEMA_TEST_PG_URL')
MONGO = os.environ.get('PARKSMART_SCHEMA_TEST_MONGO_URL')
pytestmark = pytest.mark.skipif(not PG or not MONGO, reason='Isolated schema database URLs not configured')


class Commands(monitoring.CommandListener):
    """MongoDB command listener that records the name of every command sent, to prove checks only read."""
    def __init__(self):
        self.names = []

    def started(self, event):
        self.names.append(event.command_name)

    def succeeded(self, event):
        pass

    def failed(self, event):
        pass


@pytest.fixture
def databases():
    """A temporary PostgreSQL schema and MongoDB database, dropped after the test."""
    name = 'parksmart_schema_test_' + uuid4().hex
    commands = Commands()
    client = MongoClient(MONGO, event_listeners=[commands], tz_aware=True, serverSelectionTimeoutMS=5000)
    with psycopg.connect(PG) as conn:
        assert conn.info.server_version // 10000 == 16
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(name)))
    assert client.server_info()['version'].startswith('7.')

    def connect():
        return psycopg.connect(PG, options=f'-csearch_path={name}', connect_timeout=5)
    try:
        yield connect, client[name], name, commands
    finally:
        client.drop_database(name)
        client.close()
        with psycopg.connect(PG) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))


def apply(databases):
    """Run schema apply against the temporary databases."""
    connect, db, name, _ = databases
    return schema.apply(connect, db, schema.load_contract(), name)


def test_fresh_readonly_check_apply_and_repeat(databases):
    connect, db, name, commands = databases
    expected = schema.load_contract()
    initial = schema.check(connect, db, expected, name)
    assert sum(item.startswith('table:') for item in initial['postgres']['missing']) == 19
    assert len(initial['mongo']['missing']) == 6
    assert not set(commands.names) & {'create', 'createIndexes', 'insert', 'update', 'delete', 'drop', 'collMod'}
    assert apply(databases)['status'] == 'ready'
    with connect() as conn:
        assert schema.catalogue(conn, name) == expected
        tariff_pricing.write_tariff(conn, 'standard', 'C', {'label': 'Custom', 'cents_per_minute': 7})
        before = schema.catalogue(conn, name)
    db.ingestion_jobs.insert_one({'kind': 'backfill', 'result': 'running'})
    assert apply(databases)['status'] == 'ready'
    with connect() as conn:
        assert schema.catalogue(conn, name) == before
        assert conn.execute("SELECT tariff_rules('standard')").fetchone()[0]['cents_per_minute'] == 7
    assert db.ingestion_jobs.count_documents({}) == 1
    commands.names.clear()
    assert not schema.blocked(schema.check(connect, db, expected, name))
    assert not set(commands.names) & {'create', 'createIndexes', 'insert', 'update', 'delete', 'drop', 'collMod'}


def test_baseline_upgrade_preserves_data_and_summaries(databases):
    connect, db, name, _ = databases
    with connect() as conn:
        baseline = Path(__file__).resolve().parents[1] / 'app/schema_baselines/original_four_283e82e.sql'
        conn.execute('\n'.join(line for line in baseline.read_text(encoding='utf-8').splitlines()
                               if line not in ('BEGIN;', 'COMMIT;')))
        conn.execute("UPDATE rate_schedule SET rules=%s WHERE id='standard'", (Jsonb({'cents_per_minute': 9}),))
        conn.execute("INSERT INTO carpark VALUES ('TEST','Before upgrade',1.3,103.8,'HDB','standard','SURFACE','YES','WHOLE DAY')")
    row = {'carpark_id': 'TEST', 'lot_type': 'C', 'timestamp': datetime.now(timezone.utc) - timedelta(days=200),
           'available': 40, 'total': 100, 'source': 'fixture'}
    db.availability_readings.insert_one(deepcopy(row))
    assert apply(databases)['status'] == 'blocked'  # An old schema requires an explicit migration.
    migrated = schema.migrate(connect, db, schema.load_contract(), name)
    assert migrated['status'] == 'ready', migrated
    with connect() as conn:
        assert conn.execute('SELECT address FROM carpark').fetchone()[0] == 'Before upgrade'
        assert conn.execute("SELECT tariff_rules('standard')").fetchone()[0] == {'cents_per_minute': 9}
        assert conn.execute("SELECT rate_id FROM carpark_tariff WHERE carpark_id='TEST' AND vehicle_category_id='C'").fetchone() == ('standard',)
    assert db.availability_readings.count_documents({}) == 1
    with pytest.raises(DuplicateKeyError):
        db.availability_readings.insert_one(deepcopy(row))
    assert db.hourly_summaries.count_documents({}) == 0
    store = object.__new__(LiveStore)
    store.collection, store.summaries = db.availability_readings, db.hourly_summaries
    store.refresh_summaries([row])
    assert db.hourly_summaries.find_one({})['fraction'] == .4
    assert db.availability_readings.count_documents({}) == 1
    db.ingestion_attempts.insert_many([{'result': 'running'}, {'result': 'failed', 'accepted_rows': None}])
    assert not schema.inspect_mongo(db)['incompatible']


@pytest.mark.parametrize('mutation', [
    # carpark_search depends on operator.name, so this drift fixture drops the view first.
    'DROP VIEW carpark_search; ALTER TABLE operator ALTER COLUMN name TYPE varchar(80)',
    "ALTER TABLE operator ALTER COLUMN name SET DEFAULT 'unexpected'",
    'ALTER TABLE admin_event DISABLE TRIGGER admin_event_immutable',
    'ALTER TABLE auth_session DROP CONSTRAINT auth_session_user_id_fkey; ALTER TABLE auth_session ADD CONSTRAINT auth_session_user_id_fkey FOREIGN KEY (user_id) REFERENCES app_user(id)',
    'DROP INDEX carpark_coordinates; CREATE INDEX carpark_coordinates ON carpark(lon,lat)',
    "CREATE OR REPLACE FUNCTION reject_admin_event_change() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NULL; END; $$",
    "CREATE OR REPLACE AGGREGATE tariff_lcm_agg(NUMERIC) "
    "(SFUNC=tariff_lcm, STYPE=NUMERIC, INITCOND='1', COMBINEFUNC=tariff_lcm, PARALLEL=SAFE)",
])
def test_incompatible_sql_is_not_repaired_automatically(databases, mutation):
    connect, db, name, _ = databases
    assert apply(databases)['status'] == 'ready'
    with connect() as conn:
        conn.execute(mutation)
    with connect() as conn:
        before = schema.catalogue(conn, name)
    result = apply(databases)
    assert result['status'] == 'blocked' and result['checks']['postgres']['incompatible']
    with connect() as conn:
        assert schema.catalogue(conn, name) == before


def test_missing_index_constraint_and_trigger_repair(databases):
    connect, _, _, _ = databases
    assert apply(databases)['status'] == 'ready'
    with connect() as conn:
        conn.execute('DROP INDEX saved_location_owner_name; ALTER TABLE saved_location DROP CONSTRAINT saved_location_name_check; DROP TRIGGER admin_event_immutable ON admin_event')
    assert apply(databases)['status'] == 'ready'


def test_missing_seed_primary_key_is_repaired_without_duplicate_seed(databases):
    connect, _, _, _ = databases
    assert apply(databases)['status'] == 'ready'
    with connect() as conn:
        conn.execute('ALTER TABLE carpark DROP CONSTRAINT carpark_operator_id_fkey; ALTER TABLE operator DROP CONSTRAINT operator_pkey')
    assert apply(databases)['status'] == 'ready'
    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM operator WHERE id='HDB'").fetchone()[0] == 1


def test_index_name_on_unrelated_table_blocks_before_writes(databases):
    connect, db, name, _ = databases
    with connect() as conn:
        conn.execute('CREATE TABLE unrelated (id int); CREATE INDEX carpark_coordinates ON unrelated(id)')
    result = apply(databases)
    assert result['status'] == 'blocked'
    assert 'index name occupied:carpark_coordinates' in result['checks']['postgres']['incompatible']
    assert not db.list_collection_names()


def test_exported_sql_installs_the_same_catalogue(databases):
    connect, _, name, _ = databases
    # The export contains its own BEGIN/COMMIT; isolate it with connection search_path.
    with connect() as conn:
        conn.execute(schema.export_sql())
    with connect() as conn:
        schema.configure(conn, name, read_only=True)
        assert not schema.inspect_postgres(conn, schema.load_contract(), name)['missing']
        assert schema.catalogue(conn, name) == schema.load_contract()


def test_missing_target_schema_cannot_fall_back_to_another_namespace(databases):
    connect, db, name, _ = databases
    result = schema.apply(connect, db, schema.load_contract(), name + '_absent')
    assert result['status'] == 'blocked'
    assert not result['postgres_committed'] and not db.list_collection_names()


def test_ttl_preflight_prevents_postgres_writes(databases):
    connect, db, name, _ = databases
    db.availability_readings.create_index('timestamp', expireAfterSeconds=90 * 86400)
    result = apply(databases)
    assert result['status'] == 'blocked' and not result['postgres_committed']
    assert any(item.startswith('TTL:') for item in result['checks']['mongo']['incompatible'])
    with pytest.raises(RuntimeError, match='Schema setup or migration required'):
        schema.require_ready(connect, db)
    with connect() as conn:
        assert schema.catalogue(conn, name)['tables'] == {}
    assert 'expireAfterSeconds' in db.availability_readings.index_information()['timestamp_1']


def test_wrong_mongo_unique_index_blocks_both_databases(databases):
    connect, db, name, _ = databases
    db.availability_readings.create_index([('carpark_id', 1), ('lot_type', 1), ('timestamp', -1)], unique=False)
    assert apply(databases)['status'] == 'blocked'
    with connect() as conn:
        assert not schema.catalogue(conn, name)['tables']


def test_sql_failure_rolls_back_new_tables(databases):
    connect, db, name, _ = databases
    with connect() as conn:
        conn.execute(SCHEMA)
        conn.execute('ALTER TABLE carpark DROP CONSTRAINT carpark_lat_check')
        conn.execute("INSERT INTO carpark(id,address,lat,lon,type,night_parking,short_term) "
                     "VALUES ('BAD','Invalid existing row',100,103.8,'SURFACE','YES','WHOLE DAY')")
    result = apply(databases)
    assert result['status'] == 'failed' and not result['postgres_committed']
    with connect() as conn:
        assert set(schema.catalogue(conn, name)['tables']) == {'operator', 'vehicle_category', 'rate_schedule', 'carpark'}
        assert conn.execute('SELECT lat FROM carpark').fetchone()[0] == 100
    assert not db.list_collection_names()


@pytest.mark.parametrize('module', ['verify_account_deletion', 'verify_locations', 'verify_plans', 'verify_audit', 'verify_tariffs'])
def test_existing_postgres_feature_verifiers(databases, module):
    from importlib import import_module
    connect, _, _, _ = databases
    assert apply(databases)['status'] == 'ready'
    import_module('scripts.' + module).verify(connect)


def test_workspace_partial_setup_verifier(databases):
    from scripts.verify_admin_workspace import verify
    verify(databases[0])


def test_equivalent_custom_mongo_index_name_survives_startup(databases):
    _, db, name, commands = databases
    db.availability_readings.create_index([('carpark_id', 1), ('lot_type', 1), ('timestamp', -1)], unique=True, name='custom_readings')
    assert apply(databases)['status'] == 'ready'

    def read_only_connect():
        return psycopg.connect(PG, options=f'-csearch_path={name} -cdefault_transaction_read_only=on')
    store = object.__new__(LiveStore)
    store.connect, store.db, store.collection, store.summaries = read_only_connect, db, db.availability_readings, db.hourly_summaries
    commands.names.clear()
    store.initialize()
    assert not set(commands.names) & {'create', 'createIndexes', 'insert', 'update', 'delete',
                                     'drop', 'collMod', 'dropIndexes'}
    assert 'custom_readings' in db.availability_readings.index_information()
    assert not schema.inspect_mongo(db)['incompatible']


def test_retired_reading_indexes_are_reported_then_dropped_by_apply(databases):
    connect, db, name, _ = databases
    db.availability_readings.create_index([('carpark_id', 1), ('timestamp', -1)], unique=False)
    db.availability_readings.create_index([('location', '2dsphere')])
    # MongoDB 7 adds these server options to the historical declarations. They
    # are recognised explicitly; an unknown sphere/index version is preserved.
    descriptors = {item['name']: dict(item) for item in db.availability_readings.list_indexes()}
    assert descriptors['carpark_id_1_timestamp_-1'] == {
        'v': 2, 'key': {'carpark_id': 1, 'timestamp': -1}, 'name': 'carpark_id_1_timestamp_-1'}
    assert descriptors['location_2dsphere'] == {
        'v': 2, 'key': {'location': '2dsphere'}, 'name': 'location_2dsphere', '2dsphereIndexVersion': 3}
    checked = schema.inspect_mongo(db)
    assert not checked['incompatible'] and {
        'retired index:availability_readings:carpark_id_1_timestamp_-1 (apply drops it)',
        'retired index:availability_readings:location_2dsphere (apply drops it)'} <= set(checked['warnings'])
    result = apply(databases)
    assert result['status'] == 'ready' and sorted(result['retired_indexes_dropped']) == [
        'availability_readings:carpark_id_1_timestamp_-1', 'availability_readings:location_2dsphere']
    store = object.__new__(LiveStore)
    store.connect, store.db, store.collection, store.summaries = connect, db, db.availability_readings, db.hourly_summaries
    store.initialize()   # startup neither recreates nor needs them
    assert set(db.availability_readings.index_information()) == {'_id_', 'carpark_id_1_lot_type_1_timestamp_-1'}
    assert not [item for item in schema.inspect_mongo(db)['warnings'] if 'index' in item]


@pytest.mark.parametrize('name,options', [
    ('team_custom_history', {}),
    ('carpark_id_1_timestamp_-1', {'partialFilterExpression': {'source': 'ura'}}),
    ('carpark_id_1_timestamp_-1', {'sparse': True}),
    ('carpark_id_1_timestamp_-1', {'hidden': True}),
    ('carpark_id_1_timestamp_-1', {'collation': {'locale': 'en', 'strength': 2}}),
])
def test_retirement_preserves_custom_history_indexes(databases, name, options):
    _, db, _, _ = databases
    db.availability_readings.create_index([('carpark_id', 1), ('timestamp', -1)], name=name, **options)
    before = next(dict(item) for item in db.availability_readings.list_indexes() if item['name'] == name)
    checked = schema.inspect_mongo(db)
    assert not checked['incompatible']
    assert f'extra index:availability_readings:{name}' in checked['warnings']
    assert not any(item.startswith('retired index:') for item in checked['warnings'])
    result = apply(databases)
    assert result['status'] == 'ready' and not result.get('retired_indexes_dropped')
    after = next(dict(item) for item in db.availability_readings.list_indexes() if item['name'] == name)
    assert after == before


def test_retirement_preserves_custom_sphere_index_name(databases):
    _, db, _, _ = databases
    db.availability_readings.create_index([('location', '2dsphere')], name='team_location')
    before = db.availability_readings.index_information()['team_location']
    result = apply(databases)
    assert result['status'] == 'ready' and not result.get('retired_indexes_dropped')
    assert db.availability_readings.index_information()['team_location'] == before


def test_cross_database_partial_failure_is_explicit(databases, monkeypatch):
    connect, db, name, _ = databases
    original = schema.inspect_mongo
    calls = 0

    def lose_connection(database):
        nonlocal calls
        calls += 1
        if calls > 1:
            raise ConnectionError('fixture interruption')
        return original(database)
    monkeypatch.setattr(schema, 'inspect_mongo', lose_connection)
    result = apply(databases)
    assert result['status'] == 'partial' and result['postgres_committed'] and not result['mongo_started']
    monkeypatch.setattr(schema, 'inspect_mongo', original)
    assert apply(databases)['status'] == 'ready'


def test_http_features_work_with_the_installed_schema(databases, monkeypatch):
    """Exercise real route/auth/storage integration without touching project data."""
    from fastapi.testclient import TestClient
    from app import main

    connect, _, name, _ = databases
    assert apply(databases)['status'] == 'ready'
    monkeypatch.setenv('DATABASE_URL', PG)
    monkeypatch.setenv('MONGO_URL', MONGO)
    monkeypatch.setenv('MONGO_DATABASE', name)
    store = LiveStore()
    store.connect = connect
    monkeypatch.setattr(main, 'get_store', lambda: store)
    password = 'Schema integration password 123!'
    with TestClient(main.app) as client:
        registered = client.post('/api/account/register', json={
            'username': 'schema_user', 'password': password, 'display_name': 'Schema User'})
        assert registered.status_code == 201, registered.text
        user_id = registered.json()['id']
        headers = {'x-csrf-token': client.cookies['parksmart_csrf']}
        assert client.get('/api/account/me').json()['id'] == user_id
        assert client.get('/api/admin/overview').status_code == 403

        location = {'name': 'Office', 'lat': 1.3, 'lon': 103.8}
        assert client.post('/api/locations', json=location).status_code == 403
        saved = client.post('/api/locations', json=location, headers=headers)
        assert saved.status_code == 201, saved.text
        assert client.post('/api/locations', json=location | {'name': 'OFFICE'}, headers=headers).status_code == 409
        location_url = '/api/locations/' + saved.json()['id']
        update = location | {'revision': saved.json()['revision'], 'name': 'Work'}
        assert client.put(location_url, json=update, headers=headers).status_code == 200
        assert client.put(location_url, json=update, headers=headers).status_code == 409

        plan = {'name': 'Commute', 'destination': 'Independent destination', 'lat': 1.31, 'lon': 103.81,
                'arrival': (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
                'duration': 60, 'radius': 1000, 'preference': 'balanced', 'history_days': 30}
        saved_plan = client.post('/api/plans', json=plan, headers=headers)
        assert saved_plan.status_code == 201, saved_plan.text
        assert client.get('/api/plans/' + saved_plan.json()['id']).json()['lat'] == 1.31

        # Promotion is fixture setup in an isolated schema, never a public API feature.
        with connect() as conn:
            conn.execute("UPDATE app_user SET role='admin' WHERE id=%s", (user_id,))
        overview = client.get('/api/admin/overview')
        assert overview.status_code == 200
        assert all(module['available'] for module in overview.json()['modules'])
        tariff = client.post('/api/admin/tariffs', headers=headers,
                             json={'id': 'schema_rate', 'label': 'Fixture tariff', 'cents_per_minute': 3})
        assert tariff.status_code == 201, tariff.text
        events = client.get('/api/admin/events')
        assert events.status_code == 200 and len(events.json()['items']) == 1
        assert events.json()['items'][0]['actor_id'] == user_id
        assert client.get('/api/admin/monitoring').status_code == 200

        deleted = client.request('DELETE', '/api/account/me', headers=headers,
                                 json={'password': password, 'confirmation': 'schema_user'})
        assert deleted.status_code == 204, deleted.text
        assert client.get('/api/account/me').status_code == 401
    with connect() as conn:
        for table in ('app_user', 'auth_session', 'saved_location', 'parking_plan'):
            assert conn.execute(sql.SQL('SELECT COUNT(*) FROM {}').format(sql.Identifier(table))).fetchone()[0] == 0
        assert conn.execute('SELECT actor_id FROM admin_event').fetchone()[0] == user_id
