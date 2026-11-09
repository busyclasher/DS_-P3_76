"""Typed tariff bridge and SQL quote parity; DB cases use an isolated schema."""
import os
from copy import deepcopy
from datetime import datetime
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import pytest

from app import sql_pricing, tariff_pricing
from app.domain import SG, estimate_cost
from scripts.bench.a06_cost import cases


@pytest.fixture
def pg():
    url = os.environ.get('PARKSMART_SCHEMA_TEST_PG_URL')
    if not url:
        pytest.skip('Set PARKSMART_SCHEMA_TEST_PG_URL for isolated PostgreSQL 16 verification')
    name = 'tariff_test_' + uuid4().hex
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(name)))
    try:
        with psycopg.connect(url, options=f'-csearch_path={name}') as conn:
            conn.execute('CREATE TABLE rate_schedule (id TEXT PRIMARY KEY, rules JSONB NOT NULL)')
            conn.execute(tariff_pricing.SCHEMA)
            conn.execute(sql_pricing.SCHEMA)
            conn.commit()
            yield conn
    finally:
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))


def put(conn, ident, rules):
    conn.execute('INSERT INTO rate_schedule VALUES (%s, %s)', (ident, Jsonb(rules)))


@pytest.mark.parametrize('rules', [
    {'cents_per_minute': -1}, {'cents_per_minute': 1.5}, {'cents_per_minute': True},
    {'cents_per_minute': 1, 'central': 'true'},
    {'cents_per_minute': 1, 'central': True, 'peak_cents_per_minute': None},
    {'kind': 'session', 'session_cents': -1}, {'kind': 'future', 'cents_per_minute': 1},
    {'kind': 'bands', 'system': 'unknown'}, {'kind': 'bands', 'bands': None},
    {'kind': 'bands', 'bands': [{'start': '24:00', 'end': '07:00'}]},
    {'kind': 'bands', 'bands': [{'start': '7:00', 'end': '8:00', 'weekday': [-1, 30]}]},
    {'kind': 'bands', 'bands': [{'start': '7:00', 'end': '8:00', 'weekday': [1, 0]}]},
    {'kind': 'bands', 'bands': [{'start': '7:00', 'end': '8:00', 'weekday': [1, 2, 3]}]},
])
def test_preflight_rejects_invalid_prices(rules):
    with pytest.raises(ValueError):
        tariff_pricing.validate_rules(rules)


def test_preflight_accepts_all_benchmark_rules_without_mutating_them():
    sample = cases()
    assert len(sample) == 3548
    for rules, _, _ in sample:
        before = deepcopy(rules)
        tariff_pricing.validate_rules(rules)
        assert rules == before


def test_full_quote_parity_for_all_3548_benchmark_stays(pg):
    sample = cases()
    with pg.cursor() as cur:
        cur.executemany('INSERT INTO rate_schedule VALUES (%s, %s)',
                        [(f'case-{i}', Jsonb(rate)) for i, (rate, _, _) in enumerate(sample)])
    arrays = ([f'case-{i}' for i in range(len(sample))], [c[1] for c in sample], [c[2] for c in sample])
    rows = pg.execute('SELECT tariff_quote(r, a, m) FROM unnest(%s::text[], %s::timestamptz[], %s::integer[]) '
                      'WITH ORDINALITY AS x(r, a, m, i) ORDER BY i', arrays).fetchall()
    unknown = 0
    for i, (row, case) in enumerate(zip(rows, sample)):
        actual = sql_pricing.decode_quote(row[0])
        expected = estimate_cost(*case)
        assert actual == expected, f'Full quote mismatch at benchmark case {i}: {case}'
        unknown += actual['amount'] is None
    assert len(rows) == 3548
    assert unknown == 436
    assert tariff_pricing.projection_errors(pg) == []


def test_projection_atomicity_metadata_and_readonly_preflight(pg):
    rules = {'cents_per_minute': 2, 'revision': 7, 'label': 'Custom', 'archived': False,
             'verified': True, 'verified_at': '2026-11-01T01:23:00+08:00', 'notes': 'Keep me'}
    put(pg, 'custom', rules)
    pg.commit()
    with pg.transaction():
        pg.execute('SET TRANSACTION READ ONLY')
        assert tariff_pricing.validate_existing(pg) == []
        assert tariff_pricing.projection_errors(pg) == []
    with pg.transaction():
        assert tariff_pricing.backfill(pg) == 0
        assert pg.execute('SELECT rules FROM rate_schedule').fetchone()[0] == rules
    with pytest.raises(psycopg.errors.CheckViolation):
        with pg.transaction():
            pg.execute("UPDATE rate_schedule SET rules = rules || '{\"cents_per_minute\": -1}'")
    assert pg.execute('SELECT rules FROM rate_schedule').fetchone()[0] == rules
    assert pg.execute('SELECT cents_per_minute FROM tariff_pricing').fetchone()[0] == 2
    # Rollback covers source, projection and any other work in the caller's unit.
    with pytest.raises(RuntimeError):
        with pg.transaction():
            pg.execute("UPDATE rate_schedule SET rules = rules || '{\"cents_per_minute\": 5, \"revision\": 8}'")
            assert pg.execute('SELECT cents_per_minute FROM tariff_pricing').fetchone()[0] == 5
            raise RuntimeError('caller audit/write failed')
    assert pg.execute('SELECT rules FROM rate_schedule').fetchone()[0] == rules
    assert tariff_pricing.projection_errors(pg) == []


