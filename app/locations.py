"""Private saved destinations. Install the additive schema explicitly after backup."""
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from psycopg.errors import UniqueViolation

LOCATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS saved_location (
 id UUID PRIMARY KEY,
 user_id UUID NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
 name TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 60),
 lat DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN 1.15 AND 1.5),
 lon DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN 103.55 AND 104.15),
 revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS saved_location_owner_name ON saved_location(user_id, lower(name));
"""
COLUMNS = 'id,name,lat,lon,revision,created_at,updated_at'


class LocationError(Exception):
    def __init__(self, status, detail):
        self.status, self.detail = status, detail
        super().__init__(detail)


class LocationInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=60)
    lat: float = Field(ge=1.15, le=1.5, allow_inf_nan=False)
    lon: float = Field(ge=103.55, le=104.15, allow_inf_nan=False)


class LocationUpdate(LocationInput):
    revision: int = Field(strict=True, ge=1)


def public_location(row):
    return dict(zip(('id', 'name', 'lat', 'lon', 'revision', 'created_at', 'updated_at'),
                    (str(row[0]), *row[1:])))


def list_locations(connect, user_id):
    with connect() as conn:
        rows = conn.execute(f'SELECT {COLUMNS} FROM saved_location WHERE user_id=%s ORDER BY lower(name),id', (user_id,)).fetchall()
    return [public_location(row) for row in rows]


def get_location(connect, user_id, ident):
    with connect() as conn:
        row = conn.execute(f'SELECT {COLUMNS} FROM saved_location WHERE id=%s AND user_id=%s', (ident, user_id)).fetchone()
    if row is None:
        raise LocationError(404, 'Saved location not found')
    return public_location(row)


def create_location(connect, user_id, payload):
    try:
        with connect() as conn:
            row = conn.execute(f'INSERT INTO saved_location (id,user_id,name,lat,lon) VALUES (%s,%s,%s,%s,%s) RETURNING {COLUMNS}',
                               (uuid4(), user_id, payload.name, payload.lat, payload.lon)).fetchone()
    except UniqueViolation as exc:
        raise LocationError(409, 'You already have a saved location with that name') from exc
    return public_location(row)


def _missing_or_changed(conn, user_id, ident):
    # Only the owner can learn whether a record exists, including conflict checks.
    exists = conn.execute('SELECT EXISTS (SELECT 1 FROM saved_location WHERE id=%s AND user_id=%s)', (ident, user_id)).fetchone()[0]
    raise LocationError(409 if exists else 404,
                        'Saved location changed. Reload before trying again.' if exists else 'Saved location not found')


def update_location(connect, user_id, ident, payload):
    try:
        with connect() as conn:
            row = conn.execute(f'UPDATE saved_location SET name=%s,lat=%s,lon=%s,revision=revision+1,updated_at=now() '
                               f'WHERE id=%s AND user_id=%s AND revision=%s RETURNING {COLUMNS}',
                               (payload.name, payload.lat, payload.lon, ident, user_id, payload.revision)).fetchone()
            if row is None:
                _missing_or_changed(conn, user_id, ident)
    except UniqueViolation as exc:
        raise LocationError(409, 'You already have a saved location with that name') from exc
    return public_location(row)


def delete_location(connect, user_id, ident, revision):
    with connect() as conn:
        row = conn.execute('DELETE FROM saved_location WHERE id=%s AND user_id=%s AND revision=%s RETURNING id',
                           (ident, user_id, revision)).fetchone()
        if row is None:
            _missing_or_changed(conn, user_id, ident)


def install_schema(connect):
    with connect() as conn:
        conn.execute(LOCATION_SCHEMA)


if __name__ == '__main__':
    import os
    import psycopg
    url = os.environ.get('DATABASE_URL', 'postgresql://parksmart:local-dev-only@localhost:5432/parksmart')
    install_schema(lambda: psycopg.connect(url, connect_timeout=5))
    print('Saved location table is ready')
