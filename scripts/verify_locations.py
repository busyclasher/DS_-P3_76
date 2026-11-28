"""Check real PostgreSQL saved-location CRUD in a unique temporary schema.

Uses DATABASE_URL; does not require MongoDB or change application records.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
import os

import psycopg
from psycopg import sql

from app import accounts, locations


def verify(connect):
    """Exercise saved-location create, read, update and delete, owner isolation, revisions and races."""
    alice, _, _ = accounts.register(connect, 'alice', 'integration-password', 'Alice')
    bob, _, _ = accounts.register(connect, 'bob', 'integration-password', 'Bob')
    payload = locations.LocationInput(name='Office', lat=1.2847, lon=103.8324)
    created = locations.create_location(connect, alice['id'], payload)
    ident = created['id']
    # A repeat additive setup must preserve saved data and its ownership.
    locations.install_schema(connect)
    assert locations.get_location(connect, alice['id'], ident) == created
    assert locations.list_locations(connect, bob['id']) == []

    def rejects(status, action):
        """Assert that the action fails with this HTTP status."""
        try:
            action()
        except locations.LocationError as exc:
            assert exc.status == status, (exc.status, status)
        else:
            raise AssertionError('Expected operation rejection')

    rejects(409, lambda: locations.create_location(connect, alice['id'], locations.LocationInput(name='office', lat=1.3, lon=103.8)))
    # Different owners can use the same name, but cannot read/change/delete each other's record.
    locations.create_location(connect, bob['id'], payload)
    updated_payload = locations.LocationUpdate(name='Home', lat=1.31, lon=103.85, revision=1)
    rejects(404, lambda: locations.get_location(connect, bob['id'], ident))
    rejects(404, lambda: locations.update_location(connect, bob['id'], ident, updated_payload))
    rejects(404, lambda: locations.delete_location(connect, bob['id'], ident, 1))
    edited = locations.update_location(connect, alice['id'], ident, updated_payload)
    assert edited['name'] == 'Home' and edited['revision'] == 2
    assert edited['created_at'] == created['created_at']
    assert locations.get_location(connect, alice['id'], ident)['lat'] == 1.31
    rejects(409, lambda: locations.update_location(connect, alice['id'], ident, updated_payload))
    rejects(409, lambda: locations.delete_location(connect, alice['id'], ident, 1))
    locations.delete_location(connect, alice['id'], ident, 2)
    assert locations.list_locations(connect, alice['id']) == []
    rejects(404, lambda: locations.get_location(connect, alice['id'], ident))

    # Concurrent same-name creates must serialize through the unique owner/name index.
    barrier = Barrier(2)

    def create_race(_):
        """One of two concurrent creates with the same name; returns 'saved' or the refusal status."""
        barrier.wait(timeout=10)
        try:
            locations.create_location(connect, alice['id'], payload)
            return 'saved'
        except locations.LocationError as exc:
            return exc.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create_race, range(2)))
    assert sorted(results, key=str) == [409, 'saved'], results
    assert len(locations.list_locations(connect, alice['id'])) == 1
    with connect() as conn:
        conn.execute('DELETE FROM app_user WHERE id=%s', (bob['id'],))
        assert conn.execute('SELECT count(*) FROM saved_location WHERE user_id=%s', (bob['id'],)).fetchone()[0] == 0


def main():
    """Run the check in a new temporary schema and drop it afterwards."""
    schema = 'locations_check_' + uuid4().hex
    url = os.environ['DATABASE_URL']
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))

    def connect():
        """Open a connection whose search path is the temporary schema."""
        return psycopg.connect(url, options=f'-csearch_path={schema}', connect_timeout=5)
    try:
        accounts.install_schema(connect)
        locations.install_schema(connect)
        verify(connect)
        print('PASS: saved-location CRUD, persistence, ownership isolation, duplicate names, revision conflicts, idempotent setup and account cascade')
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


if __name__ == '__main__':
    main()
