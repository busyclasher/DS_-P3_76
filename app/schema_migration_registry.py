"""Immutable migration identity, separate from the current schema source hash.

The first bridge release accidentally hashed the application's current DDL on
every inspection. A later SQL comment produced another deployed checksum without
changing the database catalogue. Both historical ledger values are recognised;
neither is rewritten. New migrations must have their own frozen payload and ID.
"""
from dataclasses import dataclass
import hashlib
from pathlib import Path


PAYLOADS = Path(__file__).with_name('schema_migration_payloads')
BRIDGE_ID = '20261106_schema_bridge'
CUTOVER_ID = '20261116_relational_tariffs'
CUTOVER_CHECKSUM = '34de34f0b32c8c634db6cbdc58a18fa4a75db3173245ad4919acec8af4fb2f09'
BRIDGE_CHECKSUM = '702406de5459ca258ef089959b7ae7aadefcfd4c5482eb39be1908827b6074fc'
BRIDGE_COMMENT_CHECKSUM = 'b761c9f952975944ab26a765370ab26050790b0f2d798d63560ca0a77452f46d'


@dataclass(frozen=True)
class Migration:
    """One registered migration: its frozen SQL payload, checksum and position in the upgrade path.

    aliases are other checksums already recorded for the same migration; from_profiles and
    to_profiles name the schema releases it upgrades from and to.
    """
    id: str
    payload: str
    checksum: str
    aliases: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    from_profiles: tuple[str, ...] = ()
    to_profiles: tuple[str, ...] = ()

    def accepts(self, value):
        """Whether a recorded checksum belongs to this migration."""
        return value == self.checksum or value in self.aliases


MIGRATIONS = (
    Migration(
        id=BRIDGE_ID,
        payload='20261106_schema_bridge.sql',
        checksum=BRIDGE_CHECKSUM,
        aliases=(BRIDGE_COMMENT_CHECKSUM,),
        from_profiles=('original_four', 'schema_ten', 'schema_thirteen'),
        to_profiles=('schema_nineteen_78af17a', 'schema_nineteen_0851239'),
    ),
    Migration(
        id=CUTOVER_ID, payload='20261116_relational_tariffs.sql', checksum=CUTOVER_CHECKSUM,
        requires=(BRIDGE_ID,),
        from_profiles=('schema_nineteen_78af17a', 'schema_nineteen_0851239'),
        to_profiles=('relational_tariffs',),
    ),
)


def _ordered(migrations):
    """Return the migrations after checking IDs are unique, predecessors come first and payloads are local files."""
    seen = set()
    for migration in migrations:
        if migration.id in seen:
            raise ValueError(f'Duplicate registered migration: {migration.id}')
        if any(predecessor not in seen for predecessor in migration.requires):
            raise ValueError(f'Migration predecessors must be registered first: {migration.id}')
        if Path(migration.payload).name != migration.payload:
            raise ValueError(f'Migration payload must be a local filename: {migration.id}')
        seen.add(migration.id)
    return migrations


def verify_payloads():
    """Verify the committed historical bytes, never the current DDL constants."""
    for migration in _ordered(MIGRATIONS):
        content = (PAYLOADS / migration.payload).read_bytes()
        if hashlib.sha256(content).hexdigest() != migration.checksum:
            raise ValueError(f'Migration payload checksum mismatch: {migration.id}')


def bridge_payload():
    """The verified SQL of the bridge migration."""
    verify_payloads()
    return (PAYLOADS / MIGRATIONS[0].payload).read_text(encoding='utf-8')


def bridge_upgrade_sql():
    """The historical conditional column addition, applied only if absent."""
    return bridge_payload().partition('\n')[0]


def bridge_ddl():
    """Frozen bridge DDL after its conditional ALTER, run within the caller's transaction."""
    return bridge_payload().partition('\n')[2]


def inspect_rows(rows, migrations=None):
    """Read-only ledger classification with an explicit pending dependency list.

    Known IDs with unknown checksums are incompatible, as are unknown/newer IDs
    and successors recorded without their predecessors. An accepted alias remains
    exactly as recorded. The optional registry supports isolated dependency tests.
    """
    migrations = _ordered(MIGRATIONS if migrations is None else tuple(migrations))
    known = {migration.id: migration for migration in migrations}
    recorded, errors = {}, []
    for row in rows:
        ident, value = (row['id'], row['checksum']) if isinstance(row, dict) else row
        if ident in recorded:
            errors.append(f'migration:{ident}:duplicate')
        recorded[ident] = value
        if ident not in known:
            errors.append(f'migration:{ident}:unknown')
        elif not known[ident].accepts(value):
            errors.append(f'migration:{ident}:checksum')
    for migration in migrations:
        if migration.id in recorded:
            errors.extend(f'migration:{migration.id}:missing_predecessor:{predecessor}'
                          for predecessor in migration.requires if predecessor not in recorded)
    return {
        'pending_migrations': [migration.id for migration in migrations if migration.id not in recorded],
        'applied_migrations': [migration.id for migration in migrations if migration.id in recorded],
        'incompatible': errors,
    }


def ledger_status(conn):
    """Classify the rows of the schema_migration table."""
    verify_payloads()
    return inspect_rows(conn.execute('SELECT id,checksum FROM schema_migration ORDER BY id').fetchall())


def record(conn, migration_id=BRIDGE_ID):
    """Record completion without modifying an accepted historical ledger entry."""
    verify_payloads()
    migration = next((item for item in MIGRATIONS if item.id == migration_id), None)
    if migration is None:
        raise ValueError(f'Unregistered migration: {migration_id}')
    # Setup's advisory lock serialises cooperating tools; this table lock also
    # closes the check/insert race with direct concurrent ledger modifications.
    conn.execute('LOCK TABLE schema_migration IN SHARE ROW EXCLUSIVE MODE')
    status = ledger_status(conn)
    if status['incompatible']:
        raise ValueError('Incompatible migration ledger: ' + ', '.join(status['incompatible']))
    if any(item not in status['applied_migrations'] for item in migration.requires):
        raise ValueError(f'Migration predecessors are not applied: {migration_id}')
    if migration_id in status['applied_migrations']:
        return
    conn.execute('INSERT INTO schema_migration (id,checksum) VALUES (%s,%s)',
                 (migration.id, migration.checksum))


def cutover_payload():
    """The verified SQL of the relational tariff migration."""
    verify_payloads()
    migration = next(item for item in MIGRATIONS if item.id == CUTOVER_ID)
    return (PAYLOADS / migration.payload).read_text(encoding="utf-8")
