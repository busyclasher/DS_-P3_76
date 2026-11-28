"""Administrator car-park records; optional additive management metadata."""
import hashlib
import json
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator
from psycopg.errors import UniqueViolation

from . import audit, tariffs

MANAGEMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS carpark_management (
 carpark_id TEXT PRIMARY KEY REFERENCES carpark(id) ON DELETE CASCADE,
 active BOOLEAN NOT NULL DEFAULT TRUE,
 reference_locked BOOLEAN NOT NULL DEFAULT FALSE,
 revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
 created_by TEXT NOT NULL, updated_by TEXT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""
FIELDS = ('id', 'address', 'lat', 'lon', 'type', 'night_parking', 'short_term', 'tariff_id',
          'operator_id', 'active', 'revision', 'reference_locked', 'updated_by', 'updated_at')
SELECT = """SELECT c.id,c.address,c.lat,c.lon,c.type,c.night_parking,c.short_term,t.rate_id,c.operator_id,
 COALESCE(m.active,TRUE),COALESCE(m.revision,0),COALESCE(m.reference_locked,FALSE),m.updated_by,m.updated_at
 FROM carpark c LEFT JOIN carpark_management m ON m.carpark_id=c.id
 LEFT JOIN carpark_tariff t ON t.carpark_id=c.id AND t.vehicle_category_id='C'"""


class CarparkError(Exception):
    """A car park management failure with the HTTP status to return."""
    def __init__(self, status, detail):
        """Keep the status code and the message shown to the administrator."""
        self.status, self.detail = status, detail
        super().__init__(detail)


class CarparkInput(BaseModel):
    """Fields an administrator can set on a car park, validated before any SQL runs."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    address: str = Field(min_length=1, max_length=200)
    lat: float = Field(ge=1.15, le=1.5, allow_inf_nan=False)
    lon: float = Field(ge=103.55, le=104.15, allow_inf_nan=False)
    type: str = Field(min_length=1, max_length=80)
    night_parking: str = Field(pattern=r'^(YES|NO)$')
    short_term: str = Field(min_length=1, max_length=40)
    tariff_id: str = Field(min_length=1, max_length=64)

    @field_validator('short_term')
    @classmethod
    def schedule(cls, value):
        """Normalise the short-term parking hours to WHOLE DAY, NO or a valid time range."""
        compact = value.upper().replace(' ', '')
        if compact == 'WHOLEDAY':
            return 'WHOLE DAY'
        if compact in {'NO', 'NONE'}:
            return 'NO'
        match = re.fullmatch(r'(\d{1,2})(?:\.(\d{2}))?(AM|PM)-(\d{1,2})(?:\.(\d{2}))?(AM|PM)', compact)
        if match:
            a, b, c, d, e, f = match.groups()
            if 1 <= int(a) <= 12 and 1 <= int(d) <= 12 and int(b or 0) < 60 and int(e or 0) < 60:
                start = (int(a) % 12 + (12 if c == 'PM' else 0)) * 60 + int(b or 0)
                end = (int(d) % 12 + (12 if f == 'PM' else 0)) * 60 + int(e or 0)
                if start != end:
                    return compact
        raise ValueError('Use WHOLE DAY, NO, or a time range such as 7AM-10.30PM')


class CarparkCreate(CarparkInput):
    """A new car park, with its ID."""
    id: str = Field(pattern=r'^[A-Z0-9][A-Z0-9_-]{0,31}$')


class CarparkUpdate(CarparkInput):
    """An edit to a car park, with the version token it was loaded at."""
    tariff_id: str | None = Field(None, min_length=1, max_length=64)
    version: str = Field(pattern=r'^[a-f0-9]{64}$')


class StatusUpdate(BaseModel):
    """Deactivate or reactivate a car park at a known version."""
    model_config = ConfigDict(extra='forbid')
    active: bool = Field(strict=True)
    version: str = Field(pattern=r'^[a-f0-9]{64}$')


class ImportProtectionUpdate(BaseModel):
    """Turn reference-import protection on or off at a known version."""
    model_config = ConfigDict(extra='forbid')
    protected: bool = Field(strict=True)
    version: str = Field(pattern=r'^[a-f0-9]{64}$')


def management_ready(conn):
    """Whether the carpark_management table exists."""
    return conn.execute("SELECT to_regclass('carpark_management') IS NOT NULL").fetchone()[0]


def lock_changes(conn):
    """Serialize reference imports and management writes before taking row locks."""
    conn.execute('SELECT pg_advisory_xact_lock(hashtext(current_schema()),1347635024)')


def _ready(conn):
    """Raise a 503 that names the setup command when the management table is missing."""
    if not management_ready(conn):
        raise CarparkError(503, 'Car park management requires setup; run python -m app.carparks after a PostgreSQL backup')


def public_carpark(row):
    """Car park fields with a version hash over its stored values, used to detect concurrent edits."""
    result = dict(zip(FIELDS, row))
    # Includes reference fields and tariff assignment, detecting imports or other admin screens too.
    result['version'] = hashlib.sha256(json.dumps(row[:12], ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    return result


def _load(conn, ident, lock=False):
    """Read one car park, optionally locking its row first; 404 if it does not exist."""
    if lock:
        # Read metadata in a fresh statement after waiting for the base-row lock.
        # A single joined SELECT could otherwise retain pre-wait metadata.
        locked = conn.execute('SELECT id FROM carpark WHERE id=%s FOR UPDATE', (ident,)).fetchone()
        if locked is None:
            raise CarparkError(404, 'Car park not found')
    row = conn.execute(SELECT + ' WHERE c.id=%s', (ident,)).fetchone()
    if row is None:
        raise CarparkError(404, 'Car park not found')
    return public_carpark(row)


def _version(record, expected):
    """Raise a 409 when the car park changed after the administrator loaded it."""
    if record['version'] != expected:
        raise CarparkError(409, 'Car park changed since it was loaded. Reload before saving.')


def _active_tariff(conn, ident):
    """Lock the tariff and refuse it if it is archived."""
    record = tariffs._load(conn, ident, lock=True)
    if record[2].get('archived'):
        raise CarparkError(409, 'Choose an active tariff schedule')


def _metadata(conn, ident, active, locked, actor):
    """Create or update the management record, bumping its revision."""
    conn.execute('INSERT INTO carpark_management (carpark_id,active,reference_locked,created_by,updated_by) '
                 'VALUES (%s,%s,%s,%s,%s) ON CONFLICT (carpark_id) DO UPDATE SET '
                 'active=EXCLUDED.active,reference_locked=EXCLUDED.reference_locked,'
                 'revision=carpark_management.revision+1,updated_by=EXCLUDED.updated_by,updated_at=now()',
                 (ident, active, locked, actor['username'], actor['username']))


def list_carparks(connect):
    """Every car park with its management fields."""
    with connect() as conn:
        _ready(conn)
        rows = conn.execute(SELECT + ' ORDER BY c.id').fetchall()
    return [public_carpark(row) for row in rows]


def get_carpark(connect, ident):
    """One car park with its management fields."""
    with connect() as conn:
        _ready(conn)
        return _load(conn, ident)


def create_carpark(connect, payload, actor):
    """Create an HDB car park with its car tariff and audit event in one transaction."""
    try:
        with connect() as conn:
            _ready(conn)
            lock_changes(conn)
            # All writers changing an assignment lock the tariff before the car park.
            _active_tariff(conn, payload.tariff_id)
            conn.execute('INSERT INTO carpark (id,address,lat,lon,type,night_parking,short_term,operator_id) '
                         "VALUES (%s,%s,%s,%s,%s,%s,%s,'HDB')",
                         (payload.id, payload.address, payload.lat, payload.lon, payload.type,
                          payload.night_parking, payload.short_term))
            conn.execute("INSERT INTO carpark_tariff (carpark_id,vehicle_category_id,rate_id) VALUES (%s,'C',%s)",
                         (payload.id, payload.tariff_id))
            _metadata(conn, payload.id, True, True, actor)
            after = _load(conn, payload.id)
            audit.record(conn, actor, 'carpark', payload.id, 'create', None, after)
            return after
    except UniqueViolation as exc:
        raise CarparkError(409, 'Car park ID is already in use') from exc


def update_carpark(connect, ident, payload, actor):
    """Edit a car park and optionally change its car tariff, recording the before and after state."""
    with connect() as conn:
        _ready(conn)
        lock_changes(conn)
        supplied = 'tariff_id' in payload.model_fields_set
        # Take a requested target's lock before the park, but only enforce its
        # active status if the assignment actually changes. Echoing an existing
        # imported/archived tariff must not prevent a metadata-only edit.
        target = tariffs._load(conn, payload.tariff_id, lock=True) if supplied and payload.tariff_id is not None else None
        record = _load(conn, ident, lock=True)
        _version(record, payload.version)
        changed_assignment = supplied and payload.tariff_id != record['tariff_id']
        if changed_assignment:
            if payload.tariff_id is None:
                raise CarparkError(409, 'Removing a car tariff is not supported')
            if target[2].get('archived'):
                raise CarparkError(409, 'Choose an active tariff schedule')
        conn.execute('UPDATE carpark SET address=%s,lat=%s,lon=%s,type=%s,night_parking=%s,short_term=%s WHERE id=%s',
                     (payload.address, payload.lat, payload.lon, payload.type, payload.night_parking,
                      payload.short_term, ident))
        if changed_assignment:
            conn.execute("INSERT INTO carpark_tariff (carpark_id,vehicle_category_id,rate_id) VALUES (%s,'C',%s) "
                         'ON CONFLICT (carpark_id,vehicle_category_id) DO UPDATE SET rate_id=EXCLUDED.rate_id',
                         (ident, payload.tariff_id))
        _metadata(conn, ident, record['active'], True, actor)
        after = _load(conn, ident)
        audit.record(conn, actor, 'carpark', ident, 'edit', record, after)
        return after


def set_active(connect, ident, payload, actor):
    """Deactivate or reactivate a car park; reactivation needs an active tariff."""
    with connect() as conn:
        _ready(conn)
        lock_changes(conn)
        if payload.active:
            initial = _load(conn, ident)
            if not initial['tariff_id']:
                raise CarparkError(409, 'Assign an active tariff before reactivating')
            _active_tariff(conn, initial['tariff_id'])
        record = _load(conn, ident, lock=True)
        _version(record, payload.version)
        _metadata(conn, ident, payload.active, record['reference_locked'], actor)
        after = _load(conn, ident)
        audit.record(conn, actor, 'carpark', ident, 'reactivate' if payload.active else 'deactivate', record, after)
        return after


def set_import_protection(connect, ident, payload, actor):
    """Turn reference-import protection on or off, with an audit event."""
    with connect() as conn:
        _ready(conn)
        lock_changes(conn)
        record = _load(conn, ident, lock=True)
        _version(record, payload.version)
        _metadata(conn, ident, record['active'], payload.protected, actor)
        after = _load(conn, ident)
        audit.record(conn, actor, 'carpark', ident, 'edit', record, after)
        return after


def install_schema(connect):
    """Create the carpark_management table if it does not exist."""
    with connect() as conn:
        conn.execute(MANAGEMENT_SCHEMA)


if __name__ == '__main__':
    import os
    import psycopg
    url = os.environ.get('DATABASE_URL', 'postgresql://parksmart:local-dev-only@localhost:5432/parksmart')
    install_schema(lambda: psycopg.connect(url, connect_timeout=5))
    print('Car park management metadata is ready')
