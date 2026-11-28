"""Pinned historical upgrades, exercised only on isolated PG16/Mongo7 stores.

Set PARKSMART_SCHEMA_TEST_PG_URL and PARKSMART_SCHEMA_TEST_MONGO_URL. Each test
creates a random SQL schema and Mongo database; project data is never migrated.
The offline provenance test also runs when integration URLs are unavailable.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from pymongo import MongoClient, monitoring
from pymongo.errors import DuplicateKeyError
import pytest

from app import schema, schema_migration_registry as registry


BASELINES = Path(__file__).resolve().parents[1] / 'app' / 'schema_baselines'
PROFILES = json.loads((BASELINES / 'manifest.json').read_text(encoding='utf-8'))['profiles']
OLD_PROFILES = [profile for profile in PROFILES if profile['tables'] < 19]
BRIDGE_PROFILES = [profile for profile in PROFILES if profile['tables'] == 19]
MONGO_WRITES = {'create', 'createIndexes', 'insert', 'update', 'delete', 'drop', 'collMod',
                'dropIndexes', 'renameCollection', 'findAndModify'}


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
    """A temporary PostgreSQL schema and MongoDB database, dropped after the test; skipped without test URLs."""
    pg_url = os.environ.get('PARKSMART_SCHEMA_TEST_PG_URL')
    mongo_url = os.environ.get('PARKSMART_SCHEMA_TEST_MONGO_URL')
    if not pg_url or not mongo_url:
        pytest.skip('Isolated schema database URLs not configured')
    name = 'parksmart_migration_test_' + uuid4().hex
    commands = Commands()
    client = MongoClient(mongo_url, event_listeners=[commands], tz_aware=True,
                         serverSelectionTimeoutMS=5000)
    with psycopg.connect(pg_url) as conn:
        assert conn.info.server_version // 10000 == 16
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(name)))
    assert client.server_info()['version'].startswith('7.')

    def connect():
        return psycopg.connect(pg_url, options=f'-csearch_path={name}', connect_timeout=5)

    def read_only_connect():
        return psycopg.connect(pg_url, options=f'-csearch_path={name} -cdefault_transaction_read_only=on',
                              connect_timeout=5)

    try:
        yield connect, client[name], name, commands, read_only_connect
    finally:
        client.drop_database(name)
        client.close()
        with psycopg.connect(pg_url) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))


def install_baseline(connect, profile):
    """Install a pinned historical schema release in the caller's transaction."""
    # Keep the fixture inside its caller's transaction, including for rollback tests.
    content = (BASELINES / profile['sql']).read_text(encoding='utf-8')
    content = '\n'.join(line for line in content.splitlines() if line not in ('BEGIN;', 'COMMIT;'))
    with connect() as conn:
        conn.execute(content)


def snapshot(connect, name):
    """Catalogue of the schema, read in a read-only transaction."""
    with connect() as conn:
        schema.configure(conn, name, read_only=True)
        return schema.catalogue(conn, name)


def assert_ready(connect, db, name, expected):
    """Assert that both databases pass the schema check."""
    checks = schema.check(connect, db, expected, name)
    assert not schema.blocked(checks), checks
    assert not any(item['missing'] for item in checks.values()), checks


def test_historical_fixture_provenance_is_pinned():
    assert [profile['tables'] for profile in PROFILES] == [4, 10, 13, 19, 19]
    for profile in PROFILES:
        content = (BASELINES / profile['sql']).read_bytes()
        assert hashlib.sha256(content).hexdigest() == profile['sql_sha256']
        assert profile['commit'].encode() in content
        assert len(profile['commit']) == 40
        # Do not turn these into aliases of current application constants.
        assert content.count(b'CREATE TABLE IF NOT EXISTS ') == profile['tables']
        if profile['tables'] < 19:
            assert b'source_code' not in content
        contract = json.loads((BASELINES / profile['contract']).read_text(encoding='utf-8'))
        assert contract['source_sha256'] == profile['sql_sha256']
        assert contract['postgres_major'] == 16
        assert len(contract['catalogue']['tables']) == profile['tables']
        assert {'views', 'functions', 'aggregates'} <= contract['catalogue'].keys()


