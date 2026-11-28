"""B-07: weekday and hour aggregation, four ways, plus the cost of keeping the precomputed versions.

  PostgreSQL GROUP BY over raw readings       (A-03)
  PostgreSQL materialized view                (A-07)
  MongoDB pipeline over raw readings          (A-03)
  MongoDB pipeline over hourly_summaries      (A-03, the application's method)

Run: python -m scripts.bench.b07_aggregation --size 1M
"""
import argparse

from .common import (RESULTS, TIMEOUT_MS, append_csv, mongo, mongo_hint, mongo_plan_summary, nearest_ids, pg, pg_plan, pg_rows,
                     result_row, timed, window, write_csv, write_json, dataset)
from . import a03_occupancy as a03, a07_matview as a07

CASES = [("1 car park, 365 days", 1, 365, True), ("20 car parks, 365 days", 20, 365, False)]


def keyed(rows):
    """SQL profile rows keyed by (car park, weekday, hour)."""
    return {(r[0], r[1], r[2]): (r[3], r[4]) for r in rows}


def mongo_raw(db, ids, start, end, indexed):
    """Profile from MongoDB raw readings, optionally forcing a collection scan."""
    return a03._keyed(db.availability_readings.aggregate(a03.raw_pipeline(ids, start, end), allowDiskUse=True,
                                                          maxTimeMS=TIMEOUT_MS, **mongo_hint(indexed)))


def mongo_summary(db, ids, start, end):
    """Profile from the MongoDB hourly summaries."""
    return a03._keyed(db.hourly_summaries.aggregate(a03.summary_pipeline(ids, start, end), maxTimeMS=TIMEOUT_MS))


def precompute(size, db):
    """Build both precomputed versions from scratch and record what that costs.

    These are one-off multi-second jobs, so each is repeated (3 times up to 20M readings,
    once at full size) and the median is recorded."""
    from statistics import median
    repeats = 3 if dataset(size)["readings"] <= 21_000_000 else 1
    create, refresh, concurrent, rebuild = [], [], [], []
    for _ in range(repeats):
        with pg(autocommit=True) as conn:
            create.append(a07.build(conn))
            refresh.append(a07.refresh(conn, concurrently=False))
            concurrent.append(a07.refresh(conn, concurrently=True))
        db.hourly_summaries.delete_many({})
        rebuild.append(a07.mongo_rebuild_seconds())
    with pg() as conn:
        view_rows = conn.execute("SELECT count(*) FROM bench.hourly_occupancy").fetchone()[0]
        view_bytes = conn.execute("SELECT pg_total_relation_size('bench.hourly_occupancy')").fetchone()[0]
    create_s, refresh_s, concurrent_s, mongo_s = map(median, (create, refresh, concurrent, rebuild))
    stats = db.command("collStats", "hourly_summaries")
    row = {"size": size, "readings": dataset(size)["readings"], "repeats": repeats,
           "postgres_matview_create_s": round(create_s, 2), "postgres_refresh_s": round(refresh_s, 2),
           "postgres_refresh_concurrently_s": round(concurrent_s, 2), "postgres_matview_rows": view_rows,
           "postgres_matview_mb": round(view_bytes / 2**20, 1),
           "mongo_summary_rebuild_s": round(mongo_s, 2), "mongo_summary_docs": stats["count"],
           "mongo_summary_mb": round((stats["storageSize"] + stats["totalIndexSize"]) / 2**20, 1)}
    write_csv("B-07-precompute", [row])
    append_csv(RESULTS / "timings" / "B-07-precompute.csv",
               [{"size": size, "readings": row["readings"], "measure": measure, "repeat": i, "seconds": round(s, 3)}
                for measure, runs in (("postgres_matview_create_s", create), ("postgres_refresh_s", refresh),
                                      ("postgres_refresh_concurrently_s", concurrent), ("mongo_summary_rebuild_s", rebuild))
                for i, s in enumerate(runs, 1)])
    return row


def run(size):
    """Time the four ways of building the profile for every case, after a parity check."""
    client, db = mongo()
    print("precompute:", precompute(size, db))
    rows, plans = [], {}
    with pg() as conn:
        for name, n, days, unindexed in CASES:
            ids = nearest_ids(n)
            start, end = window(days)
            params = (ids, start, end)
            reference = keyed(pg_rows(conn, a03.SQL, params))
            for label, value in (("matview", keyed(pg_rows(conn, a07.PROFILE, params))),
                                 ("mongo raw", mongo_raw(db, ids, start, end, True)),
                                 ("mongo summaries", mongo_summary(db, ids, start, end))):
                same, diff = a03.compare(reference, value)
                if not same or diff > 1e-9:
                    raise SystemExit(f"{name}: {label} differs from the SQL result")
            variants = [("PostgreSQL", "GROUP BY on raw readings", True, lambda: pg_rows(conn, a03.SQL, params)),
                        ("PostgreSQL", "materialized view", True, lambda: pg_rows(conn, a07.PROFILE, params)),
                        ("MongoDB", "pipeline on raw readings", True, lambda: mongo_raw(db, ids, start, end, True)),
                        ("MongoDB", "pipeline on hourly summaries", True, lambda: mongo_summary(db, ids, start, end))]
            if unindexed:
                variants += [("PostgreSQL", "GROUP BY on raw readings", False, lambda: pg_rows(conn, a03.SQL, params, False)),
                             ("MongoDB", "pipeline on raw readings", False, lambda: mongo_raw(db, ids, start, end, False))]
            for database, variant, indexed, fn in variants:
                stats = timed(fn)
                rows.append(result_row(size, name, database, variant, indexed, stats, groups=len(reference)))
            key = name
            plans[key] = {"postgres_raw": pg_plan(conn, a03.SQL, params),
                          "postgres_matview": pg_plan(conn, a07.PROFILE, params),
                          "mongo_raw": mongo_plan_summary(db, "availability_readings", a03.raw_pipeline(ids, start, end), True),
                          "mongo_summaries": mongo_plan_summary(db, "hourly_summaries", a03.summary_pipeline(ids, start, end), True)}
    client.close()
    write_csv("B-07-aggregation", rows)
    write_json(f"plans/B-07-{size}", plans)
    for r in rows:
        print(r["case"], "|", r["database"], "|", r["variant"], "| index", r["index"], "| p50", r["p50_ms"], "| p95", r["p95_ms"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", required=True)
    run(parser.parse_args().size)
