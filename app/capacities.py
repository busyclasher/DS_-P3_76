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
    return latest_candidates([
        {'carpark_id': ident, 'vehicle_category_id': vehicle, 'total_lots': total,
         'observed_at': fetched_at, 'source': 'ura_details'}
        for (ident, vehicle), total in capacity.items()
    ])


def decision(existing, row):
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


def upsert_capacities(conn, rows, *, preview=False):
    """Use the caller's transaction; unknown references are counted, never invented."""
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
    for row in rows:
        ident, vehicle = row['carpark_id'], row['vehicle_category_id']
        if ident not in parks:
            counts['unknown_carparks'] += 1
            continue
        if vehicle not in vehicles:
            counts['unknown_categories'] += 1
            continue
        wanted_operator = {'hdb_availability':'HDB', 'ura_details':'URA'}.get(row['source'])
        if wanted_operator and parks[ident] != wanted_operator:
            counts['operator_mismatch'] += 1
            continue
        existing = conn.execute('SELECT total_lots,observed_at,source FROM carpark_capacity '
                                'WHERE carpark_id=%s AND vehicle_category_id=%s', (ident, vehicle)).fetchone()
        outcome = decision(existing, row)
        if preview or outcome != 'changed':
            counts[outcome] += 1
            continue
        result = conn.execute(
            'INSERT INTO carpark_capacity (carpark_id,vehicle_category_id,total_lots,observed_at,source) '
            'VALUES (%(carpark_id)s,%(vehicle_category_id)s,%(total_lots)s,%(observed_at)s,%(source)s) '
            'ON CONFLICT (carpark_id,vehicle_category_id) DO UPDATE SET '
            'total_lots=EXCLUDED.total_lots,observed_at=EXCLUDED.observed_at,source=EXCLUDED.source,updated_at=now() '
            "WHERE (carpark_capacity.source='legacy_observation' AND EXCLUDED.source<>'legacy_observation') "
            'OR (carpark_capacity.source=EXCLUDED.source AND EXCLUDED.observed_at>carpark_capacity.observed_at) '
            'RETURNING total_lots', row).fetchone()
        if result is not None:
            counts['changed'] += 1
        else:
            # A concurrent writer may have committed a newer snapshot after our read.
            current = conn.execute('SELECT total_lots,observed_at,source FROM carpark_capacity '
                                   'WHERE carpark_id=%s AND vehicle_category_id=%s', (ident, vehicle)).fetchone()
            counts[decision(current, row) if current is not None else 'stale'] += 1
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
                    {'carpark_id':ident, 'lot_type':vehicle, 'timestamp':{'$lte':latest_allowed},
                     'total':{'$type':['int','long'], '$gte':0, '$lte':2147483647}},
                    {'total':1,'timestamp':1}, sort=[('timestamp', -1)], max_time_ms=5000)
                if row is None:
                    missing += 1
                    continue
                rows.append({'carpark_id':ident, 'vehicle_category_id':vehicle, 'total_lots':row['total'],
                             'observed_at':row['timestamp'],
                             'source':'hdb_availability' if operator == 'HDB' else 'legacy_observation'})
        result = upsert_capacities(conn, rows, preview=not apply)
    if not apply:
        result['would_change'] = result.pop('changed')
    return {'operation':'reconcile', 'mode':'apply' if apply else 'preview',
            'carparks_checked':len(parks), 'missing_readings':missing, **result}


def main(argv=None):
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
        print(json.dumps({'status':'failed', 'error':type(exc).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
