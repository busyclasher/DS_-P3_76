"""Vehicle categories, per-vehicle tariff links and HDB's published tariffs.

All vehicle categories are linked through carpark_tariff, a junction table
between carpark and rate_schedule: one car park can have tariffs for several
vehicle categories, and one tariff (such as HDB's motorcycle rate) is shared by
many car parks. A composite foreign key
guarantees that a linked tariff belongs to the same vehicle category. The
primary key permits at most one tariff per car park and vehicle category.
"""
from datetime import datetime, timezone

VEHICLES = {"C": "Car", "M": "Motorcycle"}

TARIFF_LINK_SCHEMA = """
CREATE TABLE IF NOT EXISTS carpark_tariff (
 carpark_id TEXT NOT NULL REFERENCES carpark(id) ON DELETE CASCADE,
 vehicle_category_id TEXT NOT NULL REFERENCES vehicle_category(id),
 rate_id TEXT NOT NULL,
 PRIMARY KEY (carpark_id, vehicle_category_id),
 CONSTRAINT carpark_tariff_rate_fkey FOREIGN KEY (rate_id, vehicle_category_id)
  REFERENCES rate_schedule(id, vehicle_category_id)
);
CREATE INDEX IF NOT EXISTS carpark_tariff_rate ON carpark_tariff(rate_id);
"""

HDB_SOURCE = "https://www.hdb.gov.sg/parking/other-parking-matters/shortterm-parking/shortterm-parking-charges"
# HDB's published list of car parks within the Central Area, from HDB_SOURCE.
HDB_CENTRAL_AREA = ("ACB", "BBB", "BRB1", "CY", "DUXM", "HLM", "KAB", "KAM", "KAS", "PRM",
                    "SLS", "SR1", "SR2", "TPM", "UCS", "WCB")
IMPORTER = "reference-import"
NOT_MODELLED = ("Not modelled: daily caps, the 15-minute grace period, Sunday/PH free parking schemes "
                "and peak-hour car parks.")


def hdb_tariffs(now=None):
    """HDB's published short-term charges as rate_schedule rows: (id, category, rules)."""
    now = now or datetime.now(timezone.utc).isoformat()
    meta = {"verified": True, "verification_source": HDB_SOURCE, "archived": False, "revision": 1,
            "created_at": now, "created_by": IMPORTER, "updated_at": now, "updated_by": IMPORTER,
            "verified_at": now, "verified_by": IMPORTER}
    return [
        ("hdb-standard", "C", meta | {
            "label": "HDB short-term parking · outside Central Area", "cents_per_minute": 2,
            "central": False, "night_cap_cents": 500, "free_sunday": False,
            "verification_notes": "$0.60 per half-hour, charged per minute; $5 cap per night "
                                  "(10:30pm–7am) at Night Parking Scheme car parks. " + NOT_MODELLED}),
        ("hdb-central", "C", meta | {
            "label": "HDB short-term parking · Central Area", "cents_per_minute": 2,
            "peak_cents_per_minute": 4, "central": True, "night_cap_cents": 500, "free_sunday": False,
            "verification_notes": "$1.20 per half-hour 7am–5pm Mon–Sat, $0.60 per half-hour at other "
                                  "times; $5 cap per night. Applies to HDB's 16 listed Central Area "
                                  "car parks. " + NOT_MODELLED}),
        ("hdb-motorcycle", "M", meta | {
            "kind": "session", "label": "HDB motorcycle lot · $0.65 per day or night",
            "session_cents": 65,
            "verification_notes": "$0.65 per lot for the whole day (7am–10:30pm) and $0.65 per lot "
                                  "for the whole night (10:30pm–7am)."}),
    ]


def links_ready(conn):
    """Whether the carpark_tariff table exists."""
    return conn.execute("SELECT to_regclass('carpark_tariff') IS NOT NULL").fetchone()[0]


def seed_categories(conn):
    """Make sure the motorcycle category and the URA operator exist."""
    conn.execute("INSERT INTO vehicle_category VALUES ('M','Motorcycle') ON CONFLICT DO NOTHING")
    conn.execute("INSERT INTO operator VALUES ('URA','Urban Redevelopment Authority') ON CONFLICT DO NOTHING")


