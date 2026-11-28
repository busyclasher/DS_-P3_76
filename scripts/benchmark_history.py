"""Read-only comparison of raw, hourly, final and stored-summary history queries.

Run only against a preserved test copy or a live database after the TTL migration.
The script never creates indexes, deletes documents or calls LiveStore.initialize().
"""
import argparse
import json
import math
import time
import tracemalloc
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import urlopen

from bson import BSON

from app.domain import SG, distance_m
from app.history import (WINDOWS, bounds, forecast_pipeline, forecast_summary,
                         history_profile, hourly_pipeline, profile_from_hourly,
                         profile_pipeline, profile_points, summary_forecast_pipeline,
                         summary_from_hourly, summary_profile_pipeline)
from app.store import DESTINATIONS, LiveStore


def percentile(values, fraction):
    """Nearest-rank percentile of the values."""
    return sorted(values)[math.ceil(len(values) * fraction) - 1]


def shape(values):
    """Median and 95th percentile, in milliseconds."""
    return {"p50_ms": round(percentile(values, .5), 2),
            "p95_ms": round(percentile(values, .95), 2)}


def raw_query(ids, start, end):
    """MongoDB filter for valid car readings of these car parks in the window."""
    return {"carpark_id": {"$in": sorted(ids)}, "lot_type": "C",
            "timestamp": {"$gte": start, "$lt": end},
            "total": {"$gt": 0}, "available": {"$gte": 0}}


def rows_with_size(cursor, stats):
    """Yield the cursor's rows while counting them and their BSON size."""
    for row in cursor:
        stats["rows"] += 1
        stats["bytes"] += len(BSON.encode(row))
        yield row


def run_candidate(store, strategy, task, ids, arrival, weekday, start, end):
    """Compute the forecast or chart with one strategy; returns the value, time and transfer size."""
    stats = {"rows": 0, "bytes": 0}
    t0 = time.perf_counter()
    if strategy == "raw":
        cursor = store.collection.find(raw_query(ids, start, end),
                                       {"carpark_id": 1, "lot_type": 1, "timestamp": 1,
                                        "available": 1, "total": 1})
        readings = rows_with_size(cursor, stats)
        value = (forecast_summary(readings, ids, arrival, start, end) if task == "forecast"
                 else history_profile(readings, next(iter(ids)), weekday, start, end))
    elif strategy == "summary":
        # The path the application now uses: averages over the stored hourly summaries.
        pipeline = (summary_forecast_pipeline(ids, arrival, start, end) if task == "forecast"
                    else summary_profile_pipeline(next(iter(ids)), weekday, start, end))
        rows = list(rows_with_size(store.summaries.aggregate(pipeline, maxTimeMS=60000), stats))
        value = ({row["_id"]: {"fraction": row["fraction"], "sample_days": row["sample_days"]} for row in rows}
                 if task == "forecast" else profile_points(rows))
    else:
        if strategy == "hourly":
            pipeline = hourly_pipeline(ids, start, end)
        elif task == "forecast":
            pipeline = forecast_pipeline(ids, arrival, start, end)
        else:
            pipeline = profile_pipeline(next(iter(ids)), weekday, start, end)
        rows = list(rows_with_size(store.collection.aggregate(pipeline, maxTimeMS=60000), stats))
        if strategy == "hourly":
            value = (summary_from_hourly(rows, arrival) if task == "forecast"
                     else profile_from_hourly(rows, weekday))
        elif task == "forecast":
            value = {row["_id"]: {"fraction": row["fraction"],
                                  "sample_days": row["sample_days"]} for row in rows}
        else:
            value = profile_points(rows)
    return value, stats, (time.perf_counter() - t0) * 1000


def same(left, right, task):
    """Whether two strategies produced the same forecast or chart."""
    if task == "chart":
        return all(a["sample_days"] == b["sample_days"] and
                   a["available_percent"] == b["available_percent"]
                   for a, b in zip(left, right))
    return left.keys() == right.keys() and all(
        left[key]["sample_days"] == right[key]["sample_days"] and
        abs(left[key]["fraction"] - right[key]["fraction"]) < 1e-9 for key in left)


