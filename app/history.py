"""
app/history.py - Bounded history calculations and optimized MongoDB aggregation pipelines.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from .domain import SG, parse_time

WINDOWS = (7, 30, 90, 365)
SUMMARY_COLLECTION = "hourly_summaries"
MOTORCYCLE_SUMMARY_COLLECTION = "hourly_summaries_motorcycle"
SUMMARY_COLLECTIONS = {"C": SUMMARY_COLLECTION, "M": MOTORCYCLE_SUMMARY_COLLECTION}


def bounds(end: Any, days: int) -> tuple[datetime, datetime]:
    """Calculates UTC start and end bounds for the given number of history days."""
    if days not in WINDOWS:
        raise ValueError("Unsupported history window")
    end_dt = parse_time(end).astimezone(timezone.utc)
    start_dt = end_dt - timedelta(days=days)
    return start_dt, end_dt


def hour_start(stamp: Any) -> datetime:
    """Rounds a timestamp down to the Singapore hour start."""
    when = parse_time(stamp)
    return when.replace(minute=0, second=0, microsecond=0)


def summary_build_pipeline(
    ids: set[str],
    start: datetime,
    end: datetime,
    collection_name: str = SUMMARY_COLLECTION,
    vehicle: str = "C",
) -> List[Dict[str, Any]]:
    """Builds an aggregation pipeline to recompute hourly summaries and merge them."""
    return [
        {
            "$match": {
                "carpark_id": {"$in": sorted(ids)},
                "lot_type": vehicle,
                "timestamp": {"$gte": start, "$lt": end},
                "total": {"$gt": 0},
                "available": {"$gte": 0},
            }
        },
        {"$match": {"$expr": {"$lte": ["$available", "$total"]}}},
        {
            "$group": {
                "_id": {
                    "carpark_id": "$carpark_id",
                    "hour_start": {
                        "$dateTrunc": {
                            "date": "$timestamp",
                            "unit": "hour",
                            "timezone": "Asia/Singapore",
                        }
                    },
                },
                "day": {
                    "$first": {
                        "$dateTrunc": {
                            "date": "$timestamp",
                            "unit": "day",
                            "timezone": "Asia/Singapore",
                        }
                    }
                },
                "weekday": {
                    "$first": {
                        "$isoDayOfWeek": {
                            "date": "$timestamp",
                            "timezone": "Asia/Singapore",
                        }
                    }
                },
                "hour": {
                    "$first": {
                        "$hour": {
                            "date": "$timestamp",
                            "timezone": "Asia/Singapore",
                        }
                    }
                },
                "fraction": {"$avg": {"$divide": ["$available", "$total"]}},
                "readings": {"$sum": 1},
            }
        },
        {
            "$project": {
                "_id": 0,
                "carpark_id": "$_id.carpark_id",
                "hour_start": "$_id.hour_start",
                "day": 1,
                "weekday": 1,
                "hour": 1,
                "fraction": 1,
                "readings": 1,
            }
        },
        {
            "$merge": {
                "into": collection_name,
                "on": ["carpark_id", "hour_start"],
                "whenMatched": "replace",
                "whenNotMatched": "insert",
            }
        },
    ]


def summary_forecast_pipeline(
    ids: set[str], arrival: Any, start: datetime, end: datetime
) -> List[Dict[str, Any]]:
    """Indexed pipeline querying hourly summaries for matching weekday and hour."""
    arr = parse_time(arrival)
    return [
        {
            "$match": {
                "carpark_id": {"$in": sorted(ids)},
                "weekday": arr.isoweekday(),
                "hour": arr.hour,
                "hour_start": {"$gte": start, "$lt": end},
            }
        },
        {
            "$group": {
                "_id": "$carpark_id",
                "fraction": {"$avg": "$fraction"},
                "sample_days": {"$sum": 1},
            }
        },
    ]


def summary_profile_pipeline(
    ident: str, weekday: int, start: datetime, end: datetime
) -> List[Dict[str, Any]]:
    """Indexed pipeline generating a 24-hour profile from hourly summaries."""
    iso_weekday = weekday + 1
    return [
        {
            "$match": {
                "carpark_id": ident,
                "weekday": iso_weekday,
                "hour_start": {"$gte": start, "$lt": end},
            }
        },
        {
            "$group": {
                "_id": "$hour",
                "fraction": {"$avg": "$fraction"},
                "sample_days": {"$sum": 1},
                "readings": {"$sum": "$readings"},
            }
        },
        {"$sort": {"_id": 1}},
    ]


def profile_points(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Converts MongoDB profile rows into a contiguous 24-hour list."""
    by_hour = {r["_id"]: r for r in rows}
    points = []
    for h in range(24):
        r = by_hour.get(h)
        if r and r.get("fraction") is not None:
            points.append({
                "hour": h,
                "available_percent": round(100 * r["fraction"], 1),
                "sample_days": r.get("sample_days", 0),
            })
        else:
            points.append({"hour": h, "available_percent": None, "sample_days": 0})
    return points


