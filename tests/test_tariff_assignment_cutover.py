"""Admin behaviour against relational tariffs and the unified assignment table."""
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Barrier
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

from app import audit, carparks, tariff_pricing, tariffs, vehicle_tariffs
from app.store import SCHEMA


ACTOR = {'id': 'assignment-admin', 'username': 'operator', 'role': 'admin'}
PARK = {'address': 'Original address', 'lat': 1.3, 'lon': 103.8,
        'type': 'SURFACE CAR PARK', 'night_parking': 'YES', 'short_term': 'WHOLE DAY'}


@pytest.fixture
def connect():
    """Connection factory for a temporary schema with the current release; dropped after the test."""
    url = os.environ.get('PARKSMART_SCHEMA_TEST_PG_URL')
    if not url:
        pytest.skip('Set PARKSMART_SCHEMA_TEST_PG_URL for isolated PostgreSQL verification')
    namespace = 'assignment_test_' + uuid4().hex
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(namespace)))

    def open_connection():
        return psycopg.connect(url, options=f'-csearch_path={namespace} -clock_timeout=5000 -cstatement_timeout=15000')
    try:
        with open_connection() as conn:
            for ddl in (SCHEMA, vehicle_tariffs.TARIFF_LINK_SCHEMA, tariff_pricing.SCHEMA,
                        carparks.MANAGEMENT_SCHEMA, audit.SCHEMA):
                conn.execute(ddl)
            for ident, category, rules in (
                ('standard', 'C', {'label': 'Standard', 'cents_per_minute': 2, 'revision': 1}),
                ('other', 'C', {'label': 'Other', 'cents_per_minute': 3, 'revision': 1}),
                ('archived', 'C', {'label': 'Archived', 'cents_per_minute': 4, 'revision': 1, 'archived': True}),
                ('ura-band', 'C', {'label': 'Imported', 'kind': 'bands', 'system': 'electronic',
                                   'bands': [{'start': '00:00', 'end': '00:00', 'weekday': [50, 30]}],
                                   'revision': 7, 'imported': True}),
                ('motorcycle', 'M', {'label': 'Motorcycle', 'kind': 'session', 'session_cents': 65}),
            ):
                tariff_pricing.write_tariff(conn, ident, category, rules)
        yield open_connection
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(namespace)))


def add_park(connect, ident='A', car_rate='standard'):
    """Insert a car park with a car tariff."""
    with connect() as conn:
        conn.execute('INSERT INTO carpark (id,address,lat,lon,type,night_parking,short_term,operator_id) '
                     "VALUES (%s,%s,%s,%s,%s,%s,%s,'HDB')", (ident, *PARK.values()))
        conn.execute("INSERT INTO carpark_tariff VALUES (%s,'M','motorcycle')", (ident,))
        if car_rate is not None:
            conn.execute("INSERT INTO carpark_tariff VALUES (%s,'C',%s)", (ident, car_rate))
    return carparks.get_carpark(connect, ident)


def links(connect, ident='A'):
    """The car park's tariff links as (vehicle, tariff) pairs."""
    with connect() as conn:
        return conn.execute('SELECT vehicle_category_id,rate_id FROM carpark_tariff WHERE carpark_id=%s '
                            'ORDER BY vehicle_category_id', (ident,)).fetchall()


@pytest.mark.parametrize('car_rate', ['standard', 'ura-band', 'archived', None])
@pytest.mark.parametrize('echo_assignment', [False, True])
def test_metadata_edits_preserve_all_assignments_and_tariff_state(connect, car_rate, echo_assignment):
    before = add_park(connect, car_rate=car_rate)
    before_links = links(connect)
    with connect() as conn:
        before_rates = conn.execute('SELECT id,tariff_rules(id) FROM rate_schedule ORDER BY id').fetchall()
    body = PARK | {'address': 'Edited address', 'version': before['version']}
    if echo_assignment:
        body['tariff_id'] = car_rate
    after = carparks.update_carpark(connect, 'A', carparks.CarparkUpdate(**body), ACTOR)
    assert after['tariff_id'] == car_rate and after['address'] == 'Edited address'
    assert after['revision'] == 1 and after['reference_locked'] is True
    assert links(connect) == before_links
    with connect() as conn:
        assert conn.execute('SELECT id,tariff_rules(id) FROM rate_schedule ORDER BY id').fetchall() == before_rates
        event = conn.execute('SELECT before_state,after_state FROM admin_event').fetchone()
        assert event[0]['tariff_id'] == event[1]['tariff_id'] == car_rate


