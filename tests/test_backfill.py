"""History backfill from saved snapshots, and the validation applied to each snapshot."""
import gzip
import json
import pytest
from app.ingest import load_backfill, normalize


def snapshot(stamp, parks):
    """A data.gov.sg availability payload with one entry per (car park, update time, lot type, total, free)."""
    return {'items': [{'timestamp': stamp, 'carpark_data': [
        {'carpark_number': ident, 'update_datetime': updated,
         'carpark_info': [{'total_lots': str(total), 'lot_type': lot, 'lots_available': str(free)}]}
        for ident, updated, lot, total, free in parks]}]}


def test_normalize_rejects_stale_sensors():
    payload = snapshot('2025-09-15T18:00:00+08:00', [
        ('A1', '2025-09-15T17:59:00', 'C', 100, 40),   # fresh
        ('A2', '2025-09-15T17:31:00', 'C', 100, 40),   # 29 minutes old: kept
        ('B9', '2018-12-17T07:42:34', 'C', 612, 121)])  # sensor frozen since 2018
    rows, rejected = normalize(payload)
    assert [r['carpark_id'] for r in rows] == ['A1', 'A2'] and rejected == 1


def test_normalize_without_snapshot_time_keeps_previous_behaviour():
    payload = {'items': [{'carpark_data': [{'carpark_number': 'A1', 'update_datetime': '2018-01-01T12:00:00',
                                            'carpark_info': [{'lot_type': 'C', 'lots_available': '5', 'total_lots': '10'}]}]}]}
    rows, rejected = normalize(payload)
    assert len(rows) == 1 and rejected == 0


class FakeStore:
    """In-memory store that keeps readings by key and reports duplicates like the unique index."""
    def __init__(self):
        self.rows = {}

    def insert_readings(self, rows):
        before = len(self.rows)
        for r in rows:
            self.rows.setdefault((r['carpark_id'], r['lot_type'], r['timestamp']), r)
        inserted = len(self.rows) - before
        return inserted, len(rows) - inserted


def test_backfill_loads_files_and_is_safe_to_rerun(tmp_path):
    folder = tmp_path / '2025-09-15' / '18'
    folder.mkdir(parents=True)
    for n, minute in enumerate((0, 15, 30)):
        payload = snapshot(f'2025-09-15T18:{minute:02d}:30+08:00', [
            ('A1', f'2025-09-15T18:{minute:02d}:10', 'C', 100, 40 + n),
            ('A2', '2025-09-15T18:10:05', 'C', 50, 10),                 # unchanged sensor: stored once
            ('A3', f'2025-09-15T18:{minute:02d}:10', 'Y', 20, 5),       # HDB motorcycle lots: stored as M
            ('A4', f'2025-09-15T18:{minute:02d}:10', 'H', 10, 2)])      # heavy vehicles are skipped
        with gzip.open(folder / f'snapshot-20250915T18{minute:02d}00.json.gz', 'wt') as f:
            json.dump(payload, f)
    (folder / 'snapshot-broken.json.gz').write_bytes(b'not gzip')
    store = FakeStore()
    progress = []
    totals = load_backfill(store, tmp_path, progress=progress.append)
    assert totals['inserted'] == 7 and totals['unreadable_files'] == 1
    assert sorted({key[1] for key in store.rows}) == ['C', 'M']
    assert {key[0] for key in store.rows if key[1] == 'M'} == {'A3'}
    assert progress[0]['files_processed'] == 0 and progress[-1]['files_processed'] == 4
    assert progress[-1]['inserted'] == totals['inserted']
    assert all(type(value) is int for item in progress for value in item.values())
    again = load_backfill(store, tmp_path)
    assert again['inserted'] == 0 and again['duplicates'] == 9
    # --vehicle motorcycle loads only motorcycle readings.
    bikes = FakeStore()
    assert load_backfill(bikes, tmp_path, lot_types=('M',))['inserted'] == 3
    assert {key[1] for key in bikes.rows} == {'M'}


def test_backfill_requires_snapshot_files(tmp_path):
    with pytest.raises(ValueError):
        load_backfill(FakeStore(), tmp_path)
