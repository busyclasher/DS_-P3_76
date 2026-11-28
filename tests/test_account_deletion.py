"""Account deletion: password and username confirmation, lockout, rollback and the DELETE /api/account/me route."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from app import accounts
from app.main import app

USER = {'id': 'user-a', 'username': 'alice', 'display_name': 'Alice', 'role': 'user'}
PASSWORD = 'a correct long password'


class Transaction:
    """Fake PostgreSQL transaction holding one user and session, recording every statement."""
    def __init__(self):
        self.user = [USER['id'], USER['username'], 'stored-hash', 0, None]
        self.session = accounts.token_digest('csrf')
        self.calls = []
        self.deleted = []
        self.fail = False

    def __enter__(self):
        self.original = deepcopy((self.user, self.deleted))
        return self

    def __exit__(self, kind, *_):
        if kind:
            self.user, self.deleted = self.original

    def execute(self, sql, params):
        self.calls.append((sql, params))
        value = None
        if sql.startswith('SELECT id,username,password_hash'):
            assert sql.endswith('FOR UPDATE') and params == (USER['id'],)
            value = tuple(self.user) if self.user else None
        elif sql.startswith('SELECT csrf_hash'):
            assert 'user_id=%s' in sql and 'expires_at>now()' in sql
            assert params == (accounts.token_digest('session'), USER['id'])
            value = (self.session,) if self.session is not None else None
        elif sql.startswith('UPDATE app_user SET failed_logins'):
            self.user[3], self.user[4] = params[:2]
        elif sql.startswith('DELETE FROM app_user'):
            assert params == (USER['id'],)
            if self.fail:
                raise RuntimeError('dependent record failure')
            self.deleted.append(params[0])
            self.user = None
        else:
            raise AssertionError(sql)
        return SimpleNamespace(fetchone=lambda: value)


@pytest.fixture
def transaction(monkeypatch):
    """A fake transaction with password checks stubbed to compare against PASSWORD."""
    monkeypatch.setattr(accounts, 'verify_password', lambda password, _: password == PASSWORD)
    monkeypatch.setattr(accounts, '_dummy_verify', lambda _: None)
    return Transaction()


def delete(conn, **overrides):
    """Call delete_account on the fake transaction, overriding any of the default arguments."""
    values = dict(user_id=USER['id'], token='session', csrf='csrf', password=PASSWORD, confirmation='alice') | overrides
    return accounts.delete_account(lambda: conn, **values)


def test_authenticated_owner_is_locked_rechecked_and_deleted(transaction):
    assert delete(transaction) == 'deleted'
    assert transaction.deleted == [USER['id']]
    assert [sql.split()[0] for sql, _ in transaction.calls] == ['SELECT', 'SELECT', 'DELETE']
    assert not any('saved_location' in sql or 'parking_plan' in sql for sql, _ in transaction.calls)


@pytest.mark.parametrize('change', [{'token': None}, {'csrf': None}, {'csrf': 'invalid'}, {'confirmation': 'ALICE'}, {'password': 'wrong'}])
def test_invalid_session_confirmation_or_password_cannot_delete(transaction, change):
    assert delete(transaction, **change) != 'deleted'
    assert transaction.deleted == [] and transaction.user is not None


def test_deleted_user_or_expired_session_cannot_delete(transaction):
    transaction.session = None
    assert delete(transaction) == 'unauthenticated'
    transaction.user = None
    assert delete(transaction) == 'unauthenticated'
    assert not transaction.deleted


def test_bad_password_counts_commit_and_lockout_blocks_correct_password(transaction):
    for attempt in range(5):
        assert delete(transaction, password='wrong') == 'invalid_credentials'
        assert not transaction.deleted
        if attempt < 4:
            assert transaction.user[3] == attempt + 1
    assert transaction.user[3] == 0 and transaction.user[4] > datetime.now(timezone.utc)
    assert delete(transaction) == 'invalid_credentials'
    transaction.user[4] = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert delete(transaction) == 'deleted'


def test_deletion_error_rolls_back_and_can_be_retried(transaction):
    transaction.fail = True
    with pytest.raises(RuntimeError):
        delete(transaction)
    assert transaction.user is not None and not transaction.deleted
    transaction.fail = False
    assert delete(transaction) == 'deleted'


@pytest.fixture
def client(monkeypatch):
    """Demo-mode API client whose signed-in user and store can be changed by each test."""
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    identity = {'user': USER}
    monkeypatch.setattr(accounts, 'current_user', lambda *_: identity['user'])
    monkeypatch.setattr(accounts, 'valid_csrf', lambda _, token, csrf: token == 'session' and csrf == 'csrf')

    class Store:
        mode = 'live'
        connect = object()

        def close(self):
            pass
    with TestClient(app) as api:
        api.app.state.store = Store()
        api.cookies.set('parksmart_session', 'session')
        api.cookies.set('parksmart_csrf', 'csrf')
        yield api, identity


def request(api, **kwargs):
    """Send the account deletion request with the default payload unless one is given."""
    return api.request('DELETE', '/api/account/me', json=kwargs.pop('payload', {'password': PASSWORD, 'confirmation': 'alice'}), **kwargs)


def test_delete_endpoint_requires_session_csrf_and_origin(client, monkeypatch):
    api, identity = client
    calls = []
    monkeypatch.setattr(accounts, 'delete_account', lambda *_: calls.append(True))
    assert request(api).status_code == 403
    assert request(api, headers={'x-csrf-token': 'bad'}).status_code == 403
    assert request(api, headers={'x-csrf-token': 'csrf', 'origin': 'https://elsewhere.example'}).status_code == 403
    identity['user'] = None
    assert request(api, headers={'x-csrf-token': 'csrf'}).status_code == 401
    assert calls == []


def test_delete_endpoint_binds_owner_and_clears_cookies(client, monkeypatch):
    api, _ = client

    def operation(connect, user_id, token, csrf, password, confirmation):
        assert user_id == USER['id'] and token == 'session' and csrf == 'csrf'
        assert password == PASSWORD and confirmation == 'alice'
        return 'deleted'
    monkeypatch.setattr(accounts, 'delete_account', operation)
    response = request(api, headers={'x-csrf-token': 'csrf'})
    assert response.status_code == 204 and not response.content
    cookies = response.headers.get_list('set-cookie')
    assert len(cookies) == 2 and all('Max-Age=0' in cookie for cookie in cookies)
    assert response.headers['cache-control'] == 'private, no-store'


@pytest.mark.parametrize('outcome,status', [('invalid_credentials', 403), ('confirmation_mismatch', 422), ('unauthenticated', 401)])
def test_failed_deletion_retains_cookies(client, monkeypatch, outcome, status):
    api, _ = client
    monkeypatch.setattr(accounts, 'delete_account', lambda *_: outcome)
    response = request(api, headers={'x-csrf-token': 'csrf'})
    assert response.status_code == status and 'set-cookie' not in response.headers


@pytest.mark.parametrize('change', [{'password': ''}, {'password': 'x' * 129}, {'confirmation': ''}, {'user_id': 'someone-else'}, {'role': 'admin'}])
def test_delete_payload_rejects_empty_excessive_and_spoofed_fields(client, change):
    api, _ = client
    response = request(api, payload={'password': PASSWORD, 'confirmation': 'alice'} | change, headers={'x-csrf-token': 'csrf'})
    assert response.status_code == 422
