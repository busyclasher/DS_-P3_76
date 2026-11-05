"""The carpark_search view is the single read model for search and cost inputs."""
import os
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import pytest

from app.store import DEFAULT_RATE, SCHEMA, LiveStore

PG = os.environ.get('PARKSMART_SCHEMA_TEST_PG_URL')


def test_schema_creates_view_only_when_missing():
    assert "IF to_regclass('carpark_search') IS NULL THEN" in SCHEMA
    assert 'CREATE VIEW carpark_search AS' in SCHEMA


@pytest.mark.parametrize('managed', [False, True])
def test_search_reads_the_view(managed):
    reads = []
    class Cursor:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def execute(self, query, params=None): reads.append((query, params))
        def fetchall(self): return []
    class Connection:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def execute(self, *_): return SimpleNamespace(fetchone=lambda: (managed,))
        def cursor(self, **_): return Cursor()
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
            conn.execute(SCHEMA)
            conn.execute(SCHEMA)  # repeat start-up must be a no-op
            conn.execute("INSERT INTO rate_schedule VALUES ('standard','C',%s)", (Jsonb(DEFAULT_RATE),))
            conn.execute("INSERT INTO carpark VALUES ('A1','Block 1',1.30,103.80,'HDB','standard','SURFACE','YES','WHOLE DAY'),"
                         "('B2','Block 2',1.31,103.81,'HDB','standard','MULTI','NO','7AM-10.30PM')")
            view = conn.execute('SELECT id,address,lat,lon,operator,type,night_parking,short_term,rate '
                                'FROM carpark_search ORDER BY id').fetchall()
            join = conn.execute('SELECT c.id,c.address,c.lat,c.lon,o.name,c.type,c.night_parking,c.short_term,r.rules '
                                'FROM carpark c JOIN operator o ON o.id=c.operator_id '
                                'JOIN rate_schedule r ON r.id=c.rate_id ORDER BY c.id').fetchall()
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
            conn.execute(SCHEMA)
            with pytest.raises(psycopg.errors.FeatureNotSupported):
                conn.execute('ALTER TABLE operator ALTER COLUMN name TYPE varchar(80)')
    finally:
        with psycopg.connect(PG) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))
