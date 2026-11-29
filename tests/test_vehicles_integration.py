"""Motorcycle tariffs, URA import and planning areas against real PG16/Mongo7.

Uses the isolated databases fixture from test_schema_integration (opt in with
PARKSMART_SCHEMA_TEST_PG_URL/MONGO_URL); nothing touches project data.
"""
import json
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app import areas, ura
from app.history import MOTORCYCLE_SUMMARY_COLLECTION, SUMMARY_COLLECTION
from app.store import LiveStore
from app.tariff_pricing import write_tariff
from app.vehicle_tariffs import apply_hdb_tariffs
from tests.test_schema_integration import MONGO, PG, apply, databases  # noqa: F401  (fixture)

pytestmark = pytest.mark.skipif(not PG or not MONGO, reason='Isolated schema database URLs not configured')

HDB_PARKS = [('ACB', 1.3006, 103.8559), ('A1', 1.3500, 103.8500), ('A2', 1.3100, 103.8100), ('A3', 1.3200, 103.8200)]
SQUARE = [[103.80, 1.29], [103.90, 1.29], [103.90, 1.40], [103.80, 1.40], [103.80, 1.29]]


def ura_rows():
    """URA details rows for a car park with car and motorcycle bands and a motorcycle-only one."""
    def row(code, vehicle, start, end, rate, capacity):
        return {'ppCode': code, 'ppName': f'STREET {code}', 'vehCat': vehicle, 'startTime': start, 'endTime': end,
                'weekdayRate': rate, 'weekdayMin': '30 mins', 'satdayRate': rate, 'satdayMin': '30 mins',
                'sunPHRate': '$0.00', 'sunPHMin': '30 mins', 'parkingSystem': 'B', 'parkCapacity': capacity,
                'geometries': [{'coordinates': '30000.0, 31000.0'}]}
    return [row('A0004', 'Car', '08.30 AM', '05.00 PM', '$0.60', 50),
            row('A0004', 'Motorcycle', '08.30 AM', '05.00 PM', '$0.65', 10),
            row('M0001', 'Motorcycle', '08.30 AM', '05.00 PM', '$0.65', 8)]


@pytest.fixture
def installed(databases):
    """The isolated databases with the current schema applied and test car parks and areas loaded."""
    connect, db, name, _ = databases
    assert apply(databases)['status'] == 'ready'
    with connect() as conn:
        for ident, lat, lon in HDB_PARKS:
            conn.execute("INSERT INTO carpark (id,address,lat,lon,operator_id,type,night_parking,short_term) "
                         "VALUES (%s,%s,%s,%s,'HDB','SURFACE','YES','WHOLE DAY')",
                         (ident, f'Block {ident}', lat, lon))
            conn.execute("INSERT INTO carpark_tariff VALUES (%s,'C','standard')", (ident,))
        write_tariff(conn, 'admin_rate', 'C', {'cents_per_minute': 3})
        conn.execute("UPDATE carpark_tariff SET rate_id='admin_rate' WHERE carpark_id='A2' AND vehicle_category_id='C'")
        conn.execute("INSERT INTO carpark_management (carpark_id,reference_locked,created_by,updated_by) "
                     "VALUES ('A3',TRUE,'fixture','fixture')")
    return databases


def test_hdb_tariffs_respect_admin_choices_locks_and_reruns(installed):
    connect = installed[0]
    with connect() as conn:
        first = apply_hdb_tariffs(conn, {'ACB', 'A1', 'A2', 'A3', 'NOPE'})
        rates = dict(conn.execute("SELECT carpark_id,rate_id FROM carpark_tariff WHERE vehicle_category_id='C'").fetchall())
        links = dict(conn.execute("SELECT carpark_id, rate_id FROM carpark_tariff WHERE vehicle_category_id='M'").fetchall())
    assert first == {'car_tariffs_changed': 2, 'motorcycle_links_added': 3}
    assert rates == {'ACB': 'hdb-central', 'A1': 'hdb-standard', 'A2': 'admin_rate', 'A3': 'standard'}
    assert links == {'ACB': 'hdb-motorcycle', 'A1': 'hdb-motorcycle', 'A2': 'hdb-motorcycle'}
    with connect() as conn:
        conn.execute("UPDATE tariff_pricing SET session_cents=70 WHERE rate_id='hdb-motorcycle'")
        assert apply_hdb_tariffs(conn, {'ACB', 'A1'}) == {'car_tariffs_changed': 0, 'motorcycle_links_added': 0}
        assert conn.execute("SELECT tariff_rules('hdb-motorcycle')->>'session_cents'").fetchone()[0] == '70'


def test_tariff_links_enforce_vehicle_category(installed):
    connect = installed[0]
    with connect() as conn:
        apply_hdb_tariffs(conn, {'A1'})
    for rate, vehicle in (('standard', 'M'), ('hdb-motorcycle', 'C'), ('missing', 'M')):
        with pytest.raises(psycopg.errors.IntegrityError), connect() as conn:
            conn.execute("INSERT INTO carpark_tariff VALUES ('A2',%s,%s)", (vehicle, rate))
    with pytest.raises(psycopg.errors.ForeignKeyViolation), connect() as conn:
        conn.execute("DELETE FROM rate_schedule WHERE id='hdb-motorcycle'")   # still linked to A1
    with connect() as conn:
        conn.execute("DELETE FROM carpark WHERE id='A1'")                     # links go with the car park
        assert conn.execute("SELECT COUNT(*) FROM carpark_tariff WHERE carpark_id='A1'").fetchone()[0] == 0


