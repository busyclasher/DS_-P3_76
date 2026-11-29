"""Real PostgreSQL FR-16 check inside a uniquely named temporary schema only.

Run with DATABASE_URL and PYTHONPATH=. Uses no MongoDB or application records.
"""
import os
from uuid import uuid4
import psycopg
from psycopg import sql
from app import audit, tariffs
from scripts.schema_fixture import install_current_schema
from scripts.verify_carparks import verify as verify_carparks


def verify(connect):
    """Check every audit action, filters, pagination, the append-only guard and rollback with the change."""
    verify_carparks(connect)
    actor = {'id': 'check-admin', 'username': 'audit-integration-check'}
    tariffs.assign_tariff(connect, 'A', tariffs.Assignment(tariff_id='standard', expected_tariff_id='custom'), actor)
    tariffs.update_tariff(connect, 'custom', tariffs.TariffUpdate(label='Edited', cents_per_minute=4, revision=1), actor)
    tariffs.archive_tariff(connect, 'custom', tariffs.ArchiveUpdate(archived=True, revision=2), actor)
    tariffs.archive_tariff(connect, 'custom', tariffs.ArchiveUpdate(archived=False, revision=3), actor)
    events = audit.list_events(connect, limit=100)['items']
    assert {event['action'] for event in events} == {'create', 'edit', 'deactivate', 'reactivate', 'assign_tariff', 'archive', 'restore'}
    edit = next(event for event in events if event['entity_type'] == 'tariff' and event['action'] == 'edit')
    assert edit['actor_id'] == 'check-admin' and edit['before']['rules']['cents_per_minute'] == 3
    assert edit['after']['rules']['cents_per_minute'] == 4
    first = audit.list_events(connect, limit=2)
    second = audit.list_events(connect, limit=2, before=first['next_cursor'])
    assert {row['id'] for row in first['items']}.isdisjoint({row['id'] for row in second['items']})
    filtered = audit.list_events(connect, entity='tariff', entity_id='custom', actor=actor['username'], action='edit')['items']
    assert len(filtered) == 1 and filtered[0]['id'] == edit['id']
    audit.install_schema(connect)
    assert len(audit.list_events(connect, limit=100)['items']) == len(events)
    for query in ['UPDATE admin_event SET actor_username=actor_username', 'DELETE FROM admin_event', 'TRUNCATE admin_event']:
        try:
            with connect() as conn:
                conn.execute(query)
        except psycopg.errors.RaiseException:
            pass
        else:
            raise AssertionError('Event mutation was allowed')
    # Simulate unavailable audit storage: business mutation must roll back with it.
    with connect() as conn:
        conn.execute("""CREATE FUNCTION reject_fixture_event() RETURNS trigger LANGUAGE plpgsql AS $$
          BEGIN RAISE EXCEPTION 'fixture audit failure'; END; $$;
          CREATE TRIGGER reject_fixture_event BEFORE INSERT ON admin_event
          FOR EACH ROW EXECUTE FUNCTION reject_fixture_event();""")
    try:
        tariffs.create_tariff(connect, tariffs.TariffCreate(id='must-rollback', label='Rollback', cents_per_minute=2), actor)
    except psycopg.errors.RaiseException:
        pass
    else:
        raise AssertionError('Audit insertion failure was ignored')
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM rate_schedule WHERE id='must-rollback'").fetchone()[0] == 0
        assert conn.execute('SELECT count(*) FROM admin_event').fetchone()[0] == len(events)
    print('PASS: all event actions, actor/snapshots, filters, pagination, repeat setup, append-only guards and atomic rollback')


def main():
    """Run the check in a new temporary schema and drop it afterwards."""
    url = os.environ['DATABASE_URL']
    schema = 'audit_check_' + uuid4().hex
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))

    def connect():
        """Open a connection whose search path is the temporary schema."""
        return psycopg.connect(url, options=f'-csearch_path={schema}', connect_timeout=5)
    try:
        install_current_schema(connect)
        verify(connect)
    finally:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


if __name__ == '__main__':
    main()
