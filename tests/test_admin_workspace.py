"""Administrator workspace overview and the private, uncached administrator responses."""
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from app import accounts, admin, carparks, tariffs
from app.main import app

USER = {'id': 'admin-id', 'username': 'operator', 'display_name': 'Operator', 'role': 'admin'}


@pytest.mark.parametrize('missing', [set(), {'admin_event'}, {'carpark_management'}, {'carpark'}, {'rate_schedule'}, set(admin.TABLES)])
def test_overview_reports_read_and_write_setup_separately(missing):
    calls = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, query, params=()):
            calls.append((query, params))
            return SimpleNamespace(fetchone=lambda: tuple(table not in missing for table in admin.TABLES))
    data = admin.overview(Connection, USER | {'password_hash': 'secret', 'token': 'never expose'})
    modules = {item['id']: item for item in data['modules']}
    assert data['user'] == USER and len(calls) == 2
    assert calls[0][0] == 'SET LOCAL statement_timeout = 5000'
    assert calls[1][1] == admin.TABLES
    assert modules['monitoring']['available'] and not modules['monitoring']['can_edit']
    assert modules['history']['available'] == ('admin_event' not in missing)
    if missing == {'admin_event'}:
        for ident in ('carparks', 'tariffs'):
            assert modules[ident]['available'] and not modules[ident]['can_edit']
            assert 'before edits' in modules[ident]['note']
    elif missing == {'carpark_management'}:
        assert not modules['carparks']['available'] and modules['tariffs']['can_edit']
    elif not missing:
        assert modules['carparks']['can_edit'] and modules['tariffs']['can_edit']
    elif 'carpark' in missing or 'rate_schedule' in missing:
        assert not modules['carparks']['available'] and not modules['tariffs']['available']
    assert 'secret' not in str(data) and 'never expose' not in str(data)


@pytest.fixture
def client(monkeypatch):
    """Demo-mode API client with a fake live store and a changeable signed-in user."""
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    identity = {'user': USER}
    monkeypatch.setattr(accounts, 'current_user', lambda *_: identity['user'])

    class Store:
        mode = 'live'
        connect = object()

        def close(self):
            pass
    with TestClient(app) as api:
        api.app.state.store = Store()
        yield api, identity


@pytest.mark.parametrize('path', ['/api/admin/overview', '/api/admin/carparks', '/api/admin/carparks/A',
    '/api/admin/tariffs', '/api/admin/tariffs/standard', '/api/admin/events', '/api/admin/monitoring'])
def test_all_admin_reads_are_private_even_when_access_is_denied(client, path):
    api, identity = client
    for user, status in [(None, 401), (USER | {'role': 'user'}, 403)]:
        identity['user'] = user
        response = api.get(path)
        assert response.status_code == status and response.headers['cache-control'] == 'private, no-store'


def test_workspace_api_binds_authenticated_admin_and_public_shell_has_no_identity(client, monkeypatch):
    api, _ = client
    calls = []

    def overview(connect, user):
        calls.append(user)
        return {'user': user, 'modules': []}
    monkeypatch.setattr(admin, 'overview', overview)
    shell = api.get('/admin')
    assert shell.status_code == 200 and 'admin-id' not in shell.text
    response = api.get('/api/admin/overview')
    assert response.status_code == 200 and response.json()['user'] == USER and calls == [USER]
    assert response.headers['cache-control'] == 'private, no-store'
    assert api.post('/api/admin/overview').status_code == 405


def test_existing_successful_admin_reads_receive_private_cache_headers(client, monkeypatch):
    api, _ = client
    monkeypatch.setattr(tariffs, 'list_tariffs', lambda *_: [])
    monkeypatch.setattr(tariffs, 'get_tariff', lambda *_: {'id': 'standard'})
    monkeypatch.setattr(tariffs, 'list_carparks', lambda *_: [])
    monkeypatch.setattr(carparks, 'get_carpark', lambda *_: {'id': 'A'})
    for path in ['/api/admin/tariffs', '/api/admin/tariffs/standard', '/api/admin/carparks', '/api/admin/carparks/A']:
        response = api.get(path)
        assert response.status_code == 200 and response.headers['cache-control'] == 'private, no-store'


def test_demo_workspace_api_is_unavailable_and_private(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as api:
        assert api.get('/admin').status_code == 200
        response = api.get('/api/admin/overview')
        assert response.status_code == 503 and response.headers['cache-control'] == 'private, no-store'


def test_unexpected_admin_service_failure_is_also_private(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    monkeypatch.setattr(accounts, 'current_user', lambda *_: USER)

    def unavailable(*_):
        raise RuntimeError('internal service detail')
    monkeypatch.setattr(admin, 'overview', unavailable)

    class Store:
        mode = 'live'
        connect = object()

        def close(self):
            pass
    with TestClient(app, raise_server_exceptions=False) as api:
        api.app.state.store = Store()
        response = api.get('/api/admin/overview')
        assert response.status_code == 503 and response.headers['cache-control'] == 'private, no-store'
        assert 'internal service detail' not in response.text