def test_postcommit_verification_outage_reports_partial(databases, monkeypatch):
    connect, db, name, _, _ = databases
    install_baseline(connect, OLD_PROFILES[-1])
    original = schema.inspect_mongo
    calls = 0

    def unavailable_at_postflight(database):
        nonlocal calls
        calls += 1
        if calls >= 3:
            raise ConnectionError('Isolated postflight outage')
        return original(database)

    monkeypatch.setattr(schema, 'inspect_mongo', unavailable_at_postflight)
    result = schema.migrate(connect, db, schema.load_contract(), name)
    assert result['status'] == 'partial', result
    assert result['postgres_committed'] and result['mongo_started']
    assert result['checks']['mongo']['unavailable']
    monkeypatch.setattr(schema, 'inspect_mongo', original)
    assert schema.migrate(connect, db, schema.load_contract(), name)['status'] == 'ready'


@pytest.mark.parametrize('profile', OLD_PROFILES, ids=lambda item: item['id'])
def test_actual_historical_upgrade_preserves_records_and_is_repeatable(databases, profile):
    connect, db, name, commands, read_only_connect = databases
    expected = schema.load_contract()
    install_baseline(connect, profile)
    rules = {'label': 'Administrator custom tariff', 'cents_per_minute': 9,
             'verified': False, 'revision': 4, 'verification_notes': 'Keep this note'}
    user_id = uuid4()
    with connect() as conn:
        conn.execute("UPDATE rate_schedule SET rules=%s WHERE id='standard'", (Jsonb(rules),))
        conn.execute("INSERT INTO carpark VALUES ('CUSTOM-PARK','Keep this address',1.3,103.8,"
                     "'HDB','standard','SURFACE','YES','WHOLE DAY')")
        if profile['tables'] >= 10:
            conn.execute("INSERT INTO app_user (id,username,password_hash,display_name) "
                         "VALUES (%s,'legacy_owner','fixture-hash','Legacy Owner')", (user_id,))
            conn.execute("INSERT INTO saved_location (id,user_id,name,lat,lon) "
                         "VALUES (%s,%s,'Office',1.31,103.81)", (uuid4(), user_id))
            conn.execute("INSERT INTO admin_event (actor_id,actor_username,entity_type,entity_id,action,after_state) "
                         "VALUES (%s,'legacy_owner','tariff','standard','edit',%s)",
                         (str(user_id), Jsonb({'rules': rules})))
        if profile['tables'] == 13:
            # These are present on real databases initialised by the old application,
            # even though the old schema export omitted them.
            conn.execute('CREATE INDEX carpark_operator_id_idx ON carpark(operator_id)')
            conn.execute('CREATE INDEX carpark_rate_id_idx ON carpark(rate_id)')
            conn.execute('CREATE INDEX local_carpark_address ON carpark(address)')
    reading = {'carpark_id': 'CUSTOM-PARK', 'lot_type': 'C',
               'timestamp': datetime.now(timezone.utc) - timedelta(days=200),
               'available': 40, 'total': 100, 'source': 'fixture'}
    db.availability_readings.insert_one(deepcopy(reading))
    db.ingestion_jobs.insert_one({'kind': 'backfill', 'result': 'running'})
    before = snapshot(connect, name)

    # apply cannot quietly rewrite old table columns; the explicit migration is required.
    result = schema.apply(connect, db, expected, name)
    assert result['status'] == 'blocked', result
    assert not result['postgres_committed']
    assert snapshot(connect, name) == before

    commands.names.clear()
    preview = schema.migrate(read_only_connect, db, expected, name, dry_run=True)
    assert preview['status'] not in ('failed', 'blocked', 'partial'), preview
    assert not preview['postgres_committed']
    assert not set(commands.names) & MONGO_WRITES
    assert snapshot(connect, name) == before

    outcome = schema.migrate(connect, db, expected, name)
    assert outcome['status'] == 'ready', outcome
    assert_ready(connect, db, name, expected)
    with connect() as conn:
        assert conn.execute("SELECT address,source_code FROM carpark WHERE id='CUSTOM-PARK'").fetchone() == (
            'Keep this address', None)
        assert conn.execute("SELECT tariff_rules(id) FROM rate_schedule WHERE id='standard'").fetchone()[0] == rules
        assert conn.execute("SELECT rate_id FROM carpark_tariff WHERE carpark_id='CUSTOM-PARK' AND vehicle_category_id='C'").fetchone() == ('standard',)
        assert conn.execute("SELECT cents_per_minute FROM tariff_pricing WHERE rate_id='standard'").fetchone()[0] == 9
        assert conn.execute('SELECT count(*) FROM carpark_capacity').fetchone()[0] == 0
        assert conn.execute('SELECT count(*) FROM favourite').fetchone()[0] == 0
        if profile['tables'] >= 10:
            assert conn.execute('SELECT username FROM app_user WHERE id=%s', (user_id,)).fetchone()[0] == 'legacy_owner'
            assert conn.execute('SELECT name FROM saved_location WHERE user_id=%s', (user_id,)).fetchone()[0] == 'Office'
            assert conn.execute('SELECT actor_id,after_state FROM admin_event').fetchone() == (
                str(user_id), {'rules': rules})
        history = conn.execute('SELECT * FROM schema_migration ORDER BY id').fetchall()
        assert history
        if profile['tables'] == 13:
            assert conn.execute("SELECT to_regclass('local_carpark_address')").fetchone()[0]
    assert db.availability_readings.count_documents({}) == 1
    assert db.availability_readings.find_one({}, {'_id': 0})['total'] == 100
    assert db.ingestion_jobs.find_one({}, {'_id': 0}) == {'kind': 'backfill', 'result': 'running'}
    assert db.hourly_summaries.count_documents({}) == 0
    with pytest.raises(DuplicateKeyError):
        db.availability_readings.insert_one(deepcopy(reading))

    after = snapshot(connect, name)
    assert schema.migrate(connect, db, expected, name)['status'] == 'ready'
    assert schema.apply(connect, db, expected, name)['status'] == 'ready'
    assert snapshot(connect, name) == after
    with connect() as conn:
        assert conn.execute('SELECT * FROM schema_migration ORDER BY id').fetchall() == history


