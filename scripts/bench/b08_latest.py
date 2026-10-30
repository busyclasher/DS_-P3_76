"""B-08: latest reading per car park, three SQL versions against the application's MongoDB pipeline.

Run: python -m scripts.bench.b08_latest --size 1M
"""
import argparse
from datetime import datetime, timezone

from .common import (TIMEOUT_MS, data_end, dataset, mongo, mongo_hint, mongo_plan_summary, nearest_ids, pg, pg_plan,
                     pg_rows, result_row, timed, write_csv, write_json)
from . import a04_latest as a04


def mongo_latest(db, ids, now, indexed):
    rows = db.availability_readings.aggregate(a04.mongo_pipeline(ids, now), maxTimeMS=TIMEOUT_MS, **mongo_hint(indexed))
    return {r["_id"]: (r["row"]["timestamp"], r["row"]["available"], r["row"]["total"]) for r in rows}


def sql_latest(conn, variant, ids, now, indexed=True):
    rows = pg_rows(conn, a04.SQL[variant], {"ids": list(ids), "now": now}, indexed)
    return {r[0]: (r[1], r[2], r[3]) for r in rows}


def run(size):
    client, db = mongo()
    now = data_end()
    largest = min(70, dataset(size)["carparks"])
    cases = [(f"20 car parks", 20, True), (f"{largest} car parks", largest, False)]
    rows, plans = [], {}
    with pg() as conn:
        for name, n, unindexed in cases:
            ids = nearest_ids(n)
            reference = mongo_latest(db, ids, now, True)
            for variant in a04.SQL:
                if sql_latest(conn, variant, ids, now) != reference:
                    raise SystemExit(f"{name}: {variant} differs from MongoDB")
            for indexed in ((True, False) if unindexed else (True,)):
                for variant in a04.SQL:
                    stats = timed(lambda: sql_latest(conn, variant, ids, now, indexed))
                    rows.append(result_row(size, name, "PostgreSQL", variant, indexed, stats))
                stats = timed(lambda: mongo_latest(db, ids, now, indexed))
                rows.append(result_row(size, name, "MongoDB", "$sort + $group $first", indexed, stats))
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