def forecast_pipeline(ids: set[str], arrival: Any, start: datetime, end: datetime) -> List[Dict[str, Any]]:
    """Raw readings fallback pipeline for forecast calculation."""
    arr = parse_time(arrival)
    return [
        {
            "$match": {
                "carpark_id": {"$in": sorted(ids)},
                "lot_type": "C",
                "timestamp": {"$gte": start, "$lt": end},
                "total": {"$gt": 0},
                "available": {"$gte": 0},
            }
        },
        {"$match": {"$expr": {"$lte": ["$available", "$total"]}}},
        # Keep only the arrival's weekday and hour before grouping, so the grouping reads
        # 1/168 of the window instead of every reading in it.
        {
            "$match": {
                "$expr": {
                    "$and": [
                        {"$eq": [{"$isoDayOfWeek": {"date": "$timestamp", "timezone": "Asia/Singapore"}}, arr.isoweekday()]},
                        {"$eq": [{"$hour": {"date": "$timestamp", "timezone": "Asia/Singapore"}}, arr.hour]},
                    ]
                }
            }
        },
        {
            "$group": {
                "_id": {
                    "carpark_id": "$carpark_id",
                    "day": {"$dateTrunc": {"date": "$timestamp", "unit": "day", "timezone": "Asia/Singapore"}},
                },
                "fraction": {"$avg": {"$divide": ["$available", "$total"]}},
            }
        },
        {
            "$group": {
                "_id": "$_id.carpark_id",
                "fraction": {"$avg": "$fraction"},
                "sample_days": {"$sum": 1},
            }
        },
    ]


def profile_pipeline(ident: str, weekday: int, start: datetime, end: datetime) -> List[Dict[str, Any]]:
    """Raw readings pipeline for 24-hour profile calculation."""
    return [
        {
            "$match": {
                "carpark_id": ident,
                "lot_type": "C",
                "timestamp": {"$gte": start, "$lt": end},
                "total": {"$gt": 0},
                "available": {"$gte": 0},
            }
        },
        {"$match": {"$expr": {"$lte": ["$available", "$total"]}}},
        {
            "$group": {
                "_id": {
                    "day": {"$dateTrunc": {"date": "$timestamp", "unit": "day", "timezone": "Asia/Singapore"}},
                    "hour": {"$hour": {"date": "$timestamp", "timezone": "Asia/Singapore"}},
                    "weekday": {"$isoDayOfWeek": {"date": "$timestamp", "timezone": "Asia/Singapore"}},
                },
                "fraction": {"$avg": {"$divide": ["$available", "$total"]}},
            }
        },
        {"$match": {"_id.weekday": weekday + 1}},
        {
            "$group": {
                "_id": "$_id.hour",
                "fraction": {"$avg": "$fraction"},
                "sample_days": {"$sum": 1},
            }
        },
        {"$sort": {"_id": 1}},
    ]


def hourly_pipeline(ids: set[str], start: datetime, end: datetime) -> List[Dict[str, Any]]:
    """Benchmark raw hourly pipeline."""
    return [
        {
            "$match": {
                "carpark_id": {"$in": sorted(ids)},
                "lot_type": "C",
                "timestamp": {"$gte": start, "$lt": end},
                "total": {"$gt": 0},
                "available": {"$gte": 0},
            }
        },
        {"$match": {"$expr": {"$lte": ["$available", "$total"]}}},
        {
            "$group": {
                "_id": {
                    "carpark_id": "$carpark_id",
                    "day": {"$dateTrunc": {"date": "$timestamp", "unit": "day", "timezone": "Asia/Singapore"}},
                    "hour": {"$hour": {"date": "$timestamp", "timezone": "Asia/Singapore"}},
                },
                "fraction": {"$avg": {"$divide": ["$available", "$total"]}},
            }
        },
    ]


