"""Administrator tariff operations using the existing PostgreSQL rate_schedule table."""
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, model_validator
from psycopg.errors import UniqueViolation
from . import audit, tariff_pricing


class TariffError(Exception):
    """A tariff management failure with the HTTP status to return."""
    def __init__(self, status, detail):
        """Keep the status code and the message shown to the administrator."""
        self.status, self.detail = status, detail
        super().__init__(detail)


class TariffInput(BaseModel):
    """The fields of a per-minute car tariff an administrator can set."""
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
        """A Central Area tariff needs a peak rate, and a verified tariff needs a source."""
        if self.central and self.peak_cents_per_minute is None:
            raise ValueError('Central tariffs require a peak rate')
        if self.verified and not self.verification_source:
            raise ValueError('Verified tariffs require a verification source')
        return self


class TariffCreate(TariffInput):
    """A new tariff, with its ID."""
    id: str = Field(pattern=r'^[a-z0-9][a-z0-9_-]{0,63}$')


class TariffUpdate(TariffInput):
    """An edit to a tariff, with the revision it was loaded at."""
    revision: int = Field(strict=True, ge=0)


class ArchiveUpdate(BaseModel):
    """Archive or restore a tariff at a known revision."""
    model_config = ConfigDict(extra='forbid')
    archived: bool = Field(strict=True)
    revision: int = Field(strict=True, ge=0)