@pytest.mark.parametrize('target,status', [(None, 409), ('archived', 409), ('motorcycle', 404)])
def test_invalid_reassignment_rolls_back_metadata_and_audit(connect, target, status):
    before = add_park(connect)
    with pytest.raises((carparks.CarparkError, tariffs.TariffError)) as error:
        carparks.update_carpark(connect, 'A', carparks.CarparkUpdate(
            **(PARK | {'address': 'Must not persist', 'tariff_id': target, 'version': before['version']})), ACTOR)
    assert error.value.status == status
    assert carparks.get_carpark(connect, 'A') == before
    assert links(connect) == [('C', 'standard'), ('M', 'motorcycle')]
    with connect() as conn:
        assert conn.execute('SELECT count(*) FROM admin_event').fetchone()[0] == 0


def test_explicit_full_body_update_changes_only_the_car_assignment(connect):
    before = add_park(connect, car_rate='ura-band')
    after = carparks.update_carpark(connect, 'A', carparks.CarparkUpdate(
        **(PARK | {'tariff_id': 'other', 'version': before['version']})), ACTOR)
    assert after['tariff_id'] == 'other' and after['version'] != before['version']
    assert links(connect) == [('C', 'other'), ('M', 'motorcycle')]
    with connect() as conn:
        event = conn.execute('SELECT before_state,after_state FROM admin_event').fetchone()
        assert event[0]['tariff_id'] == 'ura-band' and event[1]['tariff_id'] == 'other'


def test_concurrent_first_assignments_use_parent_lock_and_optimistic_conflict(connect):
    before = add_park(connect, car_rate=None)
    barrier = Barrier(2)

    def assign(rate):
        barrier.wait(timeout=10)
        try:
            return tariffs.assign_tariff(connect, 'A', tariffs.Assignment(tariff_id=rate, expected_tariff_id=None), ACTOR)
        except tariffs.TariffError as exc:
            return exc.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(assign, ['standard', 'other']))
    assert sum(isinstance(result, dict) for result in outcomes) == 1 and 409 in outcomes
    winner = next(result['tariff_id'] for result in outcomes if isinstance(result, dict))
    assert links(connect) == [('C', winner), ('M', 'motorcycle')]
    assert carparks.get_carpark(connect, 'A')['version'] != before['version']
    with connect() as conn:
        events = conn.execute('SELECT before_state,after_state FROM admin_event').fetchall()
        assert len(events) == 1 and events[0][0]['tariff_id'] is None and events[0][1]['tariff_id'] == winner


def test_archive_racing_assignment_cannot_leave_an_archived_assigned_tariff(connect):
    add_park(connect, car_rate=None)
    barrier = Barrier(2)

    def assign():
        barrier.wait(timeout=10)
        try:
            tariffs.assign_tariff(connect, 'A', tariffs.Assignment(tariff_id='other', expected_tariff_id=None), ACTOR)
            return 'assigned'
        except tariffs.TariffError as exc:
            return exc.status

    def archive():
        barrier.wait(timeout=10)
        try:
            tariffs.archive_tariff(connect, 'other', tariffs.ArchiveUpdate(archived=True, revision=1), ACTOR)
            return 'archived'
        except tariffs.TariffError as exc:
            return exc.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(assign), pool.submit(archive)
        outcomes = [first.result(), second.result()]
    assert 409 in outcomes
    record = tariffs.get_tariff(connect, 'other')
    assert (record['archived'], record['assigned_carparks']) in [(True, 0), (False, 1)]


def test_tariff_crud_counts_categories_and_revision_policies(connect):
    add_park(connect, car_rate='other')
    assert tariffs.get_tariff(connect, 'other')['assigned_carparks'] == 1
    assert {row['id'] for row in tariffs.list_tariffs(connect)} == {'standard', 'other', 'archived'}
    assert tariffs.list_carparks(connect) == [{'id': 'A', 'address': PARK['address'], 'tariff_id': 'other'}]
    created = tariffs.create_tariff(connect, tariffs.TariffCreate(id='new-rate', label='Custom', cents_per_minute=5), ACTOR)
    with pytest.raises(tariffs.TariffError) as error:
        tariffs.create_tariff(connect, tariffs.TariffCreate(id='new-rate', label='Overwrite', cents_per_minute=9), ACTOR)
    assert error.value.status == 409 and tariffs.get_tariff(connect, 'new-rate')['rules'] == created['rules']
    updated = tariffs.update_tariff(connect, 'new-rate', tariffs.TariffUpdate(label='Changed', cents_per_minute=7, revision=1), ACTOR)
    assert updated['revision'] == 2 and updated['rules']['cents_per_minute'] == 7
    with pytest.raises(tariffs.TariffError) as error:
        tariffs.update_tariff(connect, 'new-rate', tariffs.TariffUpdate(label='Stale', cents_per_minute=1, revision=1), ACTOR)
    assert error.value.status == 409
    with pytest.raises(tariffs.TariffError) as error:
        tariffs.archive_tariff(connect, 'other', tariffs.ArchiveUpdate(archived=True, revision=1), ACTOR)
    assert error.value.status == 409
    with pytest.raises(tariffs.TariffError) as error:
        tariffs.update_tariff(connect, 'ura-band', tariffs.TariffUpdate(label='Wrong editor', cents_per_minute=1, revision=7), ACTOR)
    assert error.value.status == 409


