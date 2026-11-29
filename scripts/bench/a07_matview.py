"""A-07: hourly occupancy as a PostgreSQL materialized view, the SQL counterpart of hourly_summaries.

bench.hourly_occupancy holds one row per car park and Singapore hour, like the MongoDB
hourly_summaries collection: the hour's start, weekday, hour, average availability fraction
and reading count. A unique index allows REFRESH MATERIALIZED VIEW CONCURRENTLY, which
rebuilds it without blocking readers.
Run: python -m scripts.bench.a07_matview   (row-for-row parity with MongoDB, plus build timings)
"""
import os
import time

from .common import mongo, nearest_ids, pg, window, write_json
from . import a03_occupancy, config as c

VIEW = """
CREATE MATERIALIZED VIEW bench.hourly_occupancy AS
WITH valid AS (
    SELECT carpark_id, date_trunc('hour', ts AT TIME ZONE 'Asia/Singapore') AS local_hour, available, total
    FROM bench.readings
    WHERE lot_type = 'C' AND total > 0 AND available BETWEEN 0 AND total)
SELECT carpark_id,
       local_hour AT TIME ZONE 'Asia/Singapore' AS hour_start,
       extract(isodow FROM local_hour)::int AS weekday,
       extract(hour FROM local_hour)::int AS hour,
       avg(available::float8 / total) AS fraction,
       count(*) AS readings
FROM valid
GROUP BY carpark_id, local_hour
"""
INDEXES = ("CREATE UNIQUE INDEX hourly_occupancy_key ON bench.hourly_occupancy (carpark_id, hour_start)",
           "CREATE INDEX hourly_occupancy_search ON bench.hourly_occupancy (carpark_id, weekday, hour, hour_start)")

PROFILE = """
SELECT carpark_id, weekday, hour, avg(fraction) AS fraction, count(*) AS sample_days
FROM bench.hourly_occupancy
WHERE carpark_id = ANY(%s) AND hour_start >= %s AND hour_start < %s
GROUP BY carpark_id, weekday, hour
"""


def build(conn):
    """Drop and create the view with its indexes; returns seconds taken."""
    t0 = time.perf_counter()
    conn.execute("DROP MATERIALIZED VIEW IF EXISTS bench.hourly_occupancy")
    conn.execute(VIEW)
    for index in INDEXES:
        conn.execute(index)
    conn.execute("ANALYZE bench.hourly_occupancy")
    return time.perf_counter() - t0


def refresh(conn, concurrently):
    """Refresh the view, optionally CONCURRENTLY; returns seconds taken."""
    t0 = time.perf_counter()
    conn.execute("REFRESH MATERIALIZED VIEW " + ("CONCURRENTLY " if concurrently else "") + "bench.hourly_occupancy")
    return time.perf_counter() - t0


def view_profile(conn, ids, start, end):
    """Weekday and hour profile per car park from the materialized view."""
    return {(r[0], r[1], r[2]): (r[3], r[4]) for r in conn.execute(PROFILE, (list(ids), start, end)).fetchall()}


def mongo_rebuild_seconds():
    """Time the application's own full summary rebuild on the benchmark copy."""
    os.environ.update({"DATABASE_URL": c.PG_URL, "MONGO_URL": c.MONGO_URL, "MONGO_DATABASE": c.MONGO_DB})
    from app.store import LiveStore
    store = LiveStore()
    try:
        t0 = time.perf_counter()
        store.rebuild_summaries()
        return time.perf_counter() - t0
    finally:
        store.close()


def main():
    """Build and refresh the view, then check it matches the MongoDB summaries and profiles."""
    client, db = mongo()
    with pg(autocommit=True) as conn:
        build_s = build(conn)
        refresh_s = refresh(conn, concurrently=False)
        concurrent_s = refresh(conn, concurrently=True)
        view_rows = {(r[0], r[1]): (r[2], r[3], r[4], r[5]) for r in conn.execute(
            "SELECT carpark_id, hour_start, weekday, hour, fraction, readings FROM bench.hourly_occupancy").fetchall()}
        profile_checks = []
        for n in (1, 20):
            ids = nearest_ids(n)
            for days in (30, 365):
                start, end = window(days)
                same, diff = a03_occupancy.compare(view_profile(conn, ids, start, end), a03_occupancy.sql_profile(conn, ids, start, end))
                profile_checks.append({"carparks": n, "days": days, "matches_raw_sql": same, "max_diff": diff})
    mongo_s = mongo_rebuild_seconds()
    summaries = {(d["carpark_id"], d["hour_start"]): (d["weekday"], d["hour"], d["fraction"], d["readings"])
                 for d in db.hourly_summaries.find({}, {"_id": 0})}
    client.close()
    same_keys = view_rows.keys() == summaries.keys()
    max_diff = max(abs(view_rows[k][2] - summaries[k][2]) for k in view_rows) if same_keys else None
    same_fields = same_keys and all(view_rows[k][0] == summaries[k][0] and view_rows[k][1] == summaries[k][1]
                                    and view_rows[k][3] == summaries[k][3] for k in view_rows)
    ok = same_fields and max_diff < 1e-9 and all(p["matches_raw_sql"] and p["max_diff"] < 1e-9 for p in profile_checks)
    write_json("A-07-matview-parity", {
        "all_match": ok, "rows": len(view_rows), "mongo_summaries": len(summaries),
        "same_keys_weekday_hour_and_counts": same_fields, "max_fraction_diff": max_diff,
        "profile_checks": profile_checks,
        "timing_s": {"postgres_create_with_indexes": round(build_s, 2), "postgres_refresh": round(refresh_s, 2),
                     "postgres_refresh_concurrently": round(concurrent_s, 2),
                     "mongo_full_rebuild_app_4_workers": round(mongo_s, 2)}})
    print(f"view rows {len(view_rows):,} | mongo summaries {len(summaries):,} | identical rows: {same_fields} | max diff {max_diff}")
    print(f"create {build_s:.2f}s | refresh {refresh_s:.2f}s | refresh concurrently {concurrent_s:.2f}s | mongo rebuild {mongo_s:.2f}s")
    print("ALL MATCH" if ok else "MISMATCH")
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
