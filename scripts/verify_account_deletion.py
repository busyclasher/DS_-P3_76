"""FR-09 PostgreSQL deletion check using only its own temporary schema.

Requires DATABASE_URL; uses no MongoDB or application records.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
import os
import psycopg
from psycopg import sql
from app import accounts, audit, locations, plans

PASSWORD = 'integration-password'


def verify(connect):
    """Check account deletion: confirmation, session revocation, cascades, audit retention, rollback and a login race."""
    accounts.install_schema(connect)
    # Base account deletion must also work without the optional personal-data tables.
    legacy, token, csrf = accounts.register(connect, 'legacy', PASSWORD, 'Legacy')
    assert accounts.delete_account(connect, legacy['id'], token, csrf, PASSWORD, 'legacy') == 'deleted'
    locations.install_schema(connect)
    plans.install_schema(connect)
    audit.install_schema(connect)
    alice, token, csrf = accounts.register(connect, 'alice', PASSWORD, 'Alice')
    bob, bob_token, _ = accounts.register(connect, 'bob', PASSWORD, 'Bob')
    second = accounts.login(connect, 'alice', PASSWORD)
    for user in (alice, bob):
        locations.create_location(connect, user['id'], locations.LocationInput(name='Home', lat=1.3, lon=103.8))
        plans.create_plan(connect, user['id'], plans.PlanInput(name='Daily', destination='Home', lat=1.3, lon=103.8,
            arrival='2026-10-25T10:00:00+08:00', duration=60, radius=800, preference='balanced', history_days=30))
    with connect() as conn:
        audit.record(conn, alice, 'tariff', 'retained-example', 'create', None, {'id': 'retained-example', 'rules': {'label': 'Historical example'}})
    assert accounts.delete_account(connect, alice['id'], token, csrf, 'incorrect', 'alice') == 'invalid_credentials'
    assert accounts.current_user(connect, token) is not None
    assert accounts.delete_account(connect, alice['id'], token, csrf, PASSWORD, 'bob') == 'confirmation_mismatch'
    # A dependent-table failure must roll back user deletion and all cascades.
    with connect() as conn:
        conn.execute("""CREATE FUNCTION block_plan_fixture() RETURNS trigger LANGUAGE plpgsql AS $$
          BEGIN RAISE EXCEPTION 'fixture dependent failure'; END; $$;
          CREATE TRIGGER block_plan_fixture BEFORE DELETE ON parking_plan
          FOR EACH ROW EXECUTE FUNCTION block_plan_fixture();""")
    try:
        accounts.delete_account(connect, alice['id'], token, csrf, PASSWORD, 'alice')
    except psycopg.errors.RaiseException:
        pass
    else:
        raise AssertionError('Dependent failure did not abort deletion')
    assert accounts.current_user(connect, token) is not None
    assert len(locations.list_locations(connect, alice['id'])) == 1
    with connect() as conn:
        conn.execute('DROP TRIGGER block_plan_fixture ON parking_plan')
    assert accounts.delete_account(connect, alice['id'], token, csrf, PASSWORD, 'alice') == 'deleted'
    assert accounts.current_user(connect, token) is accounts.current_user(connect, second[1]) is None
    assert not locations.list_locations(connect, alice['id']) and not plans.list_plans(connect, alice['id'])
    assert accounts.current_user(connect, bob_token)['id'] == bob['id']
    assert len(locations.list_locations(connect, bob['id'])) == len(plans.list_plans(connect, bob['id'])) == 1
    event = audit.list_events(connect, actor='alice')['items'][0]
    assert event['actor_id'] == alice['id'] and event['actor_username'] == 'alice'
    assert accounts.delete_account(connect, alice['id'], token, csrf, PASSWORD, 'alice') == 'unauthenticated'
    # Concurrent login cannot leave a surviving session for a deleted user.
    race, race_token, race_csrf = accounts.register(connect, 'race', PASSWORD, 'Race')
    barrier = Barrier(2)

    def attempt(kind):
        """Log in or delete, starting together with the other thread."""
        barrier.wait(timeout=10)
        return accounts.login(connect, 'race', PASSWORD) if kind == 'login' else accounts.delete_account(
            connect, race['id'], race_token, race_csrf, PASSWORD, 'race')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ['login', 'delete']))
    assert results[1] == 'deleted'
    if results[0]:
        assert accounts.current_user(connect, results[0][1]) is None
    with connect() as conn:
        assert conn.execute('SELECT count(*) FROM auth_session WHERE user_id=%s', (race['id'],)).fetchone()[0] == 0
    print('PASS: deletion, password/username confirmation, all-session revocation, optional-table compatibility, owner cascades, audit retention, rollback and concurrent login')


def main():
    """Run the check in a new temporary schema and drop it afterwards."""
    url = os.environ['DATABASE_URL']
    schema = 'account_delete_check_' + uuid4().hex
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))

    def connect():
        """Open a connection whose search path is the temporary schema."""
        return psycopg.connect(url, options=f'-csearch_path={schema}', connect_timeout=5)
    try:
        verify(connect)
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


if __name__ == '__main__':
    main()