@pytest.mark.parametrize('representation', ['explicit_minute', 'null_kind', 'native_relational'])
def test_all_minute_representations_support_admin_listing_edit_and_archive(connect, representation):
    with connect() as conn:
        if representation == 'native_relational':
            conn.execute("INSERT INTO rate_schedule(id,vehicle_category_id,metadata) "
                         "VALUES ('minute-form','C','{\"label\":\"Native\",\"revision\":1}')")
            conn.execute("INSERT INTO tariff_pricing(rate_id,kind,cents_per_minute) VALUES ('minute-form','minute',6)")
        else:
            tariff_pricing.write_tariff(conn, 'minute-form', 'C', {
                'label': 'Explicit representation', 'revision': 1, 'cents_per_minute': 6,
                'kind': 'minute' if representation == 'explicit_minute' else None})
    assert 'minute-form' in {row['id'] for row in tariffs.list_tariffs(connect)}
    saved = tariffs.update_tariff(connect, 'minute-form',
        tariffs.TariffUpdate(label='Edited', cents_per_minute=7, revision=1), ACTOR)
    assert saved['rules']['cents_per_minute'] == 7 and saved['revision'] == 2
    archived = tariffs.archive_tariff(connect, 'minute-form',
        tariffs.ArchiveUpdate(archived=True, revision=2), ACTOR)
    assert archived['archived'] is True and archived['revision'] == 3


@pytest.mark.parametrize('kind', ['bands', 'session'])
def test_non_minute_car_tariffs_remain_excluded_and_read_only(connect, kind):
    rules = ({'kind': 'bands', 'bands': []} if kind == 'bands'
             else {'kind': 'session', 'session_cents': 65})
    with connect() as conn:
        tariff_pricing.write_tariff(conn, 'imported-car', 'C', rules | {'revision': 1, 'label': 'Imported'})
    assert 'imported-car' not in {row['id'] for row in tariffs.list_tariffs(connect)}
    for action in (
        lambda: tariffs.update_tariff(connect, 'imported-car',
            tariffs.TariffUpdate(label='Not a minute rate', cents_per_minute=7, revision=1), ACTOR),
        lambda: tariffs.archive_tariff(connect, 'imported-car',
            tariffs.ArchiveUpdate(archived=True, revision=1), ACTOR),
    ):
        with pytest.raises(tariffs.TariffError) as error:
            action()
        assert error.value.status == 409


def test_assignment_and_relational_tariff_mutation_roll_back_with_failed_audit(connect, monkeypatch):
    before = add_park(connect)
    before_tariff = tariffs.get_tariff(connect, 'other')

    def fail(*args, **kwargs):
        raise RuntimeError('Audit insert failed')
    monkeypatch.setattr(audit, 'record', fail)
    for operation in (
        lambda: tariffs.assign_tariff(connect, 'A', tariffs.Assignment(tariff_id='other', expected_tariff_id='standard'), ACTOR),
        lambda: tariffs.update_tariff(connect, 'other', tariffs.TariffUpdate(label='Rollback', cents_per_minute=99, revision=1), ACTOR),
        lambda: carparks.create_carpark(connect, carparks.CarparkCreate(**PARK, id='NEW', tariff_id='other'), ACTOR),
    ):
        with pytest.raises(RuntimeError, match='Audit insert failed'):
            operation()
    assert carparks.get_carpark(connect, 'A') == before
    assert tariffs.get_tariff(connect, 'other') == before_tariff
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM carpark WHERE id='NEW'").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM carpark_tariff WHERE carpark_id='NEW'").fetchone()[0] == 0
        assert conn.execute('SELECT count(*) FROM admin_event').fetchone()[0] == 0


def test_composite_foreign_key_rejects_wrong_vehicle_assignments(connect):
    add_park(connect, car_rate=None)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with connect() as conn:
            conn.execute("INSERT INTO carpark_tariff VALUES ('A','C','motorcycle')")
    assert links(connect) == [('M', 'motorcycle')]
