"""B-12: storage built for time-series data, in both databases.

PostgreSQL: no time index, a B-tree on ts, and a BRIN index on ts. The readings are stored
in time order, as live polling writes them, which is the layout BRIN depends on.
MongoDB: the normal collection without and with a timestamp index, and a native time-series
collection (MongoDB's built-in bucketing, with car park and lot type as the metaField).
The query reads every car park over one hour and over one day. Each extra index or
collection is created for the test and removed afterwards.
Run: python -m scripts.bench.b12_timeseries --size 1M
"""
import argparse
import time
from datetime import timedelta

from .common import TIMEOUT_MS, data_end, dataset, mongo, nearest_ids, pg, pg_plan, pg_rows, result_row, timed, write_csv, write_json
from . import config as c

MB = 2 ** 20
SQL = ("SELECT count(*), avg(available::float8 / total) FROM bench.readings "
       "WHERE lot_type = 'C' AND ts >= %s AND ts < %s")
TS_SPEC = {"timeField": "timestamp", "metaField": "meta", "granularity": "hours"}


def windows():
    """The one-hour and one-day windows starting ten days before the data ends."""
    hour = data_end() - timedelta(days=10)
    return [("all car parks, 1 hour", hour, hour + timedelta(hours=1)),
            ("all car parks, 1 day", hour, hour + timedelta(days=1))]


def mongo_range(collection, lot_field, start, end):
    """Count and average free share of car readings in a window."""
    pipeline = [{"$match": {lot_field: "C", "timestamp": {"$gte": start, "$lt": end}}},
                {"$group": {"_id": None, "n": {"$sum": 1}, "avg": {"$avg": {"$divide": ["$available", "$total"]}}}}]
    rows = list(collection.aggregate(pipeline, maxTimeMS=TIMEOUT_MS))
    return (rows[0]["n"], rows[0]["avg"]) if rows else (0, None)


def same(a, b):
    """Whether two (count, average) results agree."""
    return a[0] == b[0] and (a[1] is None and b[1] is None or abs(a[1] - b[1]) < 1e-9)


def postgres(size, rows, plans, build):
    """Time the window queries on the plain table and on the time-series layouts; returns the results."""
    with pg(autocommit=True) as conn:
        def timed_variant(variant):
            """Time each window on the current layout, yielding its result for comparison."""
            for name, start, end in windows():
                result = tuple(pg_rows(conn, SQL, (start, end))[0])
                stats = timed(lambda: pg_rows(conn, SQL, (start, end)))
                rows.append(result_row(size, name, "PostgreSQL", variant, True, stats, rows_matched=result[0]))
                plans[f"PostgreSQL | {variant} | {name}"] = pg_plan(conn, SQL, (start, end))
                yield name, result
        results = dict(timed_variant("no time index (primary key only)"))
        for variant, ddl in (("B-tree on ts", "CREATE INDEX bench_readings_ts_btree ON bench.readings (ts)"),
                             ("BRIN on ts", "CREATE INDEX bench_readings_ts_brin ON bench.readings USING brin (ts)")):
            index = ddl.split()[2]
            t0 = time.perf_counter()
            conn.execute(ddl)
            conn.execute("ANALYZE bench.readings")
            built = time.perf_counter() - t0
            mb = conn.execute("SELECT pg_relation_size(%s)", ("bench." + index,)).fetchone()[0] / MB
            build.append({"size": size, "database": "PostgreSQL", "structure": variant, "build_s": round(built, 2), "mb": round(mb, 3)})
            for name, result in timed_variant(variant):
                if not same(result, results[name]):
                    raise SystemExit(f"{variant} changed the answer for {name}")
            conn.execute(f"DROP INDEX bench.{index}")
    return results