def test_fresh_setup_has_nineteen_tables_and_readonly_inspection(databases):
    connect, db, name, commands, read_only_connect = databases
    expected = schema.load_contract()
    initial = schema.check(read_only_connect, db, expected, name)
    assert sum(item.startswith('table:') for item in initial['postgres']['missing']) == 19
    assert not set(commands.names) & MONGO_WRITES
    result = schema.apply(connect, db, expected, name)
    assert result['status'] == 'ready', result
    assert len(snapshot(connect, name)['tables']) == 19
    # Six required collections plus the optional forecast log, which apply also creates.
    assert sorted(db.list_collection_names()) == sorted([*schema.MONGO_INDEXES, *schema.OPTIONAL_MONGO_INDEXES])
    assert len(schema.MONGO_INDEXES) == 6 and list(schema.OPTIONAL_MONGO_INDEXES) == ['forecast_log']
    commands.names.clear()
    assert_ready(read_only_connect, db, name, expected)
    assert not set(commands.names) & MONGO_WRITES


@pytest.mark.parametrize('mutation', [
    'DROP VIEW carpark_search; ALTER TABLE operator ALTER COLUMN name TYPE varchar(80)',
    'DROP INDEX carpark_coordinates; CREATE INDEX carpark_coordinates ON carpark(lon,lat)',
    'ALTER TABLE admin_event DISABLE TRIGGER admin_event_immutable',
    'CREATE UNIQUE INDEX unexpected_unique_address ON carpark(address)',
    'CREATE TABLE tariff_pricing (wrong_column integer)',
])
def test_migration_refuses_unknown_drift_without_writes(databases, mutation):
    connect, db, name, commands, _ = databases
    install_baseline(connect, OLD_PROFILES[-1])
    with connect() as conn:
        conn.execute(mutation)
    before = snapshot(connect, name)
    commands.names.clear()
    result = schema.migrate(connect, db, schema.load_contract(), name)
    assert result['status'] == 'blocked', result
    assert not result['postgres_committed']
    assert snapshot(connect, name) == before
    assert not set(commands.names) & MONGO_WRITES


