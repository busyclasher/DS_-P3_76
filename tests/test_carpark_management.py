"""Administrator car park management: input validation, versions, permissions, routes and import protection."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import accounts, carparks, tariffs
from app.main import app
from app.store import LiveStore

ADMIN = {'id': 'admin-id', 'username': 'operator', 'role': 'admin', 'display_name': 'Operator'}
BASE = dict(address='Test address', lat=1.3, lon=103.8, type='SURFACE CAR PARK',
            short_term='WHOLE DAY', night_parking='YES', tariff_id='standard')
ROW = ('A', 'Test address', 1.3, 103.8, 'SURFACE CAR PARK', 'YES', 'WHOLE DAY', 'standard', 'HDB', True, 0, False, None, None)


@pytest.mark.parametrize('change', [
    {'address': ' '}, {'lat': 0}, {'lon': float('nan')}, {'night_parking': 'UNKNOWN'},
    {'short_term': '25AM-7PM'}, {'short_term': '0AM-7PM'}, {'short_term': '7.60AM-7PM'},
    {'short_term': '7AM-7AM'}, {'short_term': 'UNKNOWN'}, {'id': 'lowercase'},
    {'active': False}, {'reference_locked': False}, {'operator_id': 'ANY'},
])
def test_management_input_rejects_invalid_or_uncontrolled_fields(change):
    with pytest.raises(ValidationError):
        carparks.CarparkCreate.model_validate(BASE | {'id': 'MANUAL-1'} | change)


@pytest.mark.parametrize('value,expected', [('whole day', 'WHOLE DAY'), ('NONE', 'NO'),
    ('7AM - 10.30PM', '7AM-10.30PM'), ('10PM-7AM', '10PM-7AM')])
def test_supported_schedules_are_normalized(value, expected):
    assert carparks.CarparkCreate(**(BASE | {'short_term': value}), id='A').short_term == expected


def test_record_version_changes_for_imports_assignments_and_status():
    first = carparks.public_carpark(ROW)
    for index, value in [(1, 'Changed by importer'), (7, 'custom-rate'), (9, False), (10, 1)]:
        changed = list(ROW)
        changed[index] = value
        assert carparks.public_carpark(tuple(changed))['version'] != first['version']
    with pytest.raises(carparks.CarparkError) as error:
        carparks._version(first, '0' * 64)
    assert error.value.status == 409


def test_archived_tariff_cannot_be_used(monkeypatch):
    monkeypatch.setattr(tariffs, '_load', lambda *_args, **_kwargs: ('old', 'C', {'archived': True}))
    with pytest.raises(carparks.CarparkError) as error:
        carparks._active_tariff(object(), 'old')
    assert error.value.status == 409


@pytest.fixture
def client(monkeypatch):
    """Demo-mode API client with a fake live store and a signed-in administrator."""
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    identity = {'user': ADMIN}
    monkeypatch.setattr(accounts, 'current_user', lambda *_: identity['user'])
    monkeypatch.setattr(accounts, 'valid_csrf', lambda _connect, token, csrf: token == 'session' and csrf == 'csrf')

    class FakeLive:
        mode = 'live'
        connect = object()

        def close(self):
            pass
    with TestClient(app) as api:
        api.app.state.store = FakeLive()
        api.cookies.set('parksmart_session', 'session')
        api.cookies.set('parksmart_csrf', 'csrf')
        yield api, identity


ENDPOINTS = [('GET', '/api/admin/carparks?full=true', None), ('GET', '/api/admin/carparks/A', None),
             ('POST', '/api/admin/carparks', BASE | {'id': 'A'}),
             ('PUT', '/api/admin/carparks/A', BASE | {'version': '0' * 64}),
             ('PATCH', '/api/admin/carparks/A/status', {'active': False, 'version': '0' * 64}),
             ('PATCH', '/api/admin/carparks/A/import-protection', {'protected': False, 'version': '0' * 64})]


@pytest.mark.parametrize('method,path,payload', ENDPOINTS)
def test_all_record_endpoints_require_admin(client, method, path, payload):
    api, identity = client
    identity['user'] = None
    assert api.request(method, path, json=payload).status_code == 401
    identity['user'] = ADMIN | {'role': 'user'}
    assert api.request(method, path, json=payload, headers={'x-csrf-token': 'csrf'}).status_code == 403


@pytest.mark.parametrize('method,path,payload', [item for item in ENDPOINTS if item[0] != 'GET'])
def test_record_writes_require_csrf_and_origin(client, method, path, payload):
    api, _ = client
    assert api.request(method, path, json=payload).status_code == 403
    assert api.request(method, path, json=payload, headers={'x-csrf-token': 'wrong'}).status_code == 403
    assert api.request(method, path, json=payload, headers={'x-csrf-token': 'csrf', 'origin': 'https://other.example'}).status_code == 403


def test_admin_routes_and_backward_compatible_assignment_list(client, monkeypatch):
    api, _ = client
    record = carparks.public_carpark(ROW)
    monkeypatch.setattr(carparks, 'list_carparks', lambda *_: [record])
    monkeypatch.setattr(carparks, 'get_carpark', lambda *_: record)
    monkeypatch.setattr(tariffs, 'list_carparks', lambda *_: [{'id': 'A', 'address': 'Test address', 'tariff_id': 'standard'}])
    assert api.get('/api/admin/carparks?full=true').json() == [record]
    assert api.get('/api/admin/carparks/A').json() == record
    assert api.get('/api/admin/carparks').json() == [{'id': 'A', 'address': 'Test address', 'tariff_id': 'standard'}]

    def create(_connect, payload, actor):
        assert isinstance(payload, carparks.CarparkCreate) and actor == ADMIN
        return record
    monkeypatch.setattr(carparks, 'create_carpark', create)
    response = api.post('/api/admin/carparks', json=BASE | {'id': 'A'}, headers={'x-csrf-token': 'csrf'})
    assert response.status_code == 201

    def conflict(*_):
        raise carparks.CarparkError(409, 'Reload before saving')
    monkeypatch.setattr(carparks, 'update_carpark', conflict)
    assert api.put('/api/admin/carparks/A', json=BASE | {'version': '0' * 64}, headers={'x-csrf-token': 'csrf'}).status_code == 409
    assert api.get('/admin/carparks').status_code == 200


@pytest.mark.parametrize('managed', [False, True])
def test_live_store_filters_inactive_and_protects_imports_only_when_metadata_exists(managed):
    reads, writes = [], []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, sql, params=None):
            reads.append((sql, params))

        def fetchall(self):
            return []

        def executemany(self, sql, values):
            writes.append(sql)

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, *_):
            return SimpleNamespace(fetchone=lambda: (managed,))

        def cursor(self, **_):
            return Cursor()
    store = SimpleNamespace(connect=Connection)
    LiveStore.carparks(store)
    LiveStore.carparks(store, bbox=(1.2, 1.4, 103.7, 103.9))
    LiveStore.upsert_parks(store, [dict(BASE, id='A')])
    assert len(reads) == 2 and reads[0][1] == {}
    assert all(('WHERE COALESCE(m.active,TRUE)' in statement) is managed for statement, _ in reads)
    assert all('FROM carpark_search v' in statement for statement, _ in reads)
    assert 'v.lat BETWEEN %(min_lat)s AND %(max_lat)s' in reads[1][0]
    assert 'v.lon BETWEEN %(min_lon)s AND %(max_lon)s' in reads[1][0]
    assert reads[1][1] == {'min_lat': 1.2, 'max_lat': 1.4, 'min_lon': 103.7, 'max_lon': 103.9}
    assert len(writes) == 2
    inserted, metadata_update = writes
    assert 'ON CONFLICT (id) DO NOTHING RETURNING id' in inserted
    assert 'INSERT INTO carpark_tariff' in inserted and "SELECT id,'C','standard' FROM inserted" in inserted
    assert metadata_update.lstrip().startswith('UPDATE carpark SET')
    assert ('m.reference_locked' in metadata_update) is managed
    assert 'rate_id' not in metadata_update and 'carpark_tariff' not in metadata_update


def test_missing_management_setup_is_actionable():
    conn = SimpleNamespace(execute=lambda *_: SimpleNamespace(fetchone=lambda: (False,)))
    with pytest.raises(carparks.CarparkError) as error:
        carparks._ready(conn)
    assert error.value.status == 503 and 'python -m app.carparks' in error.value.detail


@pytest.mark.parametrize('payload', [
    {'protected': 'false', 'version': '0' * 64}, {'protected': 1, 'version': '0' * 64},
    {'protected': False, 'version': 'invalid'}, {'protected': True, 'version': '0' * 64, 'active': True},
])
def test_import_protection_payload_is_strict(payload):
    with pytest.raises(ValidationError):
        carparks.ImportProtectionUpdate.model_validate(payload)


def test_import_protection_route_passes_validated_actor_and_conflicts(client, monkeypatch):
    api, _ = client

    def operation(connect, ident, payload, actor):
        assert ident == 'A' and actor == ADMIN and isinstance(payload, carparks.ImportProtectionUpdate)
        assert payload.protected is False and payload.version == '0' * 64
        return {'id': 'A', 'reference_locked': False}
    monkeypatch.setattr(carparks, 'set_import_protection', operation)
    response = api.patch('/api/admin/carparks/A/import-protection', json={'protected': False, 'version': '0' * 64}, headers={'x-csrf-token': 'csrf'})
    assert response.status_code == 200 and response.json()['reference_locked'] is False
    assert response.headers['cache-control'] == 'private, no-store'

    def conflict(*_):
        raise carparks.CarparkError(409, 'Car park changed since it was loaded. Reload before saving.')
    monkeypatch.setattr(carparks, 'set_import_protection', conflict)
    assert api.patch('/api/admin/carparks/A/import-protection', json={'protected': False, 'version': '0' * 64}, headers={'x-csrf-token': 'csrf'}).status_code == 409