def mongodb(size, rows, plans, build, expected):
    """Time the window queries on the normal collection and on a native time-series collection."""
    from .common import mongo_plan_summary
    from .b06_history import mongo_find
    client, db = mongo()
    readings = db.availability_readings

    def timed_variant(collection, lot_field, variant):
        """Time each window on one collection after checking it matches PostgreSQL."""
        for name, start, end in windows():
            result = mongo_range(collection, lot_field, start, end)
            if not same(result, expected[name]):
                raise SystemExit(f"MongoDB {variant} differs from PostgreSQL for {name}")
            stats = timed(lambda: mongo_range(collection, lot_field, start, end))
            rows.append(result_row(size, name, "MongoDB", variant, True, stats, rows_matched=result[0]))
            pipeline = [{"$match": {lot_field: "C", "timestamp": {"$gte": start, "$lt": end}}},
                        {"$group": {"_id": None, "n": {"$sum": 1}}}]
            plans[f"MongoDB | {variant} | {name}"] = mongo_plan_summary(db, collection.name, pipeline, True)

    timed_variant(readings, "lot_type", "normal collection, no time index")
    t0 = time.perf_counter()
    readings.create_index([("timestamp", 1)], name="bench_ts")
    built = time.perf_counter() - t0
    stats = db.command("collStats", "availability_readings")
    build.append({"size": size, "database": "MongoDB", "structure": "timestamp index on normal collection",
                  "build_s": round(built, 2), "mb": round(stats["indexSizes"]["bench_ts"] / MB, 3)})
    timed_variant(readings, "lot_type", "normal collection + timestamp index")
    readings.drop_index("bench_ts")

    db.drop_collection("readings_ts")
    t0 = time.perf_counter()
    readings.aggregate([{"$project": {"_id": 0, "timestamp": 1, "available": 1, "total": 1,
                                      "meta": {"carpark_id": "$carpark_id", "lot_type": "$lot_type"}}},
                        {"$out": {"db": c.MONGO_DB, "coll": "readings_ts", "timeseries": TS_SPEC}}], allowDiskUse=True)
    db.readings_ts.create_index([("meta.carpark_id", 1), ("timestamp", 1)])
    built = time.perf_counter() - t0
    st = next(db.readings_ts.aggregate([{"$collStats": {"storageStats": {}}}]))["storageStats"]
    if db.readings_ts.count_documents({}) != dataset(size)["readings"]:
        raise SystemExit("time-series copy is incomplete")
    build.append({"size": size, "database": "MongoDB", "structure": "native time-series collection (granularity hours)",
                  "build_s": round(built, 2), "mb": round((st["storageSize"] + st["totalIndexSize"]) / MB, 1),
                  "buckets": st.get("timeseries", {}).get("bucketCount")})
    timed_variant(db.readings_ts, "meta.lot_type", "native time-series collection")

    # Per-car-park history: the time-series collection against the normal collection (the B-06 query).
    ids = nearest_ids(1)
    end = data_end()
    start = end - timedelta(days=30)
    flt = {"meta.carpark_id": {"$in": ids}, "timestamp": {"$gte": start, "$lt": end}}
    ts_find = lambda: list(db.readings_ts.find(flt, {"_id": 0}, max_time_ms=TIMEOUT_MS))
    if len(ts_find()) != len(mongo_find(db, ids, start, end, True)):
        raise SystemExit("time-series history differs from the normal collection")
    rows.append(result_row(size, "1 car park, 30 days history", "MongoDB", "native time-series collection", True, timed(ts_find)))
    rows.append(result_row(size, "1 car park, 30 days history", "MongoDB", "normal collection", True,
                           timed(lambda: mongo_find(db, ids, start, end, True))))
    db.drop_collection("readings_ts")
    client.close()


def run(size):
    """Run the time-series storage comparison for one dataset size and save the results."""
    rows, plans, build = [], {}, []
    expected = postgres(size, rows, plans, build)
    mongodb(size, rows, plans, build, expected)
    write_csv("B-12-timeseries", rows)
    write_csv("B-12-structures", build)
    write_json(f"plans/B-12-{size}", plans)
    for r in rows:
        print(r["case"], "|", r["database"], "|", r["variant"], "| p50", r["p50_ms"], "| p95", r["p95_ms"])
    for b in build:
        print(b)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", required=True)
    run(parser.parse_args().size)
