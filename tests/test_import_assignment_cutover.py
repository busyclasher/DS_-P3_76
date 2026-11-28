"""Import and startup regressions for unified, relational tariff assignments."""
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

import pytest

from app import schema, tariffs, ura, vehicle_tariffs
from app.store import LiveStore
from app.tariff_pricing import load_tariff, write_tariff
from app.vehicle_tariffs import apply_hdb_tariffs
from tests.test_schema_integration import MONGO, PG, apply, databases  # noqa: F401
from tests.test_vehicles_integration import ura_rows


@pytest.fixture
def installed(request):
    """A LiveStore on the isolated databases with the current schema applied."""
    if not PG or not MONGO:
        pytest.skip('Isolated schema database URLs not configured')
    fixture = request.getfixturevalue('databases')
    assert apply(fixture)['status'] == 'ready'
    connect, db, _, _ = fixture
    store = object.__new__(LiveStore)
    store.connect, store.db = connect, db
    store.collection, store.summaries = db.availability_readings, db.hourly_summaries
    return store


def hdb_park(ident, **changes):
    """An HDB reference record with the given changes."""
    return dict(id=ident, address=ident, lat=1.3, lon=103.8, source_code=ident,
                type='SURFACE', night_parking='YES', short_term='WHOLE DAY') | changes


def assignments(store, vehicle='C'):
    """Current tariff assignments for a vehicle type, as {car park: tariff}."""
    with store.connect() as conn:
        return dict(conn.execute('SELECT carpark_id,rate_id FROM carpark_tariff '
                                 'WHERE vehicle_category_id=%s', (vehicle,)).fetchall())


def test_hdb_reimport_keeps_absent_custom_and_protected_assignments(installed):
    store = installed
    parks = [hdb_park(ident) for ident in ('NEW', 'NONE', 'CUSTOM', 'LOCKED')]
    store.upsert_parks(parks)
    assert set(assignments(store).values()) == {'standard'}
    with store.connect() as conn:
        write_tariff(conn, 'custom-car', 'C', {'cents_per_minute': 7, 'note': 'Keep me'})
        conn.execute("DELETE FROM carpark_tariff WHERE carpark_id='NONE' AND vehicle_category_id='C'")
        conn.execute("UPDATE carpark_tariff SET rate_id='custom-car' WHERE carpark_id='CUSTOM'")
        conn.execute("INSERT INTO carpark_management (carpark_id,reference_locked,created_by,updated_by) "
                     "VALUES ('LOCKED',TRUE,'test','test')")
    store.upsert_parks([park | {'address': 'Refreshed'} for park in reversed(parks)])
    with store.connect() as conn:
        result = apply_hdb_tariffs(conn, {'NEW', 'NONE', 'CUSTOM', 'LOCKED'})
        assert conn.execute("SELECT address FROM carpark WHERE id='LOCKED'").fetchone()[0] == 'LOCKED'
        assert conn.execute("SELECT address FROM carpark WHERE id='NONE'").fetchone()[0] == 'Refreshed'
    assert result == {'car_tariffs_changed': 1, 'motorcycle_links_added': 3}
    assert assignments(store) == {'NEW': 'hdb-standard', 'CUSTOM': 'custom-car', 'LOCKED': 'standard'}
    assert set(assignments(store, 'M')) == {'NEW', 'NONE', 'CUSTOM'}
    assert {park['id'] for park in store.carparks()} == {'NEW', 'CUSTOM', 'LOCKED'}
    assert {park['id'] for park in store.carparks('M')} == {'NEW', 'NONE', 'CUSTOM'}


def test_hdb_import_preserves_customised_tariff_rows_and_annotations(installed):
    store = installed
    store.upsert_parks([hdb_park('A1')])
    custom = {'kind': 'session', 'session_cents': 91, 'label': 'Reviewed price',
              'revision': 9, 'verified': False, 'custom_annotation': {'owner': 'team'}}
    with store.connect() as conn:
        write_tariff(conn, 'hdb-motorcycle', 'M', custom)
        before = conn.execute("SELECT metadata FROM rate_schedule WHERE id='hdb-motorcycle'").fetchone()[0]
        apply_hdb_tariffs(conn, {'A1'})
        apply_hdb_tariffs(conn, {'A1'})
        assert load_tariff(conn, 'hdb-motorcycle')[2] == custom
        assert conn.execute("SELECT metadata FROM rate_schedule WHERE id='hdb-motorcycle'").fetchone()[0] == before
    assert store.carparks('M')[0]['rate'] == custom


