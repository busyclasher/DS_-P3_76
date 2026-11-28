"""Saved locations: validation, sign-in and CSRF checks, owner scoping, revisions and setup errors."""
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import UndefinedTable, UniqueViolation
from pydantic import ValidationError

from app import accounts, locations
from app.main import app

USER = {'id': str(uuid4()), 'username': 'alice', 'display_name': 'Alice', 'role': 'user'}
IDENT = str(uuid4())
BASE = {'name': 'Office', 'lat': 1.2847, 'lon': 103.8324}


@pytest.mark.parametrize('change', [
    {'name': '  '}, {'name': 'x' * 61}, {'lat': 0}, {'lon': 0},
    {'lat': float('nan')}, {'lon': float('inf')},
    {'user_id': 'someone-else'}, {'id': str(uuid4())}, {'revision': 3},
])
def test_location_validation(change):
    with pytest.raises(ValidationError):
        locations.LocationInput.model_validate(BASE | change)


def test_location_labels_are_trimmed_and_revision_is_strict():
    assert locations.LocationInput(**(BASE | {'name': ' Office '})).name == 'Office'
    with pytest.raises(ValidationError):
        locations.LocationUpdate(**BASE, revision=True)


@pytest.fixture
def client(monkeypatch):
    """Demo-mode API client with a fake live store and a changeable signed-in user."""
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    identity = {'user': USER.copy()}
    monkeypatch.setattr(accounts, 'current_user', lambda *_: identity['user'])
    monkeypatch.setattr(accounts, 'valid_csrf', lambda _connect, token, csrf: token == 'session' and csrf == 'csrf')

    class FakeLive:
        mode = 'live'
        connect = object()

        def close(self):
            pass
    with TestClient(app) as client:
        client.app.state.store = FakeLive()
        client.cookies.set('parksmart_session', 'session')
        client.cookies.set('parksmart_csrf', 'csrf')
        yield client, identity


ENDPOINTS = [('GET', '/api/locations', None), ('POST', '/api/locations', BASE),
             ('GET', f'/api/locations/{IDENT}', None),
             ('PUT', f'/api/locations/{IDENT}', BASE | {'revision': 1}),
             ('DELETE', f'/api/locations/{IDENT}?revision=1', None)]


@pytest.mark.parametrize('method,path,payload', ENDPOINTS)
def test_every_endpoint_requires_sign_in(client, method, path, payload):
    api, identity = client
    identity['user'] = None
    assert api.request(method, path, json=payload).status_code == 401


@pytest.mark.parametrize('method,path,payload', [item for item in ENDPOINTS if item[0] != 'GET'])
def test_every_write_requires_csrf_and_same_origin(client, method, path, payload):
    api, _ = client
    assert api.request(method, path, json=payload).status_code == 403
    assert api.request(method, path, json=payload, headers={'x-csrf-token': 'wrong'}).status_code == 403
    assert api.request(method, path, json=payload, headers={'x-csrf-token': 'csrf', 'origin': 'https://elsewhere.example'}).status_code == 403


