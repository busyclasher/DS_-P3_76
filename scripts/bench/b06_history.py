"""B-06: history retrieval, PostgreSQL SELECT against MongoDB find, with and without an index.

Run: python -m scripts.bench.b06_history --size 1M
"""
import argparse

from .common import (TIMEOUT_MS, mongo, mongo_hint, nearest_ids, pg, pg_plan, pg_rows, result_row,
                     timed, window, write_csv, write_json)

SQL = ("SELECT carpark_id, ts, available, total FROM bench.readings "
       "WHERE carpark_id = ANY(%s) AND lot_type = 'C' AND ts >= %s AND ts < %s")
PROJECTION = {"_id": 0, "carpark_id": 1, "timestamp": 1, "available": 1, "total": 1}
# (name, car parks, days, also run with the index forced off)
CASES = [("1 car park, 30 days", 1, 30, True), ("1 car park, 365 days", 1, 365, False),
         ("20 car parks, 30 days", 20, 30, False)]


def mongo_filter(ids, start, end):
    """MongoDB filter for the car parks' readings in the window."""
    return {"carpark_id": {"$in": sorted(ids)}, "lot_type": "C", "timestamp": {"$gte": start, "$lt": end}}


def mongo_find(db, ids, start, end, indexed):
    """Fetch the readings, forcing a collection scan when indexed is False."""
    cursor = db.availability_readings.find(mongo_filter(ids, start, end), PROJECTION, max_time_ms=TIMEOUT_MS)
    if not indexed:
        cursor = cursor.hint([("$natural", 1)])
    return list(cursor)


def mongo_find_plan(db, ids, start, end, indexed):
    """Stage names and documents examined for the find, from explain."""
    command = {"find": "availability_readings", "filter": mongo_filter(ids, start, end), "projection": PROJECTION,
               **mongo_hint(indexed)}
    stats = db.command("explain", command, verbosity="executionStats", maxTimeMS=TIMEOUT_MS)["executionStats"]
    stage = stats["executionStages"]
    names = []
    while stage:
        names.append(stage["stage"])
        stage = stage.get("inputStage")
    return {"stages": names, "docs_examined": stats["totalDocsExamined"], "keys_examined": stats["totalKeysExamined"]}


def run(size):
    """Time every history case on both engines, with and without the index, after a parity check."""
    client, db = mongo()
    rows, plans = [], {}
    with pg() as conn:
        for name, n, days, unindexed in CASES:
            ids = nearest_ids(n)
            start, end = window(days)
            params = (ids, start, end)
            pg_result = pg_rows(conn, SQL, params)
            mongo_result = mongo_find(db, ids, start, end, True)
            if len(pg_result) != len(mongo_result) or sum(r[2] for r in pg_result) != sum(d["available"] for d in mongo_result):
                raise SystemExit(f"{name}: PostgreSQL and MongoDB returned different readings")
            for indexed in ((True, False) if unindexed else (True,)):
                pg_stats = timed(lambda: pg_rows(conn, SQL, params, indexed))
                mongo_stats = timed(lambda: mongo_find(db, ids, start, end, indexed))
                plan_pg = pg_plan(conn, SQL, params, indexed) if not pg_stats.get("timeout") else ["timeout"]
                plan_mongo = mongo_find_plan(db, ids, start, end, indexed) if not mongo_stats.get("timeout") else {"stages": ["timeout"]}
                rows.append(result_row(size, name, "PostgreSQL", "SELECT", indexed, pg_stats, rows_returned=len(pg_result),
                                       plan=plan_pg[0].split("  (")[0].strip()))
                rows.append(result_row(size, name, "MongoDB", "find", indexed, mongo_stats, rows_returned=len(mongo_result),
                                       plan=" > ".join(plan_mongo["stages"])))
                plans[f"{name} | index {'yes' if indexed else 'off'}"] = {"postgres": plan_pg, "mongo": plan_mongo}
    client.close()
    write_csv("B-06-history", rows)
    write_json(f"plans/B-06-{size}", plans)
    for r in rows:
        print(r["case"], "|", r["database"], "| index", r["index"], "| p50", r["p50_ms"], "ms | p95", r["p95_ms"], "ms |", r["plan"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", required=True)
    run(parser.parse_args().size)