@pytest.mark.parametrize('replacement', [
    "CREATE VIEW carpark_search AS SELECT 'incorrect'::text AS id",
    'CREATE TABLE carpark_search (id text)',
])
def test_existing_incompatible_search_view_blocks_both_paths(databases, replacement):
    connect, db, name, _, _ = databases
    expected = schema.load_contract()
    assert schema.apply(connect, db, expected, name)['status'] == 'ready'
    with connect() as conn:
        conn.execute('DROP VIEW carpark_search')
        conn.execute(replacement)
    before = snapshot(connect, name)
    checks = schema.check(connect, db, expected, name)
    assert checks['postgres']['incompatible']
    assert schema.apply(connect, db, expected, name)['status'] == 'blocked'
    assert schema.migrate(connect, db, expected, name)['status'] == 'blocked'
    assert snapshot(connect, name) == before


def test_missing_view_indexes_and_new_seeds_are_inspected_and_repaired(databases):
    connect, db, name, _, _ = databases
    expected = schema.load_contract()
    assert schema.apply(connect, db, expected, name)['status'] == 'ready'
    with connect() as conn:
        conn.execute('DROP VIEW carpark_search')
        conn.execute('DROP INDEX carpark_operator_id_idx; DROP INDEX carpark_tariff_rate')
        conn.execute("DELETE FROM operator WHERE id='URA'; DELETE FROM vehicle_category WHERE id='M'")
    missing = schema.check(connect, db, expected, name)['postgres']['missing']
    assert any('carpark_search' in item for item in missing), missing
    assert 'indexes:carpark:carpark_operator_id_idx' in missing
    assert 'indexes:carpark_tariff:carpark_tariff_rate' in missing
    assert 'seed:operator:URA' in missing
    assert 'seed:vehicle_category:M' in missing
    result = schema.apply(connect, db, expected, name)
    assert result['status'] == 'ready', result
    assert_ready(connect, db, name, expected)


def test_migration_failure_rolls_back_column_tables_and_ledger(databases, monkeypatch):
    connect, db, name, commands, _ = databases
    expected = schema.load_contract()
    install_baseline(connect, OLD_PROFILES[-1])
    before = snapshot(connect, name)
    frozen = registry.bridge_ddl()
    monkeypatch.setattr(registry, 'bridge_ddl', lambda: frozen + '\nSELECT 1 / 0;')
    commands.names.clear()
    result = schema.migrate(connect, db, expected, name)
    assert result['status'] == 'failed', result
    assert not result['postgres_committed']
    assert snapshot(connect, name) == before
    assert not set(commands.names) & MONGO_WRITES


def test_ttl_blocks_migration_without_removing_index_or_records(databases):
    connect, db, name, commands, _ = databases
    install_baseline(connect, PROFILES[1])
    # A fresh timestamp avoids a live TTL monitor racing this preservation assertion.
    db.availability_readings.insert_one({'carpark_id': 'LEGACY', 'lot_type': 'C',
                                        'timestamp': datetime.now(timezone.utc), 'available': 1, 'total': 2})
    db.availability_readings.create_index('timestamp', expireAfterSeconds=90 * 86400)
    before = snapshot(connect, name)
    commands.names.clear()
    result = schema.migrate(connect, db, schema.load_contract(), name)
    assert result['status'] == 'blocked', result
    assert not result['postgres_committed']
    assert any(item.startswith('TTL:') for item in result['checks']['mongo']['incompatible'])
    assert snapshot(connect, name) == before
    assert not set(commands.names) & MONGO_WRITES
    assert db.availability_readings.count_documents({}) == 1
    assert db.availability_readings.index_information()['timestamp_1']['expireAfterSeconds'] == 90 * 86400


def test_unsupported_legacy_tariff_cannot_be_silently_repriced(databases):
    connect, db, name, commands, _ = databases
    install_baseline(connect, OLD_PROFILES[-1])
    rules = {'kind': 'unrecognised_scheme', 'label': 'Review this tariff', 'price': 17}
    with connect() as conn:
        conn.execute("INSERT INTO rate_schedule VALUES ('needs-review','C',%s)", (Jsonb(rules),))
    before = snapshot(connect, name)
    commands.names.clear()
    result = schema.migrate(connect, db, schema.load_contract(), name)
    assert result['status'] in ('blocked', 'failed'), result
    assert not result['postgres_committed']
    assert snapshot(connect, name) == before
    assert not set(commands.names) & MONGO_WRITES
    with connect() as conn:
        assert conn.execute("SELECT rules FROM rate_schedule WHERE id='needs-review'").fetchone()[0] == rules


