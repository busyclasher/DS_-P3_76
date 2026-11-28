"""Parking plans: validation, sign-in and CSRF checks, owner scoping, revisions and arrival time zones."""
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import UndefinedTable, UniqueViolation
from pydantic import ValidationError

from app import accounts, plans
from app.main import app

USER = {'id': str(uuid4()), 'username': 'alice', 'display_name': 'Alice', 'role': 'user'}
IDENT = str(uuid4())
BASE = {'name': 'Office', 'destination': 'Office destination', 'lat': 1.2847, 'lon': 103.8324,
        'arrival': '2026-10-26T18:00:00+08:00', 'duration': 90, 'radius': 2000, 'preference': 'cost', 'history_days': 90}


@pytest.mark.parametrize('change', [
    {'name': '  '}, {'name': 'x' * 61}, {'lat': 0}, {'lon': 0},
    {'lat': float('nan')}, {'lon': float('inf')},
    {'user_id': 'someone-else'}, {'id': str(uuid4())}, {'revision': 3},
])
def test_plan_validation(change):
    with pytest.raises(ValidationError):
        plans.PlanInput.model_validate(BASE | change)


def test_plan_labels_are_trimmed_and_revision_is_strict():
    assert plans.PlanInput(**(BASE | {'name': ' Office '})).name == 'Office'
    with pytest.raises(ValidationError):
        plans.PlanUpdate(**BASE, revision=True)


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


ENDPOINTS = [('GET', '/api/plans', None), ('POST', '/api/plans', BASE),
             ('GET', f'/api/plans/{IDENT}', None),
             ('PUT', f'/api/plans/{IDENT}', BASE | {'revision': 1}),
             ('DELETE', f'/api/plans/{IDENT}?revision=1', None)]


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
            raise plans.PlanError(404, 'Saved plan not found')
        return item[1]

    def listing(_connect, owner):
        return [row for user, row in records.values() if user == owner]

    def update(conn, owner, ident, payload):
        old = get(conn, owner, ident)
        if old['revision'] != payload.revision:
            raise plans.PlanError(409, 'Reload before trying again')
        records[str(ident)] = (owner, old | payload.model_dump() | {'revision': old['revision'] + 1})
        return records[str(ident)][1]

    def delete(conn, owner, ident, revision):
        old = get(conn, owner, ident)
        if old['revision'] != revision:
            raise plans.PlanError(409, 'Reload before trying again')
        del records[str(ident)]
    for function, fake in [('create_plan', create), ('get_plan', get), ('list_plans', listing),
                           ('update_plan', update), ('delete_plan', delete)]:
        monkeypatch.setattr(plans, function, fake)
    headers = {'x-csrf-token': 'csrf'}
    created = api.post('/api/plans', json=BASE, headers=headers)
    assert created.status_code == 201
    assert api.get('/api/plans').json() == [created.json()]
    assert api.get('/api/plans').headers['cache-control'] == 'private, no-store'
    assert api.get(f'/api/plans/{IDENT}').json() == created.json()
    assert api.get(f'/api/plans/{IDENT}').headers['cache-control'] == 'private, no-store'
    edited = api.put(f'/api/plans/{IDENT}', json=BASE | {'name': 'Home', 'revision': 1}, headers=headers)
    assert edited.status_code == 200 and edited.json()['revision'] == 2
    assert api.put(f'/api/plans/{IDENT}', json=BASE | {'revision': 1}, headers=headers).status_code == 409
    assert api.delete(f'/api/plans/{IDENT}?revision=1', headers=headers).status_code == 409
    identity['user'] = USER | {'id': str(uuid4())}
    assert api.get('/api/plans').json() == []
    assert api.get(f'/api/plans/{IDENT}').status_code == 404
    assert api.put(f'/api/plans/{IDENT}', json=BASE | {'revision': 2}, headers=headers).status_code == 404
    assert api.delete(f'/api/plans/{IDENT}?revision=2', headers=headers).status_code == 404
    identity['user'] = USER
    assert api.delete(f'/api/plans/{IDENT}?revision=2', headers=headers).status_code == 204
    assert api.get('/api/plans').json() == []


def test_client_cannot_supply_an_owner_or_skip_delete_revision(client):
    api, _ = client
    headers = {'x-csrf-token': 'csrf'}
    assert api.post('/api/plans', json=BASE | {'user_id': str(uuid4())}, headers=headers).status_code == 422
    assert api.delete(f'/api/plans/{IDENT}', headers=headers).status_code == 422
    assert api.get('/api/plans/not-a-uuid').status_code == 422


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
    with pytest.raises(plans.PlanError) as error:
        if operation == 'get':
            plans.get_plan(Connection, USER['id'], UUID(IDENT))
        elif operation == 'update':
            plans.update_plan(Connection, USER['id'], UUID(IDENT), plans.PlanUpdate(**BASE, revision=1))
        else:
            plans.delete_plan(Connection, USER['id'], UUID(IDENT), 1)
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
    with pytest.raises(plans.PlanError) as error:
        plans.create_plan(Connection, USER['id'], plans.PlanInput(**BASE))
    assert error.value.status == 409
    api, _ = client

    def missing(*_):
        raise UndefinedTable()
    monkeypatch.setattr(plans, 'list_plans', missing)
    response = api.get('/api/plans')
    assert response.status_code == 503 and 'python -m app.plans' in response.json()['detail']


def test_demo_plans_are_disabled(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as api:
        assert api.get('/api/plans').status_code == 503


@pytest.mark.parametrize('change', [
    {'duration': 0}, {'duration': 1441}, {'duration': 90.5}, {'radius': 99}, {'radius': 5001},
    {'radius': True}, {'preference': 'other'}, {'history_days': 14}, {'arrival': 'bad'},
    {'arrival': 12345}, {'arrival': '9999-12-31T23:59:59-12:00'},
    {'amount': 10}, {'availability': {'available': 50}},
])
def test_plan_settings_and_stale_result_fields_are_rejected(change):
    with pytest.raises(ValidationError):
        plans.PlanInput.model_validate(BASE | change)


def test_plan_arrival_timezone_and_expired_plans_are_preserved():
    local = plans.PlanInput(**BASE)
    utc = plans.PlanInput(**(BASE | {'arrival': '2026-10-26T10:00:59Z'}))
    assert local.arrival == utc.arrival
    assert local.arrival.isoformat() == '2026-10-26T18:00:00+08:00'
    naive = plans.PlanInput(**(BASE | {'arrival': '2026-10-26T18:00:00'}))
    assert naive.arrival == local.arrival
    old = plans.PlanInput(**(BASE | {'arrival': '2020-01-01T12:00:00'}))
    assert old.arrival.year == 2020  # Saving a plan does not silently reschedule it.
