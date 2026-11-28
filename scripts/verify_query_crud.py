"""Run the documented CRUD examples on isolated PostgreSQL 16 and MongoDB 7 services.

Set PARKSMART_SCHEMA_TEST_PG_URL and PARKSMART_SCHEMA_TEST_MONGO_URL, then run
python -m scripts.verify_query_crud [--output evidence.json].
"""
import argparse
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from pymongo import MongoClient

from app import history, locations


def expect(actual, expected):
    """Raise AssertionError unless the values are equal."""
    if actual != expected:
        raise AssertionError(f'Expected {expected!r}, observed {actual!r}')


def check_postgres(url):
    """Create, read, update and delete saved locations in PostgreSQL 16 and return what was observed."""
    owner = uuid4()
    with psycopg.connect(url, connect_timeout=5) as conn:
        version = conn.execute('SHOW server_version').fetchone()[0]
        expect(conn.info.server_version // 10000, 16)
        # The helpers normally open connections. Here all four share a transaction
        # and can resolve only our session's temporary tables.

        def connect():
            """Hand the helpers the shared transaction instead of a new connection."""
            return nullcontext(conn)

        conn.execute('CREATE TEMP TABLE app_user (id uuid PRIMARY KEY)')
        conn.execute('SET LOCAL search_path = pg_temp')
        locations.install_schema(connect)
        table_oid, persistence = conn.execute(
            "SELECT oid, relpersistence FROM pg_class WHERE relnamespace = pg_my_temp_schema() "
            "AND relname = 'saved_location'").fetchone()
        expect(persistence, 't')
        conn.execute('INSERT INTO app_user VALUES (%s)', (owner,))
        target_input = locations.LocationInput(name='Work', lat=1.30, lon=103.80)
        control_input = locations.LocationInput(name='Home', lat=1.32, lon=103.85)

        def read():
            """The owner's saved locations as [name, revision] pairs."""
            return sorted(
                [[row['name'], row['revision']] for row in locations.list_locations(connect, owner)]
            )

        before = read()
        expect(before, [])
        target = locations.create_location(connect, owner, target_input)
        control = locations.create_location(connect, owner, control_input)
        target_id = target['id']
        created = read()
        expect(created, [['Home', 1], ['Work', 1]])
        expect(locations.get_location(connect, owner, target_id), target)

        patch = locations.LocationUpdate(name='Office', lat=1.31, lon=103.82, revision=1)
        locations.update_location(connect, owner, target_id, patch)
        updated = read()
        expect(updated, [['Home', 1], ['Office', 2]])
        changed = locations.get_location(connect, owner, target_id)
        expect([changed[k] for k in ('name', 'lat', 'lon', 'revision')], ['Office', 1.31, 103.82, 2])
        expect(locations.get_location(connect, owner, control['id']), control)

        locations.delete_location(connect, owner, target_id, 2)
        deleted = read()
        expect(deleted, [['Home', 1]])
        expect(locations.get_location(connect, owner, control['id']), control)
        conn.rollback()
        remaining = conn.execute('SELECT count(*) FROM pg_class WHERE oid = %s', (table_oid,)).fetchone()[0]
        expect(remaining, 0)
    return {
        'version': version, 'scope': 'Session-temporary saved_location table and fixture owner',
        'code': 'app.locations.create_location/get_location/list_locations/update_location/delete_location',
        'row_fields': ['name', 'revision'], 'before': before, 'after_create': created,
        'after_update': updated, 'after_delete': deleted, 'control_unchanged': True,
        'temporary_table_absent_after_rollback': True,
    }


def check_mongo(url):
    """Create, read, update and delete readings and hourly summaries in MongoDB 7 and return what was observed."""
    suffix = uuid4().hex
    start = datetime(2026, 1, 5, 0, tzinfo=timezone.utc)
    with MongoClient(url, serverSelectionTimeoutMS=5000) as client:
        version = client.server_info()['version']
        expect(version.split('.')[0], '7')
        db = client['query_crud_' + suffix]
        expect(db.list_collection_names(), [])
        owned = []
        try:
            raw = db.create_collection('readings_' + suffix)
            owned.append(raw)
            summaries = db.create_collection('summaries_' + suffix)
            owned.append(summaries)
            summaries.create_index([('carpark_id', 1), ('hour_start', 1)], unique=True)

            def rebuild(ids):
                """Rebuild the summaries for these car parks for the test hour."""
                stages = history.summary_build_pipeline(ids, start, start + timedelta(hours=1), summaries.name)
                list(raw.aggregate(stages))

            def read():
                """Every summary as [car park, fraction, readings]."""
                return [[d['carpark_id'], d['fraction'], d['readings']]
                        for d in summaries.find().sort('carpark_id', 1)]

            def observation(park, minute, available):
                """One test reading at the given minute."""
                return {'carpark_id': park, 'lot_type': 'C', 'timestamp': start + timedelta(minutes=minute),
                        'available': available, 'total': 8}

            before = read()
            expect(before, [])
            raw.insert_many([observation('CONTROL', 5, 2), observation('TARGET', 5, 4)])
            rebuild({'TARGET', 'CONTROL'})
            created = read()
            expect(created, [['CONTROL', 0.25, 1], ['TARGET', 0.5, 1]])
            control = summaries.find_one({'carpark_id': 'CONTROL'})
            raw.insert_one(observation('TARGET', 15, 8))
            rebuild({'TARGET'})
            updated = read()
            expect(updated, [['CONTROL', 0.25, 1], ['TARGET', 0.75, 2]])
            expect(summaries.find_one({'carpark_id': 'CONTROL'}), control)
            # Only the verifier deletes a derived row. ParkSmart keeps raw history.
            result = summaries.delete_one({'carpark_id': 'TARGET', 'hour_start': start})
            expect(result.deleted_count, 1)
            deleted = read()
            expect(deleted, [['CONTROL', 0.25, 1]])
            expect(summaries.find_one({'carpark_id': 'CONTROL'}), control)
            raw_count = raw.count_documents({})
            expect(raw_count, 3)
        finally:
            for collection in owned:
                collection.drop()
        expect(db.list_collection_names(), [])
    return {
        'version': version, 'scope': db.name, 'create_update': 'app.history.summary_build_pipeline ($merge)',
        'read': 'find on derived hourly summaries',
        'delete': 'Fixture-only delete_one by carpark_id and hour_start on a derived summary',
        'document_fields': ['carpark_id', 'fraction', 'readings'], 'before': before,
        'after_create': created, 'after_update': updated, 'after_delete': deleted,
        'deleted_count': result.deleted_count, 'control_unchanged': True,
        'raw_readings_after_scoped_delete': raw_count, 'fixture_collections_removed': True,
    }


def main():
    """Run both checks against the test services and print, or also save, the results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='Also write the verified results to this JSON file')
    args = parser.parse_args()
    pg_url = os.environ.get('PARKSMART_SCHEMA_TEST_PG_URL')
    mongo_url = os.environ.get('PARKSMART_SCHEMA_TEST_MONGO_URL')
    if not (pg_url and mongo_url):
        parser.error('Set PARKSMART_SCHEMA_TEST_PG_URL and PARKSMART_SCHEMA_TEST_MONGO_URL to test services')
    report = {
        'run_at_utc': datetime.now(timezone.utc).isoformat(), 'fixture': 'Synthetic, two records per engine',
        'expected': 'Only the target changes on update and disappears on delete. The control survives unchanged.',
        'postgresql': check_postgres(pg_url), 'mongodb': check_mongo(mongo_url), 'outcome': 'PASS',
    }
    output = json.dumps(report, indent=2) + '\n'
    if args.output:
        args.output.write_text(output, encoding='utf-8')
    print(output, end='')


if __name__ == '__main__':
    main()