def test_migration_missing_namespace_never_uses_public(databases):
    connect, db, name, commands, _ = databases
    commands.names.clear()
    result = schema.migrate(connect, db, schema.load_contract(), name + '_absent')
    assert result['status'] == 'blocked', result
    assert not result['postgres_committed']
    assert not set(commands.names) & MONGO_WRITES
    assert not snapshot(connect, name)['tables']


def test_mongo_failure_after_sql_migration_is_partial_and_retryable(databases, monkeypatch):
    connect, db, name, _, _ = databases
    expected = schema.load_contract()
    install_baseline(connect, OLD_PROFILES[-1])
    original = schema.ensure_indexes

    def fail_indexes(_):
        raise ConnectionError('isolated Mongo interruption')

    monkeypatch.setattr(schema, 'ensure_indexes', fail_indexes)
    result = schema.migrate(connect, db, expected, name)
    assert result['status'] == 'partial', result
    assert result['postgres_committed']
    assert result['failed_stage'] == 'mongo'
    with connect() as conn:
        history = conn.execute('SELECT * FROM schema_migration ORDER BY id').fetchall()
        assert history
        assert conn.execute("SELECT to_regclass('tariff_pricing')").fetchone()[0]
    monkeypatch.setattr(schema, 'ensure_indexes', original)
    result = schema.migrate(connect, db, expected, name)
    assert result['status'] == 'ready', result
    assert_ready(connect, db, name, expected)
    with connect() as conn:
        assert conn.execute('SELECT * FROM schema_migration ORDER BY id').fetchall() == history


@pytest.mark.parametrize('profile', BRIDGE_PROFILES, ids=lambda item: item['id'])
def test_both_nineteen_table_releases_keep_checksum_timestamp_and_records(databases, profile):
    connect, db, name, commands, read_only_connect = databases
    expected = schema.load_contract()
    install_baseline(connect, profile)
    with connect() as conn:
        history = conn.execute('SELECT id,checksum,applied_at FROM schema_migration ORDER BY id').fetchall()
        assert history[0][1] in (registry.BRIDGE_CHECKSUM, registry.BRIDGE_COMMENT_CHECKSUM)
        conn.execute("UPDATE rate_schedule SET rules=%s WHERE id='standard'",
                     (Jsonb({'label': 'Keep customised tariff', 'cents_per_minute': 11, 'revision': 7}),))
    before = snapshot(connect, name)
    commands.names.clear()
    checks = schema.check(read_only_connect, db, expected, name)
    assert not checks['postgres']['incompatible'], checks
    assert checks['postgres']['migration_required']
    assert checks['postgres']['pending_migrations'] == [registry.CUTOVER_ID]
    preview = schema.migrate(read_only_connect, db, expected, name, dry_run=True)
    assert preview['status'] == 'planned', preview
    assert preview['pending_migrations'] == [registry.CUTOVER_ID]
    assert not set(commands.names) & MONGO_WRITES
    assert snapshot(connect, name) == before
    assert schema.apply(connect, db, expected, name)['status'] == 'blocked'
    for operation in (schema.migrate, schema.apply, schema.migrate):
        result = operation(connect, db, expected, name)
        assert result['status'] == 'ready', result
        with connect() as conn:
            rows = conn.execute('SELECT id,checksum,applied_at FROM schema_migration ORDER BY id').fetchall()
            assert rows[:1] == history
            assert rows[1][0:2] == (registry.CUTOVER_ID, registry.CUTOVER_CHECKSUM)
            assert conn.execute("SELECT tariff_rules(id) FROM rate_schedule WHERE id='standard'").fetchone()[0] == {
                'label': 'Keep customised tariff', 'cents_per_minute': 11, 'revision': 7}
    assert_ready(connect, db, name, expected)