def test_api_crud_uses_session_owner_and_preserves_versions(client, monkeypatch):
    api, identity = client
    records = {}

    def create(_connect, owner, payload):
        assert owner == USER['id']
        record = {'id': IDENT, **payload.model_dump(), 'revision': 1}
        records[IDENT] = (owner, record)
        return record

    def get(_connect, owner, ident):
        item = records.get(str(ident))
        if not item or item[0] != owner:
            raise locations.LocationError(404, 'Saved location not found')
        return item[1]

    def listing(_connect, owner):
        return [row for user, row in records.values() if user == owner]

    def update(conn, owner, ident, payload):
        old = get(conn, owner, ident)
        if old['revision'] != payload.revision:
            raise locations.LocationError(409, 'Reload before trying again')
        records[str(ident)] = (owner, old | payload.model_dump() | {'revision': old['revision'] + 1})
        return records[str(ident)][1]

    def delete(conn, owner, ident, revision):
        old = get(conn, owner, ident)
        if old['revision'] != revision:
            raise locations.LocationError(409, 'Reload before trying again')
        del records[str(ident)]
    for function, fake in [('create_location', create), ('get_location', get), ('list_locations', listing),
                           ('update_location', update), ('delete_location', delete)]:
        monkeypatch.setattr(locations, function, fake)
    headers = {'x-csrf-token': 'csrf'}
    created = api.post('/api/locations', json=BASE, headers=headers)
    assert created.status_code == 201
    assert api.get('/api/locations').json() == [created.json()]
    assert api.get('/api/locations').headers['cache-control'] == 'private, no-store'
    assert api.get(f'/api/locations/{IDENT}').json() == created.json()
    assert api.get(f'/api/locations/{IDENT}').headers['cache-control'] == 'private, no-store'
    edited = api.put(f'/api/locations/{IDENT}', json=BASE | {'name': 'Home', 'revision': 1}, headers=headers)
    assert edited.status_code == 200 and edited.json()['revision'] == 2
    assert api.put(f'/api/locations/{IDENT}', json=BASE | {'revision': 1}, headers=headers).status_code == 409
    assert api.delete(f'/api/locations/{IDENT}?revision=1', headers=headers).status_code == 409
    identity['user'] = USER | {'id': str(uuid4())}
    assert api.get('/api/locations').json() == []
    assert api.get(f'/api/locations/{IDENT}').status_code == 404
    assert api.put(f'/api/locations/{IDENT}', json=BASE | {'revision': 2}, headers=headers).status_code == 404
    assert api.delete(f'/api/locations/{IDENT}?revision=2', headers=headers).status_code == 404
    identity['user'] = USER
    assert api.delete(f'/api/locations/{IDENT}?revision=2', headers=headers).status_code == 204
    assert api.get('/api/locations').json() == []


def test_client_cannot_supply_an_owner_or_skip_delete_revision(client):
    api, _ = client
    headers = {'x-csrf-token': 'csrf'}
    assert api.post('/api/locations', json=BASE | {'user_id': str(uuid4())}, headers=headers).status_code == 422
    assert api.delete(f'/api/locations/{IDENT}', headers=headers).status_code == 422
    assert api.get('/api/locations/not-a-uuid').status_code == 422


@pytest.mark.parametrize('operation', ['get', 'update', 'delete'])
def test_repository_queries_include_owner_and_hide_nonowned_records(operation):
    calls = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, sql, params):
            calls.append((sql, params))
            return SimpleNamespace(fetchone=lambda: (False,) if sql.startswith('SELECT EXISTS') else None)
    with pytest.raises(locations.LocationError) as error:
        if operation == 'get':
            locations.get_location(Connection, USER['id'], UUID(IDENT))
        elif operation == 'update':
            locations.update_location(Connection, USER['id'], UUID(IDENT), locations.LocationUpdate(**BASE, revision=1))
        else:
            locations.delete_location(Connection, USER['id'], UUID(IDENT), 1)
    assert error.value.status == 404
    assert all('user_id=%s' in sql and USER['id'] in params for sql, params in calls)


def test_duplicate_name_and_missing_schema_have_actionable_errors(client, monkeypatch):
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, *_):
            raise UniqueViolation()
    with pytest.raises(locations.LocationError) as error:
        locations.create_location(Connection, USER['id'], locations.LocationInput(**BASE))
    assert error.value.status == 409
    api, _ = client

    def missing(*_):
        raise UndefinedTable()
    monkeypatch.setattr(locations, 'list_locations', missing)
    response = api.get('/api/locations')
    assert response.status_code == 503 and 'python -m app.locations' in response.json()['detail']


def test_demo_locations_are_disabled(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as api:
        assert api.get('/api/locations').status_code == 503
