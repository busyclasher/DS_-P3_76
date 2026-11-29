"""Real PostgreSQL tariff smoke check in an isolated, temporary schema.

Run with DATABASE_URL set, e.g. inside the API container. Does not use MongoDB.
Creates and drops only a uniquely named schema owned by this check.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4
import os

import psycopg
from psycopg import sql

from app import audit, tariffs
from app.domain import estimate_cost
from app.store import LiveStore
from scripts.schema_fixture import install_current_schema


def verify(connect):
    """Exercise tariff creation, edits, archiving, assignment and concurrent archive or assignment."""
    audit.install_schema(connect)
    actor = {'username': 'tariff-integration-check'}
    base = dict(label='Integration tariff', cents_per_minute=3, night_cap_cents=500,
                verified=True, verification_source='Synthetic integration fixture')
    payload = tariffs.TariffCreate(id='test-rate', **base)
    created = tariffs.create_tariff(connect, payload, actor)
    assert created['revision'] == 1 and created['assigned_carparks'] == 0
    assert tariffs.get_tariff(connect, 'test-rate')['rules']['verified_by'] == actor['username']
    assert len(tariffs.list_tariffs(connect)) == 2

    def rejects(status, action):
        """Assert that the action fails with this HTTP status."""
        try:
            action()
        except tariffs.TariffError as exc:
            assert exc.status == status, (exc.status, status)
        else:
            raise AssertionError('Expected operation rejection')

    rejects(409, lambda: tariffs.create_tariff(connect, payload, actor))
    rejects(404, lambda: tariffs.get_tariff(connect, 'missing'))
    park = dict(id='TEST-A', address='Integration fixture', lat=1.3, lon=103.8,
                type='SURFACE CAR PARK', night_parking='YES', short_term='WHOLE DAY')
    store = SimpleNamespace(connect=connect)
    LiveStore.upsert_parks(store, [park])
    assigned = tariffs.assign_tariff(connect, 'TEST-A', tariffs.Assignment(tariff_id='test-rate', expected_tariff_id='standard'), actor)
    assert assigned['tariff_id'] == 'test-rate'
    assert tariffs.get_tariff(connect, 'test-rate')['assigned_carparks'] == 1
    rejects(409, lambda: tariffs.archive_tariff(connect, 'test-rate', tariffs.ArchiveUpdate(archived=True, revision=1), actor))
    rejects(409, lambda: tariffs.archive_tariff(connect, 'standard', tariffs.ArchiveUpdate(archived=True, revision=0), actor))
    rejects(409, lambda: tariffs.assign_tariff(connect, 'TEST-A', tariffs.Assignment(tariff_id='standard', expected_tariff_id='standard'), actor))
    rejects(404, lambda: tariffs.assign_tariff(connect, 'missing', tariffs.Assignment(tariff_id='standard', expected_tariff_id=None), actor))
    saved = tariffs.update_tariff(connect, 'test-rate', tariffs.TariffUpdate(**(base | {'cents_per_minute': 4}), revision=1), actor)
    assert saved['revision'] == 2
    rejects(409, lambda: tariffs.update_tariff(connect, 'test-rate', tariffs.TariffUpdate(**base, revision=1), actor))
    # Re-imports must preserve custom assignments; cost estimation uses the edited rate.
    LiveStore.upsert_parks(store, [park])
    with connect() as conn:
        rate = conn.execute("SELECT tariff_rules(rate_id) FROM carpark_tariff "
                            "WHERE carpark_id=%s AND vehicle_category_id='C'", ('TEST-A',)).fetchone()[0]
    assert estimate_cost(rate, '2026-10-26T12:00', 60)['amount'] == 2.4
    assert LiveStore.costs(store, [{'id': 'TEST-A'}], '2026-10-26T12:00', 60)['TEST-A'] == \
        estimate_cost(rate, '2026-10-26T12:00', 60)
    tariffs.assign_tariff(connect, 'TEST-A', tariffs.Assignment(tariff_id='standard', expected_tariff_id='test-rate'), actor)
    archived = tariffs.archive_tariff(connect, 'test-rate', tariffs.ArchiveUpdate(archived=True, revision=2), actor)
    assert archived['archived'] is True
    rejects(409, lambda: tariffs.assign_tariff(connect, 'TEST-A', tariffs.Assignment(tariff_id='test-rate', expected_tariff_id='standard'), actor))
    restored = tariffs.archive_tariff(connect, 'test-rate', tariffs.ArchiveUpdate(archived=False, revision=3), actor)
    assert restored['archived'] is False and restored['revision'] == 4
    assert tariffs.list_carparks(connect)[0]['tariff_id'] == 'standard'

    # Simultaneous archive/assignment: the row lock must allow exactly one to succeed.
    tariffs.create_tariff(connect, tariffs.TariffCreate(id='race-rate', **base), actor)
    barrier = Barrier(2)

    def race(archive):
        """Archive the tariff or assign it, concurrently with the other; returns the outcome."""
        barrier.wait(timeout=10)
        try:
            if archive:
                tariffs.archive_tariff(connect, 'race-rate', tariffs.ArchiveUpdate(archived=True, revision=1), actor)
            else:
                tariffs.assign_tariff(connect, 'TEST-A', tariffs.Assignment(tariff_id='race-rate', expected_tariff_id='standard'), actor)
            return 'saved'
        except tariffs.TariffError as exc:
            return exc.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(race, [True, False]))
    assert sorted(results, key=str) == [409, 'saved'], results
    final = tariffs.get_tariff(connect, 'race-rate')
    assert not (final['archived'] and final['assigned_carparks'])


def main():
    """Run the check in a new temporary schema and drop it afterwards."""
    schema = 'tariff_check_' + uuid4().hex
    url = os.environ['DATABASE_URL']
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))

    def connect():
        """Open a connection whose search path is the temporary schema."""
        return psycopg.connect(url, options=f'-csearch_path={schema}', connect_timeout=5)
    try:
        install_current_schema(connect)
        verify(connect)
        print('PASS: tariff CRUD, verification, assignment, import preservation, pricing, revision conflicts and concurrent archive/assignment')
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


if __name__ == '__main__':
    main()
