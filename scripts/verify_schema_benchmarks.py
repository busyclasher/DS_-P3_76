"""Run current-schema benchmark compatibility checks on disposable synthetic data.

Set DATABASE_URL/MONGO_URL to isolated PG16/Mongo7 test services. This creates and
removes only random namespaces. Timings are smoke-test evidence, not a repeat of
the team's full-size performance experiment. HTTP API parity is not exercised.
Run: python -m scripts.verify_schema_benchmarks --output-dir test-results/schema-benchmarks
"""
import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from pymongo import MongoClient

from app import schema
from app.store import DESTINATIONS, LiveStore
from app.vehicle_tariffs import apply_hdb_tariffs
from scripts.audit_dataset import audit
from scripts.bench import a01_search_parity, a06_managed_pricing, b10_capacity, common, config
from scripts.schema_fixture import install_current_schema


def main():
    """Run the benchmark compatibility checks on disposable data and write their results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    names = ('A-01-query-parity.json', 'A-06-pricing-smoke.json', 'dataset-audit-smoke.json',
             'B-10-capacity-sync.csv', 'summary.json')
    if any((output / name).exists() for name in names):
        parser.error('Use a new output directory; previous evidence must be preserved')
    url, mongo_url = os.environ['DATABASE_URL'], os.environ['MONGO_URL']
    namespace, database = 'benchmark_check_' + uuid4().hex, 'benchmark_check_' + uuid4().hex
    with psycopg.connect(url) as conn:
        assert conn.info.server_version // 10000 == 16
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(namespace)))
    client = MongoClient(mongo_url, tz_aware=True, serverSelectionTimeoutMS=5000)
    store = object.__new__(LiveStore)
    store.connect = lambda: psycopg.connect(url, options=f'-csearch_path={namespace}', connect_timeout=5)
    store.mongo, store.db = client, client[database]
    store.collection, store.summaries = store.db.availability_readings, store.db.hourly_summaries

    def save(name, value):
        """Write one result as JSON in the output folder."""
        (output / name).write_text(json.dumps(value, indent=2, default=str) + '\n', encoding='utf-8')

    try:
        assert client.server_info()['version'].startswith('7.')
        install_current_schema(store.connect)
        schema.install_mongo(store.db, {})
        parks = [dict(id=f'CHECK-{n}-{i}', address=f'Synthetic {destination["name"]} {i}',
                      lat=destination['lat'], lon=destination['lon'] + i * .001,
                      type='SURFACE', night_parking='YES', short_term='WHOLE DAY')
                 for n, destination in enumerate(DESTINATIONS) for i in range(2)]
        store.upsert_parks(parks)
        with store.connect() as conn:
            apply_hdb_tariffs(conn, {park['id'] for park in parks[::2]})
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        store.write_readings([dict(carpark_id=park['id'], lot_type='C', timestamp=now - timedelta(days=day),
                                  available=30, total=60, source='synthetic verifier')
                              for park in parks for day in (0, 7, 14, 21)])
        store.initialize()
        query = a01_search_parity.query_parity(store)
        assert query == {'C': {'rows': 10, 'identical': True}, 'M': {'rows': 5, 'identical': True}}
        save('A-01-query-parity.json', {'fixture': 'synthetic', 'query_level': query, 'api_status': 'not_run'})
        pricing = a06_managed_pricing.benchmark(store, warmups=1, runs=3)
        assert pricing['all_identical'] and len(pricing['cases']) == 30
        save('A-06-pricing-smoke.json', pricing | {'fixture': 'synthetic smoke; not a full-size benchmark'})
        inventory = audit(store, now + timedelta(minutes=1))
        assert inventory['postgresql']['carparks_with_rate'] == 10
        assert inventory['postgresql']['carparks_with_verified_rate'] == 10
        save('dataset-audit-smoke.json', inventory | {'fixture': 'synthetic; sparse coverage expected'})
        config.PG_URL, config.MONGO_URL = url, mongo_url
        common.RESULTS = output
        capacity = b10_capacity.run(parks=[(park['id'], 60) for park in parks], source_schema=namespace,
                                    polls=3, batches=3, motorcycle_parks=5, batch_rows=60)
        assert len(capacity) == 7 and all(row['capacities_stored'] == 15 for row in capacity)
        summary = {'status': 'passed', 'fixture': '10 synthetic HDB parks; 5 motorcycle assignments',
                   'run_at': now, 'postgres_major': 16, 'mongo_major': 7,
                   'query_parity_rows': 15, 'pricing_cases': 30, 'quotes_compared': pricing['quotes_compared'],
                   'capacity_paths': 2, 'capacity_rows_per_path': 15,
                   'http_api_comparison': 'not_run', 'full_size_benchmark': 'not_run',
                   'schema_source_sha256': schema.source_hash()}
        save('summary.json', summary)
        print(json.dumps(summary, indent=2, default=str))
    finally:
        client.drop_database(database)
        client.close()
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(namespace)))


if __name__ == '__main__':
    main()