@pytest.mark.parametrize('mutation', [
    "UPDATE schema_migration SET checksum='unknown'",
    "INSERT INTO schema_migration (id,checksum) VALUES ('29990101_newer_schema','unknown')",
])
def test_unknown_ledger_entries_block_all_setup_paths_without_rewriting(databases, mutation):
    connect, db, name, commands, _ = databases
    expected = schema.load_contract()
    install_baseline(connect, BRIDGE_PROFILES[0])
    with connect() as conn:
        conn.execute(mutation)
        history = conn.execute('SELECT * FROM schema_migration ORDER BY id').fetchall()
    before = snapshot(connect, name)
    commands.names.clear()
    for operation in (schema.apply, schema.migrate):
        result = operation(connect, db, expected, name)
        assert result['status'] == 'blocked', result
        assert not result['postgres_committed']
    assert not set(commands.names) & MONGO_WRITES
    assert snapshot(connect, name) == before
    with connect() as conn:
        assert conn.execute('SELECT * FROM schema_migration ORDER BY id').fetchall() == history


def test_accepted_ledger_does_not_hide_incompatible_catalogue(databases):
    connect, db, name, _, _ = databases
    install_baseline(connect, BRIDGE_PROFILES[0])
    with connect() as conn:
        conn.execute("ALTER TABLE operator ALTER COLUMN name SET DEFAULT 'drift'")
    before = snapshot(connect, name)
    result = schema.migrate(connect, db, schema.load_contract(), name)
    assert result['status'] == 'blocked', result
    assert snapshot(connect, name) == before


@pytest.mark.parametrize('profile', PROFILES, ids=lambda item: item['id'])
def test_all_releases_preserve_exact_metadata_prices_and_absent_car_assignment(databases, profile):
    from tests.test_tariff_authority import CASES
    from app.domain import estimate_cost, SG
    from app.sql_pricing import quote_tariff
    connect, db, name, _, _ = databases
    install_baseline(connect, profile)
    with connect() as conn:
        conn.execute("INSERT INTO vehicle_category VALUES ('M','Motorcycle') ON CONFLICT DO NOTHING")
        for index, rules in enumerate(CASES):
            conn.execute('INSERT INTO rate_schedule VALUES (%s,%s,%s)',
                         (f'exact-{index}', 'M' if rules.get('kind') == 'session' else 'C', Jsonb(rules)))
        conn.execute("INSERT INTO carpark(id,address,lat,lon,operator_id,rate_id,type,night_parking,short_term) VALUES "
                     "('linked','Keep linked',1.3,103.8,'HDB','exact-0','SURFACE','YES','WHOLE DAY'),"
                     "('unassigned','Keep absent',1.31,103.81,'HDB',NULL,'SURFACE','YES','WHOLE DAY')")
        if profile['tables'] >= 13:
            conn.execute("INSERT INTO carpark_tariff VALUES ('unassigned','M','exact-3')")
        before = conn.execute('SELECT id,vehicle_category_id,rules FROM rate_schedule ORDER BY id').fetchall()
    result = schema.migrate(connect, db, schema.load_contract(), name)
    assert result['status'] == 'ready', result
    with connect() as conn:
        assert conn.execute('SELECT id,vehicle_category_id,tariff_rules(id) FROM rate_schedule ORDER BY id').fetchall() == before
        assert conn.execute("SELECT carpark_id,vehicle_category_id,rate_id FROM carpark_tariff ORDER BY 1,2").fetchall() == (
            [('linked', 'C', 'exact-0'), ('unassigned', 'M', 'exact-3')] if profile['tables'] >= 13
            else [('linked', 'C', 'exact-0')])
        assert not conn.execute("SELECT 1 FROM information_schema.columns WHERE table_schema=%s "
                                "AND ((table_name='carpark' AND column_name='rate_id') "
                                "OR (table_name='rate_schedule' AND column_name='rules'))", (name,)).fetchone()
        for ident, _, rules in before:
            arrival = datetime(2026, 11, 15, 22, 30, tzinfo=SG)
            assert quote_tariff(conn, ident, arrival, 720) == estimate_cost(rules, arrival, 720)


