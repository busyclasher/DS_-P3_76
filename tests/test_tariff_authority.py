"""Relational tariff authority, lossless DTOs and transaction boundaries."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from copy import deepcopy
from datetime import datetime
import os
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

from app import sql_pricing, tariff_pricing as tariffs
from app.domain import SG, estimate_cost


@pytest.fixture
def pg():
    """A connection to a temporary schema holding only the tariff tables and pricing functions."""
    url = os.environ.get('PARKSMART_SCHEMA_TEST_PG_URL')
    if not url:
        pytest.skip('Set PARKSMART_SCHEMA_TEST_PG_URL for isolated PostgreSQL 16 verification')
    name = 'authority_' + uuid4().hex
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(name)))
    try:
        with psycopg.connect(url, options=f'-csearch_path={name}') as conn:
            conn.execute('CREATE TABLE rate_schedule (id TEXT PRIMARY KEY, vehicle_category_id TEXT, metadata JSONB NOT NULL)')
            conn.execute(tariffs.SCHEMA)
            conn.execute(sql_pricing.SCHEMA)
            conn.commit()
            yield conn
    finally:
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))


CASES = [
    {'cents_per_minute': 0, 'notes': {'custom': ['keep', None]}, 'revision': 7},
    {'kind': None, 'cents_per_minute': 2, 'central': None, 'free_sunday': None,
     'peak_cents_per_minute': None, 'night_cap_cents': None},
    {'kind': 'minute', 'cents_per_minute': 2, 'central': False, 'free_sunday': False,
     'night_cap_cents': 0, 'peak_cents_per_minute': 0},
    {'kind': 'session', 'session_cents': 65, 'label': None, 'archived': True},
    {'kind': 'bands'},
    {'kind': 'bands', 'system': 'electronic', 'bands': []},
    {'kind': 'bands', 'system': 'coupon', 'label': 'Non-padded clock', 'bands': [
        {'start': '7:0', 'end': '08:1', 'weekday': [50, 30], 'saturday': None,
         'note': 'Keep band metadata', 'custom': {'source': 3}},
        {'start': '0:00', 'end': '0:00', 'sunday_ph': [0, 15]},
    ]},
]


@pytest.mark.parametrize('rules', CASES)
def test_encoding_retains_only_metadata_and_representation_hints(rules):
    before = deepcopy(rules)
    metadata, pricing, bands, prices = tariffs.encode_rules(rules)
    assert not set(metadata) & set(tariffs.PRICING_FIELDS)
    assert tariffs._valid_metadata(metadata)
    assert rules == before
    expected = tariffs._expected_rows('id', rules)
    assert (('id', *pricing), [('id', *row) for row in bands], [('id', *row) for row in prices]) == expected
    hints = metadata['_wire_format']
    assert set(hints) == {'version', 'fields', 'nulls', 'bands'}
    for band in hints['bands']:
        assert set(band) == {'fields', 'widths', 'extras'}
        assert set(band['widths']) <= {1, 2}
        assert not set(band['extras']) & {'start', 'end', *tariffs.DAYS}


@pytest.mark.parametrize('rules', [
    {'cents_per_minute': 2, '_wire_format': {}},
    {'cents_per_minute': 2, 'session_cents': None},
    {'kind': 'session', 'session_cents': 65, 'cents_per_minute': 2},
    {'kind': 'bands', 'bands': [], 'free_sunday': False},
    {'kind': 'bands', 'bands': [{'start': '0:0', 'end': '0:0', '_wire_format': {}}]},
])
def test_unrepresentable_rules_are_rejected_before_writing(rules):
    with pytest.raises(ValueError, match='reserved|Inactive'):
        tariffs.encode_rules(rules)


@pytest.mark.parametrize('rules', CASES)
def test_full_dto_round_trip_and_read_only_inspection(pg, rules):
    assert tariffs.write_tariff(pg, 'custom', 'C', rules)
    pg.commit()
    with pg.transaction():
        pg.execute('SET TRANSACTION READ ONLY')
        assert tariffs.load_tariff(pg, 'custom') == ('custom', 'C', rules)
        assert tariffs.validate_existing(pg) == []
        assert tariffs.integrity_errors(pg) == []
        metadata = pg.execute('SELECT metadata FROM rate_schedule').fetchone()[0]
        assert not set(metadata) & set(tariffs.PRICING_FIELDS)


def test_writer_preserves_insert_only_and_rolls_back_with_callers_work(pg):
    original = CASES[-1]
    tariffs.write_tariff(pg, 'custom', 'C', original)
    pg.commit()
    with pg.transaction():
        before = pg.execute('SELECT metadata FROM rate_schedule').fetchone()[0]
        assert not tariffs.write_tariff(pg, 'custom', 'M', {'kind': 'session', 'session_cents': 99}, insert_only=True)
        assert pg.execute('SELECT metadata FROM rate_schedule').fetchone()[0] == before
        assert tariffs.load_tariff(pg, 'custom') == ('custom', 'C', original)
    with pytest.raises(RuntimeError, match='audit failed'):
        with pg.transaction():
            tariffs.write_tariff(pg, 'custom', 'M', {'kind': 'session', 'session_cents': 99})
            assert tariffs.load_tariff(pg, 'custom')[2] == {'kind': 'session', 'session_cents': 99}
            raise RuntimeError('audit failed')
    assert tariffs.load_tariff(pg, 'custom') == ('custom', 'C', original)


def test_typed_sql_edits_change_dto_and_prices_without_json_copy(pg):
    rules = {'cents_per_minute': 2, 'central': None}
    tariffs.write_tariff(pg, 'direct', 'C', rules)
    pg.commit()
    with pg.transaction():
        pg.execute('UPDATE tariff_pricing SET cents_per_minute=9,peak_cents_per_minute=11,central=TRUE,night_cap_cents=0')
    expected = {'cents_per_minute': 9, 'central': True, 'peak_cents_per_minute': 11, 'night_cap_cents': 0}
    assert tariffs.load_tariff(pg, 'direct')[2] == expected
    arrival = datetime(2026, 11, 6, 9, tzinfo=SG)
    assert sql_pricing.quote_tariff(pg, 'direct', arrival, 61) == estimate_cost(expected, arrival, 61)


@pytest.mark.parametrize('statement', [
    "DELETE FROM tariff_pricing WHERE rate_id='guard'",
    "DELETE FROM tariff_band_price WHERE rate_id='guard' AND day_type='weekday'",
    "UPDATE tariff_pricing SET kind='minute',system=NULL,cents_per_minute=2 WHERE rate_id='guard'",
    "INSERT INTO rate_schedule VALUES ('incomplete','C','{}')",
    "UPDATE tariff_band SET ordinal=2 WHERE rate_id='guard'",
    "UPDATE rate_schedule SET metadata=metadata || '{\"cents_per_minute\": 999}'",
    "UPDATE rate_schedule SET metadata='{\"_wire_format\": {\"version\": 1, \"fields\": [], \"nulls\": [], \"bands\": [{\"fields\": [], \"widths\": [7,0,8,0], \"extras\": {}}]}}'",
])
def test_incomplete_or_competing_authority_cannot_commit(pg, statement):
    rules = {'kind': 'bands', 'bands': [{'start': '0:0', 'end': '0:0', 'weekday': [50, 30]}]}
    tariffs.write_tariff(pg, 'guard', 'C', rules)
    pg.commit()
    with pytest.raises((psycopg.errors.CheckViolation, psycopg.errors.ForeignKeyViolation)):
        with pg.transaction():
            pg.execute(statement)
    assert tariffs.load_tariff(pg, 'guard')[2] == rules


@pytest.mark.parametrize('table', ['rate_schedule', *tariffs.TABLES])
def test_truncate_cannot_bypass_completeness(pg, table):
    tariffs.write_tariff(pg, 'guard', 'C', {'cents_per_minute': 2})
    pg.commit()
    with pytest.raises(psycopg.errors.CheckViolation):
        with pg.transaction():
            pg.execute(sql.SQL('TRUNCATE {} CASCADE').format(sql.Identifier(table)))
    assert tariffs.load_tariff(pg, 'guard')[2] == {'cents_per_minute': 2}


def test_parent_deletion_cascades_and_zero_band_tariff_remains_unknown(pg):
    tariffs.write_tariff(pg, 'unknown', 'C', {'kind': 'bands'})
    pg.commit()
    quote = sql_pricing.quote_tariff(pg, 'unknown', datetime(2026, 11, 6, 12, tzinfo=SG), 30)
    assert quote['amount'] is None and quote['unpublished_minutes'] == 30
    pg.execute("DELETE FROM rate_schedule WHERE id='unknown'")
    pg.commit()
    assert tariffs.load_tariff(pg, 'unknown') is None
    assert tariffs.integrity_errors(pg) == []


def test_locked_reader_gets_fresh_committed_children(pg):
    tariffs.write_tariff(pg, 'concurrent', 'C', {'cents_per_minute': 2, 'revision': 1})
    pg.commit()
    tariffs.load_tariff(pg, 'concurrent', lock=True)
    tariffs.write_tariff(pg, 'concurrent', 'C', {'cents_per_minute': 9, 'revision': 2})
    namespace = pg.execute('SELECT current_schema()').fetchone()[0]

    def reader():
        with psycopg.connect(os.environ['PARKSMART_SCHEMA_TEST_PG_URL'], options=f'-csearch_path={namespace}') as other:
            other.execute("SET LOCAL statement_timeout='5s'")
            return tariffs.load_tariff(other, 'concurrent', lock=True)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(reader)
        with pytest.raises(TimeoutError):
            future.result(timeout=0.2)
        pg.commit()
        assert future.result(timeout=5) == ('concurrent', 'C', {'cents_per_minute': 9, 'revision': 2})


def test_direct_child_writer_waits_for_parent_editor_lock(pg):
    tariffs.write_tariff(pg, 'concurrent', 'C', {'cents_per_minute': 2})
    pg.commit()
    tariffs.load_tariff(pg, 'concurrent', lock=True)
    namespace = pg.execute('SELECT current_schema()').fetchone()[0]

    def writer():
        with psycopg.connect(os.environ['PARKSMART_SCHEMA_TEST_PG_URL'], options=f'-csearch_path={namespace}') as other:
            other.execute("SET LOCAL statement_timeout='5s'")
            other.execute("UPDATE tariff_pricing SET cents_per_minute=8 WHERE rate_id='concurrent'")

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(writer)
        with pytest.raises(TimeoutError):
            future.result(timeout=0.2)
        pg.commit()
        future.result(timeout=5)
    assert tariffs.load_tariff(pg, 'concurrent')[2] == {'cents_per_minute': 8}


def test_repeatable_read_cannot_hide_concurrent_band_insertion(pg):
    tariffs.write_tariff(pg, 'snapshot', 'C', {'kind': 'bands'})
    pg.commit()
    namespace = pg.execute('SELECT current_schema()').fetchone()[0]
    pg.commit()
    with psycopg.connect(os.environ['PARKSMART_SCHEMA_TEST_PG_URL'], options=f'-csearch_path={namespace}') as stale:
        with pytest.raises(psycopg.errors.SerializationFailure):
            with stale.transaction():
                stale.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                assert stale.execute('SELECT count(*) FROM tariff_band').fetchone()[0] == 0
                pg.execute("INSERT INTO tariff_band VALUES ('snapshot',0,0,0)")
                pg.execute("INSERT INTO tariff_band_price SELECT 'snapshot',0,day,NULL,NULL "
                           "FROM unnest(ARRAY['weekday','saturday','sunday_ph']) day")
                pg.commit()
                stale.execute("UPDATE tariff_pricing SET kind='minute',system=NULL,cents_per_minute=2 WHERE rate_id='snapshot'")
    assert tariffs.integrity_errors(pg) == []
    assert tariffs.load_tariff(pg, 'snapshot')[2]['kind'] == 'bands'
