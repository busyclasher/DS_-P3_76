"""Administrator insights: MongoDB's per-car-park averages aggregated by area in PostgreSQL."""
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest
from fastapi.testclient import TestClient

from app import insights, schema, tariff_pricing
from app.domain import SG
from app.store import DEFAULT_RATE

PG = os.environ.get('PARKSMART_SCHEMA_TEST_PG_URL')
BOUNDARY = '[[[103.8, 1.3], [103.9, 1.3], [103.9, 1.4], [103.8, 1.3]]]'


@pytest.mark.skipif(not PG, reason='Isolated schema database URL not configured')
def test_area_report_aggregates_mongodb_averages_with_rollup_filter_having_and_rank():
    name = 'insights_test_' + uuid4().hex
    with psycopg.connect(PG) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(name)))
    try:
        connect = lambda: psycopg.connect(PG, options=f'-csearch_path={name}')
        with connect() as conn:
            for statement in schema.DDL:
                conn.execute(statement)
            tariff_pricing.write_tariff(conn, 'standard', 'C', DEFAULT_RATE)
            tariff_pricing.write_tariff(conn, 'central', 'C', DEFAULT_RATE | {'central': True, 'label': 'Central'})
            tariff_pricing.write_tariff(conn, 'motorcycle', 'M', {'kind': 'session', 'session_cents': 65})
            conn.execute("INSERT INTO planning_area VALUES ('AA','Area A','North',FALSE,%s),"
                         "('BB','Area B','North',FALSE,%s),('CC','Area C','South',TRUE,%s),('DD','Area D','South',FALSE,%s)",
                         (BOUNDARY,) * 4)
            parks = [  # id, area, tariff, lots
                ('A1', 'AA', 'standard', 100), ('A2', 'AA', 'standard', 300), ('A3', 'AA', 'standard', 100),
                ('B1', 'BB', 'standard', 200), ('B2', 'BB', 'standard', 200), ('B3', 'BB', 'standard', 200),
                ('C1', 'CC', 'central', 100), ('C2', 'CC', 'central', 100), ('C3', 'CC', 'central', 100),
                ('C4', 'CC', 'central', 100),
                ('D1', 'DD', 'standard', 50), ('D2', 'DD', 'standard', 50),
            ]
            for ident, area, tariff, lots in parks:
                conn.execute("INSERT INTO carpark(id,address,lat,lon,operator_id,type,night_parking,short_term) "
                             "VALUES (%s,%s,1.35,103.85,'HDB','SURFACE','YES','WHOLE DAY')", (ident, 'Block ' + ident))
                conn.execute("INSERT INTO carpark_tariff VALUES (%s,'C',%s)", (ident, tariff))
                conn.execute("INSERT INTO carpark_area VALUES (%s,%s)", (ident, area))
                conn.execute("INSERT INTO carpark_capacity(carpark_id,vehicle_category_id,total_lots,observed_at,source) "
                             "VALUES (%s,'C',%s,now(),'hdb_availability')", (ident, lots))
            conn.execute("INSERT INTO carpark_tariff VALUES ('A1','M','motorcycle')")
            conn.execute("INSERT INTO carpark_management(carpark_id,active,created_by,updated_by) VALUES ('C4',FALSE,'t','t')")

        averages = {  # carpark_id -> (average free fraction, dates averaged)
            'A1': (0.50, 4), 'A2': (0.20, 4), 'A3': (0.90, 1),   # A3 has one date: shown but not counted
            'B1': (0.60, 3), 'B2': (0.70, 3), 'B3': (0.80, 3),
            'C1': (0.10, 2), 'C2': (0.30, 2), 'C3': (0.20, 2), 'C4': (0.99, 9),  # C4 is deactivated
            'D1': (0.40, 2),                                     # D has only one counted car park
        }
        asked = {}

        def forecast_summary(ids, arrival, start, end, vehicle='C'):
            asked.update(ids=set(ids), vehicle=vehicle)
            return {i: {'fraction': f, 'sample_days': d} for i, (f, d) in averages.items() if i in ids}

        store = SimpleNamespace(connect=connect, forecast_summary=forecast_summary)
        arrival = datetime(2026, 11, 29, 20, 0, tzinfo=SG)
        end = datetime.now(timezone.utc)
        report = insights.report(store, arrival, end - timedelta(days=30), end, vehicle='C', min_carparks=2)

        assert asked == {'ids': {p[0] for p in parks} - {'C4'}, 'vehicle': 'C'}
        assert (report['weekday'], report['hour'], report['carparks_considered']) == (7, 20, 11)
        rows = {(r['level'], r['region'], r['planning_area']): r for r in report['areas']}
        area_a = rows['area', 'North', 'Area A']
        assert (area_a['carparks'], area_a['carparks_with_history'], area_a['lots_with_history']) == (3, 2, 400)
        assert area_a['expected_free_lots'] == round(100 * 0.5 + 300 * 0.2)   # 110
        assert area_a['expected_free_percent'] == 27.5
        area_b = rows['area', 'North', 'Area B']
        assert (area_b['expected_free_lots'], area_b['expected_free_percent']) == (420, 70.0)
        area_c = rows['area', 'South', 'Area C']   # deactivated C4 excluded from every count
        assert (area_c['carparks'], area_c['carparks_with_history'], area_c['expected_free_lots']) == (3, 3, 60)
        assert area_c['expected_free_percent'] == 20.0
        assert ('area', 'South', 'Area D') not in rows   # HAVING: fewer than 2 counted car parks
        assert [r['planning_area'] for r in sorted((r for r in report['areas'] if r['level'] == 'area'),
                                                   key=lambda r: r['busiest_rank'])] == ['Area C', 'Area A', 'Area B']
        north, south, everywhere = rows['region', 'North', None], rows['region', 'South', None], rows['all', None, None]
        assert (north['carparks'], north['expected_free_lots'], north['expected_free_percent']) == (6, 530, 53.0)
        assert (south['carparks'], south['carparks_with_history'], south['expected_free_lots']) == (5, 4, 80)
        assert (everywhere['carparks'], everywhere['carparks_with_history'], everywhere['lots_with_history']) == (11, 9, 1350)
        assert everywhere['expected_free_lots'] == 110 + 420 + 60 + 20
        assert all(r['busiest_rank'] is None for r in (north, south, everywhere))

        tariffs = {(r['vehicle'], r['tariff_id']): r for r in report['tariffs']}
        assert (tariffs['C', 'standard']['carparks'], tariffs['C', 'standard']['average_lots']) == (8, 150)
        assert (tariffs['C', 'central']['carparks'], tariffs['C', 'central']['central_area_carparks'],
                tariffs['C', 'central']['active_carparks']) == (4, 4, 3)
        assert tariffs['M', 'motorcycle']['carparks'] == 1
    finally:
        with psycopg.connect(PG) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))


def test_insights_route_requires_an_administrator(monkeypatch):
    from app import main
    client = TestClient(main.app)
    monkeypatch.setattr(main, 'require_admin', lambda request: (_ for _ in ()).throw(main.HTTPException(403, 'Administrator access required')))
    response = client.get('/api/admin/insights')
    assert response.status_code == 403
    assert response.headers['cache-control'] == 'private, no-store'


def test_insights_route_rejects_unsupported_history_windows(monkeypatch):
    from app import main
    client = TestClient(main.app)
    monkeypatch.setattr(main, 'require_admin', lambda request: {'username': 'admin', 'role': 'admin'})
    assert client.get('/api/admin/insights?history_days=14').status_code == 422
    assert client.get('/api/admin/insights?vehicle=X').status_code == 422
