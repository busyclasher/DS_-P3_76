"""Administrator tariff management: validation, verification, archiving, revisions, permissions and routes."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from psycopg.errors import UniqueViolation

from app import accounts, tariffs
from app.domain import estimate_cost
from app.main import app

ADMIN = {'id': 'admin-id', 'username': 'operator', 'display_name': 'Operator', 'role': 'admin'}
BASE = {'label': 'Test schedule', 'cents_per_minute': 2, 'night_cap_cents': 500}


@pytest.mark.parametrize('change', [
    {'label': '   '}, {'cents_per_minute': -1}, {'cents_per_minute': 1.5},
    {'cents_per_minute': True}, {'night_cap_cents': -1}, {'night_cap_cents': 2.5},
    {'central': True}, {'verified': True, 'verification_source': '   '},
    {'verified_by': 'someone-else'}, {'archived': True}, {'revision': 10},
    {'id': 'bad/id'}, {'id': ''},
])
def test_tariff_validation_rejects_invalid_and_spoofed_rules(change):
    with pytest.raises(ValidationError):
        tariffs.TariffCreate.model_validate(BASE | {'id': 'test'} | change)


def test_verification_is_recorded_by_server_and_revoked_on_unverified_save():
    payload = tariffs.TariffCreate.model_validate(BASE | {'id': 'test', 'verified': True,
        'verification_source': '  Official operator schedule  ', 'verification_notes': ' Checked on site '})
    rules = tariffs.saved_rules(payload, ADMIN)
    assert rules['verified_by'] == 'operator'
    assert rules['verified_at'] == rules['updated_at']
    assert rules['verification_source'] == 'Official operator schedule'
    assert rules['verification_notes'] == 'Checked on site'
    updated = tariffs.saved_rules(tariffs.TariffUpdate.model_validate(BASE | {'revision': 1}), ADMIN, rules)
    assert updated['verified'] is False
    assert updated['verified_by'] is updated['verified_at'] is None
    assert updated['revision'] == 2
    assert updated['created_at'] == rules['created_at']


def test_zero_rates_and_no_cap_are_valid_and_usable_by_estimator():
    payload = tariffs.TariffCreate(id='free', label='Free', cents_per_minute=0)
    rules = tariffs.saved_rules(payload, ADMIN)
    assert estimate_cost(rules, '2026-10-24T23:00', 120)['amount'] == 0
    assert rules['night_cap_cents'] is None
    assert 'peak_cents_per_minute' not in rules


class LockedTariffConnection:
    """Minimal transaction fixture for archive/revision policy checks."""
    def __init__(self, ident='test', count=0, archived=False):
        self.ident = ident
        self.count = count
        self.rules = dict(BASE, revision=1, archived=archived)
        self.calls = []

    def __enter__(self):
        self.before = deepcopy(self.rules)
        self.locked = False
        return self

    def __exit__(self, kind, *_):
        if kind:
            self.rules = self.before

    def execute(self, sql, params=()):
        self.calls.append(sql)
        if sql.startswith('SELECT pg_advisory_xact_lock'):
            value = None
        elif sql.startswith('SELECT count(*)'):
            assert self.locked, 'Archive counts must be read after locking the tariff'
            assert 'FROM carpark_tariff' in sql
            value = (self.count,)
        elif sql.startswith('INSERT INTO admin_event'):
            assert params[1] == ADMIN['username']
            value = None
        else:
            raise AssertionError(sql)
        return SimpleNamespace(fetchone=lambda: value)


@pytest.fixture(autouse=True)
def tariff_storage_boundary(monkeypatch):
    """Exercise admin policy independently of the relational storage layout."""
    original_load = tariffs.tariff_pricing.load_tariff
    original_write = tariffs.tariff_pricing.write_tariff

    def load(conn, ident, lock=False):
        if not isinstance(conn, LockedTariffConnection):
            return original_load(conn, ident, lock=lock)
        if lock:
            conn.locked = True
            conn.calls.append('lock tariff')
        return (conn.ident, 'C', deepcopy(conn.rules)) if ident == conn.ident else None

    def write(conn, ident, category, rules, *, insert_only=False):
        if not isinstance(conn, LockedTariffConnection):
            return original_write(conn, ident, category, rules, insert_only=insert_only)
        assert conn.locked and category == 'C'
        conn.rules = deepcopy(rules)
        conn.calls.append('write tariff')
        return True
    monkeypatch.setattr(tariffs.tariff_pricing, 'load_tariff', load)
    monkeypatch.setattr(tariffs.tariff_pricing, 'write_tariff', write)


@pytest.mark.parametrize('ident,count', [('standard', 0), ('test', 1)])
def test_archive_protects_default_and_assigned_schedules(ident, count):
    conn = LockedTariffConnection(ident, count)
    with pytest.raises(tariffs.TariffError) as error:
        tariffs.archive_tariff(lambda: conn, ident, tariffs.ArchiveUpdate(archived=True, revision=1), ADMIN)
    assert error.value.status == 409
    assert conn.rules['archived'] is False


def test_archive_restore_and_revision_conflicts_preserve_rules():
    conn = LockedTariffConnection()
    archived = tariffs.archive_tariff(lambda: conn, 'test', tariffs.ArchiveUpdate(archived=True, revision=1), ADMIN)
    assert archived['archived'] is True and archived['revision'] == 2
    with pytest.raises(tariffs.TariffError) as error:
        tariffs.update_tariff(lambda: conn, 'test', tariffs.TariffUpdate(**BASE, revision=2), ADMIN)
    assert error.value.status == 409
    restored = tariffs.archive_tariff(lambda: conn, 'test', tariffs.ArchiveUpdate(archived=False, revision=2), ADMIN)
    assert restored['archived'] is False and restored['revision'] == 3
    with pytest.raises(tariffs.TariffError) as error:
        tariffs.update_tariff(lambda: conn, 'test', tariffs.TariffUpdate(**BASE, revision=1), ADMIN)
    assert error.value.status == 409 and conn.rules['revision'] == 3
    saved = tariffs.update_tariff(lambda: conn, 'test', tariffs.TariffUpdate(**(BASE | {'cents_per_minute': 3}), revision=3), ADMIN)
    assert saved['revision'] == 4
    assert saved['rules']['cents_per_minute'] == 3


def test_duplicate_id_is_a_conflict():
    class DuplicateConnection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, *_):
            raise UniqueViolation()
    with pytest.raises(tariffs.TariffError) as error:
        tariffs.create_tariff(DuplicateConnection, tariffs.TariffCreate(**BASE, id='test'), ADMIN)
    assert error.value.status == 409


def test_archived_tariff_cannot_be_assigned():
    conn = LockedTariffConnection(archived=True)
    with pytest.raises(tariffs.TariffError) as error:
        tariffs.assign_tariff(lambda: conn, 'A', tariffs.Assignment(tariff_id='test', expected_tariff_id='standard'), ADMIN)
    assert error.value.status == 409
    assert not any(sql.startswith('UPDATE carpark') for sql in conn.calls)


@pytest.fixture
def admin_client(monkeypatch):
    """Demo-mode API client with a fake live store and a signed-in administrator."""
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    identity = {'user': ADMIN}

    class FakeLive:
        mode = 'live'
        connect = object()

        def close(self):
            pass
    monkeypatch.setattr(accounts, 'current_user', lambda *_: identity['user'])
    monkeypatch.setattr(accounts, 'valid_csrf', lambda _connect, token, csrf: token == 'session' and csrf == 'csrf')
    with TestClient(app) as client:
        client.app.state.store = FakeLive()
        client.cookies.set('parksmart_session', 'session')
        client.cookies.set('parksmart_csrf', 'csrf')
        yield client, identity


ENDPOINTS = [
    ('GET', '/api/admin/tariffs', None),
    ('GET', '/api/admin/tariffs/test', None),
    ('POST', '/api/admin/tariffs', BASE | {'id': 'test'}),
    ('PUT', '/api/admin/tariffs/test', BASE | {'revision': 1}),
    ('PATCH', '/api/admin/tariffs/test/archive', {'archived': True, 'revision': 1}),
    ('GET', '/api/admin/carparks', None),
    ('PUT', '/api/admin/carparks/A/tariff', {'tariff_id': 'test', 'expected_tariff_id': 'standard'}),
]


@pytest.mark.parametrize('method,path,payload', ENDPOINTS)
def test_every_management_endpoint_requires_admin(admin_client, method, path, payload):
    client, identity = admin_client
    identity['user'] = None
    assert client.request(method, path, json=payload).status_code == 401
    identity['user'] = ADMIN | {'role': 'user'}
    assert client.request(method, path, json=payload, headers={'x-csrf-token': 'csrf'}).status_code == 403


@pytest.mark.parametrize('method,path,payload', [item for item in ENDPOINTS if item[0] != 'GET'])
def test_every_write_requires_csrf_and_same_origin(admin_client, method, path, payload):
    client, _ = admin_client
    assert client.request(method, path, json=payload).status_code == 403
    assert client.request(method, path, json=payload, headers={'x-csrf-token': 'wrong'}).status_code == 403
    assert client.request(method, path, json=payload, headers={'x-csrf-token': 'csrf', 'Origin': 'https://other.example'}).status_code == 403


def test_admin_api_routes_typed_payloads_and_conflicts(admin_client, monkeypatch):
    client, _ = admin_client
    headers = {'x-csrf-token': 'csrf'}
    record = tariffs.public_tariff(('test', 'C', dict(BASE, revision=1)))
    monkeypatch.setattr(tariffs, 'list_tariffs', lambda *_: [record])
    monkeypatch.setattr(tariffs, 'get_tariff', lambda *_: record)

    def create(_connect, payload, user):
        assert isinstance(payload, tariffs.TariffCreate) and user == ADMIN
        return record
    monkeypatch.setattr(tariffs, 'create_tariff', create)
    assert client.get('/api/admin/tariffs').json() == [record]
    assert client.get('/api/admin/tariffs/test').json() == record
    response = client.post('/api/admin/tariffs', json=BASE | {'id': 'test'}, headers=headers)
    assert response.status_code == 201 and response.json() == record

    def changed(*_):
        raise tariffs.TariffError(409, 'Reload before saving')
    monkeypatch.setattr(tariffs, 'update_tariff', changed)
    assert client.put('/api/admin/tariffs/test', json=BASE | {'revision': 1}, headers=headers).status_code == 409
    assert client.post('/api/admin/tariffs', json=BASE | {'id': 'test', 'verified': True}, headers=headers).status_code == 422


def test_demo_management_is_disabled(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as client:
        assert client.get('/admin/tariffs').status_code == 200
        assert client.get('/api/admin/tariffs').status_code == 503


@pytest.mark.parametrize('method,path,payload,function,model', [
    ('PUT', '/api/admin/tariffs/test', BASE | {'revision': 1}, 'update_tariff', tariffs.TariffUpdate),
    ('PATCH', '/api/admin/tariffs/test/archive', {'archived': True, 'revision': 1}, 'archive_tariff', tariffs.ArchiveUpdate),
    ('PUT', '/api/admin/carparks/A/tariff', {'tariff_id': 'test', 'expected_tariff_id': 'standard'}, 'assign_tariff', tariffs.Assignment),
])
def test_authorized_writes_forward_validated_payloads(admin_client, monkeypatch, method, path, payload, function, model):
    client, _ = admin_client
    received = []

    def operation(*args):
        received.extend(args)
        return {'saved': True}
    monkeypatch.setattr(tariffs, function, operation)
    response = client.request(method, path, json=payload, headers={'x-csrf-token': 'csrf'})
    assert response.status_code == 200 and response.json() == {'saved': True}
    assert isinstance(received[2], model)
    for field, value in payload.items():
        assert getattr(received[2], field) == value
    assert received[3] == ADMIN


def test_missing_tariff_returns_not_found():
    conn = LockedTariffConnection()
    with pytest.raises(tariffs.TariffError) as error:
        tariffs.update_tariff(lambda: conn, 'missing', tariffs.TariffUpdate(**BASE, revision=1), ADMIN)
    assert error.value.status == 404