def summary_from_hourly(rows: List[Dict[str, Any]], arrival: Any) -> Dict[str, Any]:
    arr = parse_time(arrival)
    buckets: Dict[str, List[float]] = {}
    for r in rows:
        info = r["_id"]
        day = parse_time(info["day"])
        if day.weekday() == arr.weekday() and info["hour"] == arr.hour:
            cid = info.get("carpark_id", "default")
            buckets.setdefault(cid, []).append(r["fraction"])
    return {
        cid: {"fraction": sum(f) / len(f), "sample_days": len(f)}
        for cid, f in buckets.items()
    }


def profile_from_hourly(rows: List[Dict[str, Any]], weekday: int) -> List[Dict[str, Any]]:
    by_hour: Dict[int, List[float]] = {h: [] for h in range(24)}
    for r in rows:
        info = r["_id"]
        day = parse_time(info["day"])
        if day.weekday() == weekday:
            by_hour[info["hour"]].append(r["fraction"])
    points = []
    for h in range(24):
        f = by_hour[h]
        if f:
            points.append({
                "hour": h,
                "available_percent": round(100 * sum(f) / len(f), 1),
                "sample_days": len(f),
            })
        else:
            points.append({"hour": h, "available_percent": None, "sample_days": 0})
    return points


def forecast_summary(
    readings: Any, ids: set[str], arrival: Any, start: Any, end: Any, vehicle: str = "C"
) -> Dict[str, Any]:
    """Computes equal-day-weighted forecast summaries from in-memory readings."""
    arr = parse_time(arrival)
    start_t, end_t = parse_time(start), parse_time(end)
    buckets: Dict[str, Dict[str, List[float]]] = {ident: {} for ident in ids}
    for r in readings:
        if r.get("carpark_id") not in buckets or r.get("lot_type", "C") != vehicle:
            continue
        t = parse_time(r["timestamp"])
        if not (start_t <= t < end_t):
            continue
        if not (isinstance(r.get("total"), (int, float)) and r["total"] > 0 and 0 <= r.get("available", -1) <= r["total"]):
            continue
        if t.weekday() == arr.weekday() and t.hour == arr.hour:
            buckets[r["carpark_id"]].setdefault(t.date().isoformat(), []).append(r["available"] / r["total"])
    result = {}
    for ident, dates in buckets.items():
        if dates:
            date_means = [sum(vals) / len(vals) for vals in dates.values()]
            result[ident] = {"fraction": sum(date_means) / len(date_means), "sample_days": len(dates)}
    return result


def history_profile(
    readings: Any, ident: str, weekday: int, start: Any, end: Any, vehicle: str = "C"
) -> List[Dict[str, Any]]:
    """Computes equal-day-weighted 24-hour availability profiles from in-memory readings."""
    start_t, end_t = parse_time(start), parse_time(end)
    buckets: Dict[int, Dict[str, List[float]]] = {h: {} for h in range(24)}
    for r in readings:
        if r.get("carpark_id") != ident or r.get("lot_type", "C") != vehicle:
            continue
        t = parse_time(r["timestamp"])
        if not (start_t <= t < end_t):
            continue
        if not (isinstance(r.get("total"), (int, float)) and r["total"] > 0 and 0 <= r.get("available", -1) <= r["total"]):
            continue
        if t.weekday() == weekday:
            buckets[t.hour].setdefault(t.date().isoformat(), []).append(r["available"] / r["total"])
    points = []
    for h in range(24):
        dates = buckets[h]
        if dates:
            date_means = [sum(vals) / len(vals) for vals in dates.values()]
            points.append({
                "hour": h,
                "available_percent": round(100 * sum(date_means) / len(date_means), 1),
                "sample_days": len(dates),
            })
        else:
            points.append({"hour": h, "available_percent": None, "sample_days": 0})
    return points