def test_ura_import_keeps_admin_reassignment(installed):
    connect = installed[0]
    parks, tariffs, links, capacity, skipped = ura.parse_details(ura_rows())
    with connect() as conn:
        result = ura.import_details(conn, parks, tariffs, links)
        rows = dict(conn.execute("SELECT c.id,t.rate_id FROM carpark c LEFT JOIN carpark_tariff t "
                                 "ON t.carpark_id=c.id AND t.vehicle_category_id='C' WHERE c.operator_id='URA'").fetchall())
        bikes = dict(conn.execute("SELECT carpark_id, rate_id FROM carpark_tariff WHERE vehicle_category_id='M'").fetchall())
    assert result == {'carparks': 2, 'tariffs': 2, 'motorcycle_links': 2} and skipped == 0
    assert rows['URA-A0004'].startswith('ura-c-') and rows['URA-M0001'] is None      # motorcycle-only car park
    assert bikes['URA-A0004'] == bikes['URA-M0001']                                  # same rates share one tariff
    with connect() as conn:
        conn.execute("UPDATE carpark_tariff SET rate_id='admin_rate' WHERE carpark_id='URA-A0004' AND vehicle_category_id='C'")
        ura.import_details(conn, parks, tariffs, links)
        assert conn.execute("SELECT rate_id FROM carpark_tariff WHERE carpark_id='URA-A0004' AND vehicle_category_id='C'").fetchone()[0] == 'admin_rate'
        assert conn.execute('SELECT COUNT(*) FROM rate_schedule WHERE id LIKE %s', ('ura-%',)).fetchone()[0] == 2


def test_planning_areas_place_car_parks_and_follow_new_imports(installed):
    connect = installed[0]
    text = json.dumps({'type': 'FeatureCollection', 'features': [{
        'type': 'Feature', 'properties': {'PLN_AREA_N': 'TEST AREA', 'PLN_AREA_C': 'TA', 'REGION_N': 'CENTRAL REGION', 'CA_IND': 'N'},
        'geometry': {'type': 'Polygon', 'coordinates': [SQUARE]}}]})
    with connect() as conn:
        conn.execute("INSERT INTO carpark (id,address,lat,lon,operator_id,type,night_parking,short_term) "
                     "VALUES ('FAR','Offshore',1.20,104.10,'HDB','SURFACE','NO','NO')")
        assert areas.assign_areas(conn, areas.parse_planning_areas(text)) == {
            'planning_areas': 1, 'carparks_placed': 4, 'carparks_unplaced': 1}
        conn.execute("INSERT INTO carpark (id,address,lat,lon,operator_id,type,night_parking,short_term) "
                     "VALUES ('NEW','New block',1.33,103.84,'HDB','SURFACE','NO','NO')")
        assert areas.place_new_carparks(conn)['carparks_placed'] == 1
        assert conn.execute("SELECT planning_area_id FROM carpark_area WHERE carpark_id='NEW'").fetchone()[0] == 'TA'
        conn.execute("DELETE FROM carpark WHERE id='NEW'")
        assert conn.execute('SELECT COUNT(*) FROM carpark_area').fetchone()[0] == 4


def test_live_store_serves_motorcycle_car_parks_and_summaries(installed, monkeypatch):
    connect, db, name, _ = installed
    monkeypatch.setenv('MONGO_URL', MONGO)
    monkeypatch.setenv('MONGO_DATABASE', name)
    store = LiveStore()
    store.connect = connect
    with connect() as conn:
        apply_hdb_tariffs(conn, {'A1'})
    cars, bikes = store.carparks(), store.carparks('M')
    assert {p['id'] for p in cars} == {'ACB', 'A1', 'A2', 'A3'}
    assert [(p['id'], p['rate']['kind']) for p in bikes] == [('A1', 'session')]
    stamp = datetime(2026, 10, 26, 9, 15, tzinfo=timezone.utc)
    rows = [{'carpark_id': 'A1', 'lot_type': 'C', 'timestamp': stamp, 'available': 50, 'total': 100, 'source': 'fixture'},
            {'carpark_id': 'A1', 'lot_type': 'M', 'timestamp': stamp, 'available': 3, 'total': 12, 'source': 'fixture'}]
    store.write_readings(rows)
    assert db[SUMMARY_COLLECTION].find_one({})['fraction'] == .5
    assert db[MOTORCYCLE_SUMMARY_COLLECTION].find_one({})['fraction'] == .25
    window = (stamp - timedelta(days=1), stamp + timedelta(days=1))
    assert store.forecast_summary({'A1'}, stamp, *window, vehicle='M')['A1']['fraction'] == .25
    assert store.latest({'A1'}, stamp, vehicle='M')['A1']['total'] == 12
    assert store.motorcycle_carparks() == {'A1'}
    health = store.health()
    assert health['vehicle_tariffs'] == health['planning_areas'] == 'ready'
    store.close()
