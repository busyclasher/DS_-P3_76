"""Recognised schema upgrades; no general-purpose drift repair.

Historical SQL and PostgreSQL 16 catalogues are pinned in schema_baselines.
Pricing remains JSON-authoritative throughout this migration.
"""
from copy import deepcopy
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
    """Allow only target definitions or a pinned historical column layout.

Missing compatible objects can be installed. Additional non-unique indexes are
harmless, but different constraints, views, functions and unknown columns are
not an upgrade path. Baseline constraints are unchanged or additive in this
migration; the only changed existing column list is carpark.source_code.
"""
    from .schema import compare_catalogues
    target = compare_catalogues(actual, expected)
    if not target['incompatible']:
        return 'current', target
    candidates = sorted(profiles(), key=lambda item: len(set(actual['tables']) ^ set(item[1]['tables'])))
    for name, baseline in candidates:
        candidate = deepcopy(expected)
        for table, old in baseline['tables'].items():
            found = actual['tables'].get(table)
            if found and found.get('columns') == old.get('columns'):
                candidate['tables'][table]['columns'] = old['columns']
        result = compare_catalogues(actual, candidate)
        if not result['incompatible']:
            return name, result
    return None, target


def ledger_status(conn):
    return registry.ledger_status(conn)


def inspect_ledger(conn, ddl=None):
    status = ledger_status(conn)
    return bool(status['pending_migrations']), status['incompatible']


def record(conn, ddl=None):
    registry.record(conn)


def migrate(connect, db, expected, namespace='public', dry_run=False):
    from . import schema, tariff_pricing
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
            actual = schema.catalogue(conn, namespace)
            profile, inspection = recognise(actual, expected)
            if profile is None:
                return outcome | {'status': 'blocked'}
            # Keep name-collision and data checks that pure catalogue comparison
            # cannot see; only recognised old column lists may be incompatible.
            permitted = {f'table:{name}:columns' for name, item in actual['tables'].items()
                         if item.get('columns') != expected['tables'][name]['columns']}
            other = [item for item in results['postgres']['incompatible'] if item not in permitted]
            if other:
                return outcome | {'status': 'blocked'}
            if 'rate_schedule' in actual['tables']:
                errors = tariff_pricing.validate_existing(conn)
                if errors:
                    return outcome | {'status': 'blocked', 'tariff_errors': errors}
            outcome['from_profile'] = profile
            outcome['migration'] = MIGRATION_ID
            outcome['pending_migrations'] = (ledger_status(conn)['pending_migrations']
                if 'schema_migration' in actual['tables'] else [MIGRATION_ID])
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
            # Match the import/admin lock order while projecting existing prices.
            conn.execute('SELECT pg_advisory_xact_lock(hashtext(current_schema()),1347635024)')
            again = schema.catalogue(conn, namespace)
            profile, _ = recognise(again, expected)
            if profile is None:
                raise ValueError('PostgreSQL schema changed during migration preflight')
            if 'schema_migration' in again['tables'] and ledger_status(conn)['incompatible']:
                raise ValueError('Migration ledger changed during migration preflight')
            if 'rate_schedule' in again['tables']:
                conn.execute('LOCK TABLE rate_schedule IN SHARE ROW EXCLUSIVE MODE')
                if tariff_pricing.validate_existing(conn):
                    raise ValueError('Tariff rules changed during migration preflight')
            if 'carpark' in again['tables']:
                columns = again['tables']['carpark']['columns']
                if not any(column['name'] == 'source_code' for column in columns):
                    conn.execute(UPGRADE_SQL)
            schema.install_postgres(conn, expected, namespace, ddl=(registry.bridge_ddl(),))
        outcome['postgres_committed'] = True
        stage = 'mongo'
        schema.install_mongo(db, outcome)
        outcome['checks'] = schema.check(connect, db, expected, namespace)
        outcome['pending_migrations'] = outcome['checks']['postgres'].get('pending_migrations', [])
        outcome['status'] = 'ready' if schema.result_status(outcome['checks']) == 'ready' else 'partial'
    except Exception as exc:
        outcome.update(status='partial' if outcome['postgres_committed'] else 'failed',
                       error=type(exc).__name__, failed_stage=stage)
        outcome['checks'] = schema.check(connect, db, expected, namespace)
    return outcome
