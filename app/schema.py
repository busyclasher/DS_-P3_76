"""Explicit, additive schema setup. `check` only reads database catalogues.

The PostgreSQL contract is generated from the existing DDL on PostgreSQL 16,
not maintained as a second set of CREATE TABLE statements.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pymongo import MongoClient, timeout

from . import accounts, areas, audit, carparks, locations, plans, vehicle_tariffs
from . import capacities, favourites, schema_migrations, tariff_pricing, sql_pricing
from .history import SUMMARY_COLLECTION
from .schema_indexes import MONGO_INDEXES, drop_retired_indexes, ensure_indexes, retired
from .store import DEFAULT_RATE, SCHEMA

TABLES = ('operator', 'vehicle_category', 'rate_schedule', 'carpark', 'app_user',
          'auth_session', 'saved_location', 'parking_plan', 'carpark_management', 'admin_event',
          'carpark_tariff', 'planning_area', 'carpark_area', 'carpark_capacity', 'favourite',
          *tariff_pricing.TABLES, 'schema_migration')
DDL = (SCHEMA, accounts.ACCOUNT_SCHEMA, locations.LOCATION_SCHEMA, plans.PLAN_SCHEMA,
       carparks.MANAGEMENT_SCHEMA, audit.SCHEMA, vehicle_tariffs.TARIFF_LINK_SCHEMA, areas.AREA_SCHEMA,
       capacities.CAPACITY_SCHEMA, favourites.FAVOURITE_SCHEMA, tariff_pricing.SCHEMA,
       sql_pricing.SCHEMA, schema_migrations.SCHEMA)
CONTRACT = Path(__file__).with_name('schema_contract.json')
VIEWS = ('carpark_search',)
FUNCTIONS = ('reject_admin_event_change', *tariff_pricing.FUNCTION_NAMES, *sql_pricing.FUNCTION_NAMES)


def export_sql():
    seed = json.dumps(DEFAULT_RATE, ensure_ascii=False).replace("'", "''")
    chunks = [DDL[0], "INSERT INTO rate_schedule (id,vehicle_category_id,rules) "
              f"VALUES ('standard','C','{seed}'::jsonb) ON CONFLICT DO NOTHING;", *DDL[1:],
              'SELECT tariff_project_rules(id) FROM rate_schedule ORDER BY id;',
              'INSERT INTO schema_migration (id,checksum) VALUES '
              f"('{schema_migrations.MIGRATION_ID}','{schema_migrations.checksum(DDL)}') ON CONFLICT DO NOTHING;"]
    return '-- Generated from app schema constants; review before use.\nBEGIN;\n' + '\n'.join(chunks) + '\nCOMMIT;\n'


def source_hash():
    return hashlib.sha256(export_sql().encode('utf-8')).hexdigest()


def load_contract():
    expected = json.loads(CONTRACT.read_text(encoding='utf-8'))
    if expected['source_sha256'] != source_hash():
        raise ValueError('Schema contract is stale. Regenerate it on an isolated PostgreSQL 16 schema.')
    return expected['catalogue']


def normalise(value, namespace):
    if not isinstance(value, str):
        return value
    # pg_get_indexdef always qualifies its table; defaults may qualify sequences.
    return value.replace('"' + namespace.replace('"', '""') + '".', '').replace(namespace + '.', '')


def catalogue(conn, namespace='public'):
    """SELECT-only catalogue snapshot; caller sets the search path/transaction."""
    with conn.cursor(row_factory=dict_row) as cur:
        def rows(query, args=()):
            cur.execute(query, args)
            return [{key: normalise(value, namespace) for key, value in row.items()} for row in cur.fetchall()]
        relations = rows('SELECT c.relname AS name,c.relkind AS kind,c.relpersistence AS persistence,'
                         'c.relrowsecurity AS rls,c.relforcerowsecurity AS force_rls '
                         'FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace '
                         'WHERE n.nspname=%s AND c.relname=ANY(%s) ORDER BY c.relname', (namespace, list(TABLES)))
        result = {'tables': {row.pop('name'): row for row in relations}}
        for name, table in result['tables'].items():
            if table['kind'] != 'r':
                continue
            params = (namespace, name)
            table['columns'] = rows("SELECT a.attname AS name,format_type(a.atttypid,a.atttypmod) AS type,"
                'a.attnotnull AS not_null,pg_get_expr(d.adbin,d.adrelid) AS "default",'
                "a.attidentity AS identity,a.attgenerated AS generated "
                "FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum "
                "WHERE n.nspname=%s AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum", params)
            table['constraints'] = rows('SELECT con.conname AS name,con.contype AS type,'
                'pg_get_constraintdef(con.oid) AS definition,con.convalidated AS validated '
                'FROM pg_constraint con JOIN pg_class c ON c.oid=con.conrelid '
                'JOIN pg_namespace n ON n.oid=c.relnamespace '
                'WHERE n.nspname=%s AND c.relname=%s ORDER BY con.conname', params)
            table['indexes'] = rows('SELECT i.relname AS name,pg_get_indexdef(x.indexrelid) AS definition,'
                'x.indisvalid AS valid,x.indisready AS ready,x.indisunique AS "unique" '
                'FROM pg_index x JOIN pg_class c ON c.oid=x.indrelid '
                'JOIN pg_class i ON i.oid=x.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace '
                'WHERE n.nspname=%s AND c.relname=%s ORDER BY i.relname', params)
            table['triggers'] = rows('SELECT t.tgname AS name,pg_get_triggerdef(t.oid) AS definition,t.tgenabled AS enabled '
                'FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid '
                'JOIN pg_namespace n ON n.oid=c.relnamespace '
                'WHERE n.nspname=%s AND c.relname=%s AND NOT t.tgisinternal ORDER BY t.tgname', params)
        result['functions'] = rows("SELECT p.proname AS name,pg_get_function_identity_arguments(p.oid) AS arguments,"
            "p.prosrc AS body,l.lanname AS language,pg_get_function_result(p.oid) AS result,"
            "p.prosecdef AS security_definer,p.proconfig AS config,p.provolatile AS volatility,"
            "p.proisstrict AS strict,p.proparallel AS parallel,p.proretset AS returns_set,"
            "pg_get_expr(p.proargdefaults,0) AS argument_defaults "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace JOIN pg_language l ON l.oid=p.prolang "
            "WHERE n.nspname=%s AND p.proname=ANY(%s) AND p.prokind<>'a' ORDER BY p.proname,arguments", (namespace, list(FUNCTIONS)))
        result['views'] = {}
        for view in rows('SELECT c.relname AS name,c.relkind AS kind,c.reloptions AS options,'
                         "CASE WHEN c.relkind='v' THEN pg_get_viewdef(c.oid,true) END AS definition "
                         'FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace '
                         'WHERE n.nspname=%s AND c.relname=ANY(%s) ORDER BY c.relname', (namespace, list(VIEWS))):
            name = view.pop('name')
            view['columns'] = rows('SELECT a.attname AS name,format_type(a.atttypid,a.atttypmod) AS type '
                'FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid '
                'JOIN pg_namespace n ON n.oid=c.relnamespace '
                'WHERE n.nspname=%s AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum',
                (namespace, name))
            result['views'][name] = view
        result['aggregates'] = rows('SELECT p.proname AS name,pg_get_function_identity_arguments(p.oid) AS arguments,'
            'a.aggtransfn::regprocedure::text AS transition,a.aggfinalfn::regprocedure::text AS final,'
            'a.aggcombinefn::regprocedure::text AS combine,a.aggserialfn::regprocedure::text AS serial,'
            'a.aggdeserialfn::regprocedure::text AS deserial,a.aggsortop::regoperator::text AS sort_operator,'
            'a.aggmtransfn::regprocedure::text AS moving_transition,a.aggminvtransfn::regprocedure::text AS moving_inverse,'
            'a.aggmfinalfn::regprocedure::text AS moving_final,a.aggfinalextra AS final_extra,'
            'a.aggmfinalextra AS moving_final_extra,a.aggfinalmodify AS final_modify,'
            'a.aggmfinalmodify AS moving_final_modify,a.aggnumdirectargs AS direct_args,p.proparallel AS parallel,'
            'format_type(a.aggtranstype,NULL) AS state_type,a.aggtransspace AS state_space,'
            'format_type(a.aggmtranstype,NULL) AS moving_state_type,a.aggmtransspace AS moving_state_space,'
            'a.aggminitval AS moving_initial,a.agginitval AS initial,a.aggkind AS kind '
            'FROM pg_aggregate a JOIN pg_proc p ON p.oid=a.aggfnoid '
            'JOIN pg_namespace n ON n.oid=p.pronamespace '
            'WHERE n.nspname=%s AND p.proname=ANY(%s) ORDER BY p.proname,arguments', (namespace, list(FUNCTIONS)))
        return result


def report():
    return {'missing': [], 'incompatible': [], 'warnings': [], 'unavailable': False}


def compare_catalogues(actual, expected):
    result = report()
    for name, wanted in expected['tables'].items():
        found = actual['tables'].get(name)
        if found is None:
            result['missing'].append(f'table:{name}')
            continue
        for field in ('kind', 'persistence', 'rls', 'force_rls', 'columns'):
            if found.get(field) != wanted[field]:
                result['incompatible'].append(f'table:{name}:{field}')
        for group in ('constraints', 'indexes', 'triggers'):
            existing = {item['name']: item for item in found.get(group, [])}
            required = {item['name']: item for item in wanted[group]}
            for ident, item in required.items():
                if ident not in existing:
                    result['missing'].append(f'{group}:{name}:{ident}')
                elif existing[ident] != item:
                    result['incompatible'].append(f'{group}:{name}:{ident}')
            for ident, item in existing.items():
                if ident not in required:
                    # Extra non-unique indexes do not change data acceptance.
                    bucket = 'warnings' if group == 'indexes' and not item['unique'] and item['valid'] else 'incompatible'
                    result[bucket].append(f'extra {group}:{name}:{ident}')
    for name, wanted in expected.get('views', {}).items():
        if name not in actual.get('views', {}):
            result['missing'].append(f'view:{name}')
        elif actual['views'][name] != wanted:
            result['incompatible'].append(f'view:{name}')
    for group, label in (('functions', 'function'), ('aggregates', 'aggregate')):
        present = {(f['name'], f['arguments']): f for f in actual.get(group, [])}
        required = {(f['name'], f['arguments']): f for f in expected.get(group, [])}
        for key, wanted in required.items():
            if key not in present:
                result['missing'].append(f'{label}:{key[0]}')
            elif present[key] != wanted:
                result['incompatible'].append(f'{label}:{key[0]}')
        for key in present.keys() - required.keys():
            result['incompatible'].append(f'extra {label}:{key[0]}({key[1]})')
    return result


def inspect_postgres(conn, expected, namespace='public'):
    if not conn.execute('SELECT 1 FROM pg_namespace WHERE nspname=%s', (namespace,)).fetchone():
        return report() | {'incompatible': [f'missing target schema:{namespace}']}
    result = compare_catalogues(catalogue(conn, namespace), expected)
    # Report namespace collisions too: CREATE INDEX IF NOT EXISTS otherwise skips them.
    required_names = {item['name']: name for name, table in expected['tables'].items() for item in table['indexes']}
    for name, kind, owner in conn.execute('SELECT c.relname,c.relkind,t.relname FROM pg_class c '
                                  'JOIN pg_namespace n ON n.oid=c.relnamespace '
                                  'LEFT JOIN pg_index i ON i.indexrelid=c.oid LEFT JOIN pg_class t ON t.oid=i.indrelid '
                                  'WHERE n.nspname=%s AND c.relname=ANY(%s)',
                                  (namespace, sorted(required_names))).fetchall():
        if kind != 'i' or owner != required_names[name]:
            result['incompatible'].append(f'index name occupied:{name}')
    for table, ident in [('operator', 'HDB'), ('operator', 'URA'), ('vehicle_category', 'C'),
                         ('vehicle_category', 'M'), ('rate_schedule', 'standard')]:
        if table in catalogue_tables(expected, result):
            if not conn.execute(sql.SQL('SELECT 1 FROM {} WHERE id=%s').format(sql.Identifier(table)), (ident,)).fetchone():
                result['missing'].append(f'seed:{table}:{ident}')
    from . import schema_migrations, tariff_pricing
    compatible = catalogue_tables(expected, result)
    if 'schema_migration' in compatible:
        history = schema_migrations.ledger_status(conn)
        result['pending_migrations'] = history['pending_migrations']
        result['applied_migrations'] = history['applied_migrations']
        result['missing'].extend('migration:' + ident for ident in history['pending_migrations'])
        result['incompatible'].extend(history['incompatible'])
    if 'rate_schedule' in compatible:
        result['tariff_errors'] = tariff_pricing.validate_existing(conn)
        result['incompatible'].extend('tariff:' + item['rate_id'] for item in result['tariff_errors'])
        if all(name in compatible for name in tariff_pricing.TABLES) and not result['tariff_errors']:
            result['projection_errors'] = tariff_pricing.projection_errors(conn)
            result['incompatible'].extend(result['projection_errors'])
    return result


def catalogue_tables(expected, result):
    return [name for name in expected['tables'] if f'table:{name}' not in result['missing']
            and not any(item.startswith(f'table:{name}:') for item in result['incompatible'])]


def index_name(keys):
    return '_'.join(f'{key}_{direction}' for key, direction in keys)


def inspect_mongo(db):
    result = report()
    with timeout(10):
        collections = {item['name']: item for item in db.list_collections()}
        for name, indexes in MONGO_INDEXES.items():
            if name not in collections:
                result['missing'].append(f'collection:{name}')
                continue
            meta = collections[name]
            options = meta.get('options', {})
            if meta['type'] != 'collection' or any(options.get(key) for key in
                    ('validator', 'capped', 'timeseries', 'collation', 'clusteredIndex')):
                result['incompatible'].append(f'collection options:{name}')
                continue
            existing = list(db[name].list_indexes())
            for item in existing:
                if 'expireAfterSeconds' in item:
                    result['incompatible'].append(f'TTL:{name}:{item["name"]}')
            required = [([('_id', 1)], True), *indexes]
            matched = set()
            for keys, unique in required:
                candidates = [item for item in existing if list(item['key'].items()) == keys]
                valid = [item for item in candidates if bool(item.get('unique', item['name'] == '_id_')) == unique
                         and not any(item.get(key) for key in ('sparse', 'partialFilterExpression', 'hidden', 'collation'))
                         and 'expireAfterSeconds' not in item]
                if valid:
                    matched.add(valid[0]['name'])
                elif candidates or any(item['name'] == index_name(keys) for item in existing):
                    result['incompatible'].append(f'index:{name}:{index_name(keys)}')
                else:
                    result['missing'].append(f'index:{name}:{index_name(keys)}')
            for item in existing:
                if item['name'] in matched:
                    continue
                if retired(name, item):
                    result['warnings'].append(f'retired index:{name}:{item["name"]} (apply drops it)')
                else:
                    bucket = 'incompatible' if item.get('unique') else 'warnings'
                    result[bucket].append(f'extra index:{name}:{item["name"]}')
        if 'availability_readings' in collections and SUMMARY_COLLECTION in collections:
            if db.availability_readings.find_one({}, {'_id': 1}) and not db[SUMMARY_COLLECTION].find_one({}, {'_id': 1}):
                result['warnings'].append('Raw history exists but summaries are empty; rebuild explicitly.')
    return result


def configure(conn, namespace, read_only=False):
    if read_only:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
    conn.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(sql.Identifier(namespace)))
    conn.execute('SET LOCAL statement_timeout = 15000')
    conn.execute('SET LOCAL lock_timeout = 5000')


def check(connect, db, expected, namespace='public'):
    results = {}
    for name in ('postgres', 'mongo'):
        try:
            if name == 'postgres':
                with connect() as conn:
                    configure(conn, namespace, read_only=True)
                    results[name] = inspect_postgres(conn, expected, namespace)
            else:
                results[name] = inspect_mongo(db)
        except Exception as exc:
            results[name] = report() | {'unavailable': True, 'error': type(exc).__name__}
    return results


def blocked(results):
    return any(value['unavailable'] or value['incompatible'] for value in results.values())


def add_missing_constraints(conn, expected, namespace, keys_only=False):
    snapshot = catalogue(conn, namespace)
    for name, found in snapshot['tables'].items():
        present = {item['name'] for item in found['constraints']}
        for item in expected['tables'][name]['constraints']:
            if item['name'] not in present and (not keys_only or item['type'] in ('p', 'u')):
                conn.execute(sql.SQL('ALTER TABLE {} ADD CONSTRAINT {} ').format(
                    sql.Identifier(name), sql.Identifier(item['name'])) + sql.SQL(item['definition']))


def install_postgres(conn, expected, namespace, *, ddl=None):
    """Install only after a successful preflight, inside the caller's transaction."""
    from . import schema_migrations, tariff_pricing
    statements = DDL if ddl is None else ddl
    add_missing_constraints(conn, expected, namespace, keys_only=True)
    conn.execute(statements[0])
    conn.execute("INSERT INTO rate_schedule (id,vehicle_category_id,rules) VALUES ('standard','C',%s) "
                 'ON CONFLICT DO NOTHING', (Jsonb(DEFAULT_RATE),))
    for statement in statements[1:]:
        conn.execute(statement)
    add_missing_constraints(conn, expected, namespace)
    tariff_pricing.backfill(conn)
    schema_migrations.record(conn, DDL)
    final = inspect_postgres(conn, expected, namespace)
    if final['missing'] or final['incompatible']:
        raise ValueError('PostgreSQL postflight failed: ' + ', '.join(final['missing'] + final['incompatible']))


