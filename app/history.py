"""Bounded history calculations and MongoDB pipelines for car and motorcycle lot readings.

Every function defaults to car lots (lot_type "C"); pass lot_type="M" for motorcycles.
"""
from collections import defaultdict
from datetime import timedelta
from statistics import mean

from .domain import parse_time

WINDOWS = (7, 30, 90, 365)
SG_TIMEZONE = "Asia/Singapore"


def bounds(now, days):
    if days not in WINDOWS:
        raise ValueError("Unsupported history window")
    return now - timedelta(days=days), now


def valid_readings(readings, ids, start, end, lot_type="C"):
    return (
        row for row in readings
        if row["carpark_id"] in ids and row["lot_type"] == lot_type
        and start <= parse_time(row["timestamp"]) < end
        and row["total"] > 0 and 0 <= row["available"] <= row["total"]
    )


def forecast_summary(readings, ids, arrival, start, end, lot_type="C"):
    """Reference calculation for the demo and MongoDB parity checks."""
    arrival = parse_time(arrival)
    days = defaultdict(lambda: defaultdict(list))
    for row in valid_readings(readings, ids, start, end, lot_type):
        stamp = parse_time(row["timestamp"])
        if stamp.weekday() == arrival.weekday() and stamp.hour == arrival.hour:
            days[row["carpark_id"]][stamp.date()].append(row["available"] / row["total"])
    return {ident: {"fraction": mean(mean(values) for values in dates.values()),
                    "sample_days": len(dates)} for ident, dates in days.items()}


def history_profile(readings, ident, weekday, start, end, lot_type="C"):
    days = defaultdict(list)
    for row in valid_readings(readings, {ident}, start, end, lot_type):
        stamp = parse_time(row["timestamp"])
        if stamp.weekday() == weekday:
            days[(stamp.date(), stamp.hour)].append(row["available"] / row["total"])
    hours = defaultdict(list)
    for (_, hour), values in days.items():
        hours[hour].append(mean(values))
    return [{"hour": hour, "available_percent": round(mean(hours[hour]) * 100, 1) if hours[hour] else None,
             "sample_days": len(hours[hour])} for hour in range(24)]


def analyze_profile(points, weekday, start, end, hour_start_window=False):
    """Describe hourly coverage without claiming continuous readings or distinct-date totals.

    Coverage counts Singapore date/hour buckets with at least one observation.
    Raw profiles count overlapping hours. Stored summaries select hours by their
    start timestamp and exclude the first partial hour, matching the live query.
    """
    start, end = parse_time(start), parse_time(end)
    expected = [0] * 24
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while day < end:
        if day.weekday() == weekday:
            for hour in range(24):
                slot = day + timedelta(hours=hour)
                included = slot >= start if hour_start_window else slot + timedelta(hours=1) > start
                if slot < end and included:
                    expected[hour] += 1
        day += timedelta(days=1)
    enriched = [point | {"expected_sample_days": expected[point["hour"]]} for point in points]
    observed = [point for point in enriched if point["available_percent"] is not None]
    supported = [point for point in observed if point["sample_days"] >= 2]
    possible_buckets = sum(expected)
    observed_buckets = sum(point["sample_days"] for point in observed)
    highest = max((point["available_percent"] for point in supported), default=None)
    lowest = min((point["available_percent"] for point in supported), default=None)
    return {"points": enriched, "window_start": start, "window_end": end,
            "timezone": SG_TIMEZONE,
            "window_basis": "hour_start" if hour_start_window else "reading_timestamp",
            "method": "Average within each Singapore date/hour, then weight matching dates equally.",
            "summary": {
                "status": "no_data" if not observed else "observed" if len(supported) == 24 else "limited",
                "hours_with_observations": len(observed),
                "hours_with_two_or_more_days": len(supported),
                "observed_day_hour_buckets": observed_buckets,
                "expected_day_hour_buckets": possible_buckets,
                "coverage_percent": round(100 * observed_buckets / possible_buckets, 1) if possible_buckets else None,
                "most_available_hours": [point["hour"] for point in supported if point["available_percent"] == highest],
                "most_available_percent": highest,
                "least_available_hours": [point["hour"] for point in supported if point["available_percent"] == lowest],
                "least_available_percent": lowest,
                "coverage_basis": "Date/hour buckets with at least one valid car-lot reading; not continuous data coverage. " +
                    ("Stored summaries exclude the window's first partial hour." if hour_start_window else
                     "Raw readings include hours partially overlapping the window."),
                "insight_minimum_sample_days": 2}}


