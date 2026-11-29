"""Forecast log: what search predicted, kept in MongoDB so it can be scored later.

After a live search responds, each available forecast is recorded once per car park, lot
type, target time and history window (the first issue is kept). Scoring joins each logged
forecast whose target time has passed to the first reading within ten minutes after it,
with a `$lookup` that the readings' unique index serves, and groups the errors by method
and how far ahead the forecast was made.

The collection is optional: `python -m app.schema apply` creates it, and until it exists
nothing is logged and the schema check only warns. Logging never fails a search.
"""
import logging
from datetime import datetime, timedelta, timezone

from pymongo import UpdateOne, timeout

log = logging.getLogger(__name__)

COLLECTION = "forecast_log"
INDEXES = [
    ([("carpark_id", 1), ("lot_type", 1), ("target_time", 1), ("history_days", 1)], True),
    ([("target_time", 1)], False),
]
TRUTH_TOLERANCE_MINUTES = 10
HORIZONS = ((60, "up to 1 hour"), (180, "1 to 3 hours"), (720, "3 to 12 hours"))


def ready(db):
    """True when explicit setup has created the collection with its unique key."""
    try:
        with timeout(5):
            if COLLECTION not in db.list_collection_names(filter={"name": COLLECTION}):
                return False
            keys = INDEXES[0][0]
            return any(list(item["key"].items()) == keys and item.get("unique")
                       for item in db[COLLECTION].list_indexes())
    except Exception:
        log.warning("Could not check the forecast log; forecasts will not be logged")
        return False


def entries(results, arrival, now, history_days, vehicle):
    """One document per result with a numeric forecast; target and issue times in UTC."""
    target = arrival.astimezone(timezone.utc)
    issued = now.astimezone(timezone.utc)
    docs = []
    for result in results:
        prediction = result.get("prediction") or {}
        if prediction.get("available") is None or prediction.get("fraction") is None:
            continue
        docs.append({
            "carpark_id": result["id"], "lot_type": vehicle, "target_time": target,
            "history_days": history_days, "issued_at": issued,
            "horizon_minutes": max(0, round((target - issued).total_seconds() / 60)),
            "method": prediction["method"], "available": prediction["available"],
            "fraction": prediction["fraction"], "sample_days": prediction.get("sample_days", 0),
        })
    return docs


def record(db, docs):
    """Keep the first issue of each forecast; a failure is logged, never raised."""
    if not docs:
        return
    keys = [name for name, _ in INDEXES[0][0]]
    try:
        with timeout(5):
            db[COLLECTION].bulk_write(
                [UpdateOne({key: doc[key] for key in keys}, {"$setOnInsert": doc}, upsert=True) for doc in docs],
                ordered=False)
    except Exception:
        log.warning("Could not record %d forecasts", len(docs))


def horizon_bucket():
    """MongoDB $switch expression that labels a forecast by how far ahead it was made."""
    branches = [{"case": {"$lte": ["$horizon_minutes", limit]}, "then": label} for limit, label in HORIZONS]
    return {"$switch": {"branches": branches, "default": "over 12 hours"}}


def accuracy_pipeline(since, until, tolerance_minutes=TRUTH_TOLERANCE_MINUTES):
    """Score logged forecasts with targets in [since, until) against the first later reading."""
    tolerance_ms = tolerance_minutes * 60 * 1000
    return [
        {"$match": {"target_time": {"$gte": since, "$lt": until}}},
        {"$lookup": {
            "from": "availability_readings",
            "let": {"cid": "$carpark_id", "lot": "$lot_type", "t": "$target_time"},
            "pipeline": [
                {"$match": {"$expr": {"$and": [
                    {"$eq": ["$carpark_id", "$$cid"]}, {"$eq": ["$lot_type", "$$lot"]},
                    {"$gte": ["$timestamp", "$$t"]}, {"$lte": ["$timestamp", {"$add": ["$$t", tolerance_ms]}]},
                ]}}},
                {"$sort": {"timestamp": 1}}, {"$limit": 1},
                {"$project": {"_id": 0, "available": 1, "total": 1}},
            ],
            "as": "truth",
        }},
        {"$unwind": "$truth"},
        {"$match": {"truth.total": {"$gt": 0}}},
        {"$set": {
            "error_lots": {"$subtract": ["$available", "$truth.available"]},
            "error_pp": {"$multiply": [100, {"$subtract": ["$fraction", {"$divide": ["$truth.available", "$truth.total"]}]}]},
            "horizon": horizon_bucket(),
        }},
        {"$group": {
            "_id": {"method": "$method", "horizon": "$horizon"},
            "scored": {"$sum": 1},
            "mae_lots": {"$avg": {"$abs": "$error_lots"}},
            "bias_lots": {"$avg": "$error_lots"},
            "mse_lots": {"$avg": {"$multiply": ["$error_lots", "$error_lots"]}},
            "mae_percentage_points": {"$avg": {"$abs": "$error_pp"}},
        }},
        {"$set": {"rmse_lots": {"$sqrt": "$mse_lots"}}},
        {"$unset": "mse_lots"},
        {"$sort": {"_id.method": 1, "_id.horizon": 1}},
    ]


def accuracy(db, days, now=None):
    """Errors of forecasts whose targets fell in the last `days` days and have a reading to compare."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    until = now - timedelta(minutes=TRUTH_TOLERANCE_MINUTES)
    since = now - timedelta(days=days)
    collection = db[COLLECTION]
    with timeout(30):
        logged = collection.count_documents({"target_time": {"$gte": since, "$lt": until}})
        groups = list(collection.aggregate(accuracy_pipeline(since, until), maxTimeMS=30000))
    rows = [{"method": g["_id"]["method"], "horizon": g["_id"]["horizon"], "scored": g["scored"],
             **{key: round(g[key], 2) for key in ("mae_lots", "bias_lots", "rmse_lots", "mae_percentage_points")}}
            for g in groups]
    return {"window_start": since, "window_end": until, "truth_tolerance_minutes": TRUTH_TOLERANCE_MINUTES,
            "logged": logged, "scored": sum(row["scored"] for row in rows), "groups": rows,
            "note": "Each forecast is compared with the first reading within ten minutes after its target time. "
                    "This measures the forecasts searches actually made, not a calibrated probability."}
