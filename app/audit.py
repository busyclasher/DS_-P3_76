"""Transactional administrator event history. Install explicitly after a backup."""
import json
from psycopg.types.json import Jsonb

SCHEMA = """
CREATE TABLE IF NOT EXISTS admin_event (
 id BIGSERIAL PRIMARY KEY,
 occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 actor_id TEXT, actor_username TEXT NOT NULL,
 entity_type TEXT NOT NULL CHECK (entity_type IN ('carpark','tariff')),
 entity_id TEXT NOT NULL,
 action TEXT NOT NULL CHECK (action IN ('create','edit','deactivate','reactivate','archive','restore','assign_tariff')),
 before_state JSONB, after_state JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS admin_event_entity ON admin_event(entity_type,entity_id,id DESC);
CREATE INDEX IF NOT EXISTS admin_event_actor ON admin_event(actor_username,id DESC);
CREATE OR REPLACE FUNCTION reject_admin_event_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Administrator events are append-only'; END;
$$;
DROP TRIGGER IF EXISTS admin_event_immutable ON admin_event;
CREATE TRIGGER admin_event_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON admin_event
 FOR EACH STATEMENT EXECUTE FUNCTION reject_admin_event_change();
"""
CARPARK_FIELDS = {'id','address','lat','lon','type','night_parking','short_term','tariff_id',
                  'operator_id','active','revision','reference_locked','updated_by','updated_at'}
RULE_FIELDS = {'label','cents_per_minute','peak_cents_per_minute','central','night_cap_cents',
               'free_sunday','verified','verification_source','verification_notes','revision',
               'archived','created_at','created_by','updated_at','updated_by','verified_at','verified_by'}


def clean_state(entity, state):
    if state is None: return None
    if entity == 'tariff':
        result = {key: state[key] for key in ('id','vehicle_category_id') if key in state}
        result['rules'] = {key: value for key, value in state.get('rules', {}).items() if key in RULE_FIELDS}
    else:
        result = {key: value for key, value in state.items() if key in CARPARK_FIELDS}
    # Normalize timestamp fields to JSON strings before adapting to JSONB.
    return json.loads(json.dumps(result, default=lambda value: value.isoformat()))


def record(conn, actor, entity, ident, action, before, after):
    """Use the caller's transaction: any logging failure rolls back its mutation."""
    conn.execute('INSERT INTO admin_event (actor_id,actor_username,entity_type,entity_id,action,before_state,after_state) '
                 'VALUES (%s,%s,%s,%s,%s,%s,%s)',
                 (str(actor['id']) if actor.get('id') is not None else None, actor['username'], entity, ident, action,
                  Jsonb(clean_state(entity, before)) if before is not None else None, Jsonb(clean_state(entity, after))))


def list_events(connect, *, entity=None, entity_id=None, actor=None, action=None, before=None, limit=50):
    clauses, values = [], []
    for column, value in [('entity_type',entity),('entity_id',entity_id),('actor_username',actor),('action',action)]:
        if value:
            clauses.append(column + '=%s'); values.append(value)
    if before is not None:
        clauses.append('id<%s'); values.append(before)
    query = 'SELECT id,occurred_at,actor_id,actor_username,entity_type,entity_id,action,before_state,after_state FROM admin_event'
    if clauses: query += ' WHERE ' + ' AND '.join(clauses)
    query += ' ORDER BY id DESC LIMIT %s'
    with connect() as conn:
        conn.execute('SET LOCAL statement_timeout = 5000')
        rows = conn.execute(query, (*values, limit+1)).fetchall()
    keys = ('id','occurred_at','actor_id','actor_username','entity_type','entity_id','action','before','after')
    items = [dict(zip(keys, row)) for row in rows[:limit]]
    return {'items': items, 'next_cursor': items[-1]['id'] if len(rows)>limit else None}


def install_schema(connect):
    with connect() as conn: conn.execute(SCHEMA)


if __name__ == '__main__':
    import os
    import psycopg
    install_schema(lambda: psycopg.connect(os.environ.get('DATABASE_URL',
        'postgresql://parksmart:local-dev-only@localhost:5432/parksmart'), connect_timeout=5))
    print('Administrator event history is ready')