def test_hdb_archived_targets_keep_prior_links_and_do_not_gain_assignments(installed):
    store = installed
    with store.connect() as conn:
        apply_hdb_tariffs(conn)
    for ident in ('hdb-standard', 'hdb-central'):
        tariffs.archive_tariff(store.connect, ident, tariffs.ArchiveUpdate(archived=True, revision=1),
                               {'username': 'archive-test'})
    with store.connect() as conn:
        old = load_tariff(conn, 'hdb-motorcycle')[2]
        write_tariff(conn, 'hdb-motorcycle', 'M', old | {'archived': True})
    store.upsert_parks([hdb_park(ident) for ident in ('A1', 'ACB', 'KEEP')])
    with store.connect() as conn:
        # Historical archived assignments can exist and must remain intact.
        conn.execute("UPDATE carpark_tariff SET rate_id='hdb-standard' WHERE carpark_id='KEEP'")
        conn.execute("INSERT INTO carpark_tariff VALUES ('KEEP','M','hdb-motorcycle')")
        assert apply_hdb_tariffs(conn, {'A1', 'ACB', 'KEEP'}) == {
            'car_tariffs_changed': 0, 'motorcycle_links_added': 0}
    assert assignments(store) == {'A1': 'standard', 'ACB': 'standard', 'KEEP': 'hdb-standard'}
    assert assignments(store, 'M') == {'KEEP': 'hdb-motorcycle'}


@pytest.mark.parametrize('first_writer', ['archive', 'import'])
def test_hdb_archive_and_import_serialise_after_real_lock_wait(installed, monkeypatch, first_writer):
    store = installed
    with store.connect() as conn:
        apply_hdb_tariffs(conn)
    store.upsert_parks([hdb_park('A1')])
    acquired, release, connected = Event(), Event(), Event()
    pids = {}
    owner = tariffs if first_writer == 'archive' else vehicle_tariffs
    name = '_load' if first_writer == 'archive' else 'lock_for_import'
    original = getattr(owner, name)

    def paused_after_lock(conn, *args, **kwargs):
        result = original(conn, *args, **kwargs)
        if not acquired.is_set():
            pids['first'] = conn.info.backend_pid
            acquired.set()
            assert release.wait(10), 'First writer was not released'
        return result

    monkeypatch.setattr(owner, name, paused_after_lock)

    def second_connect():
        conn = store.connect()
        pids['second'] = conn.info.backend_pid
        connected.set()
        return conn

    def operation(kind, connect):
        if kind == 'import':
            with connect() as conn:
                return apply_hdb_tariffs(conn)
        try:
            return tariffs.archive_tariff(connect, 'hdb-standard',
                tariffs.ArchiveUpdate(archived=True, revision=1), {'username': 'archive-race'})
        except tariffs.TariffError as exc:
            return exc.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(operation, first_writer, store.connect)
        try:
            assert acquired.wait(5), 'First writer did not acquire its tariff lock'
            second = pool.submit(operation, 'import' if first_writer == 'archive' else 'archive', second_connect)
            assert connected.wait(5), 'Second writer did not connect'
            deadline = monotonic() + 5
            with store.connect() as observer:
                while pids['first'] not in observer.execute('SELECT pg_blocking_pids(%s)',
                                                            (pids['second'],)).fetchone()[0]:
                    assert monotonic() < deadline, 'Second writer never waited on the first writer'
                    Event().wait(.01)
        finally:
            release.set()
        outcomes = {first_writer: first.result(timeout=10),
                    ('import' if first_writer == 'archive' else 'archive'): second.result(timeout=10)}
    if first_writer == 'archive':
        assert outcomes['archive']['archived'] is True
        assert outcomes['import']['car_tariffs_changed'] == 0
        assert assignments(store) == {'A1': 'standard'}
    else:
        assert outcomes['archive'] == 409
        assert outcomes['import']['car_tariffs_changed'] == 1
        assert assignments(store) == {'A1': 'hdb-standard'}


def test_ura_missing_car_tariff_clears_imported_car_but_keeps_motorcycle(installed):
    store = installed
    parks, tariffs, links, _, _ = ura.parse_details(ura_rows())
    with store.connect() as conn:
        ura.import_details(conn, parks, tariffs, links)
    original_cars, original_bikes = assignments(store), assignments(store, 'M')
    assert set(original_cars) == {'URA-A0004'}
    with store.connect() as conn:
        ura.import_details(conn, parks, {}, {})
    assert assignments(store) == {}
    assert assignments(store, 'M') == original_bikes
    with store.connect() as conn:
        ura.import_details(conn, parks, tariffs, links)
    assert assignments(store) == original_cars


