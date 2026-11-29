"""Read-only evidence for NFR-04: actual dataset size, coverage and query utility.

Run only after the MongoDB volume has been preserved and its legacy TTL risk reviewed.
This script does not call LiveStore.initialize(), create indexes or modify either DB.
"""
import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from app.domain import SG, distance_m, estimate_cost
from app.history import WINDOWS, bounds
from app.store import DESTINATIONS, LiveStore


def coverage_pipeline(start, end):
    """One bounded pass per window; return compact per-day and per-ID evidence."""
    return [
        {"$match": {"lot_type": "C", "timestamp": {"$gte": start, "$lt": end}}},
        {"$facet": {
            "span": [{"$group": {"_id": None, "readings": {"$sum": 1},
                                  "oldest": {"$min": "$timestamp"},
                                  "newest": {"$max": "$timestamp"}}}],
            "local_days": [{"$group": {"_id": {"$dateTrunc": {
                "date": "$timestamp", "unit": "day", "timezone": "Asia/Singapore"}},
                "readings": {"$sum": 1}}}, {"$sort": {"_id": 1}}],
            "carparks": [{"$group": {"_id": "$carpark_id", "readings": {"$sum": 1}}}],
        }},
    ]


def window_report(facet, start, end, reference_ids):
    """Coverage for one history window: span, car parks, readings and missing Singapore dates."""
    span = facet["span"][0] if facet["span"] else {}
    ids = {row["_id"] for row in facet["carparks"] if isinstance(row["_id"], str)}
    invalid_id_readings = sum(row["readings"] for row in facet["carparks"]
                              if not isinstance(row["_id"], str))
    observed = {row["_id"].astimezone(SG).date() for row in facet["local_days"]}
    first_day = start.astimezone(SG).date()
    last_day = (end - timedelta(microseconds=1)).astimezone(SG).date()
    touched = {first_day + timedelta(days=n) for n in range((last_day - first_day).days + 1)}
    missing = sorted(touched - observed)
    return {
        "start_utc": start.isoformat(), "end_utc_exclusive": end.isoformat(),
        "car_lot_readings": span.get("readings", 0),
        "oldest": span.get("oldest"), "newest": span.get("newest"),
        "distinct_carpark_ids": len(ids),
        "readings_without_string_carpark_id": invalid_id_readings,
        "ids_matching_postgresql": len(ids & reference_ids),
        "ids_missing_from_postgresql": len(ids - reference_ids),
        "postgresql_carparks_without_readings": len(reference_ids - ids),
        "local_dates_touched": len(touched),
        "local_dates_with_any_reading": len(observed),
        "local_dates_without_reading": len(missing),
        "missing_local_dates_sample": [day.isoformat() for day in missing[:10]],
    }, ids


def postgres_inventory(store):
    """Counts of car parks, operators, categories and tariffs, and how many car parks link to each."""
    with store.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        counts = conn.execute("""SELECT
            (SELECT count(*) FROM carpark), (SELECT count(*) FROM operator),
            (SELECT count(*) FROM vehicle_category), (SELECT count(*) FROM rate_schedule)""").fetchone()
        linked = conn.execute("""SELECT count(o.id), count(r.id),
            count(*) FILTER (WHERE r.metadata->>'verified' = 'true')
            FROM carpark c LEFT JOIN operator o ON o.id=c.operator_id
            LEFT JOIN carpark_tariff t ON t.carpark_id=c.id AND t.vehicle_category_id='C'
            LEFT JOIN rate_schedule r ON r.id=t.rate_id""").fetchone()
        ids = {row[0] for row in conn.execute("SELECT id FROM carpark")}
    return {"carparks": counts[0], "operators": counts[1],
            "vehicle_categories": counts[2], "rate_schedules": counts[3],
            "carparks_with_operator": linked[0], "carparks_with_rate": linked[1],
            "carparks_with_verified_rate": linked[2]}, ids