def analyze_profile(
    points: List[Dict[str, Any]],
    weekday: int,
    start: Any,
    end: Any,
    hour_start_window: bool = False,
) -> Dict[str, Any]:
    """Analyzes 24-hour profile data against expected sample days."""
    start_dt = parse_time(start).astimezone(SG)
    end_dt = parse_time(end).astimezone(SG)

    # Count possible (date, hour) buckets in the window
    expected_hours = {h: 0 for h in range(24)}
    first_hour = start_dt.replace(minute=0, second=0, microsecond=0)
    current = first_hour
    while current < end_dt:
        if hour_start_window and current == first_hour and start_dt > first_hour:
            current += timedelta(hours=1)
            continue
        if current.weekday() == weekday:
            expected_hours[current.hour] += 1
        current += timedelta(hours=1)

    annotated = []
    for p in points:
        item = deepcopy(p)
        item["expected_sample_days"] = expected_hours.get(item["hour"], 0)
        annotated.append(item)

    observed_days = sum(p["sample_days"] for p in annotated)
    expected_days = sum(item["expected_sample_days"] for item in annotated)

    eligible = [p for p in annotated if p["sample_days"] >= 2 and p["available_percent"] is not None]
    if eligible:
        max_pct = max(p["available_percent"] for p in eligible)
        min_pct = min(p["available_percent"] for p in eligible)
        most_avail = [p["hour"] for p in eligible if p["available_percent"] == max_pct]
        least_avail = [p["hour"] for p in eligible if p["available_percent"] == min_pct]
    else:
        max_pct, min_pct = None, None
        most_avail, least_avail = [], []

    has_data = any(p["available_percent"] is not None for p in annotated)
    all_observed = all(p["sample_days"] >= 2 for p in annotated) and expected_days > 0

    status = "no_data" if not has_data else "observed" if all_observed else "limited"
    coverage = round(100 * observed_days / expected_days, 1) if expected_days > 0 else None

    return {
        "points": annotated,
        "summary": {
            "status": status,
            "hours_with_observations": sum(p["available_percent"] is not None for p in annotated),
            "hours_with_two_or_more_days": len(eligible),
            "most_available_hours": most_avail,
            "most_available_percent": max_pct,
            "least_available_hours": least_avail,
            "least_available_percent": min_pct,
            "expected_day_hour_buckets": expected_days,
            "observed_day_hour_buckets": observed_days,
            "coverage_percent": coverage,
            "coverage_basis": "Date/hour buckets with at least one valid car-lot reading; not continuous data coverage. "
            + ("Stored summaries exclude the window's first partial hour." if hour_start_window
               else "Raw readings include hours partially overlapping the window."),
            "insight_minimum_sample_days": 2,
        },
        "window_start": start_dt.isoformat(),
        "window_end": end_dt.isoformat(),
        "timezone": "Asia/Singapore",
        "window_basis": "hour_start" if hour_start_window else "reading_timestamp",
        "method": "Average within each Singapore date/hour, then weight matching dates equally.",
    }


def build_history_pipeline(
    carpark_id: str, start_time: datetime, end_time: datetime, limit: int = 100
) -> List[Dict[str, Any]]:
    """Optimized aggregation pipeline leveraging the compound index before any lookup stages."""
    return [
        {
            "$match": {
                "carpark_id": carpark_id,
                "timestamp": {"$gte": start_time, "$lte": end_time},
            }
        },
        {"$sort": {"timestamp": -1}},
        {"$limit": limit},
        {
            "$project": {
                "_id": 0,
                "carpark_id": 1,
                "timestamp": 1,
                "available_lots": "$available",
                "total_lots": "$total",
                "lot_type": 1,
            }
        },
    ]


async def fetch_carpark_history(
    db: Any, carpark_id: str, start_time: datetime, end_time: datetime, limit: int = 100
) -> List[Dict[str, Any]]:
    """Executes the optimized history pipeline against MongoDB."""
    pipeline = build_history_pipeline(carpark_id, start_time, end_time, limit)
    cursor = db.availability_readings.aggregate(pipeline)
    return await cursor.to_list(length=limit)
