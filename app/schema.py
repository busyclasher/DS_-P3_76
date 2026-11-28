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
from pymongo import MongoClient, timeout

from . import accounts, areas, audit, carparks, locations, plans, vehicle_tariffs
from . import capacities, favourites, schema_migrations, tariff_pricing, sql_pricing
from .history import SUMMARY_COLLECTION
from .schema_indexes import MONGO_INDEXES, OPTIONAL_MONGO_INDEXES, drop_retired_indexes, ensure_indexes, retired
from .store import DEFAULT_RATE, SCHEMA, SEARCH_SCHEMA
from . import schema_migration_registry as registry

TABLES = ('operator', 'vehicle_category', 'rate_schedule', 'carpark', 'app_user',
          'auth_session', 'saved_location', 'parking_plan', 'carpark_management', 'admin_event',
          'carpark_tariff', 'planning_area', 'carpark_area', 'carpark_capacity', 'favourite',
          *tariff_pricing.TABLES, 'schema_migration')
DDL = (SCHEMA, accounts.ACCOUNT_SCHEMA, locations.LOCATION_SCHEMA, plans.PLAN_SCHEMA,
       carparks.MANAGEMENT_SCHEMA, audit.SCHEMA, vehicle_tariffs.TARIFF_LINK_SCHEMA, areas.AREA_SCHEMA,
       capacities.CAPACITY_SCHEMA, favourites.FAVOURITE_SCHEMA, tariff_pricing.SCHEMA,
       sql_pricing.SCHEMA, SEARCH_SCHEMA, schema_migrations.SCHEMA)
CONTRACT = Path(__file__).with_name('schema_contract.json')
VIEWS = ('carpark_search',)
LEGACY_FUNCTIONS = ('tariff_rule_integer', 'tariff_rule_clock', 'tariff_validate_rules',
                    'tariff_project_rules', 'tariff_sync_rules', 'tariff_guard_projection')
FUNCTIONS = tuple(dict.fromkeys(('reject_admin_event_change', *tariff_pricing.FUNCTION_NAMES,
                                 *sql_pricing.FUNCTION_NAMES, *LEGACY_FUNCTIONS)))


def seed_sql():
    """Fresh-install default, inserted only when the parent is newly created."""
    metadata, pricing, bands, prices = tariff_pricing.encode_rules(DEFAULT_RATE)
    if bands or prices:
        raise ValueError('The default seed must remain a minute tariff')

    def literal(value):
        """Render a Python value as a SQL literal for the exported script."""
        if value is None:
            return 'NULL'
        if isinstance(value, bool):
            return 'TRUE' if value else 'FALSE'
        if isinstance(value, int):
            return str(value)
        return "'" + str(value).replace("'", "''") + "'"
    meta = literal(json.dumps(metadata, ensure_ascii=False)) + '::jsonb'
    fields = ','.join(literal(value) for value in pricing)
    return ("WITH inserted AS (INSERT INTO rate_schedule(id,vehicle_category_id,metadata) "
            f"VALUES ('standard','C',{meta}) ON CONFLICT DO NOTHING RETURNING id) "
            "INSERT INTO tariff_pricing(rate_id,kind,cents_per_minute,peak_cents_per_minute,central,"
            f"night_cap_cents,free_sunday,session_cents,system) SELECT id,{fields} FROM inserted;")


def export_sql():
    """The whole PostgreSQL schema as one reviewable SQL script, with the migration ledger rows."""
    registry.verify_payloads()
    chunks = [*DDL, seed_sql()]
    chunks += ['INSERT INTO schema_migration (id,checksum) VALUES '
               f"('{item.id}','{item.checksum}') ON CONFLICT DO NOTHING;" for item in registry.MIGRATIONS]
    chunks.append('SET CONSTRAINTS ALL IMMEDIATE;')
    return '-- Generated from app schema constants; review before use.\nBEGIN;\n' + '\n'.join(chunks) + '\nCOMMIT;\n'