def test_ura_archived_targets_preserve_existing_links_without_adding_new_ones(installed):
    store = installed
    parks, rates, links, _, _ = ura.parse_details(ura_rows())
    with store.connect() as conn:
        ura.import_details(conn, parks, rates, links)
        for ident, (category, _) in rates.items():
            write_tariff(conn, ident, category, load_tariff(conn, ident)[2] | {'archived': True})
    original_cars, original_bikes = assignments(store), assignments(store, 'M')
    extra = 'URA-NEW'
    expanded = parks | {extra: parks['URA-A0004'] | {'id': extra, 'source_code': 'NEW'}}
    expanded_links = links | {(extra, vehicle): links[('URA-A0004', vehicle)] for vehicle in ('C', 'M')}
    with store.connect() as conn:
        result = ura.import_details(conn, expanded, rates, expanded_links)
        assert result['motorcycle_links'] == 0
    assert assignments(store) == original_cars
    assert assignments(store, 'M') == original_bikes
    assert store.has_carpark(extra)


def test_ura_import_keeps_custom_links_tariffs_and_protected_parents(installed):
    store = installed
    parks, tariffs, links, _, _ = ura.parse_details(ura_rows())
    with store.connect() as conn:
        ura.import_details(conn, parks, tariffs, links)
        write_tariff(conn, 'custom-car', 'C', {'cents_per_minute': 8})
        write_tariff(conn, 'custom-bike', 'M', {'kind': 'session', 'session_cents': 99})
        conn.execute("UPDATE carpark_tariff SET rate_id='custom-car' "
                     "WHERE carpark_id='URA-A0004' AND vehicle_category_id='C'")
        conn.execute("UPDATE carpark_tariff SET rate_id='custom-bike' "
                     "WHERE carpark_id='URA-A0004' AND vehicle_category_id='M'")
        imported_id = links[('URA-M0001', 'M')]
        modified = load_tariff(conn, imported_id)[2] | {'label': 'User edited URA metadata', 'revision': 8}
        write_tariff(conn, imported_id, 'M', modified)
        conn.execute("INSERT INTO carpark_management (carpark_id,reference_locked,created_by,updated_by) "
                     "VALUES ('URA-M0001',TRUE,'test','test')")
        before_address = conn.execute("SELECT address FROM carpark WHERE id='URA-M0001'").fetchone()[0]
    changed_parks = {ident: park | {'address': 'Changed'} for ident, park in parks.items()}
    with store.connect() as conn:
        ura.import_details(conn, changed_parks, tariffs, links)
        ura.import_details(conn, changed_parks, {}, {})
        assert load_tariff(conn, imported_id)[2] == modified
        assert conn.execute("SELECT address FROM carpark WHERE id='URA-M0001'").fetchone()[0] == before_address
    assert assignments(store) == {'URA-A0004': 'custom-car'}
    assert assignments(store, 'M') == {'URA-A0004': 'custom-bike', 'URA-M0001': imported_id}


def test_initialize_requires_ready_before_reading_history(monkeypatch):
    store = object.__new__(LiveStore)
    store.connect, store.db = object(), object()
    # No collection properties are supplied: a failed gate must stop before any
    # collection access, let alone the old automatic setup/index writes.

    def blocked(connect, db):
        assert (connect, db) == (store.connect, store.db)
        raise RuntimeError('Schema setup or migration required')
    monkeypatch.setattr(schema, 'require_ready', blocked)
    with pytest.raises(RuntimeError, match='Schema setup or migration required'):
        store.initialize()


def test_initialize_ready_only_reads_summary_counts(monkeypatch, caplog):
    store = object.__new__(LiveStore)
    store.connect, store.db = object(), object()
    events = []
    monkeypatch.setattr(schema, 'require_ready', lambda connect, db: events.append('ready'))
    store.summaries = SimpleNamespace(estimated_document_count=lambda: events.append('summaries') or 0)
    store.collection = SimpleNamespace(estimated_document_count=lambda: events.append('readings') or 1)
    store.initialize()
    assert events == ['ready', 'summaries', 'readings']
    assert 'Hourly summaries are empty' in caplog.text