def reading_match(ids, start, end, lot_type="C"):
    return [
        {"$match": {"carpark_id": {"$in": sorted(ids)}, "lot_type": lot_type,
                    "timestamp": {"$gte": start, "$lt": end},
                    "total": {"$gt": 0}, "available": {"$gte": 0}}},
        {"$match": {"$expr": {"$lte": ["$available", "$total"]}}},
    ]


def day_expression():
    return {"$dateTrunc": {"date": "$timestamp", "unit": "day", "timezone": SG_TIMEZONE}}


def forecast_pipeline(ids, arrival, start, end):
    arrival = parse_time(arrival)
    return reading_match(ids, start, end) + [
        {"$match": {"$expr": {"$and": [
            {"$eq": [{"$isoDayOfWeek": {"date": "$timestamp", "timezone": SG_TIMEZONE}}, arrival.isoweekday()]},
            {"$eq": [{"$hour": {"date": "$timestamp", "timezone": SG_TIMEZONE}}, arrival.hour]},
        ]}}},
        {"$group": {"_id": {"carpark_id": "$carpark_id", "day": day_expression()},
                    "fraction": {"$avg": {"$divide": ["$available", "$total"]}}}},
        {"$group": {"_id": "$_id.carpark_id", "fraction": {"$avg": "$fraction"},
                    "sample_days": {"$sum": 1}}},
    ]


def profile_pipeline(ident, weekday, start, end):
    return reading_match({ident}, start, end) + [
        {"$group": {"_id": {"day": day_expression(),
                             "hour": {"$hour": {"date": "$timestamp", "timezone": SG_TIMEZONE}}},
                    "fraction": {"$avg": {"$divide": ["$available", "$total"]}}}},
        {"$match": {"$expr": {"$eq": [
            {"$isoDayOfWeek": {"date": "$_id.day", "timezone": SG_TIMEZONE}}, weekday + 1]}}},
        {"$group": {"_id": "$_id.hour", "fraction": {"$avg": "$fraction"},
                    "sample_days": {"$sum": 1}}},
        {"$sort": {"_id": 1}},
    ]


def profile_points(rows):
    found = {int(row["_id"]): row for row in rows}
    return [{"hour": hour,
             "available_percent": round(found[hour]["fraction"] * 100, 1) if hour in found else None,
             "sample_days": int(found[hour]["sample_days"]) if hour in found else 0}
            for hour in range(24)]


def hourly_pipeline(ids, start, end):
    """Benchmark candidate: one row per carpark and Singapore day/hour."""
    return reading_match(ids, start, end) + [
        {"$group": {"_id": {"carpark_id": "$carpark_id", "day": day_expression(),
                             "hour": {"$hour": {"date": "$timestamp", "timezone": SG_TIMEZONE}}},
                    "fraction": {"$avg": {"$divide": ["$available", "$total"]}}}},
    ]


def summary_from_hourly(rows, arrival):
    arrival = parse_time(arrival)
    days = defaultdict(list)
    for row in rows:
        day = parse_time(row["_id"]["day"])
        if day.weekday() == arrival.weekday() and row["_id"]["hour"] == arrival.hour:
            days[row["_id"]["carpark_id"]].append(row["fraction"])
    return {ident: {"fraction": mean(values), "sample_days": len(values)}
            for ident, values in days.items()}