def test_legacy_backfill_and_projection_guard(pg):
    pg.execute('ALTER TABLE rate_schedule DISABLE TRIGGER rate_schedule_pricing_sync')
    rules = {'kind': 'bands', 'system': 'coupon', 'revision': 19, 'imported': True,
             'bands': [{'start': '00:00', 'end': '00:00', 'weekday': [50, 30]}]}
    put(pg, 'legacy', rules)
    pg.execute('ALTER TABLE rate_schedule ENABLE TRIGGER rate_schedule_pricing_sync')
    assert tariff_pricing.projection_errors(pg) == ['tariff_projection:legacy']
    assert tariff_pricing.backfill(pg) == 1
    assert tariff_pricing.backfill(pg) == 0
    assert pg.execute('SELECT rules FROM rate_schedule').fetchone()[0] == rules
    assert tariff_pricing.projection_errors(pg) == []
    for statement in ("UPDATE tariff_pricing SET system = 'electronic'", 'DELETE FROM tariff_band_price',
                      'DELETE FROM tariff_pricing', 'UPDATE tariff_band SET ordinal = 2'):
        with pytest.raises(psycopg.errors.CheckViolation):
            with pg.transaction():
                pg.execute(statement)
    pg.execute("DELETE FROM rate_schedule WHERE id = 'legacy'")
    for table in tariff_pricing.TABLES:
        assert pg.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == 0


def test_detects_typed_drift_and_does_not_modify_it(pg):
    put(pg, 'drift', {'cents_per_minute': 2})
    pg.execute("SET LOCAL parksmart.tariff_projection = 'on'")
    pg.execute('UPDATE tariff_pricing SET cents_per_minute = 99')
    pg.execute("SET LOCAL parksmart.tariff_projection = ''")
    assert tariff_pricing.projection_errors(pg) == ['tariff_projection:drift']
    assert pg.execute('SELECT cents_per_minute FROM tariff_pricing').fetchone()[0] == 99


def test_batch_adapter_duplicates_empty_and_unknown_id(pg):
    arrival = datetime(2026, 11, 6, 22, 29, 41, tzinfo=SG)
    rules = {'cents_per_minute': 2, 'night_cap_cents': 100, 'central': True}
    put(pg, 'one', rules)
    expected = estimate_cost(rules, arrival, 61)
    assert sql_pricing.quote_tariff(pg, 'one', arrival, 61) == expected
    assert sql_pricing.quote_tariffs(pg, ['one', 'one'], arrival, 61) == [expected, expected]
    assert sql_pricing.quote_tariffs(pg, [], arrival, 61) == []
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        with pg.transaction():
            sql_pricing.quote_tariffs(pg, ['one', 'missing'], arrival, 61)
    for duration in (0, 1441, None):
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            with pg.transaction():
                sql_pricing.quote_tariff(pg, 'one', arrival, duration)


def test_carpark_adapter_resolves_both_assignment_paths_and_missing_results(pg):
    pg.execute('CREATE TABLE carpark (id TEXT PRIMARY KEY, rate_id TEXT REFERENCES rate_schedule(id))')
    pg.execute('CREATE TABLE carpark_tariff (carpark_id TEXT REFERENCES carpark(id), '
               'vehicle_category_id TEXT, rate_id TEXT REFERENCES rate_schedule(id), '
               'PRIMARY KEY (carpark_id, vehicle_category_id))')
    car = {'cents_per_minute': 2}
    motorcycle = {'kind': 'session', 'session_cents': 65}
    put(pg, 'car', car)
    put(pg, 'motorcycle', motorcycle)
    pg.execute("INSERT INTO carpark VALUES ('both', 'car'), ('car-only', 'car'), ('neither', NULL)")
    pg.execute("INSERT INTO carpark_tariff VALUES ('both', 'M', 'motorcycle')")
    ids = ['both', 'absent', 'car-only', 'both', 'neither']
    arrival = datetime(2026, 11, 6, 22, 29, tzinfo=SG)
    for vehicle, rules, statuses in (
        ('C', car, ['ok', 'missing_carpark', 'ok', 'ok', 'missing_assignment']),
        ('M', motorcycle, ['ok', 'missing_carpark', 'missing_assignment', 'ok', 'missing_assignment']),
    ):
        rows = sql_pricing.quote_carparks(pg, ids, vehicle, arrival, 61)
        assert [r['carpark_id'] for r in rows] == ids
        assert [r['status'] for r in rows] == statuses
        assert all(r['vehicle_category'] == vehicle for r in rows)
        for result in rows:
            assert result['cost'] == (estimate_cost(rules, arrival, 61) if result['status'] == 'ok' else None)
            assert result['rate_id'] == (('car' if vehicle == 'C' else 'motorcycle') if result['status'] == 'ok' else None)
    assert sql_pricing.quote_carparks(pg, [], 'C', arrival, 61) == []
    with pytest.raises(ValueError, match='Vehicle category'):
        sql_pricing.quote_carparks(pg, ids, 'H', arrival, 61)