def source_hash():
    """SHA-256 of the exported schema script, which the contract file must match."""
    return hashlib.sha256(export_sql().encode('utf-8')).hexdigest()


def load_contract():
    """Read the expected catalogue, refusing a contract generated from older DDL."""
    expected = json.loads(CONTRACT.read_text(encoding='utf-8'))
    if expected['source_sha256'] != source_hash():
        raise ValueError('Schema contract is stale. Regenerate it on an isolated PostgreSQL 16 schema.')
    return expected['catalogue']


def normalise(value, namespace):
    """Drop the schema name from catalogue text so contracts compare across schemas."""
    if not isinstance(value, str):
        return value
    # pg_get_indexdef always qualifies its table; defaults may qualify sequences.
    return value.replace('"' + namespace.replace('"', '""') + '".', '').replace(namespace + '.', '')


def catalogue(conn, namespace='public'):
    """SELECT-only catalogue snapshot; caller sets the search path/transaction."""
    with conn.cursor(row_factory=dict_row) as cur:
        def rows(query, args=()):
            """Run a catalogue query and return its rows with schema names removed."""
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
    """An empty check result."""
    return {'missing': [], 'incompatible': [], 'warnings': [], 'unavailable': False}


def compare_catalogues(actual, expected):
    """Compare a live catalogue with the contract; list what is missing, incompatible or only a warning."""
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
    """Check PostgreSQL against the contract, including seeds, migrations and tariff integrity.

    A database that matches a known older release is reported as needing a migration rather than
    as incompatible.
    """
    if not conn.execute('SELECT 1 FROM pg_namespace WHERE nspname=%s', (namespace,)).fetchone():
        return report() | {'incompatible': [f'missing target schema:{namespace}']}
    actual = catalogue(conn, namespace)
    target = compare_catalogues(actual, expected)
    # Keep this set tied to the target layout, before historical differences are
    # reclassified. A legacy rules column must never be queried as metadata.
    compatible = catalogue_tables(expected, target)
    profile, historical = schema_migrations.recognise(actual, expected)
    migration_required = profile is not None and profile != 'current'
    result = historical if migration_required else target
    result.update(migration_required=migration_required, from_profile=profile)
    if migration_required:
        result['target_differences'] = {key: target[key] for key in ('missing', 'incompatible')}

    # Catalogue matching cannot see names occupied by unrelated relations. Keep
    # these blockers for recognised upgrades as well as current installations.
    installations = [expected]
    if migration_required:
        installations.append(dict(schema_migrations.profiles())['schema_nineteen_78af17a'])
    required_names = {item['name']: name for contract in installations
                      for name, table in contract['tables'].items() for item in table['indexes']}
    for name, kind, owner in conn.execute('SELECT c.relname,c.relkind,t.relname FROM pg_class c '
                                  'JOIN pg_namespace n ON n.oid=c.relnamespace '
                                  'LEFT JOIN pg_index i ON i.indexrelid=c.oid LEFT JOIN pg_class t ON t.oid=i.indrelid '
                                  'WHERE n.nspname=%s AND c.relname=ANY(%s)',
                                  (namespace, sorted(required_names))).fetchall():
        if kind != 'i' or owner != required_names[name]:
            result['incompatible'].append(f'index name occupied:{name}')
    for table, ident in [('operator', 'HDB'), ('operator', 'URA'), ('vehicle_category', 'C'),
                         ('vehicle_category', 'M'), ('rate_schedule', 'standard')]:
        if table in compatible:
            if not conn.execute(sql.SQL('SELECT 1 FROM {} WHERE id=%s').format(sql.Identifier(table)), (ident,)).fetchone():
                result['missing'].append(f'seed:{table}:{ident}')

    history = None
    if 'schema_migration' in compatible:
        history = schema_migrations.ledger_status(conn)
    elif 'schema_migration' not in actual['tables']:
        history = registry.inspect_rows([])
    if history is not None:
        result['pending_migrations'] = history['pending_migrations']
        result['applied_migrations'] = history['applied_migrations']
        result['missing'].extend('migration:' + ident for ident in history['pending_migrations'])
        result['incompatible'].extend(history['incompatible'])
        if migration_required:
            if registry.CUTOVER_ID in history['applied_migrations']:
                result['incompatible'].append('migration:cutover:catalogue')
            if registry.BRIDGE_ID in history['applied_migrations'] and not profile.startswith('schema_nineteen_'):
                result['incompatible'].append('migration:bridge:catalogue')
    if migration_required:
        result['tariff_errors'] = schema_migrations._legacy_preflight(conn, actual)
        for item in result['tariff_errors']:
            key = 'carpark_id' if 'carpark_id' in item else 'rate_id'
            result['incompatible'].append(('assignment:' if key == 'carpark_id' else 'tariff:') + item[key])
    elif 'rate_schedule' in compatible and all(name in compatible for name in tariff_pricing.TABLES):
        result['tariff_errors'] = tariff_pricing.validate_existing(conn)
        result['incompatible'].extend('tariff:' + item['rate_id'] for item in result['tariff_errors'])
        if not result['tariff_errors']:
            result['integrity_errors'] = tariff_pricing.integrity_errors(conn)
            result['incompatible'].extend(result['integrity_errors'])
    return result


