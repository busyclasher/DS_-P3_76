"""The carpark_search view is the single read model for search and cost inputs."""
import os
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

from app import schema, tariff_pricing
from app.store import DEFAULT_RATE, SEARCH_SCHEMA, LiveStore

PG = os.environ.get('PARKSMART_SCHEMA_TEST_PG_URL')


def test_schema_creates_view_only_when_missing():
    assert "IF to_regclass('carpark_search') IS NULL THEN" in SEARCH_SCHEMA
    assert 'CREATE VIEW carpark_search AS' in SEARCH_SCHEMA


@pytest.mark.parametrize('managed', [False, True])
def test_search_reads_the_view(managed):
    reads = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, query, params=None):
            reads.append((query, params))

        def fetchall(self):
            return []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, *_):
            return SimpleNamespace(fetchone=lambda: (managed,))

        def cursor(self, **_):
            return Cursor()
    LiveStore.carparks(SimpleNamespace(connect=Connection))
    LiveStore.carparks(SimpleNamespace(connect=Connection), bbox=(1.2, 1.3, 103.7, 103.9))
    query, _ = reads[0]
    assert 'FROM carpark_search v' in query
    assert ('WHERE COALESCE(m.active,TRUE)' in query) is managed
    boxed, params = reads[1]   # search's bounding box filters the view's coordinates
    assert 'FROM carpark_search v' in boxed and 'v.lat BETWEEN %(min_lat)s' in boxed
    assert params == {'min_lat': 1.2, 'max_lat': 1.3, 'min_lon': 103.7, 'max_lon': 103.9}


@pytest.mark.skipif(not PG, reason='Isolated schema database URL not configured')
def test_view_matches_the_explicit_join_on_postgres():
    name = 'carpark_view_test_' + uuid4().hex
    with psycopg.connect(PG) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(name)))
    try:
        with psycopg.connect(PG, options=f'-csearch_path={name}') as conn:
            for statement in schema.DDL:
                conn.execute(statement)
            conn.execute(SEARCH_SCHEMA)  # Explicit repeated view setup is a no-op.
            tariff_pricing.write_tariff(conn, 'standard', 'C', DEFAULT_RATE)
            tariff_pricing.write_tariff(conn, 'motorcycle', 'M', {'kind': 'session', 'session_cents': 65})
            conn.execute("INSERT INTO carpark(id,address,lat,lon,operator_id,type,night_parking,short_term) VALUES "
                         "('A1','Block 1',1.30,103.80,'HDB','SURFACE','YES','WHOLE DAY'),"
                         "('B2','Block 2',1.31,103.81,'HDB','MULTI','NO','7AM-10.30PM'),"
                         "('M3','Motorcycle only',1.32,103.82,'HDB','SURFACE','YES','WHOLE DAY')")
            conn.execute("INSERT INTO carpark_tariff VALUES "
                         "('A1','C','standard'),('B2','C','standard'),('A1','M','motorcycle'),('M3','M','motorcycle')")
            view = conn.execute('SELECT id,address,lat,lon,operator,type,night_parking,short_term,rate '
                                'FROM carpark_search ORDER BY id').fetchall()
            join = conn.execute('SELECT c.id,c.address,c.lat,c.lon,o.name,c.type,c.night_parking,c.short_term,tariff_rules(t.rate_id) '
                                'FROM carpark c JOIN operator o ON o.id=c.operator_id '
                                "JOIN carpark_tariff t ON t.carpark_id=c.id AND t.vehicle_category_id='C' ORDER BY c.id").fetchall()
            assert view == join and len(view) == 2
    finally:
        with psycopg.connect(PG) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))


@pytest.mark.skipif(not PG, reason='Isolated schema database URL not configured')
def test_view_blocks_type_changes_to_columns_it_reads():
    name = 'carpark_view_test_' + uuid4().hex
    with psycopg.connect(PG) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(name)))
    try:
        with psycopg.connect(PG, options=f'-csearch_path={name}') as conn:
            for statement in schema.DDL:
                conn.execute(statement)
            with pytest.raises(psycopg.errors.FeatureNotSupported):
                conn.execute('ALTER TABLE operator ALTER COLUMN name TYPE varchar(80)')
    finally:
        with psycopg.connect(PG) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))


@pytest.mark.skipif(not PG, reason='Isolated schema database URL not configured')
def test_carparks_serialises_each_tariff_once_with_per_row_results():
    """carparks() reads rate_id rows and serialises each distinct tariff once, so its
    rows must equal a per-row tariff_rules() read, for both vehicle categories and a box."""
    name = 'carpark_view_test_' + uuid4().hex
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
            conn.execute("INSERT INTO carpark(id,address,lat,lon,operator_id,type,night_parking,short_term) VALUES "
                         "('A1','Block 1',1.30,103.80,'HDB','SURFACE','YES','WHOLE DAY'),"
                         "('B2','Block 2',1.31,103.81,'HDB','MULTI','NO','7AM-10.30PM'),"
                         "('C3','Block 3',1.40,103.90,'HDB','SURFACE','YES','WHOLE DAY'),"
                         "('M4','Motorcycle only',1.32,103.82,'HDB','SURFACE','YES','WHOLE DAY')")
            conn.execute("INSERT INTO carpark_tariff VALUES ('A1','C','standard'),('B2','C','central'),"
                         "('C3','C','standard'),('A1','M','motorcycle'),('M4','M','motorcycle')")
        store = SimpleNamespace(connect=connect)
        with connect() as conn:
            for vehicle in ('C', 'M'):
                for bbox in (None, (1.29, 1.35, 103.79, 103.85)):
                    rows = LiveStore.carparks(store, vehicle=vehicle, bbox=bbox)
                    expected = {r[0]: r[1] for r in conn.execute(
                        'SELECT t.carpark_id,tariff_rules(t.rate_id) FROM carpark_tariff t '
                        'JOIN carpark c ON c.id=t.carpark_id WHERE t.vehicle_category_id=%s '
                        'AND (%s::float8 IS NULL OR (c.lat BETWEEN %s AND %s AND c.lon BETWEEN %s AND %s))',
                        (vehicle, *((bbox[0], bbox[0], bbox[1], bbox[2], bbox[3]) if bbox else (None,) * 5))).fetchall()}
                    assert {row['id']: row['rate'] for row in rows} == expected
                    assert len(rows) == len(expected)
        assert {r['id'] for r in LiveStore.carparks(store)} == {'A1', 'B2', 'C3'}
        assert {r['id'] for r in LiveStore.carparks(store, vehicle='M')} == {'A1', 'M4'}
    finally:
        with psycopg.connect(PG) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))
