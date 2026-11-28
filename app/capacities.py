"""Current per-vehicle capacity. Historical observation totals remain in MongoDB.

`python -m app.capacities reconcile` previews reconciliation from existing readings;
add `--apply` to persist the proposed current snapshots. No schema is installed here.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os

import psycopg
from pymongo import MongoClient


CAPACITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS carpark_capacity (
 carpark_id TEXT NOT NULL REFERENCES carpark(id) ON DELETE CASCADE,
 vehicle_category_id TEXT NOT NULL REFERENCES vehicle_category(id),
 total_lots INTEGER NOT NULL CHECK (total_lots >= 0),
 observed_at TIMESTAMPTZ NOT NULL,
 source TEXT NOT NULL CHECK (source IN ('hdb_availability','ura_details','legacy_observation')),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY (carpark_id, vehicle_category_id)
);
"""
SOURCES = {'hdb_availability', 'ura_details', 'legacy_observation'}


class CapacitySyncError(RuntimeError):
    """Raw observations may be saved, but current SQL capacities need attention."""


def _timestamp(value):
    """Return the time as an aware UTC datetime; a missing or non-datetime value is invalid."""
    if not isinstance(value, datetime):
        raise ValueError('Capacity requires a timestamp')
    # PyMongo clients without tz_aware return naive UTC BSON dates.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def latest_candidates(rows):
    """Validate and collapse a batch, rejecting contradictory equal-time values."""
    latest = {}
    for item in rows:
        row = dict(item, observed_at=_timestamp(item['observed_at']))
        if (not isinstance(row.get('carpark_id'), str) or not row['carpark_id']
                or row.get('vehicle_category_id') not in {'C', 'M'}
                or not isinstance(row.get('total_lots'), int) or isinstance(row['total_lots'], bool)
                or not 0 <= row['total_lots'] <= 2147483647
                or row.get('source') not in SOURCES):
            raise ValueError('Invalid capacity snapshot')
        key = row['carpark_id'], row['vehicle_category_id']
        previous = latest.get(key)
        if previous is None or (previous['source'] == 'legacy_observation' and row['source'] != 'legacy_observation'):
            latest[key] = row
        elif row['source'] == previous['source']:
            if row['observed_at'] > previous['observed_at']:
                latest[key] = row
            elif row['observed_at'] == previous['observed_at'] and row['total_lots'] != previous['total_lots']:
                raise ValueError('Conflicting capacities at the same observation time')
    return [latest[key] for key in sorted(latest)]


