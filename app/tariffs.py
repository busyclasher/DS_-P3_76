"""Administrator tariff operations using the existing PostgreSQL rate_schedule table."""
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, model_validator
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from . import audit


class TariffError(Exception):
    def __init__(self, status, detail):
        self.status, self.detail = status, detail
        super().__init__(detail)


class TariffInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=120)
    cents_per_minute: int = Field(strict=True, ge=0, le=10000)
    peak_cents_per_minute: int | None = Field(None, strict=True, ge=0, le=10000)
    central: bool = Field(False, strict=True)
    night_cap_cents: int | None = Field(None, strict=True, ge=0, le=1000000)
    free_sunday: bool = Field(False, strict=True)
    verified: bool = Field(False, strict=True)
    verification_source: str = Field('', max_length=1000)
    verification_notes: str = Field('', max_length=2000)

    @model_validator(mode='after')
    def check_rules(self):
        if self.central and self.peak_cents_per_minute is None:
            raise ValueError('Central tariffs require a peak rate')
        if self.verified and not self.verification_source:
            raise ValueError('Verified tariffs require a verification source')
        return self


class TariffCreate(TariffInput):
    id: str = Field(pattern=r'^[a-z0-9][a-z0-9_-]{0,63}$')


class TariffUpdate(TariffInput):
    revision: int = Field(strict=True, ge=0)


class ArchiveUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    archived: bool = Field(strict=True)
    revision: int = Field(strict=True, ge=0)


class Assignment(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    tariff_id: str = Field(min_length=1, max_length=64)
    expected_tariff_id: str | None = Field(..., max_length=64)


def public_tariff(row, count=0):
    ident, category, rules = row
    return {'id': ident, 'vehicle_category_id': category, 'rules': rules,
            'archived': bool(rules.get('archived')), 'revision': rules.get('revision', 0),
            'assigned_carparks': count}


def _load(conn, ident, lock=False):
    row = conn.execute('SELECT id,vehicle_category_id,rules FROM rate_schedule WHERE id=%s'
                       + (' FOR UPDATE' if lock else ''), (ident,)).fetchone()
    if row is None or row[1] != 'C':
        raise TariffError(404, 'Tariff not found')
    return row


def _editable(row):
    # Imported time-band tariffs (URA) cannot be expressed in this per-minute form.
    if row[2].get('kind'):
        raise TariffError(409, 'Imported tariffs are updated by re-running their import, not edited here')


def _count(conn, ident):
    return conn.execute('SELECT count(*) FROM carpark WHERE rate_id=%s', (ident,)).fetchone()[0]


def _revision(rules, expected):
    if rules.get('revision', 0) != expected:
        raise TariffError(409, 'Tariff changed since it was loaded. Reload before saving.')


def saved_rules(payload, actor, previous=None):
    """Record verification server-side; every save explicitly reaffirms its status."""
    now = datetime.now(timezone.utc).isoformat()
    rules = dict(previous or {}) | payload.model_dump(exclude={'id', 'revision'})
    rules.update(revision=(previous or {}).get('revision', 0) + 1,
                 updated_at=now, updated_by=actor['username'])
    if previous is None:
        rules.update(created_at=now, created_by=actor['username'], archived=False)
    if not rules['central']:
        rules.pop('peak_cents_per_minute', None)
    rules.update(verified_at=now if rules['verified'] else None,
                 verified_by=actor['username'] if rules['verified'] else None)
    return rules


def list_tariffs(connect):
    with connect() as conn:
        rows = conn.execute('SELECT r.id,r.vehicle_category_id,r.rules,count(c.id) '
                            'FROM rate_schedule r LEFT JOIN carpark c ON c.rate_id=r.id '
                            "WHERE r.vehicle_category_id='C' AND NOT r.rules ? 'kind' GROUP BY r.id ORDER BY r.id").fetchall()
    return [public_tariff(row[:3], row[3]) for row in rows]


def get_tariff(connect, ident):
    with connect() as conn:
        return public_tariff(_load(conn, ident), _count(conn, ident))


def create_tariff(connect, payload, actor):
    rules = saved_rules(payload, actor)
    try:
        with connect() as conn:
            conn.execute('INSERT INTO rate_schedule (id,vehicle_category_id,rules) VALUES (%s,%s,%s)',
                         (payload.id, 'C', Jsonb(rules)))
            audit.record(conn, actor, 'tariff', payload.id, 'create', None, public_tariff((payload.id, 'C', rules)))
    except UniqueViolation as exc:
        raise TariffError(409, 'Tariff ID is already in use') from exc
    return public_tariff((payload.id, 'C', rules))


def update_tariff(connect, ident, payload, actor):
    with connect() as conn:
        row = _load(conn, ident, lock=True)
        _editable(row)
        _revision(row[2], payload.revision)
        if row[2].get('archived'):
            raise TariffError(409, 'Restore this tariff before editing it')
        rules = saved_rules(payload, actor, row[2])
        conn.execute('UPDATE rate_schedule SET rules=%s WHERE id=%s', (Jsonb(rules), ident))
        after = public_tariff((ident, 'C', rules), _count(conn, ident))
        audit.record(conn, actor, 'tariff', ident, 'edit', public_tariff(row), after)
        return after


def archive_tariff(connect, ident, payload, actor):
    with connect() as conn:
        row = _load(conn, ident, lock=True)
        _editable(row)
        _revision(row[2], payload.revision)
        count = _count(conn, ident)
        if payload.archived and (ident == 'standard' or count):
            raise TariffError(409, 'The default tariff and tariffs assigned to car parks cannot be archived')
        rules = row[2] | {'archived': payload.archived, 'revision': payload.revision + 1,
                         'updated_at': datetime.now(timezone.utc).isoformat(), 'updated_by': actor['username']}
        conn.execute('UPDATE rate_schedule SET rules=%s WHERE id=%s', (Jsonb(rules), ident))
        after = public_tariff((ident, 'C', rules), count)
        audit.record(conn, actor, 'tariff', ident, 'archive' if payload.archived else 'restore', public_tariff(row), after)
        return after


def list_carparks(connect):
    with connect() as conn:
        rows = conn.execute('SELECT id,address,rate_id FROM carpark ORDER BY id').fetchall()
    return [{'id': row[0], 'address': row[1], 'tariff_id': row[2]} for row in rows]


def assign_tariff(connect, ident, payload, actor):
    with connect() as conn:
        # Archive and assignment serialize on the same tariff row. Count after locking.
        tariff = _load(conn, payload.tariff_id, lock=True)
        if tariff[2].get('archived'):
            raise TariffError(409, 'Archived tariffs cannot be assigned')
        row = conn.execute('UPDATE carpark SET rate_id=%s WHERE id=%s AND rate_id IS NOT DISTINCT FROM %s '
                           'RETURNING id,address,rate_id',
                           (payload.tariff_id, ident, payload.expected_tariff_id)).fetchone()
        if row is None:
            exists = conn.execute('SELECT EXISTS (SELECT 1 FROM carpark WHERE id=%s)', (ident,)).fetchone()[0]
            raise TariffError(409 if exists else 404,
                              'Car park assignment changed. Reload before assigning.' if exists else 'Car park not found')
        after = {'id': row[0], 'address': row[1], 'tariff_id': row[2]}
        before = after | {'tariff_id': payload.expected_tariff_id}
        audit.record(conn, actor, 'carpark', ident, 'assign_tariff', before, after)
    return after
