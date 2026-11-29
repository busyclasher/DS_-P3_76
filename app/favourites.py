"""Owner-scoped car-park memberships and current details for the favourites UI."""
from psycopg.errors import ForeignKeyViolation
from .carparks import management_ready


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

    def __init__(self, detail, status=404):
        """Keep the message and the HTTP status (404 unless given)."""
        super().__init__(detail)
        self.detail, self.status = detail, status


def favourite_details(connect, user_id):
    """Read memberships and current reference details together, including inactive parks."""
    with connect() as conn:
        managed = management_ready(conn)
        rows = conn.execute(
            'SELECT f.carpark_id,f.created_at,c.address,c.lat,c.lon,'
            + ('COALESCE(m.active,TRUE)' if managed else 'TRUE')
            + ' FROM favourite f JOIN carpark c ON c.id=f.carpark_id'
            + (' LEFT JOIN carpark_management m ON m.carpark_id=c.id' if managed else '')
            + ' WHERE f.user_id=%s ORDER BY f.created_at DESC,f.carpark_id', (user_id,)
        ).fetchall()
    keys = ('carpark_id', 'created_at', 'address', 'lat', 'lon', 'active')
    return [dict(zip(keys, row)) for row in rows]


def list_favourites(connect, user_id):
    """The user's favourite car park IDs, newest first."""
    with connect() as conn:
        rows = conn.execute('SELECT carpark_id,created_at FROM favourite WHERE user_id=%s '
                            'ORDER BY created_at DESC,carpark_id', (user_id,)).fetchall()
    return [{'carpark_id': ident, 'created_at': stamp} for ident, stamp in rows]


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
        raise FavouriteError('Favourite was removed concurrently; retry the addition', 409)
    return {'carpark_id': row[0], 'created_at': row[1]}


def remove_favourite(connect, user_id, carpark_id):
    """Remove a favourite; returns False when it was not saved."""
    with connect() as conn:
        return conn.execute('DELETE FROM favourite WHERE user_id=%s AND carpark_id=%s RETURNING carpark_id',
                            (user_id, carpark_id)).fetchone() is not None


def is_favourite(connect, user_id, carpark_id):
    """Whether the user has saved this car park."""
    with connect() as conn:
        return conn.execute('SELECT EXISTS (SELECT 1 FROM favourite WHERE user_id=%s AND carpark_id=%s)',
                            (user_id, carpark_id)).fetchone()[0]