def from_readings(readings):
    """Live/backfill synchronisation accepts HDB observations only.

    URA totals come from a cached details response; its fetch timestamp must be
    persisted directly, not replaced by the time of each availability poll.
    """
    return latest_candidates([
        {'carpark_id': row['carpark_id'], 'vehicle_category_id': row['lot_type'],
         'total_lots': row['total'],
         'observed_at': row['timestamp'].replace(microsecond=row['timestamp'].microsecond // 1000 * 1000),
         'source': 'hdb_availability'}
        for row in readings if row.get('source') == 'data.gov.sg'
    ])


def from_ura_details(capacity, fetched_at):
    """Capacity snapshots from URA's car park details, stamped with the time they were fetched."""
    return latest_candidates([
        {'carpark_id': ident, 'vehicle_category_id': vehicle, 'total_lots': total,
         'observed_at': fetched_at, 'source': 'ura_details'}
        for (ident, vehicle), total in capacity.items()
    ])


def decision(existing, row):
    """Compare a stored snapshot with a new one: 'changed', 'unchanged', 'stale' or 'conflicts'.

    A real source always replaces a legacy observation; otherwise only a newer snapshot from the
    same source replaces the stored one.
    """
    if existing is None:
        return 'changed'
    total, stamp, source = existing
    if source == 'legacy_observation' and row['source'] != source:
        return 'changed'
    if source != row['source']:
        return 'stale'
    if row['observed_at'] > _timestamp(stamp):
        return 'changed'
    if row['observed_at'] < _timestamp(stamp):
        return 'stale'
    return 'unchanged' if total == row['total_lots'] else 'conflicts'


def _key(row):
    """The (car park, vehicle type) key of a snapshot."""
    return row['carpark_id'], row['vehicle_category_id']


def _current(conn, keys):
    """Stored snapshots for many (car park, vehicle) keys in one statement."""
    if not keys:
        return {}
    found = conn.execute(
        'SELECT c.carpark_id,c.vehicle_category_id,c.total_lots,c.observed_at,c.source FROM carpark_capacity c '
        'JOIN unnest(%s::text[],%s::text[]) AS k(carpark_id,vehicle_category_id) USING (carpark_id,vehicle_category_id)',
        ([ident for ident, _ in keys], [vehicle for _, vehicle in keys])).fetchall()
    return {(ident, vehicle): rest for ident, vehicle, *rest in found}


def upsert_capacities(conn, rows, *, preview=False):
    """Use the caller's transaction; unknown references are counted, never invented.

    A batch costs a fixed number of statements, not two per car park: one read of the
    stored snapshots, one multi-row upsert in key order, and one re-read for any row a
    concurrent writer overtook.
    """
    rows = latest_candidates(rows)
    counts = dict.fromkeys(('considered', 'changed', 'unchanged', 'stale', 'conflicts',
                           'unknown_carparks', 'unknown_categories', 'operator_mismatch'), 0)
    counts['considered'] = len(rows)
    if not rows:
        return counts
    parks = dict(conn.execute('SELECT id,operator_id FROM carpark WHERE id=ANY(%s) ORDER BY id'
                             + ('' if preview else ' FOR KEY SHARE'),
                             (sorted({row['carpark_id'] for row in rows}),)).fetchall())
    vehicles = {row[0] for row in conn.execute('SELECT id FROM vehicle_category').fetchall()}
    eligible = []
    for row in rows:
        ident, vehicle = _key(row)
        if ident not in parks:
            counts['unknown_carparks'] += 1
            continue
        if vehicle not in vehicles:
            counts['unknown_categories'] += 1
            continue
        wanted_operator = {'hdb_availability': 'HDB', 'ura_details': 'URA'}.get(row['source'])
        if wanted_operator and parks[ident] != wanted_operator:
            counts['operator_mismatch'] += 1
            continue
        eligible.append(row)
    existing = _current(conn, [_key(row) for row in eligible])
    writes = []
    for row in eligible:
        outcome = decision(existing.get(_key(row)), row)
        if preview or outcome != 'changed':
            counts[outcome] += 1
        else:
            writes.append(row)
    if not writes:
        return counts
    written = {tuple(key) for key in conn.execute(
        'INSERT INTO carpark_capacity (carpark_id,vehicle_category_id,total_lots,observed_at,source) '
        'SELECT * FROM unnest(%s::text[],%s::text[],%s::integer[],%s::timestamptz[],%s::text[]) ORDER BY 1,2 '
        'ON CONFLICT (carpark_id,vehicle_category_id) DO UPDATE SET '
        'total_lots=EXCLUDED.total_lots,observed_at=EXCLUDED.observed_at,source=EXCLUDED.source,updated_at=now() '
        "WHERE (carpark_capacity.source='legacy_observation' AND EXCLUDED.source<>'legacy_observation') "
        'OR (carpark_capacity.source=EXCLUDED.source AND EXCLUDED.observed_at>carpark_capacity.observed_at) '
        'RETURNING carpark_id,vehicle_category_id',
        [[row[field] for row in writes] for field in
         ('carpark_id', 'vehicle_category_id', 'total_lots', 'observed_at', 'source')]).fetchall()}
    counts['changed'] += len(written)
    # A concurrent writer may have committed a newer snapshot after our read.
    overtaken = [row for row in writes if _key(row) not in written]
    current = _current(conn, [_key(row) for row in overtaken])
    for row in overtaken:
        stored = current.get(_key(row))
        counts[decision(stored, row) if stored is not None else 'stale'] += 1
    return counts


def reconcile(connect, collection, *, apply=False, carpark_ids=None, limit=None):
    """Indexed latest-reading probes, bounded by known SQL car parks; no Mongo writes."""
    with connect() as conn:
        if not apply:
            conn.execute('SET TRANSACTION READ ONLY')
        query = "SELECT id,operator_id FROM carpark WHERE operator_id IN ('HDB','URA')"
        params = []
        if carpark_ids:
            query += ' AND id=ANY(%s)'
            params.append(sorted(set(carpark_ids)))
        query += ' ORDER BY id'
        if limit is not None:
            if limit < 1:
                raise ValueError('Limit must be positive')
            query += ' LIMIT %s'
            params.append(limit)
        parks = conn.execute(query, params).fetchall()
        rows, missing = [], 0
        latest_allowed = datetime.now(timezone.utc) + timedelta(minutes=5)
        for ident, operator in parks:
            for vehicle in ('C', 'M'):
                row = collection.find_one(
                    {'carpark_id': ident, 'lot_type': vehicle, 'timestamp': {'$lte': latest_allowed},
                     'total': {'$type': ['int', 'long'], '$gte': 0, '$lte': 2147483647}},
                    {'total': 1, 'timestamp': 1}, sort=[('timestamp', -1)], max_time_ms=5000)
                if row is None:
                    missing += 1
                    continue
                rows.append({'carpark_id': ident, 'vehicle_category_id': vehicle, 'total_lots': row['total'],
                             'observed_at': row['timestamp'],
                             'source': 'hdb_availability' if operator == 'HDB' else 'legacy_observation'})
        result = upsert_capacities(conn, rows, preview=not apply)
    if not apply:
        result['would_change'] = result.pop('changed')
    return {'operation': 'reconcile', 'mode': 'apply' if apply else 'preview',
            'carparks_checked': len(parks), 'missing_readings': missing, **result}


def main(argv=None):
    """Command line: preview or apply capacity reconciliation and print the counts as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['reconcile'])
    parser.add_argument('--apply', action='store_true', help='Persist current capacities; default is a read-only preview')
    parser.add_argument('--carpark', action='append', dest='carpark_ids')
    parser.add_argument('--limit', type=int)
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error('--limit must be positive')
    pg, mongo = os.environ.get('DATABASE_URL'), os.environ.get('MONGO_URL')
    if not pg or not mongo:
        parser.error('Set DATABASE_URL and MONGO_URL explicitly')
    try:
        with MongoClient(mongo, tz_aware=True, serverSelectionTimeoutMS=5000) as client:
            result = reconcile(lambda: psycopg.connect(pg, connect_timeout=5),
                client[os.environ.get('MONGO_DATABASE', 'parksmart')].availability_readings,
                apply=args.apply, carpark_ids=args.carpark_ids, limit=args.limit)
        print(json.dumps(result, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({'status': 'failed', 'error': type(exc).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