def profile_from_hourly(rows, weekday):
    hours = defaultdict(list)
    for row in rows:
        if parse_time(row["_id"]["day"]).weekday() == weekday:
            hours[row["_id"]["hour"]].append(row["fraction"])
    return [{"hour": hour, "available_percent": round(mean(hours[hour]) * 100, 1) if hours[hour] else None,
             "sample_days": len(hours[hour])} for hour in range(24)]


# ---------------------------------------------------------------------------
# Stored hourly summaries (collection: hourly_summaries)
#
# One document per car park and Singapore day/hour, holding the average
# availability fraction of the valid car-lot readings in that hour. Searches
# and charts average these instead of raw readings, so a 365-day request reads
# about 52 documents per car park instead of tens of thousands. Results equal
# the raw pipelines above: both average within each Singapore day first, then
# across days. The one difference is the window's first partial hour, which
# summaries exclude because a summary is selected by its hour's start time.
# Raw readings remain the source of truth; summaries can be rebuilt any time.
# ---------------------------------------------------------------------------

SUMMARY_COLLECTION = "hourly_summaries"
# Motorcycle summaries use a separate collection with the same document shape
# and indexes, so the existing car summaries and their unique index stay valid.
MOTORCYCLE_SUMMARY_COLLECTION = "hourly_summaries_motorcycle"
SUMMARY_COLLECTIONS = {"C": SUMMARY_COLLECTION, "M": MOTORCYCLE_SUMMARY_COLLECTION}


def hour_start(stamp):
    """Start of the hour containing stamp (Singapore offsets are whole hours)."""
    return parse_time(stamp).replace(minute=0, second=0, microsecond=0)


def summary_build_pipeline(ids, start, end, into=SUMMARY_COLLECTION, lot_type="C"):
    """Recompute summaries for these car parks and [start, end) from raw readings.

    Whole hours should be passed so every summary is rebuilt from all of its
    readings. The result is merged into the summary collection, replacing any
    existing document for the same car park, day and hour."""
    return reading_match(ids, start, end, lot_type) + [
        {"$group": {"_id": {"carpark_id": "$carpark_id",
                            "hour_start": {"$dateTrunc": {"date": "$timestamp", "unit": "hour",
                                                          "timezone": SG_TIMEZONE}}},
                    "fraction": {"$avg": {"$divide": ["$available", "$total"]}},
                    "readings": {"$sum": 1}}},
        {"$project": {"_id": 0, "carpark_id": "$_id.carpark_id", "hour_start": "$_id.hour_start",
                      "day": {"$dateTrunc": {"date": "$_id.hour_start", "unit": "day", "timezone": SG_TIMEZONE}},
                      "weekday": {"$isoDayOfWeek": {"date": "$_id.hour_start", "timezone": SG_TIMEZONE}},
                      "hour": {"$hour": {"date": "$_id.hour_start", "timezone": SG_TIMEZONE}},
                      "fraction": 1, "readings": 1}},
        {"$merge": {"into": into, "on": ["carpark_id", "hour_start"],
                    "whenMatched": "replace", "whenNotMatched": "insert"}},
    ]


def summary_forecast_pipeline(ids, arrival, start, end):
    arrival = parse_time(arrival)
    return [
        {"$match": {"carpark_id": {"$in": sorted(ids)}, "weekday": arrival.isoweekday(),
                    "hour": arrival.hour, "hour_start": {"$gte": start, "$lt": end}}},
        {"$group": {"_id": "$carpark_id", "fraction": {"$avg": "$fraction"}, "sample_days": {"$sum": 1}}},
    ]


def summary_profile_pipeline(ident, weekday, start, end):
    return [
        {"$match": {"carpark_id": ident, "weekday": weekday + 1,
                    "hour_start": {"$gte": start, "$lt": end}}},
        {"$group": {"_id": "$hour", "fraction": {"$avg": "$fraction"}, "sample_days": {"$sum": 1}}},
        {"$sort": {"_id": 1}},
    ]
