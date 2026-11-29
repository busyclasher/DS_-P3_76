"""PostgreSQL car-park management check using its own temporary schema.

Requires DATABASE_URL; does not use MongoDB or change application records.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4
import os

import psycopg
from psycopg import sql

from app import audit, carparks, tariffs
from app.store import LiveStore
from scripts.schema_fixture import install_current_schema


def verify(connect):
    """Exercise car park creation, edits, deactivation, import protection, tariff assignment and concurrent saves."""
    audit.install_schema(connect)
    store = SimpleNamespace(connect=connect)
    actor = {'username': 'carpark-integration-check'}
    imported = dict(id='A', address='Imported address', lat=1.3, lon=103.8,
                    type='SURFACE CAR PARK', short_term='WHOLE DAY', night_parking='YES')
    LiveStore.upsert_parks(store, [imported])
    assert LiveStore.carparks(store)[0]['id'] == 'A'
    carparks.install_schema(connect)
    original = carparks.get_carpark(connect, 'A')
    assert original['revision'] == 0 and original['active'] and not original['reference_locked']
    base = {key: value for key, value in imported.items() if key != 'id'} | {'tariff_id': 'standard'}

    def rejects(status, action):
        """Assert that the action fails with this HTTP status."""
        try:
            action()
        except (carparks.CarparkError, tariffs.TariffError) as exc:
            assert exc.status == status, (exc.status, status)
        else:
            raise AssertionError('Expected operation rejection')

    manual = carparks.create_carpark(connect, carparks.CarparkCreate(**base, id='MANUAL-1'), actor)
    assert manual['active'] and manual['reference_locked']
    rejects(409, lambda: carparks.create_carpark(connect, carparks.CarparkCreate(**base, id='MANUAL-1'), actor))
    edit = carparks.CarparkUpdate(**(base | {'address': 'Administrator address'}), version=original['version'])
    saved = carparks.update_carpark(connect, 'A', edit, actor)
    LiveStore.upsert_parks(store, [dict(imported, address='New feed address')])
    assert carparks.get_carpark(connect, 'A')['address'] == 'Administrator address'
    rejects(409, lambda: carparks.update_carpark(connect, 'A', edit, actor))
    inactive = carparks.set_active(connect, 'A', carparks.StatusUpdate(active=False, version=saved['version']), actor)
    assert 'A' not in {park['id'] for park in LiveStore.carparks(store)}
    with connect() as conn:
        assert conn.execute('SELECT count(*) FROM carpark WHERE id=%s', ('A',)).fetchone()[0] == 1
    assert carparks.get_carpark(connect, 'A')['active'] is False
    restored = carparks.set_active(connect, 'A', carparks.StatusUpdate(active=True, version=inactive['version']), actor)
    assert 'A' in {park['id'] for park in LiveStore.carparks(store)}
    carparks.install_schema(connect)
    assert carparks.get_carpark(connect, 'A')['version'] == restored['version']

    # Other admin screens also invalidate stale versions by changing the tariff ID.
    tariffs.create_tariff(connect, tariffs.TariffCreate(id='custom', label='Test tariff', cents_per_minute=3), actor)
    tariffs.assign_tariff(connect, 'A', tariffs.Assignment(tariff_id='custom', expected_tariff_id='standard'), actor)
    rejects(409, lambda: carparks.update_carpark(connect, 'A', carparks.CarparkUpdate(**base, version=restored['version']), actor))

    # Deactivation alone does not freeze imported details, but remains in force after reimport.
    other = dict(imported, id='B')
    LiveStore.upsert_parks(store, [other])
    record = carparks.get_carpark(connect, 'B')
    off = carparks.set_active(connect, 'B', carparks.StatusUpdate(active=False, version=record['version']), actor)
    LiveStore.upsert_parks(store, [dict(other, address='Updated feed address')])
    current = carparks.get_carpark(connect, 'B')
    assert current['address'] == 'Updated feed address' and not current['active']
    rejects(409, lambda: carparks.set_active(connect, 'B', carparks.StatusUpdate(active=True, version=off['version']), actor))

    # Equal-version concurrent status writes must not silently overwrite each other.
    barrier = Barrier(2)
    latest = carparks.get_carpark(connect, 'MANUAL-1')

    def change(_):
        """One of two concurrent saves at the same version; returns 'saved' or the refusal status."""
        barrier.wait(timeout=10)
        try:
            carparks.set_active(connect, 'MANUAL-1', carparks.StatusUpdate(active=False, version=latest['version']), actor)
            return 'saved'
        except carparks.CarparkError as exc:
            return exc.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(change, range(2)))
    assert sorted(results, key=str) == [409, 'saved'], results

    # Release/reapply import protection while preserving assignments and active status.
    current = carparks.get_carpark(connect, 'A')
    released = carparks.set_import_protection(connect, 'A', carparks.ImportProtectionUpdate(protected=False, version=current['version']), actor)
    assert not released['reference_locked'] and released['active'] == current['active'] and released['tariff_id'] == 'custom'
    assert released['address'] == current['address']  # Releasing does not itself import anything.
    rejects(409, lambda: carparks.set_import_protection(connect, 'A', carparks.ImportProtectionUpdate(protected=True, version=current['version']), actor))
    LiveStore.upsert_parks(store, [dict(imported, address='Updated after release')])
    fresh = carparks.get_carpark(connect, 'A')
    assert fresh['address'] == 'Updated after release' and fresh['tariff_id'] == 'custom'
    protected = carparks.set_import_protection(connect, 'A', carparks.ImportProtectionUpdate(protected=True, version=fresh['version']), actor)
    LiveStore.upsert_parks(store, [dict(imported, address='Must remain blocked')])
    assert carparks.get_carpark(connect, 'A')['address'] == protected['address']
    # Releasing protection on an inactive record must not reactivate it.
    inactive = carparks.get_carpark(connect, 'B')
    changed = carparks.set_import_protection(connect, 'B', carparks.ImportProtectionUpdate(protected=True, version=inactive['version']), actor)
    changed = carparks.set_import_protection(connect, 'B', carparks.ImportProtectionUpdate(protected=False, version=changed['version']), actor)
    assert not changed['active']


def main():
    """Run the check in a new temporary schema and drop it afterwards."""
    url = os.environ['DATABASE_URL']
    schema = 'carpark_check_' + uuid4().hex
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))

    def connect():
        """Open a connection whose search path is the temporary schema."""
        return psycopg.connect(url, options=f'-csearch_path={schema}', connect_timeout=5)
    try:
        install_current_schema(connect)
        verify(connect)
        print('PASS: car park CRUD, inactive filtering, reference-import protection, assignment conflicts, idempotent setup and concurrent status writes')
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


if __name__ == '__main__':
    main()
