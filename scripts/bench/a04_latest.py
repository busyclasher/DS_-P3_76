"""A-04: latest reading per car park, three ways in SQL and the application's way in MongoDB.

  distinct_on   DISTINCT ON (carpark_id) ordered by time descending
  row_number    ROW_NUMBER() window function, keeping row 1 per car park
  lateral       one index probe per car park with LATERAL ... LIMIT 1
  mongo         the application's $sort + $group with $first pipeline

Run: python -m scripts.bench.a04_latest   (checks all four agree)
"""
from datetime import datetime, timezone

from .common import mongo, nearest_ids, pg, write_json

SQL = {
    "distinct_on": """
        SELECT DISTINCT ON (carpark_id) carpark_id, ts, available, total
        FROM bench.readings
        WHERE carpark_id = ANY(%(ids)s) AND lot_type = 'C' AND ts <= %(now)s
        ORDER BY carpark_id, ts DESC""",
    "row_number": """
        SELECT carpark_id, ts, available, total FROM (
            SELECT carpark_id, ts, available, total,
                   row_number() OVER (PARTITION BY carpark_id ORDER BY ts DESC) AS rn
            FROM bench.readings
            WHERE carpark_id = ANY(%(ids)s) AND lot_type = 'C' AND ts <= %(now)s) ranked
        WHERE rn = 1""",
    "lateral": """
        SELECT p.id, r.ts, r.available, r.total
        FROM unnest(%(ids)s::text[]) AS p(id)
        CROSS JOIN LATERAL (
            SELECT ts, available, total FROM bench.readings
            WHERE carpark_id = p.id AND lot_type = 'C' AND ts <= %(now)s
            ORDER BY ts DESC LIMIT 1) r""",
}


def sql_latest(conn, variant, ids, now):
    """Latest reading per car park with one of the SQL variants."""
    rows = conn.execute(SQL[variant], {"ids": list(ids), "now": now}).fetchall()
    return {r[0]: (r[1], r[2], r[3]) for r in rows}


def mongo_pipeline(ids, now):
    """The application's latest-reading pipeline."""
    return [
        {"$match": {"carpark_id": {"$in": sorted(ids)}, "lot_type": "C", "timestamp": {"$lte": now}}},
        {"$sort": {"carpark_id": 1, "lot_type": 1, "timestamp": -1}},
        {"$group": {"_id": "$carpark_id", "row": {"$first": "$$ROOT"}}},
    ]


def mongo_latest(db, ids, now):
    """Latest reading per car park from MongoDB, the reference answer."""
    return {r["_id"]: (r["row"]["timestamp"], r["row"]["available"], r["row"]["total"])
            for r in db.availability_readings.aggregate(mongo_pipeline(ids, now))}


def main():
    """Check that every SQL variant returns MongoDB's latest readings."""
    client, db = mongo()
    now = datetime.now(timezone.utc)
    checks = []
    with pg() as conn:
        for n in (1, 20, 29):
            ids = nearest_ids(n)
            reference = mongo_latest(db, ids, now)
            for variant in SQL:
                found = sql_latest(conn, variant, ids, now)
                checks.append({"carparks": n, "variant": variant, "rows": len(found), "matches_mongo": found == reference})
    client.close()
    ok = all(ch["matches_mongo"] and ch["rows"] == ch["carparks"] for ch in checks)
    write_json("A-04-latest-parity", {"all_match": ok, "checks": checks})
    for ch in checks:
        print(ch)
    print("ALL MATCH" if ok else "MISMATCH")
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