def catalogue_tables(expected, result):
    """Tables that exist and match the contract, so their contents can be checked."""
    return [name for name in expected['tables'] if f'table:{name}' not in result['missing']
            and not any(item.startswith(f'table:{name}:') for item in result['incompatible'])]


def index_name(keys):
    """MongoDB's default name for an index on these keys."""
    return '_'.join(f'{key}_{direction}' for key, direction in keys)


def inspect_mongo(db):
    """Check each MongoDB collection's options and indexes; the forecast log is optional and only warns."""
    result = report()
    with timeout(10):
        collections = {item['name']: item for item in db.list_collections()}
        declared = [(name, indexes, False) for name, indexes in MONGO_INDEXES.items()]
        declared += [(name, indexes, True) for name, indexes in OPTIONAL_MONGO_INDEXES.items()]
        for name, indexes, optional in declared:
            absent = 'warnings' if optional else 'missing'
            if name not in collections:
                result[absent].append(f'{"optional " if optional else ""}collection:{name}'
                                      + (' (apply creates it)' if optional else ''))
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
                    result[absent].append(f'{"optional " if optional else ""}index:{name}:{index_name(keys)}')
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
    """Pin the search path and timeouts for this transaction, optionally read-only."""
    if read_only:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
    conn.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(sql.Identifier(namespace)))
    conn.execute('SET LOCAL statement_timeout = 15000')
    conn.execute('SET LOCAL lock_timeout = 5000')


def check(connect, db, expected, namespace='public'):
    """Check both databases; one that cannot be reached is reported as unavailable."""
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
    """Whether any database is unreachable or incompatible."""
    return any(value['unavailable'] or value['incompatible'] for value in results.values())


def add_missing_constraints(conn, expected, namespace, keys_only=False):
    """Add contract constraints the existing tables lack (only keys when keys_only is set)."""
    snapshot = catalogue(conn, namespace)
    for name, found in snapshot['tables'].items():
        present = {item['name'] for item in found['constraints']}
        for item in expected['tables'][name]['constraints']:
            if item['name'] not in present and (not keys_only or item['type'] in ('p', 'u')):
                conn.execute(sql.SQL('ALTER TABLE {} ADD CONSTRAINT {} ').format(
                    sql.Identifier(name), sql.Identifier(item['name'])) + sql.SQL(item['definition']))