@pytest.mark.parametrize('vehicle', ['C', 'M'])
def test_routes_use_live_sql_quotes_on_isolated_postgres(pg, monkeypatch, vehicle):
    from contextlib import nullcontext
    from datetime import timedelta
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from app.main import app
    from app.store import LiveStore

    pg.execute('CREATE TABLE carpark (id TEXT PRIMARY KEY, rate_id TEXT REFERENCES rate_schedule(id))')
    pg.execute('CREATE TABLE carpark_tariff (carpark_id TEXT REFERENCES carpark(id), '
               'vehicle_category_id TEXT, rate_id TEXT REFERENCES rate_schedule(id))')
    car = {'cents_per_minute': 7, 'night_cap_cents': 100, 'label': 'SQL car tariff'}
    bike = {'kind': 'session', 'session_cents': 85, 'label': 'SQL motorcycle tariff'}
    put(pg, 'car', car)
    put(pg, 'bike', bike)
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as client:
        store = client.app.state.store
        for park in store.parks:
            pg.execute("INSERT INTO carpark VALUES (%s, 'car')", (park['id'],))
            pg.execute("INSERT INTO carpark_tariff VALUES (%s, 'M', 'bike')", (park['id'],))
        live = SimpleNamespace(connect=lambda: nullcontext(pg))
        monkeypatch.setattr(store, 'costs', lambda parks, arrival, minutes, vehicle='C':
                            LiveStore.costs(live, parks, arrival, minutes, vehicle))
        monkeypatch.setattr(store, 'mode', 'live')
        arrival = datetime.now(SG) + timedelta(hours=1)
        query = dict(destination='Tiong Bahru Market', arrival=arrival.isoformat(), duration=61, vehicle=vehicle)
        response = client.get('/api/search', params=query)
        assert response.status_code == 200
        results = response.json()['results']
        assert results
        expected = estimate_cost(car if vehicle == 'C' else bike, arrival, 61)
        for row in results:
            assert sql_pricing.decode_quote(row['cost']) == expected
        detail = client.get(f"/api/carparks/{results[0]['id']}/cost", params=query)
        assert detail.status_code == 200
        assert detail.json()['cost'] == results[0]['cost']


@pytest.mark.parametrize('system', ['electronic', 'coupon'])
def test_overlapping_bands_order_free_unknown_and_cross_period_runs(pg, system):
    # Same price across the 22:30 boundary is one coupon run, booked into its
    # first period; overlap selects the first array entry, not sorted clocks.
    rules = {'kind': 'bands', 'system': system, 'bands': [
        {'start': '22:00', 'end': '23:00', 'weekday': [1, 3]},
        {'start': '22:29', 'end': '00:00', 'weekday': [100, 30]},
        {'start': '00:00', 'end': '07:00', 'weekday': [0, 30]},
    ]}
    put(pg, system, rules)
    arrival = datetime(2026, 11, 6, 22, 29, tzinfo=SG)
    for duration in (1, 2, 31, 571):
        assert sql_pricing.quote_tariff(pg, system, arrival, duration) == estimate_cost(rules, arrival, duration)


def test_exact_fraction_rounding_beyond_bigint_denominators(pg):
    rules = {'kind': 'bands', 'system': 'electronic', 'bands': [
        {'start': '07:00', 'end': '07:01', 'weekday': [2147483647, 2147483647]},
        {'start': '07:01', 'end': '07:02', 'weekday': [2147483629, 2147483629]},
        {'start': '07:02', 'end': '07:03', 'weekday': [2147483587, 2147483587]},
    ]}
    put(pg, 'large-denominator', rules)
    arrival = datetime(2026, 11, 6, 7, tzinfo=SG)
    assert sql_pricing.quote_tariff(pg, 'large-denominator', arrival, 3) == estimate_cost(rules, arrival, 3)


def test_managed_ddl_is_repeatable(pg):
    put(pg, 'repeat', {'kind': 'session', 'session_cents': 0})
    pg.execute(tariff_pricing.SCHEMA)
    pg.execute(sql_pricing.SCHEMA)
    assert tariff_pricing.backfill(pg) == 0
    assert tariff_pricing.projection_errors(pg) == []
    assert pg.execute("SELECT count(*) FROM pg_trigger WHERE tgrelid = 'rate_schedule'::regclass AND NOT tgisinternal").fetchone()[0] == 1
