"""Private reusable parking-search inputs. No prices or availability are persisted."""
from datetime import datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator
from psycopg.errors import UniqueViolation

from .domain import parse_time

PLAN_SCHEMA = """
CREATE TABLE IF NOT EXISTS parking_plan (
 id UUID PRIMARY KEY, user_id UUID NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
 name TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 60),
 destination TEXT NOT NULL CHECK (length(btrim(destination)) BETWEEN 1 AND 150),
 lat DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN 1.15 AND 1.5),
 lon DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN 103.55 AND 104.15),
 arrival TIMESTAMPTZ NOT NULL,
 duration INTEGER NOT NULL CHECK (duration BETWEEN 1 AND 1440),
 radius INTEGER NOT NULL CHECK (radius BETWEEN 100 AND 5000),
 preference TEXT NOT NULL CHECK (preference IN ('balanced','availability','cost','distance')),
 history_days INTEGER NOT NULL CHECK (history_days IN (7,30,90,365)),
 revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS parking_plan_owner_name ON parking_plan(user_id,lower(name));
"""
FIELDS = ('id', 'name', 'destination', 'lat', 'lon', 'arrival', 'duration', 'radius', 'preference', 'history_days', 'revision', 'created_at', 'updated_at')
COLUMNS = ','.join(FIELDS)


class PlanError(Exception):
    """A parking plan failure with the HTTP status to return."""
    def __init__(self, status, detail):
        """Keep the status code and the message shown to the user."""
        self.status, self.detail = status, detail
        super().__init__(detail)


class PlanInput(BaseModel):
    """A saved search: destination, arrival, stay, radius, preference and history window."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=60)
    destination: str = Field(min_length=1, max_length=150)
    lat: float = Field(ge=1.15, le=1.5, allow_inf_nan=False)
    lon: float = Field(ge=103.55, le=104.15, allow_inf_nan=False)
    arrival: datetime
    duration: int = Field(strict=True, ge=1, le=1440)
    radius: int = Field(strict=True, ge=100, le=5000)
    preference: Literal['balanced', 'availability', 'cost', 'distance'] = 'balanced'
    history_days: Literal[7, 30, 90, 365] = 30

    @field_validator('arrival', mode='before')
    @classmethod
    def iso_arrival(cls, value):
        """Accept only an ISO string or a datetime for the arrival."""
        if not isinstance(value, (str, datetime)):
            raise ValueError('Arrival must be an ISO date and time')
        return value

    @field_validator('arrival')
    @classmethod
    def singapore_time(cls, value):
        """Store the arrival in Singapore time, to the minute."""
        try:
            return parse_time(value).replace(second=0, microsecond=0)
        except (ValueError, OverflowError) as exc:
            raise ValueError('Use a valid arrival date and time') from exc


class PlanUpdate(PlanInput):
    """An edit to a parking plan, with the revision it was loaded at."""
    revision: int = Field(strict=True, ge=1)


def public_plan(row):
    """A parking plan row as a dictionary for the API."""
    result = dict(zip(FIELDS, row))
    result['id'] = str(result['id'])
    result['arrival'] = parse_time(result['arrival'])
    return result


def list_plans(connect, user_id):
    """The user's parking plans in name order."""
    with connect() as conn:
        rows = conn.execute(f'SELECT {COLUMNS} FROM parking_plan WHERE user_id=%s ORDER BY lower(name),id', (user_id,)).fetchall()
    return [public_plan(row) for row in rows]


def get_plan(connect, user_id, ident):
    """One of the user's parking plans; 404 for anyone else's."""
    with connect() as conn:
        row = conn.execute(f'SELECT {COLUMNS} FROM parking_plan WHERE id=%s AND user_id=%s', (ident, user_id)).fetchone()
    if row is None:
        raise PlanError(404, 'Parking plan not found')
    return public_plan(row)


def create_plan(connect, user_id, payload):
    """Save a parking plan; names are unique per user regardless of case."""
    values = (uuid4(), user_id, payload.name, payload.destination, payload.lat, payload.lon,
              payload.arrival, payload.duration, payload.radius, payload.preference, payload.history_days)
    try:
        with connect() as conn:
            row = conn.execute(f'INSERT INTO parking_plan (id,user_id,name,destination,lat,lon,arrival,duration,radius,preference,history_days) '
                               f'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING {COLUMNS}', values).fetchone()
    except UniqueViolation as exc:
        raise PlanError(409, 'You already have a parking plan with that name') from exc
    return public_plan(row)


def _missing_or_changed(conn, user_id, ident):
    """Raise 409 if the user's plan exists at another revision, otherwise 404."""
    exists = conn.execute('SELECT EXISTS (SELECT 1 FROM parking_plan WHERE id=%s AND user_id=%s)', (ident, user_id)).fetchone()[0]
    raise PlanError(409 if exists else 404, 'Parking plan changed. Reload before trying again.' if exists else 'Parking plan not found')


def update_plan(connect, user_id, ident, payload):
    """Edit a parking plan only if it is still at the expected revision."""
    values = (payload.name, payload.destination, payload.lat, payload.lon, payload.arrival,
              payload.duration, payload.radius, payload.preference, payload.history_days, ident, user_id, payload.revision)
    try:
        with connect() as conn:
            row = conn.execute(f'UPDATE parking_plan SET name=%s,destination=%s,lat=%s,lon=%s,arrival=%s,duration=%s,radius=%s,'
                               f'preference=%s,history_days=%s,revision=revision+1,updated_at=now() '
                               f'WHERE id=%s AND user_id=%s AND revision=%s RETURNING {COLUMNS}', values).fetchone()
            if row is None:
                _missing_or_changed(conn, user_id, ident)
    except UniqueViolation as exc:
        raise PlanError(409, 'You already have a parking plan with that name') from exc
    return public_plan(row)


def delete_plan(connect, user_id, ident, revision):
    """Delete a parking plan only if it is still at the expected revision."""
    with connect() as conn:
        row = conn.execute('DELETE FROM parking_plan WHERE id=%s AND user_id=%s AND revision=%s RETURNING id', (ident, user_id, revision)).fetchone()
        if row is None:
            _missing_or_changed(conn, user_id, ident)


def install_schema(connect):
    """Create the parking_plan table if it does not exist."""
    with connect() as conn:
        conn.execute(PLAN_SCHEMA)


if __name__ == '__main__':
    import os
    import psycopg
    url = os.environ.get('DATABASE_URL', 'postgresql://parksmart:local-dev-only@localhost:5432/parksmart')
    install_schema(lambda: psycopg.connect(url, connect_timeout=5))
    print('Parking plan table is ready')
