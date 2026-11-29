"""Check workspace setup capabilities in an isolated PostgreSQL schema.

Requires DATABASE_URL. No MongoDB, application accounts or records are accessed.
"""
import os
from uuid import uuid4
import psycopg
from psycopg import sql
from app import admin, audit, carparks
from app.store import SCHEMA

USER = {'id': 'workspace-check', 'username': 'fixture', 'display_name': 'Fixture', 'role': 'admin'}


def verify(connect):
    """Check which workspace modules are available and editable as each part of the schema is installed."""
    def modules():
        """The workspace modules keyed by ID."""
        return {item['id']: item for item in admin.overview(connect, USER)['modules']}
    initial = modules()
    assert initial['monitoring']['available']
    assert not any(initial[key]['available'] for key in ('carparks', 'tariffs', 'history'))
    with connect() as conn:
        conn.execute(SCHEMA)
    base = modules()
    assert base['tariffs']['available'] and not base['tariffs']['can_edit']
    assert not base['carparks']['available']
    carparks.install_schema(connect)
    managed = modules()
    assert managed['carparks']['available'] and not managed['carparks']['can_edit']
    audit.install_schema(connect)
    complete = modules()
    assert all(item['available'] for item in complete.values())
    assert complete['carparks']['can_edit'] and complete['tariffs']['can_edit']
    assert not complete['history']['can_edit'] and not complete['monitoring']['can_edit']
    print('PASS: empty/partial/complete setup, independent monitoring access and audit-required editing')


def main():
    """Run the check in a new temporary schema and drop it afterwards."""
    url = os.environ['DATABASE_URL']
    schema = 'workspace_check_' + uuid4().hex
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))

    def connect():
        """Open a connection whose search path is the temporary schema."""
        return psycopg.connect(url, options=f'-csearch_path={schema}', connect_timeout=5)
    try:
        verify(connect)
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


if __name__ == '__main__':
    main()