def explain(store, strategy, task, ids, arrival, weekday, start, end):
    """The query plan summary for one strategy."""
    if strategy == "raw":
        command = {"find": "availability_readings", "filter": raw_query(ids, start, end),
                   "projection": {"carpark_id": 1, "lot_type": 1, "timestamp": 1,
                                  "available": 1, "total": 1}}
    elif strategy == "summary":
        pipeline = (summary_forecast_pipeline(ids, arrival, start, end) if task == "forecast"
                    else summary_profile_pipeline(next(iter(ids)), weekday, start, end))
        command = {"aggregate": "hourly_summaries", "pipeline": pipeline, "cursor": {}}
    else:
        pipeline = (hourly_pipeline(ids, start, end) if strategy == "hourly" else
                    forecast_pipeline(ids, arrival, start, end) if task == "forecast" else
                    profile_pipeline(next(iter(ids)), weekday, start, end))
        command = {"aggregate": "availability_readings", "pipeline": pipeline, "cursor": {}}
    result = store.db.command("explain", command, verbosity="executionStats")
    stages = result.get("stages", [])
    cursor = next((stage["$cursor"] for stage in stages if "$cursor" in stage), result)
    stats = cursor.get("executionStats", {})
    planner = cursor.get("queryPlanner", {})
    return {"index_plan": planner.get("winningPlan"),
            "keys_examined": stats.get("totalKeysExamined"),
            "docs_examined": stats.get("totalDocsExamined"),
            "n_returned": stats.get("nReturned"),
            "execution_ms": stats.get("executionTimeMillis"),
            "used_disk": any(stage.get("$group", {}).get("usedDisk", False) for stage in stages)}


def benchmark_case(store, task, ids, arrival, weekday, start, end, warmups, runs):
    """Check every strategy matches raw, then time them in rotating order."""
    strategies = ("raw", "hourly", "final", "summary")
    reference = run_candidate(store, "raw", task, ids, arrival, weekday, start, end)[0]
    for strategy in strategies[1:]:
        value = run_candidate(store, strategy, task, ids, arrival, weekday, start, end)[0]
        if not same(reference, value, task):
            raise AssertionError(f"{task}: {strategy} differs from raw result")
    for i in range(warmups):
        for strategy in strategies[i % len(strategies):] + strategies[:i % len(strategies)]:
            run_candidate(store, strategy, task, ids, arrival, weekday, start, end)
    times = {strategy: [] for strategy in strategies}
    transfers = {}
    for i in range(runs):
        for strategy in strategies[i % len(strategies):] + strategies[:i % len(strategies)]:
            _, stats, ms = run_candidate(store, strategy, task, ids, arrival, weekday, start, end)
            times[strategy].append(ms)
            transfers[strategy] = stats
    output = {}
    for strategy in strategies:
        tracemalloc.start()
        run_candidate(store, strategy, task, ids, arrival, weekday, start, end)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        output[strategy] = {**shape(times[strategy]), **transfers[strategy],
                            "python_peak_bytes_separate_run": peak,
                            "explain": explain(store, strategy, task, ids, arrival, weekday, start, end)}
    return output


def api_benchmark(base, ident, days, warmups, runs):
    """Time the search and chart endpoints of a running API."""
    arrival = (datetime.now(SG) + timedelta(hours=1)).isoformat()
    paths = {
        "search": "/api/search?" + urlencode({"destination": "Tiong Bahru Market", "arrival": arrival,
                                                  "history_days": days}),
        "chart": f"/api/carparks/{ident}/history?" + urlencode({"weekday": datetime.now(SG).weekday(),
                                                                  "history_days": days}),
    }
    output = {}
    for name, path in paths.items():
        samples, result_count = [], None
        for i in range(warmups + runs):
            t0 = time.perf_counter()
            with urlopen(base.rstrip("/") + path, timeout=60) as response:
                data = json.load(response)
            elapsed = (time.perf_counter() - t0) * 1000
            if i >= warmups:
                samples.append(elapsed)
            if name == "search":
                result_count = len(data["results"])
        output[name] = {**shape(samples), "search_results": result_count}
    return output