@pytest.mark.parametrize('rules', [
    {'cents_per_minute': 2, '_wire_format': {'team': 'reserved collision'}},
    {'cents_per_minute': 2, 'session_cents': 65},
    {'kind': 'bands', 'bands': [{'start': '0:0', 'end': '0:0', '_wire_format': {}}]},
])
def test_metadata_blockers_report_tariff_ids_without_writes(databases, rules):
    connect, db, name, commands, read_only_connect = databases
    install_baseline(connect, OLD_PROFILES[0])
    with connect() as conn:
        conn.execute("INSERT INTO rate_schedule VALUES ('collision','C',%s)", (Jsonb(rules),))
    before = snapshot(connect, name)
    commands.names.clear()
    for operation, kwargs in ((schema.migrate, {'dry_run': True}), (schema.migrate, {})):
        result = operation(read_only_connect, db, schema.load_contract(), name, **kwargs)
        assert result['status'] == 'blocked', result
        assert 'collision' in json.dumps(result)
        assert not result['postgres_committed']
    assert snapshot(connect, name) == before
    assert not set(commands.names) & MONGO_WRITES


def test_legacy_projection_drift_is_blocked_without_repair(databases):
    connect, db, name, commands, read_only_connect = databases
    install_baseline(connect, BRIDGE_PROFILES[0])
    with connect() as conn:
        conn.execute('ALTER TABLE tariff_pricing DISABLE TRIGGER tariff_pricing_managed')
        conn.execute("UPDATE tariff_pricing SET cents_per_minute=91 WHERE rate_id='standard'")
        conn.execute('ALTER TABLE tariff_pricing ENABLE TRIGGER tariff_pricing_managed')
    before = snapshot(connect, name)
    commands.names.clear()
    result = schema.migrate(read_only_connect, db, schema.load_contract(), name, dry_run=True)
    assert result['status'] == 'blocked', result
    assert 'standard' in json.dumps(result) and 'projection' in json.dumps(result).lower()
    assert snapshot(connect, name) == before
    with connect() as conn:
        assert conn.execute("SELECT cents_per_minute FROM tariff_pricing WHERE rate_id='standard'").fetchone() == (91,)
    assert not set(commands.names) & MONGO_WRITES


def test_car_category_mismatch_reports_park_without_reclassification(databases):
    connect, db, name, commands, _ = databases
    install_baseline(connect, BRIDGE_PROFILES[0])
    with connect() as conn:
        conn.execute("INSERT INTO rate_schedule VALUES ('motorcycle','M',%s)", (Jsonb({'kind': 'session', 'session_cents': 65}),))
        conn.execute("INSERT INTO carpark(id,address,lat,lon,operator_id,rate_id,type,night_parking,short_term) VALUES "
                     "('wrong-category','Wrong car link',1.3,103.8,'HDB','motorcycle','SURFACE','YES','WHOLE DAY')")
    before = snapshot(connect, name)
    commands.names.clear()
    result = schema.migrate(connect, db, schema.load_contract(), name)
    assert result['status'] == 'blocked', result
    assert 'wrong-category' in json.dumps(result)
    assert snapshot(connect, name) == before
    with connect() as conn:
        assert conn.execute("SELECT vehicle_category_id FROM rate_schedule WHERE id='motorcycle'").fetchone() == ('M',)
    assert not set(commands.names) & MONGO_WRITES


@pytest.mark.parametrize('profile', [OLD_PROFILES[0], BRIDGE_PROFILES[1]], ids=lambda item: item['id'])
def test_failure_after_removing_legacy_storage_restores_data_and_ledger(databases, monkeypatch, profile):
    connect, db, name, commands, _ = databases
    install_baseline(connect, profile)
    with connect() as conn:
        before_rules = conn.execute('SELECT * FROM rate_schedule ORDER BY id').fetchall()
        before_history = (conn.execute('SELECT * FROM schema_migration ORDER BY id').fetchall()
                          if profile['tables'] == 19 else None)
    before = snapshot(connect, name)
    frozen = registry.cutover_payload()
    monkeypatch.setattr(registry, 'cutover_payload', lambda: frozen + '\nSELECT 1/0;')
    commands.names.clear()
    result = schema.migrate(connect, db, schema.load_contract(), name)
    assert result['status'] == 'failed' and not result['postgres_committed'], result
    assert snapshot(connect, name) == before
    with connect() as conn:
        assert conn.execute('SELECT * FROM rate_schedule ORDER BY id').fetchall() == before_rules
        if before_history is not None:
            assert conn.execute('SELECT * FROM schema_migration ORDER BY id').fetchall() == before_history
    assert not set(commands.names) & MONGO_WRITES