def install_mongo(db, outcome):
    current = inspect_mongo(db)
    if current['incompatible']:
        raise ValueError('MongoDB schema changed during preflight')
    outcome['mongo_started'] = True
    with timeout(60):
        present = set(db.list_collection_names())
        for name in MONGO_INDEXES:
            if name not in present:
                db.create_collection(name)
            ensure_indexes(db[name])
            dropped = drop_retired_indexes(db[name])
            if dropped:
                outcome.setdefault('retired_indexes_dropped', []).extend(f'{name}:{index}' for index in dropped)


def result_status(checks, incomplete='missing'):
    return 'blocked' if blocked(checks) else incomplete if any(item['missing'] for item in checks.values()) else 'ready'


def migrate(connect, db, expected, namespace='public', dry_run=False):
    from .schema_migrations import migrate as run
    return run(connect, db, expected, namespace, dry_run)


def apply(connect, db, expected, namespace='public'):
    results = check(connect, db, expected, namespace)
    outcome = {'operation': 'apply', 'postgres_committed': False, 'mongo_started': False, 'checks': results}
    if blocked(results):
        outcome['status'] = 'blocked'
        return outcome
    stage = 'postgres'
    try:
        with connect() as conn:
            configure(conn, namespace)
            conn.execute('SELECT pg_advisory_xact_lock(hashtext(current_schema()),1347635025)')
            again = inspect_postgres(conn, expected, namespace)
            if again['incompatible']:
                raise ValueError('PostgreSQL schema changed during preflight')
            install_postgres(conn, expected, namespace)
        outcome['postgres_committed'] = True
        stage = 'mongo'
        install_mongo(db, outcome)
        outcome['checks'] = check(connect, db, expected, namespace)
        outcome['status'] = 'ready' if not blocked(outcome['checks']) and not any(
            item['missing'] for item in outcome['checks'].values()) else 'partial'
    except Exception as exc:
        outcome['status'] = 'partial' if outcome['postgres_committed'] else 'failed'
        outcome['error'] = type(exc).__name__
        outcome['failed_stage'] = stage
        if isinstance(exc, psycopg.Error):
            outcome['sqlstate'] = exc.sqlstate
            outcome['constraint'] = exc.diag.constraint_name
        outcome['checks'] = check(connect, db, expected, namespace)
    return outcome


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('check', 'apply', 'migrate', 'export-sql'))
    parser.add_argument('--dry-run', action='store_true', help='Read-only migration preflight')
    args = parser.parse_args()
    if args.dry_run and args.operation != 'migrate':
        parser.error('--dry-run is only supported for migrate')
    if args.operation == 'export-sql':
        print(export_sql(), end='')
        return 0
    try:
        expected = load_contract()
    except (OSError, ValueError) as exc:
        print(json.dumps({'status': 'configuration_error', 'detail': str(exc)}))
        return 2
    pg_url, mongo_url = os.environ.get('DATABASE_URL'), os.environ.get('MONGO_URL')
    if not pg_url or not mongo_url:
        print(json.dumps({'status': 'configuration_error', 'detail': 'Set DATABASE_URL and MONGO_URL explicitly; no implicit target.'}))
        return 2
    connect = lambda: psycopg.connect(pg_url, connect_timeout=5)
    try:
        client = MongoClient(mongo_url, serverSelectionTimeoutMS=5000, tz_aware=True)
        db = client[os.environ.get('MONGO_DATABASE', 'parksmart')]
    except Exception as exc:
        print(json.dumps({'status': 'configuration_error', 'error': type(exc).__name__}))
        return 2
    with client:
        if args.operation == 'apply':
            result = apply(connect, db, expected)
        elif args.operation == 'migrate':
            result = migrate(connect, db, expected, dry_run=args.dry_run)
        else:
            checks = check(connect, db, expected)
            status = 'blocked' if blocked(checks) else 'missing' if any(item['missing'] for item in checks.values()) else 'ready'
            result = {'operation': 'check', 'status': status, 'checks': checks}
        print(json.dumps(result, indent=2))
        return 0 if result['status'] in ('ready', 'planned') else 1


if __name__ == '__main__':
    raise SystemExit(main())
