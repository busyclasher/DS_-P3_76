"""Recognised schema upgrades; no general-purpose drift repair.

Historical SQL and PostgreSQL 16 catalogues are pinned in schema_baselines.
Historical stores traverse the frozen bridge before the atomic relational cutover.
"""
import hashlib
import json
from pathlib import Path

from . import schema_migration_registry as registry


MIGRATION_ID = registry.BRIDGE_ID
SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migration (
 id TEXT PRIMARY KEY,
 checksum TEXT NOT NULL,
 applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""
UPGRADE_SQL = registry.bridge_upgrade_sql()
BASELINES = Path(__file__).with_name('schema_baselines')


def checksum(ddl=None):
    """Compatibility entry point; historical identity never depends on current DDL."""
    registry.verify_payloads()
    return registry.BRIDGE_CHECKSUM


def profiles():
    """Yield each pinned historical release and its catalogue, after checking both checksums."""
    manifest = json.loads((BASELINES / 'manifest.json').read_text(encoding='utf-8'))
    for profile in manifest['profiles']:
        source = (BASELINES / profile['sql']).read_bytes()
        if hashlib.sha256(source).hexdigest() != profile['sql_sha256']:
            raise ValueError(f"Historical SQL checksum mismatch: {profile['id']}")
        contract = json.loads((BASELINES / profile['contract']).read_text(encoding='utf-8'))
        if contract['source_sha256'] != profile['sql_sha256']:
            raise ValueError(f"Historical contract checksum mismatch: {profile['id']}")
        yield profile['id'], contract['catalogue']


def recognise(actual, expected):
    """Match target or a pinned historical catalogue; never invent hybrid columns."""
    from .schema import compare_catalogues
    target = compare_catalogues(actual, expected)
    if not target['incompatible']:
        return 'current', target
    candidates = sorted(profiles(), key=lambda item: len(set(actual['tables']) ^ set(item[1]['tables'])))
    for name, baseline in candidates:
        if set(actual['tables']) - set(baseline['tables']):
            continue
        inspected = compare_catalogues(actual, baseline)
        if not inspected['incompatible']:
            return name, inspected
    return None, target


def ledger_status(conn):
    """Classify the rows of the schema_migration table (see the registry)."""
    return registry.ledger_status(conn)


def inspect_ledger(conn, ddl=None):
    """Whether migrations are pending, and any ledger incompatibilities."""
    status = ledger_status(conn)
    return bool(status['pending_migrations']), status['incompatible']


def record(conn, ddl=None):
    """Record the bridge migration as applied."""
    registry.record(conn)


def _legacy_rates(conn):
    """Every tariff with its legacy JSON rules."""
    return conn.execute('SELECT id,vehicle_category_id,rules FROM rate_schedule ORDER BY id').fetchall()


def _typed_rows(conn):
    """All rows of the typed tariff tables, in a stable order for comparison."""
    return {
        table: conn.execute(f'SELECT * FROM {table} ORDER BY 1,2,3').fetchall()
        for table in ('tariff_pricing', 'tariff_band', 'tariff_band_price')
    }


def _legacy_preflight(conn, actual):
    """Validate all conversions without changing source rules or projection rows."""
    from . import tariff_pricing
    errors = []
    # Missing projection tables are reconstructible from historical JSON. Rows
    # in every table that still exists must already agree; a missing sibling is
    # never permission to overwrite an unrelated price/clock mismatch.
    stored = {}
    for table in tariff_pricing.TABLES:
        if table not in actual['tables']:
            continue
        by_rate = {}
        for row in conn.execute(f'SELECT * FROM {table} ORDER BY 1,2,3'):
            by_rate.setdefault(row[0], []).append(tuple(row))
        stored[table] = by_rate
    if 'rate_schedule' in actual['tables']:
        for ident, _, rules in _legacy_rates(conn):
            found = {table: rows.pop(ident, []) for table, rows in stored.items()}
            try:
                tariff_pricing.validate_rules(rules)
                tariff_pricing.encode_rules(rules)
                pricing, bands, prices = tariff_pricing._expected_rows(ident, rules)
                expected = dict(zip(tariff_pricing.TABLES, ([pricing], bands, prices)))
                for table, rows in found.items():
                    if rows != expected[table]:
                        errors.append({'rate_id': ident,
                                       'reason': f'Legacy pricing projection differs from rules ({table})'})
            except (ValueError, TypeError, KeyError) as exc:
                errors.append({'rate_id': ident, 'reason': str(exc) if isinstance(exc, ValueError)
                               else 'Tariff cannot be represented safely'})
    orphaned = {ident for rows in stored.values() for ident in rows}
    errors += [{'rate_id': ident, 'reason': 'Orphaned legacy pricing rows'} for ident in sorted(orphaned)]
    if {'carpark', 'rate_schedule'} <= actual['tables'].keys():
        for ident, rate_id in conn.execute(
            "SELECT c.id,c.rate_id FROM carpark c LEFT JOIN rate_schedule r ON r.id=c.rate_id "
            "WHERE c.rate_id IS NOT NULL AND r.vehicle_category_id IS DISTINCT FROM 'C' ORDER BY c.id"
        ):
            errors.append({'carpark_id': ident, 'rate_id': rate_id, 'reason': 'Car assignment must reference a C tariff'})
    if 'carpark_tariff' in actual['tables']:
        # A pre-existing C row is not a valid bridge state, even if the old
        # non-car CHECK was manually removed. Do not guess which link wins.
        for ident in conn.execute("SELECT carpark_id FROM carpark_tariff WHERE vehicle_category_id='C' ORDER BY 1"):
            errors.append({'carpark_id': ident[0], 'reason': 'Unexpected car assignment in legacy junction'})
    return errors


def _preflight(conn, expected, namespace):
    """Consume the same read-only classification used by check and startup."""
    from . import schema
    checked = schema.inspect_postgres(conn, expected, namespace)
    if checked['incompatible'] or checked.get('from_profile') is None:
        return None, checked
    return checked['from_profile'], {
        'pending_migrations': checked['pending_migrations'],
        'applied_migrations': checked['applied_migrations'],
        'incompatible': [],
    }


def _install_bridge(conn, namespace):
    """Historical transition with its own frozen objects, seed and contract."""
    from . import schema, tariff_pricing
    bridge = dict(profiles())['schema_nineteen_78af17a']
    before = schema.catalogue(conn, namespace)
    missing_projection = [table for table in tariff_pricing.TABLES if table not in before['tables']]
    columns = before['tables'].get('carpark', {}).get('columns', [])
    if columns and not any(column['name'] == 'source_code' for column in columns):
        conn.execute(UPGRADE_SQL)
    schema.add_missing_constraints(conn, bridge, namespace, keys_only=True)
    conn.execute(registry.bridge_ddl())
    source = (BASELINES / 'schema_nineteen_78af17a.sql').read_text(encoding='utf-8')
    seed = next(line for line in source.splitlines() if line.startswith('INSERT INTO rate_schedule '))
    conn.execute(seed)
    if missing_projection:
        # Restore only absent tables before re-adding their children's FKs.
        # All surviving rows were compared with JSON during locked preflight.
        # Without this ordering a missing parent table with intact child rows
        # either fails FK installation or collides when the old projector runs.
        rows = {table: [] for table in missing_projection}
        for ident, _, rules in _legacy_rates(conn):
            pricing, bands, prices = tariff_pricing._expected_rows(ident, rules)
            for table, values in zip(tariff_pricing.TABLES, ([pricing], bands, prices)):
                if table in rows:
                    rows[table].extend(values)
        previous_guard = conn.execute("SELECT current_setting('parksmart.tariff_projection',TRUE)").fetchone()[0]
        conn.execute("SELECT set_config('parksmart.tariff_projection','on',TRUE)")
        with conn.cursor() as cursor:
            for table in missing_projection:
                if rows[table]:
                    placeholders = ','.join(['%s'] * len(rows[table][0]))
                    cursor.executemany(f'INSERT INTO {table} VALUES ({placeholders}) ON CONFLICT DO NOTHING', rows[table])
        conn.execute("SELECT set_config('parksmart.tariff_projection',%s,TRUE)", (previous_guard or '',))
    schema.add_missing_constraints(conn, bridge, namespace)
    conn.execute('SELECT tariff_project_rules(id) FROM rate_schedule ORDER BY id')
    actual = schema.catalogue(conn, namespace)
    checked = schema.compare_catalogues(actual, bridge)
    if checked['missing'] or checked['incompatible']:
        raise ValueError('Historical bridge postflight failed')
    registry.record(conn, registry.BRIDGE_ID)


def _cutover(conn, expected, namespace):
    """Execute the frozen schema change, verifying every DTO, price row and link."""
    from psycopg.types.json import Jsonb
    from . import schema, tariff_pricing
    rates = _legacy_rates(conn)
    metadata = [(Jsonb(tariff_pricing.encode_rules(rules)[0]), ident) for ident, _, rules in rates]
    before_prices = _typed_rows(conn)
    assignments = conn.execute("SELECT id,'C',rate_id FROM carpark WHERE rate_id IS NOT NULL "
                               "UNION ALL SELECT carpark_id,vehicle_category_id,rate_id FROM carpark_tariff "
                               "ORDER BY 1,2").fetchall()
    prepare, separator, target = registry.cutover_payload().partition('-- INSTALL RELATIONAL TARGET\n')
    if not separator:
        raise ValueError('Incomplete relational migration payload')
    conn.execute(prepare)
    with conn.cursor() as cursor:
        cursor.executemany('UPDATE rate_schedule SET metadata=%s WHERE id=%s', metadata)
    conn.execute(target)
    converted = conn.execute('SELECT id,vehicle_category_id,tariff_rules(id) FROM rate_schedule ORDER BY id').fetchall()
    if converted != rates or _typed_rows(conn) != before_prices:
        raise ValueError('Tariff conversion changed source data or prices')
    links = conn.execute('SELECT carpark_id,vehicle_category_id,rate_id FROM carpark_tariff ORDER BY 1,2').fetchall()
    if links != assignments:
        raise ValueError('Tariff conversion changed vehicle assignments')
    conn.execute('SET CONSTRAINTS ALL IMMEDIATE')
    issues = tariff_pricing.integrity_errors(conn)
    if issues:
        raise ValueError('Relational pricing postflight failed: ' + ', '.join(issues))
    registry.record(conn, registry.CUTOVER_ID)
    final = schema.inspect_postgres(conn, expected, namespace)
    if final['missing'] or final['incompatible']:
        raise ValueError('Relational schema postflight failed: ' + ', '.join(final['missing'] + final['incompatible']))


def migrate(connect, db, expected, namespace='public', dry_run=False):
    """Upgrade a recognised older schema to the current release.

    A read-only preflight runs first and dry_run stops there. The upgrade then runs in one
    PostgreSQL transaction under advisory and table locks: the frozen bridge, then the
    relational tariff cutover, each checked against its contract before it is recorded.
    """
    from . import schema
    results = schema.check(connect, db, expected, namespace)
    outcome = {'operation': 'migrate', 'dry_run': dry_run, 'postgres_committed': False,
               'mongo_started': False, 'checks': results}
    if results['mongo']['unavailable'] or results['mongo']['incompatible'] or results['postgres']['unavailable']:
        return outcome | {'status': 'blocked'}
    try:
        with connect() as conn:
            schema.configure(conn, namespace, read_only=True)
            if not conn.execute('SELECT 1 FROM pg_namespace WHERE nspname=%s', (namespace,)).fetchone():
                return outcome | {'status': 'blocked'}
            profile, history = _preflight(conn, expected, namespace)
            if profile is None:
                return outcome | {'status': 'blocked', 'preflight': history}
            outcome.update(from_profile=profile, migration=registry.CUTOVER_ID,
                           pending_migrations=history['pending_migrations'])
        if dry_run:
            return outcome | {'status': 'planned'}
    except Exception as exc:
        return outcome | {'status': 'blocked', 'error': type(exc).__name__,
                          **({'detail': str(exc)} if isinstance(exc, ValueError) else {})}
    stage = 'postgres'
    try:
        with connect() as conn:
            schema.configure(conn, namespace)
            conn.execute('SELECT pg_advisory_xact_lock(hashtext(current_schema()),1347635025)')
            conn.execute('SELECT pg_advisory_xact_lock(hashtext(current_schema()),1347635024)')
            # Lock existing tariff tables first, followed by parks/assignments.
            # New runtime writers are stopped; this also serialises direct writes
            # between the locked preflight and conversion.
            for table in ('rate_schedule', 'tariff_pricing', 'tariff_band', 'tariff_band_price',
                          'carpark', 'carpark_tariff', 'schema_migration'):
                if conn.execute('SELECT to_regclass(%s)', (table,)).fetchone()[0]:
                    conn.execute(f'LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE')
            profile, inspected = _preflight(conn, expected, namespace)
            if profile is None:
                raise ValueError('Schema or tariff data changed during migration preflight')
            if profile == 'current':
                schema.install_postgres(conn, expected, namespace)
            else:
                _install_bridge(conn, namespace)
                _cutover(conn, expected, namespace)
        outcome['postgres_committed'] = True
        stage = 'mongo'
        schema.install_mongo(db, outcome)
        outcome['checks'] = schema.check(connect, db, expected, namespace)
        outcome['pending_migrations'] = outcome['checks']['postgres'].get('pending_migrations', [])
        outcome['status'] = 'ready' if schema.result_status(outcome['checks']) == 'ready' else 'partial'
    except Exception as exc:
        outcome.update(status='partial' if outcome['postgres_committed'] else 'failed',
                       error=type(exc).__name__, failed_stage=stage)
        if isinstance(exc, ValueError):
            outcome['detail'] = str(exc)
        outcome['checks'] = schema.check(connect, db, expected, namespace)
    return outcome
