"""Known pending upgrades remain distinct from unsafe drift, without writes."""
import json
import os
from pathlib import Path
import sys
from unittest.mock import Mock
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from pymongo import MongoClient, monitoring
import pytest

from app import schema, schema_migration_registry as registry


BASELINES = Path(__file__).resolve().parents[1] / 'app' / 'schema_baselines'
PROFILES = json.loads((BASELINES / 'manifest.json').read_text(encoding='utf-8'))['profiles']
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
    url, mongo = os.environ.get('PARKSMART_SCHEMA_TEST_PG_URL'), os.environ.get('PARKSMART_SCHEMA_TEST_MONGO_URL')
    if not url or not mongo:
        pytest.skip('Set isolated PostgreSQL 16 and MongoDB 7 test URLs')
    name = 'preflight_' + uuid4().hex
    commands = Commands()
    client = MongoClient(mongo, event_listeners=[commands], serverSelectionTimeoutMS=5000)
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(name)))

    def connect():
        return psycopg.connect(url, options=f'-csearch_path={name}')

    def read_only():
        return psycopg.connect(url, options=f'-csearch_path={name} -cdefault_transaction_read_only=on')

    try:
        yield connect, read_only, client[name], name, commands
    finally:
        client.drop_database(name)
        client.close()
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))


def install(connect, profile):
    """Install a pinned historical schema release."""
    content = (BASELINES / profile['sql']).read_text(encoding='utf-8')
    with connect() as conn:
        conn.execute('\n'.join(line for line in content.splitlines() if line not in ('BEGIN;', 'COMMIT;')))


def snapshot(connect, name):
    """Catalogue of the schema, read in a read-only transaction."""
    with connect() as conn:
        schema.configure(conn, name, read_only=True)
        return schema.catalogue(conn, name)


@pytest.mark.parametrize('profile', PROFILES, ids=lambda profile: profile['id'])
def test_each_historical_profile_is_pending_and_all_inspection_is_read_only(databases, profile):
    connect, read_only, db, name, commands = databases
    install(connect, profile)
    before = snapshot(connect, name)
    commands.names.clear()
    checks = schema.check(read_only, db, schema.load_contract(), name)
    actual = checks['postgres']
    assert not actual['unavailable'] and not actual['incompatible'], checks
    assert actual['migration_required']
    assert actual['from_profile'] == profile['id'] or (
        profile['tables'] == 19 and actual['from_profile'].startswith('schema_nineteen_'))
    expected_pending = [registry.CUTOVER_ID] if profile['tables'] == 19 else [registry.BRIDGE_ID, registry.CUTOVER_ID]
    assert actual['pending_migrations'] == expected_pending
    assert actual['target_differences']['incompatible']
    assert schema.result_status(checks) == 'migration_required'
    assert not schema.blocked(checks)
    preview = schema.migrate(read_only, db, schema.load_contract(), name, dry_run=True)
    assert preview['status'] == 'planned' and preview['pending_migrations'] == expected_pending
    applied = schema.apply(read_only, db, schema.load_contract(), name)
    assert applied['status'] == 'blocked' and not applied['postgres_committed']
    with pytest.raises(RuntimeError, match='Schema setup or migration required'):
        schema.require_ready(read_only, db)
    assert snapshot(connect, name) == before
    assert not set(commands.names) & MONGO_WRITES


@pytest.mark.parametrize('occupied', ['carpark_tariff_rate', 'carpark_rate_id_idx'])
def test_pending_upgrade_refuses_target_or_bridge_index_name_collision_before_writes(databases, occupied):
    connect, read_only, db, name, commands = databases
    install(connect, PROFILES[0])
    with connect() as conn:
        conn.execute(sql.SQL('CREATE TABLE {} (marker INTEGER)').format(sql.Identifier(occupied)))
    before = snapshot(connect, name)
    commands.names.clear()
    checks = schema.check(read_only, db, schema.load_contract(), name)
    assert checks['postgres']['migration_required']
    assert f'index name occupied:{occupied}' in checks['postgres']['incompatible']
    assert schema.result_status(checks) == 'blocked'
    for dry_run in (True, False):
        result = schema.migrate(read_only, db, schema.load_contract(), name, dry_run=dry_run)
        assert result['status'] == 'blocked' and not result['postgres_committed'], result
        assert f'index name occupied:{occupied}' in result['preflight']['incompatible']
    assert snapshot(connect, name) == before
    assert not set(commands.names) & MONGO_WRITES


