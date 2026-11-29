"""Read-only baseline accuracy evaluation from MongoDB or a bounded JSONL export.

Run MongoDB mode only against an already preserved/migrated database or test copy.
No schema/index setup, summary rebuild, upstream fetch or application mutation.
"""
import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from pymongo import MongoClient
from pymongo.errors import PyMongoError

from app.backtest import ReplaySource, evaluate, validate_config
from app.domain import parse_time
from app.history import forecast_pipeline


def valid_match(ids):
    """MongoDB filter for valid car readings of these car parks."""
    return {"carpark_id": {"$in": sorted(ids)}, "lot_type": "C",
            "total": {"$type": "number", "$gt": 0, "$lt": float("inf")},
            "available": {"$type": "number", "$gte": 0, "$lt": float("inf")},
            "$expr": {"$lte": ["$available", "$total"]}}


class MongoSource:
    """Backtest source that reads raw readings from MongoDB, never the stored summaries."""
    def __init__(self, collection, max_time_ms=15000):
        """Read from this collection with a per-query time limit."""
        self.collection = collection
        self.max_time_ms = max_time_ms

    def latest(self, ids, origin):
        """The last valid reading strictly before the issue time for each car park."""
        result = {}
        for ident in ids:
            query = valid_match({ident}) | {"timestamp": {"$lt": origin}}
            row = self.collection.find_one(query, {"_id": 0}, sort=[("timestamp", -1)],
                                           max_time_ms=self.max_time_ms)
            if row:
                result[ident] = row
        return result

    def summary(self, ids, arrival, start, origin):
        """Weekday and hour summary from raw readings before the issue time."""
        pipeline = forecast_pipeline(set(ids), arrival, start, origin)
        pipeline[0]["$match"].update(valid_match(ids))
        rows = self.collection.aggregate(pipeline, maxTimeMS=self.max_time_ms)
        return {row["_id"]: {"fraction": row["fraction"], "sample_days": row["sample_days"]}
                for row in rows}

    def truth(self, ids, arrival, tolerance):
        """The first valid reading at or after arrival, within the tolerance, for each car park."""
        result = {}
        for ident in ids:
            query = valid_match({ident}) | {"timestamp": {"$gte": arrival, "$lte": arrival + tolerance}}
            row = self.collection.find_one(query, {"_id": 0}, sort=[("timestamp", 1)],
                                           max_time_ms=self.max_time_ms)
            if row:
                result[ident] = row
        return result


def load_jsonl(path, max_rows):
    """Read readings from a JSONL export, refusing more than max_rows."""
    with path.open(encoding="utf-8") as source:
        count = 0
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            count += 1
            if count > max_rows:
                raise ValueError("Input exceeds --max-input-rows; use MongoDB mode or a smaller export")
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON on input line {line_number}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"Expected an object on input line {line_number}")
            yield row


def json_default(value):
    """Encode datetimes as ISO text for the JSON report."""
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def main(argv=None):
    """Command line: replay the forecast from MongoDB or a JSONL file and print the report."""
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--mongo", action="store_true", help="Read MONGO_URL/MONGO_DATABASE; never initializes storage")
    sources.add_argument("--input", type=Path, help="JSONL raw readings; timestamps without offsets mean Singapore time")
    parser.add_argument("--ids", nargs="+", required=True)
    parser.add_argument("--start", required=True, help="First forecast issue time, ISO 8601")
    parser.add_argument("--end", required=True, help="Exclusive last issue time, ISO 8601")
    parser.add_argument("--history-days", type=int, nargs="+", default=[30])
    parser.add_argument("--horizons", type=int, nargs="+", default=[30, 60, 120], metavar="MINUTES")
    parser.add_argument("--step-minutes", type=int, default=60)
    parser.add_argument("--truth-tolerance-minutes", type=int, default=10)
    parser.add_argument("--max-cases", type=int, default=100000)
    parser.add_argument("--max-input-rows", type=int, default=200000)
    parser.add_argument("--max-time-ms", type=int, default=15000)
    parser.add_argument("--include-cases", action="store_true", help="Include auditable per-case predictions/truth")
    args = parser.parse_args(argv)
    try:
        start, end = parse_time(args.start), parse_time(args.end)
        validate_config(args.ids, start, end, args.history_days, args.horizons,
                        args.step_minutes, args.truth_tolerance_minutes, args.max_cases)
        if not 1 <= args.max_input_rows <= 1000000 or not 1 <= args.max_time_ms <= 60000:
            raise ValueError("Input row limit must be 1–1000000; query timeout must be 1–60000 ms")
    except (ValueError, TypeError, OverflowError) as exc:
        parser.error(str(exc))
    client = None
    try:
        if args.mongo:
            client = MongoClient(os.environ.get("MONGO_URL", "mongodb://localhost:27017"),
                                 serverSelectionTimeoutMS=5000, tz_aware=True)
            source = MongoSource(client[os.environ.get("MONGO_DATABASE", "parksmart")].availability_readings,
                                 args.max_time_ms)
        else:
            source = ReplaySource(load_jsonl(args.input, args.max_input_rows))
        report = evaluate(source, args.ids, start, end, args.history_days, args.horizons,
                          args.step_minutes, args.truth_tolerance_minutes, args.max_cases, args.include_cases)
        report["source"] = {"kind": "stored_mongodb" if args.mongo else "provided_jsonl",
                            "provenance_verified": False,
                            "invalid_input_rows_rejected": source.rejected if isinstance(source, ReplaySource) else None}
        print(json.dumps(report, default=json_default, indent=2, allow_nan=False))
        return 0 if report["overall"]["scored"] else 2
    except PyMongoError as exc:
        # Do not expose connection URLs, credentials or partial metric reports.
        print(f"Backtest database read failed ({type(exc).__name__}); no report produced.", file=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:
        print(f"Backtest failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