class Assignment(BaseModel):
    """Assign a tariff to a car park, naming the tariff the page expects it to have now."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    tariff_id: str = Field(min_length=1, max_length=64)
    expected_tariff_id: str | None = Field(..., max_length=64)


def public_tariff(row, count=0):
    """A tariff as the API returns it, with its archive state, revision and car park count."""
    ident, category, rules = row
    return {'id': ident, 'vehicle_category_id': category, 'rules': rules,
            'archived': bool(rules.get('archived')), 'revision': rules.get('revision', 0),
            'assigned_carparks': count}


def _load(conn, ident, lock=False):
    """Read a car tariff, optionally locking it; 404 if missing or not a car tariff."""
    row = tariff_pricing.load_tariff(conn, ident, lock=lock)
    if row is None or row[1] != 'C':
        raise TariffError(404, 'Tariff not found')
    return row


def _editable(row):
    """Refuse to edit imported session or time-band tariffs, which only their import changes."""
    # Imported time-band tariffs (URA) cannot be expressed in this per-minute form.
    if row[2].get('kind') not in (None, 'minute'):
        raise TariffError(409, 'Imported tariffs are updated by re-running their import, not edited here')


def _count(conn, ident):
    """How many car parks use this tariff for cars."""
    return conn.execute("SELECT count(*) FROM carpark_tariff WHERE rate_id=%s AND vehicle_category_id='C'",
                        (ident,)).fetchone()[0]


def _revision(rules, expected):
    """Raise a 409 when the tariff changed after the administrator loaded it."""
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
    """Every per-minute car tariff with the number of car parks using it."""
    with connect() as conn:
        rows = conn.execute('SELECT r.id,r.vehicle_category_id,tariff_rules(r.id),count(t.carpark_id) '
                            "FROM rate_schedule r JOIN tariff_pricing p ON p.rate_id=r.id "
                            "LEFT JOIN carpark_tariff t ON t.rate_id=r.id AND t.vehicle_category_id='C' "
                            "WHERE r.vehicle_category_id='C' AND p.kind='minute' GROUP BY r.id ORDER BY r.id").fetchall()
    return [public_tariff(row[:3], row[3]) for row in rows]


def get_tariff(connect, ident):
    """One car tariff with its car park count."""
    with connect() as conn:
        return public_tariff(_load(conn, ident), _count(conn, ident))


def create_tariff(connect, payload, actor):
    """Create a tariff and its audit event in one transaction."""
    rules = saved_rules(payload, actor)
    try:
        with connect() as conn:
            if not tariff_pricing.write_tariff(conn, payload.id, 'C', rules, insert_only=True):
                raise TariffError(409, 'Tariff ID is already in use')
            audit.record(conn, actor, 'tariff', payload.id, 'create', None, public_tariff((payload.id, 'C', rules)))
    except UniqueViolation as exc:
        raise TariffError(409, 'Tariff ID is already in use') from exc
    return public_tariff((payload.id, 'C', rules))


def update_tariff(connect, ident, payload, actor):
    """Edit an active per-minute tariff at the expected revision, with an audit event."""
    with connect() as conn:
        row = _load(conn, ident, lock=True)
        _editable(row)
        _revision(row[2], payload.revision)
        if row[2].get('archived'):
            raise TariffError(409, 'Restore this tariff before editing it')
        rules = saved_rules(payload, actor, row[2])
        tariff_pricing.write_tariff(conn, ident, 'C', rules)
        after = public_tariff((ident, 'C', rules), _count(conn, ident))
        audit.record(conn, actor, 'tariff', ident, 'edit', public_tariff(row), after)
        return after


def archive_tariff(connect, ident, payload, actor):
    """Archive or restore a tariff; the default and any assigned tariff cannot be archived."""
    with connect() as conn:
        row = _load(conn, ident, lock=True)
        _editable(row)
        _revision(row[2], payload.revision)
        count = _count(conn, ident)
        if payload.archived and (ident == 'standard' or count):
            raise TariffError(409, 'The default tariff and tariffs assigned to car parks cannot be archived')
        rules = row[2] | {'archived': payload.archived, 'revision': payload.revision + 1,
                         'updated_at': datetime.now(timezone.utc).isoformat(), 'updated_by': actor['username']}
        tariff_pricing.write_tariff(conn, ident, 'C', rules)
        after = public_tariff((ident, 'C', rules), count)
        audit.record(conn, actor, 'tariff', ident, 'archive' if payload.archived else 'restore', public_tariff(row), after)
        return after


def list_carparks(connect):
    """Every car park with its current car tariff, for the assignment list."""
    with connect() as conn:
        rows = conn.execute('SELECT c.id,c.address,t.rate_id FROM carpark c LEFT JOIN carpark_tariff t '
                            "ON t.carpark_id=c.id AND t.vehicle_category_id='C' ORDER BY c.id").fetchall()
    return [{'id': row[0], 'address': row[1], 'tariff_id': row[2]} for row in rows]


def assign_tariff(connect, ident, payload, actor):
    """Assign an active tariff to a car park if its current tariff is still the one expected."""
    from .carparks import lock_changes
    with connect() as conn:
        lock_changes(conn)
        # Archive and assignment serialize on the same tariff row. Count after locking.
        tariff = _load(conn, payload.tariff_id, lock=True)
        if tariff[2].get('archived'):
            raise TariffError(409, 'Archived tariffs cannot be assigned')
        # Lock the parent even when no C link exists. Read the assignment in a
        # fresh statement after waiting, so concurrent initial assignments also
        # honour expected_tariff_id rather than silently overwriting each other.
        if conn.execute('SELECT id FROM carpark WHERE id=%s FOR UPDATE', (ident,)).fetchone() is None:
            raise TariffError(404, 'Car park not found')
        row = conn.execute('SELECT c.id,c.address,t.rate_id FROM carpark c LEFT JOIN carpark_tariff t '
                           "ON t.carpark_id=c.id AND t.vehicle_category_id='C' WHERE c.id=%s", (ident,)).fetchone()
        if row[2] != payload.expected_tariff_id:
            raise TariffError(409, 'Car park assignment changed. Reload before assigning.')
        conn.execute("INSERT INTO carpark_tariff (carpark_id,vehicle_category_id,rate_id) VALUES (%s,'C',%s) "
                     'ON CONFLICT (carpark_id,vehicle_category_id) DO UPDATE SET rate_id=EXCLUDED.rate_id',
                     (ident, payload.tariff_id))
        before = {'id': row[0], 'address': row[1], 'tariff_id': row[2]}
        after = before | {'tariff_id': payload.tariff_id}
        audit.record(conn, actor, 'carpark', ident, 'assign_tariff', before, after)
    return after
