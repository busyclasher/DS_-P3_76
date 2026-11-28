"""Administrator audit trail: events written with each change, snapshots, keyset pagination and the API."""
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import UndefinedTable
from app import accounts, audit, carparks, tariffs
from app.main import app

ACTOR = {'id': 'admin-id', 'username': 'operator', 'role': 'admin'}
BASE = dict(address='Original', lat=1.3, lon=103.8, type='SURFACE CAR PARK', night_parking='YES', short_term='WHOLE DAY', tariff_id='standard')


class Transaction:
    """Transaction fake checks that event insertion and mutation share rollback."""
    def __init__(self, fail=False):
        self.fail = fail
        self.events = []
        self.park = BASE | {'id': 'A', 'active': True, 'reference_locked': False, 'revision': 0, 'version': '0' * 64}
        self.rules = {'label': 'Original', 'cents_per_minute': 2, 'revision': 1, 'archived': False}

    def __enter__(self):
        self.old = deepcopy((self.park, self.rules, self.events))
        return self

    def __exit__(self, kind, *_):
        if kind:
            self.park, self.rules, self.events = self.old

    def execute(self, sql, params=()):
        value = None
        if sql.startswith('INSERT INTO admin_event'):
            if self.fail:
                raise RuntimeError('audit storage failed')
            self.events.append(params)
        elif sql.startswith('INSERT INTO carpark '):
            self.park.update(dict(zip(('id', 'address', 'lat', 'lon', 'type', 'night_parking', 'short_term'), params)))
        elif sql.startswith('UPDATE carpark SET address='):
            self.park.update(dict(zip(('address', 'lat', 'lon', 'type', 'night_parking', 'short_term'), params)))
        elif sql.startswith('INSERT INTO carpark_tariff '):
            self.park['tariff_id'] = params[1]
        elif sql.startswith('SELECT id FROM carpark'):
            value = (self.park['id'],)
        elif sql.startswith('SELECT c.id,c.address,t.rate_id'):
            value = (self.park['id'], self.park['address'], self.park['tariff_id'])
        else:
            raise AssertionError(sql)
        return SimpleNamespace(fetchone=lambda: value)


@pytest.fixture
def operations(monkeypatch):
    """Car park and tariff operations wired to an in-memory fake database that records audit events."""
    monkeypatch.setattr(carparks, '_ready', lambda _: None)
    monkeypatch.setattr(carparks, 'lock_changes', lambda _: None)
    monkeypatch.setattr(carparks, '_active_tariff', lambda *_: None)
    monkeypatch.setattr(carparks, '_load', lambda conn, *_, **__: deepcopy(conn.park))

    def metadata(conn, ident, active, locked, actor):
        conn.park.update(active=active, reference_locked=locked, revision=conn.park['revision'] + 1)
    monkeypatch.setattr(carparks, '_metadata', metadata)
    monkeypatch.setattr(tariffs, '_load', lambda conn, *_, **__: ('standard', 'C', deepcopy(conn.rules)))
    monkeypatch.setattr(tariffs, '_count', lambda *_: 0)

    def write_tariff(conn, ident, category, rules, *, insert_only=False):
        assert category == 'C'
        conn.rules = deepcopy(rules)
        return True
    monkeypatch.setattr(tariffs.tariff_pricing, 'write_tariff', write_tariff)
    return {
        'park_create': lambda c: carparks.create_carpark(lambda: c, carparks.CarparkCreate(**BASE, id='A'), ACTOR),
        'park_edit': lambda c: carparks.update_carpark(lambda: c, 'A', carparks.CarparkUpdate(**(BASE | {'address': 'Changed'}), version='0' * 64), ACTOR),
        'deactivate': lambda c: carparks.set_active(lambda: c, 'A', carparks.StatusUpdate(active=False, version='0' * 64), ACTOR),
        'reactivate': lambda c: carparks.set_active(lambda: c, 'A', carparks.StatusUpdate(active=True, version='0' * 64), ACTOR),
        'protect': lambda c: carparks.set_import_protection(lambda: c, 'A', carparks.ImportProtectionUpdate(protected=True, version='0' * 64), ACTOR),
        'unprotect': lambda c: carparks.set_import_protection(lambda: c, 'A', carparks.ImportProtectionUpdate(protected=False, version='0' * 64), ACTOR),
        'tariff_create': lambda c: tariffs.create_tariff(lambda: c, tariffs.TariffCreate(id='standard', label='New', cents_per_minute=3), ACTOR),
        'tariff_edit': lambda c: tariffs.update_tariff(lambda: c, 'standard', tariffs.TariffUpdate(label='Changed', cents_per_minute=3, revision=1), ACTOR),
        'archive': lambda c: tariffs.archive_tariff(lambda: c, 'other', tariffs.ArchiveUpdate(archived=True, revision=1), ACTOR),
        'restore': lambda c: tariffs.archive_tariff(lambda: c, 'other', tariffs.ArchiveUpdate(archived=False, revision=1), ACTOR),
        'assign_tariff': lambda c: tariffs.assign_tariff(lambda: c, 'A', tariffs.Assignment(tariff_id='other', expected_tariff_id='standard'), ACTOR),
    }