def mongo_inventory(store, now, reference_ids, max_time_ms):
    """Size, indexes and per-window coverage of the readings collection."""
    collection = store.collection
    if "availability_readings" not in store.db.list_collection_names(filter={"name": "availability_readings"}):
        return {"collection_exists": False, "document_count": 0, "windows": {}}, {days: set() for days in WINDOWS}
    stats = store.db.command("collStats", "availability_readings")
    indexes = [{"name": index["name"], "keys": dict(index["key"]),
                "expire_after_seconds": index.get("expireAfterSeconds")}
               for index in collection.list_indexes()]
    overall = list(collection.aggregate([
        {"$match": {"timestamp": {"$type": "date"}}},
        {"$group": {"_id": None, "dated_readings": {"$sum": 1},
                    "oldest": {"$min": "$timestamp"}, "newest": {"$max": "$timestamp"}}}],
        maxTimeMS=max_time_ms))
    windows, ids_by_window = {}, {}
    for days in WINDOWS:
        start, end = bounds(now, days)
        facet = next(collection.aggregate(coverage_pipeline(start, end),
                                          maxTimeMS=max_time_ms, allowDiskUse=True))
        windows[str(days)], ids_by_window[days] = window_report(facet, start, end, reference_ids)
    return {"collection_exists": True, "document_count": stats.get("count"),
            "documents_with_date_timestamp": overall[0]["dated_readings"] if overall else 0,
            "documents_without_date_timestamp": max(
                0, stats.get("count", 0) - (overall[0]["dated_readings"] if overall else 0)),
            "average_document_bytes": stats.get("avgObjSize"),
            "logical_data_bytes": stats.get("size"),
            "storage_bytes": stats.get("storageSize"),
            "total_index_bytes": stats.get("totalIndexSize"),
            "oldest": overall[0].get("oldest") if overall else None,
            "newest": overall[0].get("newest") if overall else None,
            "indexes": indexes,
            "ttl_index_active": any(row["expire_after_seconds"] is not None for row in indexes),
            "windows": windows}, ids_by_window


def destination_coverage(parks, ids_30_days):
    """For each preset destination, car parks within 1.5 km and how many have 30 days of readings."""
    result = []
    for place in DESTINATIONS:
        nearby = [park for park in parks if distance_m(place["lat"], place["lon"],
                 park["lat"], park["lon"]) <= 1500]
        result.append({"destination": place["name"], "radius_m": 1500,
                       "carparks_with_joined_rate": len(nearby),
                       "carparks_with_30_day_readings": sum(park["id"] in ids_30_days for park in nearby)})
    return result


def sample_day_pipeline(ids, start, end):
    """MongoDB pipeline counting the Singapore dates each car park has readings on."""
    return [
        {"$match": {"carpark_id": {"$in": sorted(ids)}, "lot_type": "C",
                    "timestamp": {"$gte": start, "$lt": end}}},
        {"$group": {"_id": {"carpark_id": "$carpark_id", "local_day": {"$dateTrunc": {
            "date": "$timestamp", "unit": "day", "timezone": "Asia/Singapore"}}}}},
        {"$group": {"_id": "$_id.carpark_id", "observed_days": {"$sum": 1}}},
    ]


def sample_carpark_coverage(store, parks, now, max_time_ms):
    """Observed dates per window for the 20 car parks nearest the first destination."""
    target = DESTINATIONS[0]
    nearby = sorted((park for park in parks if distance_m(target["lat"], target["lon"],
                     park["lat"], park["lon"]) <= 1500),
                    key=lambda park: (distance_m(target["lat"], target["lon"],
                                                 park["lat"], park["lon"]), park["id"]))[:20]
    ids = [park["id"] for park in nearby]
    result = {"destination": target["name"], "radius_m": 1500,
              "selected_reference_ids": ids, "windows": {}}
    for days in WINDOWS:
        start, end = bounds(now, days)
        rows = list(store.collection.aggregate(sample_day_pipeline(ids, start, end),
                                               maxTimeMS=max_time_ms)) if ids else []
        counts = {row["_id"]: row["observed_days"] for row in rows}
        values = [counts.get(ident, 0) for ident in ids]
        result["windows"][str(days)] = {
            "ids_with_readings": sum(value > 0 for value in values),
            "minimum_observed_days_per_id": min(values) if values else None,
            "median_observed_days_per_id": median(values) if values else None,
            "maximum_observed_days_per_id": max(values) if values else None,
        }
    return result


