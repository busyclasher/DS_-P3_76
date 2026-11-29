"""B-08: latest reading per car park, three SQL versions against the MongoDB pipeline and the application's methods.

MongoDB: the $sort + $group pipeline, with and without its index; the application's current
method (app.store.LiveStore.latest, the same pipeline since 8 November 2026), called directly so
the benchmark always times the application's own code; and one indexed find_one per car park,
the method the application used from 4 to 8 November, kept for comparison. The application's
methods have no forced-off-index variant, because the application gives them no hint.
Run: python -m scripts.bench.b08_latest --size 1M
"""
import argparse
from types import SimpleNamespace

from app.store import LiveStore

from .common import (TIMEOUT_MS, data_end, dataset, mongo, mongo_hint, mongo_plan_summary, nearest_ids, pg, pg_plan,
                     pg_rows, result_row, timed, write_csv, write_json)
from . import a04_latest as a04


def mongo_latest(db, ids, now, indexed):
    """Latest reading per car park with the MongoDB pipeline, optionally forcing a collection scan."""
    rows = db.availability_readings.aggregate(a04.mongo_pipeline(ids, now), maxTimeMS=TIMEOUT_MS, **mongo_hint(indexed))
    return {r["_id"]: (r["row"]["timestamp"], r["row"]["available"], r["row"]["total"]) for r in rows}


def app_latest(db, ids, now):
    """The application's current method: LiveStore.latest."""
    rows = LiveStore.latest(SimpleNamespace(collection=db.availability_readings), set(ids), now)
    return {ident: (r["timestamp"], r["available"], r["total"]) for ident, r in rows.items()}


def find_one_latest(db, ids, now):
    """The application's method from 4 to 8 November: one indexed find_one per car park."""
    rows = {}
    for ident in ids:
        r = db.availability_readings.find_one({"carpark_id": ident, "lot_type": "C", "timestamp": {"$lte": now}},
                                              {"_id": 0}, sort=[("timestamp", -1)], max_time_ms=TIMEOUT_MS)
        if r:
            rows[ident] = (r["timestamp"], r["available"], r["total"])
    return rows


def sql_latest(conn, variant, ids, now, indexed=True):
    """Latest reading per car park with one of the SQL variants."""
    rows = pg_rows(conn, a04.SQL[variant], {"ids": list(ids), "now": now}, indexed)
    return {r[0]: (r[1], r[2], r[3]) for r in rows}


def run(size):
    """Time every latest-reading method on both engines after a parity check."""
    client, db = mongo()
    now = data_end()
    largest = min(70, dataset(size)["carparks"])
    cases = [("20 car parks", 20, True), (f"{largest} car parks", largest, False)]
    rows, plans = [], {}
    with pg() as conn:
        for name, n, unindexed in cases:
            ids = nearest_ids(n)
            reference = mongo_latest(db, ids, now, True)
            for variant in a04.SQL:
                if sql_latest(conn, variant, ids, now) != reference:
                    raise SystemExit(f"{name}: {variant} differs from MongoDB")
            if app_latest(db, ids, now) != reference:
                raise SystemExit(f"{name}: the application's method differs from the pipeline")
            if find_one_latest(db, ids, now) != reference:
                raise SystemExit(f"{name}: the find_one method differs from the pipeline")
            for indexed in ((True, False) if unindexed else (True,)):
                for variant in a04.SQL:
                    stats = timed(lambda: sql_latest(conn, variant, ids, now, indexed))
                    rows.append(result_row(size, name, "PostgreSQL", variant, indexed, stats))
                stats = timed(lambda: mongo_latest(db, ids, now, indexed))
                rows.append(result_row(size, name, "MongoDB", "$sort + $group $first", indexed, stats))
            stats = timed(lambda: app_latest(db, ids, now))
            rows.append(result_row(size, name, "MongoDB", "LiveStore.latest (current app)", True, stats))
            stats = timed(lambda: find_one_latest(db, ids, now))
            rows.append(result_row(size, name, "MongoDB", "find_one per car park (app, 4 to 8 Nov)", True, stats))
            params = {"ids": list(ids), "now": now}
            plans[name] = {variant: pg_plan(conn, a04.SQL[variant], params) for variant in a04.SQL}
            plans[name]["mongo"] = mongo_plan_summary(db, "availability_readings", a04.mongo_pipeline(ids, now), True)
    client.close()
    write_csv("B-08-latest", rows)
    write_json(f"plans/B-08-{size}", plans)
    for r in rows:
        print(r["case"], "|", r["database"], "|", r["variant"], "| index", r["index"], "| p50", r["p50_ms"], "| p95", r["p95_ms"], "| timeout", r["timeout"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", required=True)
    run(parser.parse_args().size)
