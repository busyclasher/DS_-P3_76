"""A-03: average occupancy by weekday and hour, in SQL and in MongoDB.

All three versions use the application's method: average the readings within each
Singapore date and hour first, then average the matching hours across dates, so every
date counts equally however many readings it has.

  sql_profile      PostgreSQL, two-level GROUP BY over bench.readings
  raw_profile      MongoDB, two $group stages over availability_readings
  summary_profile  MongoDB, one $group over the precomputed hourly_summaries

Run: python -m scripts.bench.a03_occupancy   (checks the three agree)
"""
from .common import mongo, nearest_ids, pg, window, write_json

TZ = "Asia/Singapore"

SQL = """
WITH hourly AS (
    SELECT carpark_id, date_trunc('hour', ts AT TIME ZONE 'Asia/Singapore') AS local_hour,
           avg(available::float8 / total) AS fraction
    FROM bench.readings
    WHERE carpark_id = ANY(%s) AND lot_type = 'C' AND ts >= %s AND ts < %s
      AND total > 0 AND available BETWEEN 0 AND total
    GROUP BY carpark_id, local_hour)
SELECT carpark_id, extract(isodow FROM local_hour)::int AS weekday, extract(hour FROM local_hour)::int AS hour,
       avg(fraction) AS fraction, count(*) AS sample_days
FROM hourly
GROUP BY carpark_id, weekday, hour
"""


def sql_profile(conn, ids, start, end):
    """Weekday and hour profile per car park from the SQL readings table."""
    rows = conn.execute(SQL, (list(ids), start, end)).fetchall()
    return {(r[0], r[1], r[2]): (r[3], r[4]) for r in rows}


def raw_pipeline(ids, start, end):
    """MongoDB pipeline for the same profile from raw readings, averaging each hour first."""
    hour = {"$dateTrunc": {"date": "$timestamp", "unit": "hour", "timezone": TZ}}
    return [
        {"$match": {"carpark_id": {"$in": sorted(ids)}, "lot_type": "C", "timestamp": {"$gte": start, "$lt": end},
                    "total": {"$gt": 0}, "available": {"$gte": 0}}},
        {"$match": {"$expr": {"$lte": ["$available", "$total"]}}},
        {"$group": {"_id": {"carpark_id": "$carpark_id", "hour": hour},
                    "fraction": {"$avg": {"$divide": ["$available", "$total"]}}}},
        {"$group": {"_id": {"carpark_id": "$_id.carpark_id",
                            "weekday": {"$isoDayOfWeek": {"date": "$_id.hour", "timezone": TZ}},
                            "hour": {"$hour": {"date": "$_id.hour", "timezone": TZ}}},
                    "fraction": {"$avg": "$fraction"}, "sample_days": {"$sum": 1}}},
    ]


def summary_pipeline(ids, start, end):
    """MongoDB pipeline for the same profile from the hourly summaries."""
    return [
        {"$match": {"carpark_id": {"$in": sorted(ids)}, "hour_start": {"$gte": start, "$lt": end}}},
        {"$group": {"_id": {"carpark_id": "$carpark_id", "weekday": "$weekday", "hour": "$hour"},
                    "fraction": {"$avg": "$fraction"}, "sample_days": {"$sum": 1}}},
    ]


def _keyed(rows):
    """Profile rows keyed by (car park, weekday, hour)."""
    return {(r["_id"]["carpark_id"], r["_id"]["weekday"], r["_id"]["hour"]): (r["fraction"], r["sample_days"]) for r in rows}


def raw_profile(db, ids, start, end):
    """Profile from MongoDB raw readings."""
    return _keyed(db.availability_readings.aggregate(raw_pipeline(ids, start, end), allowDiskUse=True))


def summary_profile(db, ids, start, end):
    """Profile from MongoDB hourly summaries."""
    return _keyed(db.hourly_summaries.aggregate(summary_pipeline(ids, start, end)))


def compare(left, right):
    """Return (same keys and sample counts, largest fraction difference)."""
    if left.keys() != right.keys():
        return False, None
    counts = all(left[k][1] == right[k][1] for k in left)
    return counts, max(abs(left[k][0] - right[k][0]) for k in left)


def main():
    """Check that all three profiles agree for 1 and 20 car parks over 30 and 365 days."""
    client, db = mongo()
    checks = []
    with pg() as conn:
        for n in (1, 20):
            ids = nearest_ids(n)
            for days in (30, 365):
                start, end = window(days)
                sql, raw, summary = sql_profile(conn, ids, start, end), raw_profile(db, ids, start, end), summary_profile(db, ids, start, end)
                raw_ok, raw_diff = compare(sql, raw)
                sum_ok, sum_diff = compare(sql, summary)
                checks.append({"carparks": n, "days": days, "groups": len(sql), "sql_vs_raw_match": raw_ok,
                               "sql_vs_raw_max_diff": raw_diff, "sql_vs_summaries_match": sum_ok,
                               "sql_vs_summaries_max_diff": sum_diff})
    client.close()
    ok = all(ch["sql_vs_raw_match"] and ch["sql_vs_summaries_match"] and ch["sql_vs_raw_max_diff"] < 1e-9
             and ch["sql_vs_summaries_max_diff"] < 1e-9 for ch in checks)
    write_json("A-03-occupancy-parity", {"all_match": ok, "tolerance": 1e-9, "checks": checks})
    for ch in checks:
        print(ch)
    print("ALL MATCH" if ok else "MISMATCH")
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
