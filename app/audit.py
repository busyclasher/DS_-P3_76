"""Append-only administrator audit trail, written in each change's own transaction and read with keyset pagination."""
from datetime import datetime
from typing import Any, Dict, List, Optional
from psycopg.types.json import Jsonb

SCHEMA = """
CREATE TABLE IF NOT EXISTS admin_event (
 id BIGSERIAL PRIMARY KEY,
 occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 actor_id TEXT,
 actor_username TEXT NOT NULL,
 entity_type TEXT NOT NULL CHECK (entity_type IN ('carpark', 'tariff')),
 entity_id TEXT NOT NULL,
 action TEXT NOT NULL CHECK (action IN ('create', 'edit', 'deactivate', 'reactivate', 'archive', 'restore', 'assign_tariff')),
 before_state JSONB,
 after_state JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS admin_event_actor ON admin_event USING btree (actor_username, id DESC);
CREATE INDEX IF NOT EXISTS admin_event_entity ON admin_event USING btree (entity_type, entity_id, id DESC);

CREATE OR REPLACE FUNCTION reject_admin_event_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Administrator events are append-only'; END;
$$;
CREATE OR REPLACE TRIGGER admin_event_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON admin_event FOR EACH STATEMENT EXECUTE FUNCTION reject_admin_event_change();
"""

ALLOWED_CARPARK_FIELDS = {
    "id", "address", "lat", "lon", "type", "night_parking", "short_term",
    "tariff_id", "operator_id", "active", "revision", "reference_locked",
    "updated_by", "updated_at"
}

ALLOWED_RULE_FIELDS = {
    "label", "cents_per_minute", "peak_cents_per_minute", "central",
    "night_cap_cents", "free_sunday", "verified", "verification_source",
    "verification_notes", "archived", "revision", "created_at", "created_by",
    "updated_at", "updated_by", "verified_at", "verified_by"
}


def clean_state(entity_type: str, state: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Sanitizes event snapshots, stripping credentials and internal version tokens."""
    if state is None:
        return None
    cleaned = dict(state)
    cleaned.pop("password", None)
    cleaned.pop("version", None)

    if entity_type == "carpark":
        if "updated_at" in cleaned and isinstance(cleaned["updated_at"], datetime):
            cleaned["updated_at"] = cleaned["updated_at"].isoformat()
        return {k: v for k, v in cleaned.items() if k in ALLOWED_CARPARK_FIELDS}

    if entity_type == "tariff":
        rules = cleaned.get("rules") or {}
        if isinstance(rules, dict):
            rules = {k: v for k, v in rules.items() if k in ALLOWED_RULE_FIELDS}
        return {"id": cleaned.get("id"), "rules": rules}

    return cleaned


def record(
    conn: Any,
    actor: Dict[str, Any],
    entity_type: str,
    entity_id: str,
    action: str,
    before: Optional[Dict[str, Any]],
    after: Dict[str, Any],
) -> None:
    """Records an administrative change event within the caller's transaction."""
    clean_before = clean_state(entity_type, before)
    clean_after = clean_state(entity_type, after)
    conn.execute(
        "INSERT INTO admin_event (actor_id, actor_username, entity_type, entity_id, action, before_state, after_state) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (
            actor.get("id"),
            actor["username"],
            entity_type,
            str(entity_id),
            action,
            Jsonb(clean_before) if clean_before is not None else None,
            Jsonb(clean_after),
        ),
    )


def list_events(
    connect: Any,
    entity: Optional[str] = None,
    entity_id: Optional[str] = None,
    actor: Optional[str] = None,
    action: Optional[str] = None,
    before: Optional[int] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """Fetches audit history using Keyset (Seek) Pagination and composite indexes."""
    where_clauses: List[str] = []
    params: List[Any] = []

    if entity:
        where_clauses.append("entity_type = %s")
        params.append(entity)
    if entity_id:
        where_clauses.append("entity_id = %s")
        params.append(entity_id)
    if actor:
        where_clauses.append("actor_username = %s")
        params.append(actor)
    if action:
        where_clauses.append("action = %s")
        params.append(action)
    if before is not None:
        where_clauses.append("id < %s")
        params.append(before)

    params.append(limit + 1)
    where_sql = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
    query = (
        f"SELECT id, occurred_at, actor_id, actor_username, entity_type, entity_id, action, before_state, after_state "
        f"FROM admin_event{where_sql} ORDER BY id DESC LIMIT %s"
    )

    with connect() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()

    has_more = len(rows) > limit
    items = [
        {
            "id": r[0],
            "occurred_at": r[1],
            "actor_id": r[2],
            "actor_username": r[3],
            "entity_type": r[4],
            "entity_id": r[5],
            "action": r[6],
            "before": r[7],
            "after": r[8],
        }
        for r in rows[:limit]
    ]
    next_cursor = items[-1]["id"] if (has_more and items) else None
    return {"items": items, "next_cursor": next_cursor}


def install_schema(connect: Any) -> None:
    """Installs the immutable audit event schema."""
    with connect() as conn:
        conn.execute(SCHEMA)