def main():
    """Compare the four history strategies over every window and print the results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--warmups", type=int, default=5)
    parser.add_argument("--api-base", help="Optional live API URL for end-to-end latency")
    args = parser.parse_args()
    if args.runs < 30 or args.warmups < 5:
        parser.error("Use at least 30 timed runs and five warmups")
    store = LiveStore()
    try:
        indexes = [dict(index) for index in store.collection.list_indexes()]
        parks = store.carparks()
        target = DESTINATIONS[0]
        parks.sort(key=lambda p: distance_m(target["lat"], target["lon"], p["lat"], p["lon"]))
        ids = [p["id"] for p in parks[:70]]
        if len(ids) < 70:
            raise RuntimeError("At least 70 reference carparks are required")
        # Summaries are selected by hour start, so hour-aligned windows give raw and summary
        # strategies exactly the same readings and the parity check can be exact.
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        arrival = (now + timedelta(hours=1)).astimezone(SG)
        samples = list(store.collection.find({}, limit=100))
        collection_stats = store.db.command("collStats", "availability_readings")
        span_rows = list(store.collection.aggregate([
            {"$group": {"_id": None, "oldest": {"$min": "$timestamp"},
                        "newest": {"$max": "$timestamp"}, "carparks": {"$addToSet": "$carpark_id"}}},
            {"$project": {"oldest": 1, "newest": 1,
                           "distinct_carparks": {"$size": "$carparks"}}},
        ], allowDiskUse=True))
        inventory = {"document_count": store.collection.count_documents({}),
                     "indexes": indexes, "sample_bson_bytes": [len(BSON.encode(row)) for row in samples],
                     "sample_ids": len(ids), "observed_windows": {},
                     "average_document_bytes": collection_stats.get("avgObjSize"),
                     "data_bytes": collection_stats.get("size"),
                     "storage_bytes": collection_stats.get("storageSize"),
                     "index_bytes": collection_stats.get("totalIndexSize"),
                     "observed_span": span_rows[0] if span_rows else None,
                     "invalid_count": store.collection.count_documents({"$or": [
                         {"total": {"$lte": 0}}, {"available": {"$lt": 0}},
                         {"$expr": {"$gt": ["$available", "$total"]}}
                     ]})}
        results = {}
        for days in WINDOWS:
            start, end = bounds(now, days)
            inventory["observed_windows"][days] = store.collection.count_documents(
                {"lot_type": "C", "timestamp": {"$gte": start, "$lt": end}})
            covered_days = list(store.collection.aggregate([
                {"$match": {"carpark_id": ids[0], "lot_type": "C",
                            "timestamp": {"$gte": start, "$lt": end}}},
                {"$group": {"_id": {"$dateTrunc": {"date": "$timestamp", "unit": "day",
                                                  "timezone": "Asia/Singapore"}}}},
                {"$count": "days"},
            ], maxTimeMS=60000))
            inventory.setdefault("sample_carpark_covered_days", {})[days] = (
                covered_days[0]["days"] if covered_days else 0)
            results[days] = {"forecast": {},
                             "chart": benchmark_case(store, "chart", {ids[0]}, arrival,
                                                     arrival.weekday(), start, end, args.warmups, args.runs)}
            for size in (1, 20, 70):
                results[days]["forecast"][size] = benchmark_case(
                    store, "forecast", set(ids[:size]), arrival, arrival.weekday(),
                    start, end, args.warmups, args.runs)
        if args.api_base:
            results["api"] = {days: api_benchmark(args.api_base, ids[0], days,
                                                   args.warmups, args.runs) for days in WINDOWS}
        print(json.dumps({"inventory": inventory, "results": results}, default=str, indent=2))
    finally:
        store.close()


if __name__ == "__main__":
    main()