def query_demonstration(store, parks, ids_30_days, now):
    """Run one real forecast query near the first destination and report its result."""
    target = DESTINATIONS[0]
    nearby = sorted((park for park in parks if park["id"] in ids_30_days
                     and distance_m(target["lat"], target["lon"], park["lat"], park["lon"]) <= 1500),
                    key=lambda park: (distance_m(target["lat"], target["lon"],
                                                 park["lat"], park["lon"]), park["id"]))[:20]
    if not nearby:
        return {"status": "no matching carpark with 30-day readings within 1.5 km of Tiong Bahru Market"}
    ids = {park["id"] for park in nearby}
    arrival = (now + timedelta(hours=1)).astimezone(SG)
    start, end = bounds(now, 30)
    latest = store.latest(ids, end)
    forecasts = store.forecast_summary(ids, arrival, start, end)
    chart = store.history_profile(nearby[0]["id"], arrival.weekday(), start, end)
    cost = estimate_cost(nearby[0]["rate"], arrival, 120)
    return {"status": "executed", "requested_ids": len(ids),
            "latest_readings_returned": len(latest),
            "forecast_summaries_returned": len(forecasts),
            "forecast_ids_with_at_least_two_sample_days": sum(
                row["sample_days"] >= 2 for row in forecasts.values()),
            "chart_carpark_id": nearby[0]["id"],
            "chart_hours_with_observations": sum(
                point["available_percent"] is not None for point in chart),
            "cost_estimate_available": cost["amount"] is not None,
            "cost_tariff_verified": cost["verified"]}


def audit(store, now, max_time_ms=120000):
    """The full read-only dataset audit as one report."""
    pg, reference_ids = postgres_inventory(store)
    mongo, ids_by_window = mongo_inventory(store, now, reference_ids, max_time_ms)
    parks = store.carparks()  # The same joined reference/rate path used by search.
    report = {"requirement": "NFR-04", "measured_at_utc": now,
              "mode": "live databases; read-only audit", "postgresql": pg,
              "mongodb": mongo,
              "destination_coverage": destination_coverage(parks, ids_by_window[30]),
              "sample_carpark_day_coverage": sample_carpark_coverage(store, parks, now, max_time_ms)}
    try:
        report["query_demonstration"] = query_demonstration(store, parks, ids_by_window[30], now)
    except Exception as exc:
        report["query_demonstration"] = {"status": "failed", "error": type(exc).__name__ + ": " + str(exc)}
    report["assessment"] = {
        "status": "REVIEW REQUIRED",
        "reason": "INF2003 specifies no minimum record count; assess distribution, coverage and useful query outputs, not count alone.",
        "flags": (["MongoDB availability collection is absent"]
                  if not mongo.get("collection_exists") else []) +
                 (["Some availability documents lack a BSON date timestamp"]
                  if mongo.get("documents_without_date_timestamp", 0) else []) +
                 (["Some car-lot readings lack a string carpark ID"]
                  if any(row["readings_without_string_carpark_id"]
                         for row in mongo.get("windows", {}).values()) else []) +
                 (["Active MongoDB TTL index: historical retention may change during measurement"]
                  if mongo.get("ttl_index_active") else []) +
                 (["No matching PostgreSQL/MongoDB carparks in the 30-day window"]
                  if not ids_by_window[30] & reference_ids else []) +
                 (["At least one 365-day window date has no car-lot readings"]
                  if mongo.get("windows", {}).get("365", {}).get("local_dates_without_reading", 0) else []),
    }
    report["measurement_completed_at_utc"] = datetime.now(timezone.utc)
    report["measurement_note"] = "Ingestion may continue during this audit; counts are not an atomic snapshot."
    return report


def main():
    """Run the audit against the live databases and print or save the report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional JSON report path")
    parser.add_argument("--max-time-ms", type=int, default=120000)
    args = parser.parse_args()
    if args.max_time_ms < 1000:
        parser.error("--max-time-ms must be at least 1000")
    store = LiveStore()
    try:
        report = audit(store, datetime.now(timezone.utc), args.max_time_ms)
        payload = json.dumps(report, default=str, indent=2) + "\n"
        if args.output:
            args.output.write_text(payload, encoding="utf-8")
        else:
            print(payload, end="")
    finally:
        store.close()


if __name__ == "__main__":
    main()