def install_postgres(conn, expected, namespace):
    """Install only after a successful preflight, inside the caller's transaction."""
    add_missing_constraints(conn, expected, namespace, keys_only=True)
    for statement in DDL:
        conn.execute(statement)
    add_missing_constraints(conn, expected, namespace)
    tariff_pricing.write_tariff(conn, 'standard', 'C', DEFAULT_RATE, insert_only=True)
    conn.execute('SET CONSTRAINTS ALL IMMEDIATE')
    for migration in registry.MIGRATIONS:
        registry.record(conn, migration.id)
    final = inspect_postgres(conn, expected, namespace)
    if final['missing'] or final['incompatible']:
        raise ValueError('PostgreSQL postflight failed: ' + ', '.join(final['missing'] + final['incompatible']))


def install_mongo(db, outcome):
    """Create the missing collections and indexes and drop retired indexes."""
    current = inspect_mongo(db)
    if current['incompatible']:
        raise ValueError('MongoDB schema changed during preflight')
    outcome['mongo_started'] = True
    with timeout(60):
        present = set(db.list_collection_names())
        for name in [*MONGO_INDEXES, *OPTIONAL_MONGO_INDEXES]:
            if name not in present:
                db.create_collection(name)
            ensure_indexes(db[name])
            dropped = drop_retired_indexes(db[name])
            if dropped:
                outcome.setdefault('retired_indexes_dropped', []).extend(f'{name}:{index}' for index in dropped)


def result_status(checks, incomplete='missing'):
    """Overall status: blocked, migration_required, the incomplete label, or ready."""
    if blocked(checks):
        return 'blocked'
    if any(item.get('migration_required') for item in checks.values()):
        return 'migration_required'
    return incomplete if any(item['missing'] for item in checks.values()) else 'ready'


def require_ready(connect, db):
    """Read-only startup gate: runtime processes never install or upgrade storage."""
    with connect() as conn:
        namespace = conn.execute('SELECT current_schema()').fetchone()[0]
    checks = check(connect, db, load_contract(), namespace)
    if result_status(checks) != 'ready':
        raise RuntimeError('Schema setup or migration required; stop writers and run '
                           'python -m app.schema check, then the documented explicit setup/migration')


def migrate(connect, db, expected, namespace='public', dry_run=False):
    """Upgrade a recognised older schema to the current one (see schema_migrations)."""
    from .schema_migrations import migrate as run
    return run(connect, db, expected, namespace, dry_run)


def apply(connect, db, expected, namespace='public'):
    """Install whatever is missing in both databases after a read-only preflight.

    PostgreSQL is installed in one transaction under an advisory lock, then MongoDB. A database
    that needs a migration or is incompatible is left untouched.
    """
    results = check(connect, db, expected, namespace)
    outcome = {'operation': 'apply', 'postgres_committed': False, 'mongo_started': False, 'checks': results}
    if blocked(results) or any(item.get('migration_required') for item in results.values()):
        outcome['status'] = 'blocked'
        return outcome
    stage = 'postgres'
    try:
        with connect() as conn:
            configure(conn, namespace)
            conn.execute('SELECT pg_advisory_xact_lock(hashtext(current_schema()),1347635025)')
            again = inspect_postgres(conn, expected, namespace)
            if again['incompatible'] or again.get('migration_required'):
                raise ValueError('PostgreSQL schema changed during preflight')
            install_postgres(conn, expected, namespace)
        outcome['postgres_committed'] = True
        stage = 'mongo'
        install_mongo(db, outcome)
        outcome['checks'] = check(connect, db, expected, namespace)
        outcome['status'] = 'ready' if result_status(outcome['checks']) == 'ready' else 'partial'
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
    """Command line: check, apply, migrate or export-sql; prints the result as JSON."""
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
            status = result_status(checks)
            result = {'operation': 'check', 'status': status, 'checks': checks}
        print(json.dumps(result, indent=2))
        return 0 if result['status'] in ('ready', 'planned') else 1


if __name__ == '__main__':
    raise SystemExit(main())
