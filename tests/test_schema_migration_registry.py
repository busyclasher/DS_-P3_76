"""Migration identity must outlive edits to the application's current DDL."""
from dataclasses import replace

import pytest

from app import schema_migration_registry as registry, schema_migrations


def test_bridge_payload_is_verified_and_checksum_ignores_current_ddl():
    registry.verify_payloads()
    assert schema_migrations.checksum(('unrelated current DDL',)) == registry.BRIDGE_CHECKSUM
    assert schema_migrations.checksum(('another SQL comment',)) == registry.BRIDGE_CHECKSUM
    assert registry.bridge_upgrade_sql() == 'ALTER TABLE carpark ADD COLUMN source_code VARCHAR(20);'
    assert registry.bridge_ddl().count('CREATE TABLE IF NOT EXISTS ') == 19
    assert registry.MIGRATIONS[0].from_profiles == ('original_four', 'schema_ten', 'schema_thirteen')
    assert registry.MIGRATIONS[0].to_profiles == ('schema_nineteen_78af17a', 'schema_nineteen_0851239')


def test_changed_frozen_payload_fails_closed(tmp_path, monkeypatch):
    payload = registry.bridge_payload()
    (tmp_path / registry.MIGRATIONS[0].payload).write_text(payload + '\n-- changed historical payload\n', encoding='utf-8')
    monkeypatch.setattr(registry, 'PAYLOADS', tmp_path)
    with pytest.raises(ValueError, match='Migration payload checksum mismatch'):
        schema_migrations.checksum()


@pytest.mark.parametrize('checksum', [registry.BRIDGE_CHECKSUM, registry.BRIDGE_COMMENT_CHECKSUM])
def test_both_deployed_bridge_checksums_are_accepted(checksum):
    state = registry.inspect_rows([(registry.BRIDGE_ID, checksum)])
    assert state == {'pending_migrations': [registry.CUTOVER_ID], 'applied_migrations': [registry.BRIDGE_ID], 'incompatible': []}


def test_no_ledger_rows_reports_bridge_pending():
    assert registry.inspect_rows([]) == {
        'pending_migrations': [registry.BRIDGE_ID, registry.CUTOVER_ID], 'applied_migrations': [], 'incompatible': []}


def test_unknown_checksum_and_unknown_or_newer_id_are_not_adopted():
    state = registry.inspect_rows([(registry.BRIDGE_ID, 'unknown'), ('29990101_future_release', 'future')])
    assert state['incompatible'] == [f'migration:{registry.BRIDGE_ID}:checksum',
                                     'migration:29990101_future_release:unknown']


def test_registered_successor_requires_recorded_predecessor():
    next_migration = registry.Migration('future_fixture', 'fixture.sql', 'fixture-checksum',
                                       requires=(registry.BRIDGE_ID,))
    entries = (*registry.MIGRATIONS, next_migration)
    missing = registry.inspect_rows([('future_fixture', 'fixture-checksum')], entries)
    assert missing['pending_migrations'] == [registry.BRIDGE_ID, registry.CUTOVER_ID]
    assert missing['incompatible'] == [f'migration:future_fixture:missing_predecessor:{registry.BRIDGE_ID}']
    valid = registry.inspect_rows([(registry.BRIDGE_ID, registry.BRIDGE_COMMENT_CHECKSUM),
                                   ('future_fixture', 'fixture-checksum')], entries)
    assert not valid['incompatible'] and valid['pending_migrations'] == [registry.CUTOVER_ID]


def test_cutover_requires_bridge_and_has_immutable_payload():
    assert registry.MIGRATIONS[1].requires == (registry.BRIDGE_ID,)
    assert 'DROP COLUMN rate_id' in registry.cutover_payload()
    state = registry.inspect_rows([(registry.CUTOVER_ID, registry.CUTOVER_CHECKSUM)])
    assert state['incompatible'] == [f'migration:{registry.CUTOVER_ID}:missing_predecessor:{registry.BRIDGE_ID}']


def test_invalid_registry_order_and_duplicate_ids_fail_closed():
    with pytest.raises(ValueError, match='predecessors must be registered first'):
        registry.inspect_rows([], (replace(registry.MIGRATIONS[0], requires=('future_fixture',)),))
    with pytest.raises(ValueError, match='Duplicate registered migration'):
        registry.inspect_rows([], registry.MIGRATIONS * 2)


def test_registry_payload_cannot_escape_its_directory():
    with pytest.raises(ValueError, match='local filename'):
        registry.inspect_rows([], (replace(registry.MIGRATIONS[0], payload='../other.sql'),))


class LedgerConnection:
    """Fake connection whose schema_migration table holds the given rows and records inserts."""
    def __init__(self, rows):
        self.rows = list(rows)
        self.writes = []

    def execute(self, statement, args=None):
        if statement.startswith('INSERT'):
            self.writes.append((statement, args))
            self.rows.append(args)
        elif not statement.startswith(('SELECT', 'LOCK')):
            raise AssertionError(statement)
        return self

    def fetchall(self):
        return list(self.rows)


@pytest.mark.parametrize('checksum', [registry.BRIDGE_CHECKSUM, registry.BRIDGE_COMMENT_CHECKSUM])
def test_record_preserves_existing_accepted_checksum_without_update(checksum):
    conn = LedgerConnection([(registry.BRIDGE_ID, checksum)])
    schema_migrations.record(conn, ('changed runtime DDL',))
    assert conn.rows == [(registry.BRIDGE_ID, checksum)]
    assert not conn.writes


def test_record_uses_canonical_checksum_once():
    conn = LedgerConnection([])
    schema_migrations.record(conn)
    schema_migrations.record(conn)
    assert conn.rows == [(registry.BRIDGE_ID, registry.BRIDGE_CHECKSUM)]
    assert len(conn.writes) == 1


def test_record_refuses_unknown_ledger_without_writes():
    conn = LedgerConnection([(registry.BRIDGE_ID, 'unknown')])
    with pytest.raises(ValueError, match='Incompatible migration ledger'):
        schema_migrations.record(conn)
    assert conn.rows == [(registry.BRIDGE_ID, 'unknown')]
    assert not conn.writes
