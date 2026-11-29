"""Favourites API contracts and owner-scoped read model using controlled doubles."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import UndefinedTable

from app import accounts, favourites
from app.main import app

USER = {'id': 'alice', 'username': 'alice', 'display_name': 'Alice', 'role': 'user'}
STAMP = datetime(2026, 11, 9, tzinfo=timezone.utc)


@pytest.fixture
def client(monkeypatch):
    """Demo-mode API client with a fake live store and a changeable signed-in user."""
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    identity = {'user': USER.copy()}
    monkeypatch.setattr(accounts, 'current_user', lambda *_: identity['user'])
    monkeypatch.setattr(accounts, 'valid_csrf', lambda _, token, csrf: token == 'session' and csrf == 'csrf')
    with TestClient(app, raise_server_exceptions=False) as api:
        api.app.state.store = SimpleNamespace(mode='live', connect=object(), close=lambda: None)
        api.cookies.set('parksmart_session', 'session')
        api.cookies.set('parksmart_csrf', 'csrf')
        yield api, identity


ENDPOINTS = [('GET', '/api/favourites', None),
             ('POST', '/api/favourites', {'carpark_id': 'A1'}),
             ('DELETE', '/api/favourites/A1', None)]


@pytest.mark.parametrize('method,path,body', ENDPOINTS)
def test_requires_sign_in_and_private_cache_controls(client, method, path, body):
    api, identity = client
    identity['user'] = None
    result = api.request(method, path, json=body)
    assert result.status_code == 401
    assert result.headers['cache-control'] == 'private, no-store'


@pytest.mark.parametrize('method,path,body', ENDPOINTS[1:])
def test_writes_require_csrf_and_same_origin(client, method, path, body):
    api, _ = client
    for headers in ({}, {'x-csrf-token': 'wrong'},
                    {'x-csrf-token': 'csrf', 'origin': 'https://elsewhere.example'}):
        result = api.request(method, path, json=body, headers=headers)
        assert result.status_code == 403
        assert result.headers['cache-control'] == 'private, no-store'


def test_memberships_use_session_owner_and_writes_are_idempotent(client, monkeypatch):
    api, identity = client
    rows = {}

    def add(_, owner, ident):
        return rows.setdefault((owner, ident), {'carpark_id': ident, 'created_at': STAMP})

    def listing(_, owner):
        return [row for (user, _), row in rows.items() if user == owner]

    def remove(_, owner, ident):
        return rows.pop((owner, ident), None) is not None

    monkeypatch.setattr(favourites, 'add_favourite', add)
    monkeypatch.setattr(favourites, 'favourite_details', listing)
    monkeypatch.setattr(favourites, 'remove_favourite', remove)
    headers = {'x-csrf-token': 'csrf'}
    first = api.post('/api/favourites', json={'carpark_id': 'A1'}, headers=headers)
    assert first.status_code == 200
    assert first.headers['cache-control'] == 'private, no-store'
    assert api.post('/api/favourites', json={'carpark_id': 'A1'}, headers=headers).json() == first.json()
    assert api.get('/api/favourites').json() == [first.json()]
    identity['user'] = USER | {'id': 'bob'}
    assert api.get('/api/favourites').json() == []
    assert api.delete('/api/favourites/A1', headers=headers).status_code == 204
    identity['user'] = USER
    assert api.get('/api/favourites').json() == [first.json()]
    for _ in range(2):
        result = api.delete('/api/favourites/A1', headers=headers)
        assert result.status_code == 204 and result.content == b''
        assert result.headers['cache-control'] == 'private, no-store'
    assert api.get('/api/favourites').json() == []


@pytest.mark.parametrize('body', [{'carpark_id': ''}, {'carpark_id': 'x' * 101},
                                {'carpark_id': 'A1', 'user_id': 'bob'},
                                {'carpark_id': 'A1', 'cost': 2}])
def test_rejects_extra_owner_and_quote_fields(client, body):
    result = client[0].post('/api/favourites', json=body, headers={'x-csrf-token': 'csrf'})
    assert result.status_code == 422
    assert result.headers['cache-control'] == 'private, no-store'


@pytest.mark.parametrize('error,status', [(favourites.FavouriteError('Car park not found'), 404),
                                        (favourites.FavouriteError('Retry addition', 409), 409),
                                        (UndefinedTable('missing'), 503),
                                        (RuntimeError('private database diagnostics'), 503)])
def test_failures_are_private_and_missing_setup_is_actionable(client, monkeypatch, error, status):
    def failed(*_):
        raise error
    monkeypatch.setattr(favourites, 'favourite_details', failed)
    result = client[0].get('/api/favourites')
    assert result.status_code == status
    assert result.headers['cache-control'] == 'private, no-store'
    assert 'private database diagnostics' not in result.text
    if isinstance(error, UndefinedTable):
        assert 'app.schema check' in result.json()['detail']


@pytest.mark.parametrize('managed', [False, True])
def test_details_join_reference_without_filtering_inactive_memberships(monkeypatch, managed):
    queries = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, query, params):
            queries.append((query, params))
            return SimpleNamespace(fetchall=lambda: [('A1', STAMP, 'Shared address', 1.3, 103.8, False)])
    monkeypatch.setattr(favourites, 'management_ready', lambda _: managed)
    rows = favourites.favourite_details(Connection, 'alice')
    assert rows == [dict(carpark_id='A1', created_at=STAMP, address='Shared address',
                         lat=1.3, lon=103.8, active=False)]
    assert len(queries) == 1
    query, params = queries[0]
    assert params == ('alice',) and 'WHERE f.user_id=%s' in query
    assert 'JOIN carpark c' in query and 'ORDER BY f.created_at DESC,f.carpark_id' in query
    assert ('LEFT JOIN carpark_management' in query) is managed
    assert 'WHERE COALESCE' not in query


def test_demo_mode_has_no_account_favourites(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as api:
        assert api.get('/api/favourites').status_code == 503