@pytest.mark.parametrize('mutation, identifier', [
    ("UPDATE schema_migration SET checksum='unknown'", 'migration:20261106_schema_bridge:checksum'),
    ("INSERT INTO schema_migration(id,checksum) VALUES ('29990101_unknown','unknown')", 'migration:29990101_unknown:unknown'),
])
def test_known_layout_does_not_hide_invalid_ledger(databases, mutation, identifier):
    connect, read_only, db, name, commands = databases
    install(connect, PROFILES[-1])
    with connect() as conn:
        conn.execute(mutation)
    commands.names.clear()
    checks = schema.check(read_only, db, schema.load_contract(), name)
    assert checks['postgres']['migration_required']
    assert identifier in checks['postgres']['incompatible']
    result = schema.migrate(read_only, db, schema.load_contract(), name, dry_run=True)
    assert result['status'] == 'blocked' and identifier in result['preflight']['incompatible']
    assert not set(commands.names) & MONGO_WRITES


def test_legacy_tariff_error_keeps_affected_identifier_and_never_queries_metadata(databases):
    connect, read_only, db, name, commands = databases
    install(connect, PROFILES[2])
    with connect() as conn:
        conn.execute("INSERT INTO rate_schedule VALUES ('review-me','C',%s)", (Jsonb({'kind': 'future'}),))
    commands.names.clear()
    checks = schema.check(read_only, db, schema.load_contract(), name)
    assert not checks['postgres']['unavailable']
    assert 'tariff:review-me' in checks['postgres']['incompatible']
    assert checks['postgres']['tariff_errors'][0]['rate_id'] == 'review-me'
    result = schema.migrate(read_only, db, schema.load_contract(), name, dry_run=True)
    assert result['status'] == 'blocked' and result['preflight']['tariff_errors'][0]['rate_id'] == 'review-me'
    assert not set(commands.names) & MONGO_WRITES


def test_unknown_catalogue_drift_is_incompatible_not_pending(databases):
    connect, read_only, db, name, _ = databases
    install(connect, PROFILES[2])
    with connect() as conn:
        conn.execute('ALTER TABLE operator ADD COLUMN unexpected INTEGER')
    checks = schema.check(read_only, db, schema.load_contract(), name)
    assert checks['postgres']['from_profile'] is None
    assert not checks['postgres']['migration_required']
    assert 'table:operator:columns' in checks['postgres']['incompatible']
    assert schema.result_status(checks) == 'blocked'


def test_missing_legacy_objects_remain_missing_alongside_pending_cutover(databases):
    connect, read_only, db, name, _ = databases
    install(connect, PROFILES[-1])
    with connect() as conn:
        conn.execute('DROP VIEW carpark_search')
        conn.execute('DROP INDEX carpark_operator_id_idx')
    checks = schema.check(read_only, db, schema.load_contract(), name)
    assert checks['postgres']['migration_required'] and not checks['postgres']['incompatible']
    assert 'view:carpark_search' in checks['postgres']['missing']
    assert 'indexes:carpark:carpark_operator_id_idx' in checks['postgres']['missing']
    assert schema.migrate(read_only, db, schema.load_contract(), name, dry_run=True)['status'] == 'planned'


@pytest.mark.parametrize('table', ['favourite', 'tariff_band_price'])
def test_current_partial_install_is_missing_not_a_legacy_transition(databases, table):
    connect, read_only, db, name, _ = databases
    expected = schema.load_contract()
    assert schema.apply(connect, db, expected, name)['status'] == 'ready'
    with connect() as conn:
        conn.execute(sql.SQL('DROP TABLE {}').format(sql.Identifier(table)))
    checks = schema.check(read_only, db, expected, name)
    assert checks['postgres']['from_profile'] == 'current'
    assert not checks['postgres']['migration_required']
    assert checks['postgres']['pending_migrations'] == []
    assert not checks['postgres']['incompatible'] and f'table:{table}' in checks['postgres']['missing']
    assert schema.result_status(checks) == 'missing'
    assert schema.apply(connect, db, expected, name)['status'] == 'ready'


