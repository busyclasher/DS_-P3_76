"""Checks independent of database services; integration cases are separate."""
from copy import deepcopy
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from app import schema


def test_generated_contract_and_sql_match_canonical_definitions():
    expected = schema.load_contract()
    assert set(expected['tables']) == set(schema.TABLES)
    # 18 business tables plus one technical migration ledger; six collections.
    assert len(expected['tables']) == 19 and len(schema.MONGO_INDEXES) == 6
    assert Path('docs/schema.sql').read_text(encoding='utf-8') == schema.export_sql()
    assert not schema.compare_catalogues(expected, expected)['incompatible']


@pytest.mark.parametrize('field,value', [('type', 'integer'), ('not_null', False),
                                       ('default', "'wrong'::text"), ('identity', 'a')])
def test_column_drift_is_not_a_missing_table(field, value):
    expected = schema.load_contract()
    actual = deepcopy(expected)
    actual['tables']['operator']['columns'][0][field] = value
    result = schema.compare_catalogues(actual, expected)
    assert 'table:operator:columns' in result['incompatible']
    assert 'table:operator' not in result['missing']


def test_missing_objects_and_altered_audit_protection_are_distinct():
    expected = schema.load_contract()
    actual = deepcopy(expected)
    del actual['tables']['saved_location']
    actual['tables']['admin_event']['triggers'][0]['enabled'] = 'D'
    next(item for item in actual['functions'] if item['name'] == 'reject_admin_event_change')['body'] = 'BEGIN RETURN NULL; END;'
    result = schema.compare_catalogues(actual, expected)
    assert 'table:saved_location' in result['missing']
    assert 'triggers:admin_event:admin_event_immutable' in result['incompatible']
    assert 'function:reject_admin_event_change' in result['incompatible']


def test_unavailable_databases_block_apply_before_mutation():
    connect = Mock(side_effect=RuntimeError('do not leak credentials'))
    db = Mock()
    db.list_collections.side_effect = RuntimeError('do not leak credentials')
    result = schema.apply(connect, db, schema.load_contract())
    assert result['status'] == 'blocked'
    assert not result['postgres_committed'] and not result['mongo_started']
    assert result['checks']['postgres']['unavailable']
    assert 'credentials' not in json.dumps(result)
    db.create_collection.assert_not_called()


def test_export_sql_needs_no_database(monkeypatch, capsys):
    monkeypatch.setattr('sys.argv', ['schema', 'export-sql'])
    monkeypatch.setattr(schema.psycopg, 'connect', Mock(side_effect=AssertionError))
    monkeypatch.setattr(schema, 'MongoClient', Mock(side_effect=AssertionError))
    assert schema.main() == 0
    assert capsys.readouterr().out == schema.export_sql()


def test_cli_requires_explicit_targets(monkeypatch, capsys):
    monkeypatch.setattr('sys.argv', ['schema', 'apply'])
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.delenv('MONGO_URL', raising=False)
    assert schema.main() == 2
    assert json.loads(capsys.readouterr().out)['status'] == 'configuration_error'


def test_invalid_mongo_configuration_is_sanitised(monkeypatch, capsys):
    monkeypatch.setattr('sys.argv', ['schema', 'check'])
    monkeypatch.setenv('DATABASE_URL', 'postgresql://localhost/test')
    monkeypatch.setenv('MONGO_URL', 'not-a-uri://secret-value')
    assert schema.main() == 2
    result = capsys.readouterr().out
    assert json.loads(result)['status'] == 'configuration_error'
    assert 'secret-value' not in result
