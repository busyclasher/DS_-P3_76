"""Capacity timestamps, source provenance and failure propagation without databases."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import capacities, ura
from app.ingest import load_reference
from tests.test_vehicles import detail

NOW = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)


def snapshot(total=30, stamp=NOW, source='hdb_availability', ident='A1', vehicle='C'):
    """A capacity snapshot with the given fields."""
    return dict(carpark_id=ident, vehicle_category_id=vehicle, total_lots=total,
                observed_at=stamp, source=source)


def test_capacity_batch_keeps_latest_and_rejects_equal_time_disagreement():
    assert capacities.latest_candidates([snapshot(20, NOW - timedelta(days=1)), snapshot()]) == [snapshot()]
    with pytest.raises(ValueError, match='Conflicting'):
        capacities.latest_candidates([snapshot(), snapshot(31)])
    for bad in (-1, True, 2147483648, '30'):
        with pytest.raises(ValueError):
            capacities.latest_candidates([snapshot(bad)])
    assert capacities.latest_candidates([snapshot(0)])[0]['total_lots'] == 0


def test_direct_details_replace_legacy_without_borrowing_a_poll_timestamp():
    direct = snapshot(40, NOW, 'ura_details', 'URA-A1')
    legacy = snapshot(20, NOW + timedelta(days=1), 'legacy_observation', 'URA-A1')
    assert capacities.latest_candidates([direct, legacy]) == [direct]
    assert capacities.latest_candidates([legacy, direct]) == [direct]
    assert capacities.decision((20, legacy['observed_at'], 'legacy_observation'), direct) == 'changed'
    assert capacities.decision((40, NOW, 'ura_details'), legacy) == 'stale'
    assert capacities.decision((20, NOW, 'hdb_availability'), snapshot(30)) == 'conflicts'


def test_hdb_candidates_use_bson_date_precision_and_do_not_relabel_ura():
    row = dict(carpark_id='A1', lot_type='C', total=20, timestamp=NOW.replace(microsecond=123456))
    assert capacities.from_readings([row | {'source': 'ura'}]) == []
    assert capacities.from_readings([row | {'source': 'data.gov.sg'}])[0]['observed_at'].microsecond == 123000


def test_ura_details_keep_zero_separate_from_unknown_capacity_and_actual_source_code():
    rows = [detail('A1', '08.30 AM', '05.00 PM', capacity=0),
            detail('A2', '08.30 AM', '05.00 PM', capacity=None),
            detail('X' * 21, '08.30 AM', '05.00 PM'),
            detail(None, '08.30 AM', '05.00 PM')]
    parks, _, _, capacity, skipped = ura.parse_details(rows)
    assert parks['URA-A1']['source_code'] == 'A1'
    assert capacity == {('URA-A1', 'C'): 0} and skipped == 2


def test_hdb_reference_retains_id_and_separate_official_source_code():
    csv = ('car_park_no,address,x_coord,y_coord,car_park_type,night_parking,short_term_parking\n'
           'A1,Block A,30000,31000,SURFACE,YES,WHOLE DAY\n')
    park = load_reference(text=csv)[0]
    assert park['id'] == park['source_code'] == 'A1'


def test_ura_capacity_cache_persists_once_with_details_fetch_time(monkeypatch):
    calls, written = [], []

    def service(name):
        calls.append(name)
        return [detail('A1', '08.30 AM', '05.00 PM')] if name == 'Car_Park_Details' else [
            {'carparkNo': 'A1', 'lotType': 'C', 'lotsAvailable': '10'}]

    def persist(conn, rows):
        written.extend(rows)
        return dict.fromkeys(('conflicts', 'unknown_carparks', 'unknown_categories', 'operator_mismatch'), 0)
    monkeypatch.setattr(ura, 'upsert_capacities', persist)
    feed = ura.UraFeed(SimpleNamespace(service=service), connect=lambda: nullcontext(object()))
    feed.readings(NOW)
    assert written == []  # Fetching cannot write SQL before raw MongoDB observations.
    feed.persist_capacities()
    readings, _ = feed.readings(NOW + timedelta(minutes=5))
    feed.persist_capacities()
    assert calls.count('Car_Park_Details') == 1 and len(written) == 1
    assert feed.capacity_fetched_at == written[0]['observed_at'] == NOW
    assert readings[0]['timestamp'] == NOW + timedelta(minutes=5)
    feed.readings(NOW + timedelta(days=1))
    feed.persist_capacities()
    assert len(written) == 2 and feed.capacity_fetched_at == NOW + timedelta(days=1)


def test_ura_capacity_failure_retains_original_timestamp_for_retry(monkeypatch):
    def fail(*_):
        raise RuntimeError('isolated test failure')
    monkeypatch.setattr(ura, 'upsert_capacities', fail)
    feed = ura.UraFeed(SimpleNamespace(service=lambda _: [detail('A1', '08.30 AM', '05.00 PM')]),
                       connect=lambda: nullcontext(object()))
    feed.readings(NOW)
    with pytest.raises(capacities.CapacitySyncError):
        feed.persist_capacities()
    assert feed.capacity_pending and feed.capacity_fetched_at == NOW
    feed.readings(NOW + timedelta(minutes=5))
    assert feed.capacity_fetched_at == NOW
    monkeypatch.setattr(ura, 'upsert_capacities', lambda *_: dict.fromkeys(
        ('conflicts', 'unknown_carparks', 'unknown_categories', 'operator_mismatch'), 0))
    feed.persist_capacities()
    assert not feed.capacity_pending and feed.capacity_fetched_at == NOW