@pytest.mark.parametrize('name', ['park_create', 'park_edit', 'deactivate', 'reactivate', 'tariff_create', 'tariff_edit', 'archive', 'restore', 'assign_tariff', 'protect', 'unprotect'])
@pytest.mark.parametrize('fail', [False, True])
def test_all_admin_changes_record_events_in_same_transaction(operations, name, fail):
    conn = Transaction(fail)
    if name == 'unprotect':
        conn.park.update(reference_locked=True, active=False, tariff_id='custom')
    original = deepcopy((conn.park, conn.rules))
    if fail:
        with pytest.raises(RuntimeError, match='audit storage failed'):
            operations[name](conn)
        assert (conn.park, conn.rules) == original and conn.events == []
    else:
        operations[name](conn)
        assert len(conn.events) == 1
        event = conn.events[0]
        assert event[:2] == ('admin-id', 'operator')
        assert event[4] == {'park_create': 'create', 'park_edit': 'edit', 'tariff_create': 'create', 'tariff_edit': 'edit', 'protect': 'edit', 'unprotect': 'edit'}.get(name, name)
        if name.endswith('create'):
            assert event[5] is None
        else:
            assert event[5].obj is not None
        if name == 'assign_tariff':
            assert event[5].obj['tariff_id'] == 'standard' and event[6].obj['tariff_id'] == 'other'
        if name in ('protect', 'unprotect'):
            assert event[6].obj['reference_locked'] is (name == 'protect')
            assert event[5].obj['active'] == event[6].obj['active']
            assert event[5].obj['tariff_id'] == event[6].obj['tariff_id']
        if name == 'park_edit':
            assert event[5].obj['address'] == 'Original' and event[6].obj['address'] == 'Changed'


def test_revision_conflict_creates_no_event(operations):
    conn = Transaction()
    conn.park['version'] = '1' * 64
    with pytest.raises(carparks.CarparkError):
        operations['park_edit'](conn)
    assert conn.events == []


def test_snapshots_whitelist_fields_and_normalize_times():
    state = BASE | {'updated_at': datetime(2026, 1, 1, tzinfo=timezone.utc), 'password': 'secret', 'version': 'not persisted'}
    result = audit.clean_state('carpark', state)
    assert result['updated_at'] == '2026-01-01T00:00:00+00:00'
    assert 'password' not in result and 'version' not in result
    result = audit.clean_state('tariff', {'id': 'x', 'password': 'secret', 'rules': {'verified': True, 'token': 'secret'}})
    assert result == {'id': 'x', 'rules': {'verified': True}}


def test_filtered_keyset_query_is_bounded_and_parameterized():
    queries = []
    rows = [(n, datetime.now(timezone.utc), 'a', 'operator', 'carpark', 'A', 'edit', {}, {}) for n in [8, 7, 6]]

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, query, params=()):
            queries.append((query, params))
            return SimpleNamespace(fetchall=lambda: rows)
    result = audit.list_events(Connection, entity='carpark', entity_id="A' OR true--", actor='operator', action='edit', before=9, limit=2)
    assert [item['id'] for item in result['items']] == [8, 7] and result['next_cursor'] == 7
    query, params = queries[-1]
    assert "A' OR true" not in query and params == ('carpark', "A' OR true--", 'operator', 'edit', 9, 3)
    assert 'id < %s' in query and 'ORDER BY id DESC LIMIT %s' in query


def test_api_permissions_filters_and_setup_failure(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    identity = {'role': None}
    monkeypatch.setattr(accounts, 'current_user', lambda *_: None if identity['role'] is None else ACTOR | {'role': identity['role']})

    class Store:
        mode = 'live'
        connect = object()

        def close(self):
            pass
    with TestClient(app) as client:
        client.app.state.store = Store()
        assert client.get('/admin/history').status_code == 200
        assert client.get('/api/admin/events').status_code == 401
        identity['role'] = 'user'
        assert client.get('/api/admin/events').status_code == 403
        identity['role'] = 'admin'

        def events(_connect, **kwargs):
            assert kwargs == dict(entity='tariff', entity_id='standard', actor='operator', action='edit', before=10, limit=2)
            return {'items': [], 'next_cursor': None}
        monkeypatch.setattr(audit, 'list_events', events)
        response = client.get('/api/admin/events?entity=tariff&entity_id=standard&actor=operator&action=edit&before=10&limit=2')
        assert response.status_code == 200 and response.headers['cache-control'] == 'private, no-store'
        for params in ['limit=101', 'limit=0', 'before=-1', 'entity=users', 'action=delete']:
            assert client.get('/api/admin/events?' + params).status_code == 422
        assert client.delete('/api/admin/events').status_code == 405

        def missing(*_, **__):
            raise UndefinedTable()
        monkeypatch.setattr(audit, 'list_events', missing)
        response = client.get('/api/admin/events')
        assert response.status_code == 503 and 'python -m app.audit' in response.json()['detail']


def test_stale_protection_change_does_not_mutate_or_audit(operations):
    conn = Transaction()
    conn.park['version'] = '1' * 64
    with pytest.raises(carparks.CarparkError) as error:
        operations['protect'](conn)
    assert error.value.status == 409 and conn.park['reference_locked'] is False and not conn.events
