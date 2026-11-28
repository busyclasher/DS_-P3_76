"""Check real PostgreSQL saved-plan CRUD in a unique temporary schema.

Uses DATABASE_URL; does not require MongoDB or change application records.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
import os

import psycopg
from psycopg import sql

from app import accounts, plans


def verify(connect):
    """Exercise parking-plan create, read, update and delete, owner isolation, revisions and races."""
    alice, _, _ = accounts.register(connect, 'alice', 'integration-password', 'Alice')
    bob, _, _ = accounts.register(connect, 'bob', 'integration-password', 'Bob')
    base = dict(name='Office', destination='Office destination', lat=1.2847, lon=103.8324,
                arrival='2026-10-26T18:00:00+08:00', duration=90, radius=2000, preference='cost', history_days=90)
    payload = plans.PlanInput(**base)
    created = plans.create_plan(connect, alice['id'], payload)
    ident = created['id']
    # A repeat additive setup must preserve saved data and its ownership.
    plans.install_schema(connect)
    assert plans.get_plan(connect, alice['id'], ident) == created
    assert plans.list_plans(connect, bob['id']) == []

    def rejects(status, action):
        """Assert that the action fails with this HTTP status."""
        try:
            action()
        except plans.PlanError as exc:
            assert exc.status == status, (exc.status, status)
        else:
            raise AssertionError('Expected operation rejection')

    rejects(409, lambda: plans.create_plan(connect, alice['id'], plans.PlanInput(**(base | {'name': 'office'}))))
    # Different owners can use the same name, but cannot read/change/delete each other's record.
    plans.create_plan(connect, bob['id'], payload)
    updated_payload = plans.PlanUpdate(**(base | {'name': 'Home', 'lat': 1.31, 'lon': 103.85}), revision=1)
    rejects(404, lambda: plans.get_plan(connect, bob['id'], ident))
    rejects(404, lambda: plans.update_plan(connect, bob['id'], ident, updated_payload))
    rejects(404, lambda: plans.delete_plan(connect, bob['id'], ident, 1))
    edited = plans.update_plan(connect, alice['id'], ident, updated_payload)
    assert edited['name'] == 'Home' and edited['revision'] == 2
    assert edited['created_at'] == created['created_at']
    assert plans.get_plan(connect, alice['id'], ident)['lat'] == 1.31
    assert (edited['duration'], edited['radius'], edited['preference'], edited['history_days']) == (90, 2000, 'cost', 90)
    assert 'amount' not in edited and 'availability' not in edited
    rejects(409, lambda: plans.update_plan(connect, alice['id'], ident, updated_payload))
    rejects(409, lambda: plans.delete_plan(connect, alice['id'], ident, 1))
    plans.delete_plan(connect, alice['id'], ident, 2)
    assert plans.list_plans(connect, alice['id']) == []
    rejects(404, lambda: plans.get_plan(connect, alice['id'], ident))

    # Concurrent same-name creates must serialize through the unique owner/name index.
    barrier = Barrier(2)

    def create_race(_):
        """One of two concurrent creates with the same name; returns 'saved' or the refusal status."""
        barrier.wait(timeout=10)
        try:
            plans.create_plan(connect, alice['id'], payload)
            return 'saved'
        except plans.PlanError as exc:
            return exc.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create_race, range(2)))
    assert sorted(results, key=str) == [409, 'saved'], results
    assert len(plans.list_plans(connect, alice['id'])) == 1
    with connect() as conn:
        conn.execute('DELETE FROM app_user WHERE id=%s', (bob['id'],))
        assert conn.execute('SELECT count(*) FROM parking_plan WHERE user_id=%s', (bob['id'],)).fetchone()[0] == 0


def main():
    """Run the check in a new temporary schema and drop it afterwards."""
    schema = 'plans_check_' + uuid4().hex
    url = os.environ['DATABASE_URL']
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))

    def connect():
        """Open a connection whose search path is the temporary schema."""
        return psycopg.connect(url, options=f'-csearch_path={schema}', connect_timeout=5)
    try:
        accounts.install_schema(connect)
        plans.install_schema(connect)
        verify(connect)
        print('PASS: saved-plan CRUD, persistence, ownership isolation, duplicate names, revision conflicts, idempotent setup and account cascade')
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


if __name__ == '__main__':
    main()