def lock_for_import(conn, tariff_ids):
    """Take the shared lock order for assignment writers: advisory lock, then tariffs, then car parks."""
    from .carparks import lock_changes, management_ready
    managed = management_ready(conn)
    if managed:
        lock_changes(conn)
    if tariff_ids:
        conn.execute("SELECT id FROM rate_schedule WHERE id = ANY(%s) ORDER BY id FOR KEY SHARE", (sorted(tariff_ids),))
    return managed


def active_import_tariffs(conn, tariff_ids):
    """Read archive state after the caller has locked the target tariffs.

    A fresh statement matters when an archive transaction committed while the
    import was waiting for its locks. Existing assignments are never removed.
    """
    return {ident for ident, metadata in conn.execute(
        'SELECT id,metadata FROM rate_schedule WHERE id=ANY(%s)', (sorted(tariff_ids),)).fetchall()
        if not metadata.get('archived')}


def apply_hdb_tariffs(conn, motorcycle_ids=()):
    """Install HDB's tariffs and assign them. Returns counts of changes.

    Seeds are inserted only when absent, so administrator edits survive re-runs.
    Car tariffs are only moved from the untouched default ('standard') or between
    the two HDB tariffs; any other assignment is an administrator's choice and is
    kept. Car parks protected from reference imports are skipped. Motorcycle links
    are added for HDB car parks that report motorcycle lots (motorcycle_ids) and
    never replace an existing motorcycle tariff. Archived targets are skipped,
    preserving the previous assignment or leaving a missing link absent.
    """
    from .tariff_pricing import write_tariff

    managed = lock_for_import(conn, {"standard", "hdb-standard", "hdb-central", "hdb-motorcycle"})
    seed_categories(conn)
    for ident, category, rules in sorted(hdb_tariffs()):
        write_tariff(conn, ident, category, rules, insert_only=True)
    active = active_import_tariffs(conn, {'hdb-standard', 'hdb-central', 'hdb-motorcycle'})
    # Assignment changes share the administrator's parent-row lock. Holding the
    # advisory lock first also serialises import-protection changes.
    conn.execute("SELECT id FROM carpark WHERE operator_id='HDB' ORDER BY id FOR UPDATE")
    unlocked = (" AND NOT EXISTS (SELECT 1 FROM carpark_management m WHERE m.carpark_id=c.id "
                "AND m.reference_locked)") if managed else ""
    cars = conn.execute(
        "UPDATE carpark_tariff t SET rate_id = CASE WHEN c.id = ANY(%s) THEN 'hdb-central' ELSE 'hdb-standard' END "
        "FROM carpark c WHERE t.carpark_id=c.id AND t.vehicle_category_id='C' "
        "AND c.operator_id='HDB' AND t.rate_id IN ('standard','hdb-standard','hdb-central') "
        "AND t.rate_id IS DISTINCT FROM CASE WHEN c.id = ANY(%s) THEN 'hdb-central' ELSE 'hdb-standard' END "
        "AND (CASE WHEN c.id = ANY(%s) THEN 'hdb-central' ELSE 'hdb-standard' END) = ANY(%s)"
        + unlocked, (list(HDB_CENTRAL_AREA), list(HDB_CENTRAL_AREA), list(HDB_CENTRAL_AREA), sorted(active))).rowcount
    motorcycles = 0
    if motorcycle_ids and 'hdb-motorcycle' in active:
        motorcycles = conn.execute(
            "INSERT INTO carpark_tariff (carpark_id,vehicle_category_id,rate_id) "
            "SELECT c.id,'M','hdb-motorcycle' FROM carpark c WHERE c.operator_id='HDB' AND c.id = ANY(%s)"
            + unlocked + " ON CONFLICT DO NOTHING", (sorted(motorcycle_ids),)).rowcount
    return {"car_tariffs_changed": cars, "motorcycle_links_added": motorcycles}