@pytest.mark.parametrize('table,ident,mutation,query,value', [
    ('tariff_pricing', 'standard', "UPDATE tariff_pricing SET cents_per_minute=99 WHERE rate_id='standard'",
     "SELECT cents_per_minute FROM tariff_pricing WHERE rate_id='standard'", 99),
    ('tariff_band', 'custom-bands', "UPDATE tariff_band SET start_minute=1 WHERE rate_id='custom-bands'",
     "SELECT start_minute FROM tariff_band WHERE rate_id='custom-bands'", 1),
])
def test_missing_legacy_projection_table_does_not_hide_existing_price_drift(databases, table, ident, mutation, query, value):
    connect, read_only, db, name, commands = databases
    install(connect, PROFILES[-1])
    with connect() as conn:
        conn.execute("INSERT INTO rate_schedule VALUES ('custom-bands','C',%s)",
                     (Jsonb({'kind': 'bands', 'bands': [{'start': '0:0', 'end': '0:0', 'weekday': [50, 30]}]}),))
        conn.execute('DROP TABLE tariff_band_price')
        conn.execute("SET LOCAL parksmart.tariff_projection='on'")
        conn.execute(mutation)
    before = snapshot(connect, name)
    commands.names.clear()
    checked = schema.check(read_only, db, schema.load_contract(), name)['postgres']
    assert not checked['unavailable'] and checked['migration_required']
    assert f'tariff:{ident}' in checked['incompatible']
    assert checked['tariff_errors'] == [{'rate_id': ident,
        'reason': f'Legacy pricing projection differs from rules ({table})'}]
    for dry_run in (True, False):
        result = schema.migrate(read_only, db, schema.load_contract(), name, dry_run=dry_run)
        assert result['status'] == 'blocked' and not result['postgres_committed']
    assert snapshot(connect, name) == before
    with read_only() as conn:
        assert conn.execute(query).fetchone()[0] == value
    assert not set(commands.names) & MONGO_WRITES


@pytest.mark.parametrize('missing_table', ['tariff_pricing', 'tariff_band', 'tariff_band_price'])
def test_missing_legacy_projection_table_alone_can_be_reconstructed(databases, missing_table):
    connect, read_only, db, name, _ = databases
    install(connect, PROFILES[-1])
    with connect() as conn:
        conn.execute("INSERT INTO rate_schedule VALUES ('custom-bands','C',%s)",
                     (Jsonb({'kind': 'bands', 'bands': [{'start': '7:0', 'end': '8:1', 'weekday': [50, 30]}]}),))
        original = conn.execute('SELECT id,rules FROM rate_schedule ORDER BY id').fetchall()
        conn.execute(sql.SQL('DROP TABLE {} CASCADE').format(sql.Identifier(missing_table)))
    checked = schema.check(read_only, db, schema.load_contract(), name)['postgres']
    assert checked['migration_required'] and not checked['incompatible']
    assert f'table:{missing_table}' in checked['missing']
    assert schema.migrate(read_only, db, schema.load_contract(), name, dry_run=True)['status'] == 'planned'
    result = schema.migrate(connect, db, schema.load_contract(), name)
    assert result['status'] == 'ready', result
    with read_only() as conn:
        assert conn.execute('SELECT id,tariff_rules(id) FROM rate_schedule ORDER BY id').fetchall() == original


def test_check_cli_reports_migration_required_consistently(monkeypatch, capsys):
    pending = schema.report() | {'migration_required': True, 'from_profile': 'schema_thirteen',
                                'pending_migrations': [registry.BRIDGE_ID, registry.CUTOVER_ID]}
    monkeypatch.setattr(sys, 'argv', ['schema', 'check'])
    monkeypatch.setenv('DATABASE_URL', 'postgresql://unused')
    monkeypatch.setenv('MONGO_URL', 'mongodb://unused')
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)
    client.__getitem__ = Mock(return_value=object())
    monkeypatch.setattr(schema, 'MongoClient', Mock(return_value=client))
    monkeypatch.setattr(schema, 'check', lambda *args: {'postgres': pending, 'mongo': schema.report()})
    assert schema.main() == 1
    assert json.loads(capsys.readouterr().out)['status'] == 'migration_required'
