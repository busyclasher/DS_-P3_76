"""The history downloader saves snapshots in the layout backfill reads, and resumes."""
import gzip
import json
from urllib.error import HTTPError

from app.ingest import normalize
from scripts import fetch_history

PAYLOAD = {"items": [{"timestamp": "2026-11-01T11:14:41+08:00", "carpark_data": [
    {"carpark_number": "TE9", "update_datetime": "2026-11-01T11:10:00",
     "carpark_info": [{"lot_type": "C", "total_lots": "132", "lots_available": "40"}]}]}]}


def test_saves_snapshots_where_backfill_reads_them_and_skips_existing(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(fetch_history, 'fetch_availability', lambda at: calls.append(at) or PAYLOAD)
    assert fetch_history.main(['--start', '2026-11-01T11:00', '--end', '2026-11-01T11:30', '--out', str(tmp_path)]) == 0
    files = sorted(tmp_path.rglob('*.json.gz'))
    assert [f.relative_to(tmp_path).as_posix() for f in files] == [
        '2026-11-01/11/snapshot-2026-11-01T11-00.json.gz', '2026-11-01/11/snapshot-2026-11-01T11-15.json.gz']
    assert sorted(calls) == ['2026-11-01T11:00:00', '2026-11-01T11:15:00']   # two threads: any order
    rows, rejected = normalize(json.load(gzip.open(files[0], 'rt')), ('C', 'M'))
    assert (len(rows), rejected, rows[0]['carpark_id']) == (1, 0, 'TE9')
    fetch_history.main(['--start', '2026-11-01T11:00', '--end', '2026-11-01T11:30', '--out', str(tmp_path)])
    assert len(calls) == 2                       # resumed: nothing fetched twice
    assert not list(tmp_path.rglob('*.part'))


def test_empty_snapshots_are_not_saved_and_rate_limits_are_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch_history.time, 'sleep', lambda seconds: None)
    replies = [HTTPError('u', 429, 'busy', {}, None), {"items": [{"timestamp": "x", "carpark_data": []}]}]
    monkeypatch.setattr(fetch_history, 'fetch_availability', lambda at: (lambda r: (_ for _ in ()).throw(r) if isinstance(r, Exception) else r)(replies.pop(0)))
    assert fetch_history.fetch_one(tmp_path, fetch_history.datetime(2026, 11, 1, 11, tzinfo=fetch_history.SG)) == 'empty'
    assert not list(tmp_path.rglob('*.json.gz'))
    monkeypatch.setattr(fetch_history, 'fetch_availability', lambda at: (_ for _ in ()).throw(HTTPError('u', 404, 'gone', {}, None)))
    assert fetch_history.fetch_one(tmp_path, fetch_history.datetime(2026, 11, 1, 12, tzinfo=fetch_history.SG)) == 'failed HTTP 404'
