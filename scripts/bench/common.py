"""Shared helpers: connections, timing and result files."""
import csv
import json
import math
import statistics
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from pymongo import MongoClient

from . import config as c

RESULTS, CHARTS = Path(c.RESULTS).resolve(), Path(c.CHARTS).resolve()


def pg(**kwargs):
    return psycopg.connect(c.PG_URL, **kwargs)


def mongo():
    client = MongoClient(c.MONGO_URL, tz_aware=True)
    return client, client[c.MONGO_DB]


def hour_aligned_now():
    now = datetime.now(timezone.utc)
    return now.replace(minute=0, second=0, microsecond=0)


def window(days, end=None):
    end = end or hour_aligned_now()
    return end - timedelta(days=days), end


def nearest_ids(n):
    """The n car parks nearest Tiong Bahru Market, in the order the datasets are built."""
    from .data import ordered_carparks
    return [cid for cid, _ in ordered_carparks()[:n]]


def stats(samples_ms):
    ordered = sorted(samples_ms)
    pick = lambda q: ordered[max(0, math.ceil(len(ordered) * q) - 1)]
    return {"runs": len(ordered), "min_ms": round(ordered[0], 2), "p50_ms": round(pick(.5), 2),
            "p95_ms": round(pick(.95), 2), "max_ms": round(ordered[-1], 2),
            "mean_ms": round(statistics.fmean(ordered), 2),
            "stdev_ms": round(statistics.stdev(ordered), 2) if len(ordered) > 1 else 0.0}


def measure(fn, warmups=5, runs=30, slow_s=2.0):
    """Time fn after warm-up runs. Cases slower than slow_s use 1 warm-up and 5 timed runs."""
    t0 = time.perf_counter(); fn(); first = time.perf_counter() - t0
    if first > slow_s:
        warmups, runs = 0, 5          # the first call above already served as the warm-up
    for _ in range(max(0, warmups - 1)):
        fn()
    samples = []
    for _ in range(runs):
        t0 = time.perf_counter(); fn(); samples.append((time.perf_counter() - t0) * 1000)
    return stats(samples)


def write_csv(name, rows):
    """Append rows (dicts) to docs/benchmarks/results/<name>.csv, writing a header for a new file."""
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{name}.csv"
    fields = list(rows[0].keys())
    new = not path.exists()
    with path.open("a", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        if new: writer.writeheader()
        writer.writerows(rows)
    return path


def write_json(name, data):
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{name}.json"
    path.write_text(json.dumps(data, indent=2, default=str) + "\n")
    return path
