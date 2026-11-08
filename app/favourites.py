"""Private car-park memberships; HTTP authentication and UI are separate handoffs."""
from psycopg.errors import ForeignKeyViolation


FAVOURITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS favourite (
 user_id UUID NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
 carpark_id TEXT NOT NULL REFERENCES carpark(id) ON DELETE CASCADE,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY (user_id, carpark_id)
);
CREATE INDEX IF NOT EXISTS favourite_carpark ON favourite(carpark_id);
"""


class FavouriteError(ValueError):
    """The supplied owner or car park no longer exists."""


def list_favourites(connect, user_id):
    with connect() as conn:
        rows = conn.execute('SELECT carpark_id,created_at FROM favourite WHERE user_id=%s '
                            'ORDER BY created_at DESC,carpark_id', (user_id,)).fetchall()
    return [{'carpark_id':ident, 'created_at':stamp} for ident, stamp in rows]


def add_favourite(connect, user_id, carpark_id):
    """Caller supplies the authenticated owner. Repeated addition is a no-op."""
    try:
        with connect() as conn:
            conn.execute('INSERT INTO favourite (user_id,carpark_id) VALUES (%s,%s) '
                         'ON CONFLICT (user_id,carpark_id) DO NOTHING', (user_id, carpark_id))
            row = conn.execute('SELECT carpark_id,created_at FROM favourite WHERE user_id=%s AND carpark_id=%s',
                               (user_id, carpark_id)).fetchone()
    except ForeignKeyViolation as exc:
        raise FavouriteError('Account or car park not found') from exc
    if row is None:
        raise FavouriteError('Favourite was removed concurrently; retry the addition')
    return {'carpark_id':row[0], 'created_at':row[1]}


def remove_favourite(connect, user_id, carpark_id):
    with connect() as conn:
        return conn.execute('DELETE FROM favourite WHERE user_id=%s AND carpark_id=%s RETURNING carpark_id',
                            (user_id, carpark_id)).fetchone() is not None


def is_favourite(connect, user_id, carpark_id):
    with connect() as conn:
        return conn.execute('SELECT EXISTS (SELECT 1 FROM favourite WHERE user_id=%s AND carpark_id=%s)',
                            (user_id, carpark_id)).fetchone()[0]
