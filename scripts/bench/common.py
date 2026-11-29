"""Shared helpers: connections, timing and result files."""
import csv
import json
import math
import re
import statistics
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from pymongo import MongoClient

from . import config as c

RESULTS, CHARTS = Path(c.RESULTS).resolve(), Path(c.CHARTS).resolve()


def pg(**kwargs):
    """Connect to the benchmark PostgreSQL with automatic prepared statements turned off."""
    # prepare_threshold=None turns off psycopg's automatic server-side prepared statements.
    # A prepared statement keeps its cached plan when planner settings change, so with it on,
    # "index forced off" runs would silently reuse the indexed plan. Every run is planned fresh.
    return psycopg.connect(c.PG_URL, prepare_threshold=None, **kwargs)


def mongo():
    """Connect to the benchmark MongoDB; returns (client, database)."""
    client = MongoClient(c.MONGO_URL, tz_aware=True)
    return client, client[c.MONGO_DB]


def hour_aligned_now():
    """The current UTC time rounded down to the hour."""
    now = datetime.now(timezone.utc)
    return now.replace(minute=0, second=0, microsecond=0)


def data_end():
    """End of the loaded dataset (the hour after its last reading), so windows do not drift during a run."""
    rows = [json.loads(line) for line in (RESULTS / "datasets.jsonl").read_text().splitlines() if line.strip()]
    last = datetime.fromisoformat(rows[-1]["end"]) + timedelta(minutes=15)
    return last.replace(minute=0, second=0, microsecond=0)


def search_arrival(at=None):
    """Arrival for the API benchmarks: one hour from now, or the next `at` (HH:MM, Singapore time).

    Search lists only car parks that allow parking at the arrival, so a run at night prices fewer
    car parks than a run in the day. A fixed daytime arrival keeps runs at any hour comparable.
    """
    sg = timezone(timedelta(hours=8))
    now = datetime.now(sg).replace(second=0, microsecond=0)
    if not at:
        return (now + timedelta(hours=1)).isoformat()
    hour, minute = (int(part) for part in at.split(":"))
    target = now.replace(hour=hour, minute=minute)
    return (target if target > now else target + timedelta(days=1)).isoformat()


def window(days, end=None):
    """(start, end) of a window of this many days ending at the data's end."""
    end = end or data_end()
    return end - timedelta(days=days), end


def nearest_ids(n):
    """The n car parks nearest Tiong Bahru Market, in the order the datasets are built."""
    from .data import ordered_carparks
    return [cid for cid, _ in ordered_carparks()[:n]]


def stats(samples_ms):
    """Summary statistics, plus every sample in run order (written to results/timings by write_csv)."""
    ordered = sorted(samples_ms)
    pick = lambda q: ordered[max(0, math.ceil(len(ordered) * q) - 1)]
    return {"runs": len(ordered), "min_ms": round(ordered[0], 2), "p50_ms": round(pick(.5), 2),
            "p95_ms": round(pick(.95), 2), "max_ms": round(ordered[-1], 2),
            "mean_ms": round(statistics.fmean(ordered), 2),
            "stdev_ms": round(statistics.stdev(ordered), 2) if len(ordered) > 1 else 0.0,
            "samples_ms": [round(x, 3) for x in samples_ms]}


def measure(fn, warmups=5, runs=30, slow_s=2.0):
    """Time fn after warm-up runs.

    Normal cases: 5 warm-ups, 30 timed runs. Slower than slow_s: 1 warm-up, 5 timed runs.
    Slower than 30 s: the single run is recorded. Every rule is reported through the "runs" column."""
    t0 = time.perf_counter()
    fn()
    first = time.perf_counter() - t0
    if first > 30:
        return stats([first * 1000])  # very slow cases: the single run is the measurement
    if first > slow_s:
        warmups, runs = 0, 5          # the first call above already served as the warm-up
    for _ in range(max(0, warmups - 1)):
        fn()
    samples = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000)
    return stats(samples)


STAT_KEYS = ("runs", "min_ms", "p50_ms", "p95_ms", "max_ms", "mean_ms", "stdev_ms", "timeout")


def append_csv(path, rows):
    """Append rows (dicts) to a CSV file.

    Columns are the union of every row's keys, in first-seen order, so rows may carry
    extra fields; if new columns appear, the existing file is rewritten with the wider header."""
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = list(csv.DictReader(path.open(newline=""))) if path.exists() else []
    fields = []
    for row in existing + rows:
        fields.extend(k for k in row if k not in fields)
    with path.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=fields, restval="")
        writer.writeheader()
        writer.writerows(existing + rows)
    return path


def write_csv(name, rows):
    """Append rows to docs/benchmarks/results/<name>.csv, and every timed run behind them
    to results/timings/<name>.csv: one line per run, with the row's identifying columns."""
    raw = []
    for row in rows:
        samples = row.pop("samples_ms", None) or []
        ident = {k: v for k, v in row.items() if k not in STAT_KEYS and k != "plan"}
        raw.extend(ident | {"run": i, "ms": ms} for i, ms in enumerate(samples, 1))
    if raw:
        append_csv(RESULTS / "timings" / f"{name}.csv", raw)
    return append_csv(RESULTS / f"{name}.csv", rows)


def write_json(name, data):
    """Write a result file as JSON under the results folder and return its path."""
    path = RESULTS / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str) + "\n")
    return path


# ---------------------------------------------------------------------------
# Benchmark helpers shared by the B tasks
# ---------------------------------------------------------------------------
TIMEOUT_MS = 120_000   # the same per-query limit for both engines

NO_INDEX_SQL = ("SET LOCAL enable_indexscan = off", "SET LOCAL enable_bitmapscan = off",
                "SET LOCAL enable_indexonlyscan = off")


def pg_rows(conn, query, params=(), indexed=True):
    """Run one query in its own transaction. indexed=False forces a sequential scan."""
    with conn.transaction():
        conn.execute(f"SET LOCAL statement_timeout = {TIMEOUT_MS}")
        if not indexed:
            for setting in NO_INDEX_SQL:
                conn.execute(setting)
        return conn.execute(query, params).fetchall()


def pg_plan(conn, query, params=(), indexed=True):
    """EXPLAIN (ANALYZE, BUFFERS) as text lines, under the same index setting as the timed run."""
    with conn.transaction():
        conn.execute(f"SET LOCAL statement_timeout = {TIMEOUT_MS}")
        if not indexed:
            for setting in NO_INDEX_SQL:
                conn.execute(setting)
        return [r[0] for r in conn.execute("EXPLAIN (ANALYZE, BUFFERS) " + query, params).fetchall()]


def mongo_hint(indexed):
    """No hint lets the planner choose; {$natural: 1} forces a full collection scan."""
    return {} if indexed else {"hint": {"$natural": 1}}


def timed(fn):
    """measure(), but a case that hits the time limit is recorded as such instead of failing the run."""
    from psycopg.errors import QueryCanceled
    from pymongo.errors import ExecutionTimeout
    try:
        return measure(fn)
    except (QueryCanceled, ExecutionTimeout):
        return {"runs": 0, "timeout": True, "min_ms": None, "p50_ms": None, "p95_ms": None,
                "max_ms": None, "mean_ms": None, "stdev_ms": None}


def dataset(size):
    """The load record for this size, from datasets.jsonl."""
    rows = [json.loads(line) for line in (RESULTS / "datasets.jsonl").read_text().splitlines() if line.strip()]
    return [r for r in rows if r["size"] == size][-1]


def result_row(size, case, database, variant, indexed, stats, **extra):
    """One CSV result row: the case, engine, variant and index setting with its timing statistics."""
    info = dataset(size)
    row = {"size": size, "readings": info["readings"], "carparks_in_dataset": info["carparks"], "case": case,
           "database": database, "variant": variant, "index": "yes" if indexed else "forced off"}
    row.update(extra)
    row.update({k: stats.get(k) for k in ("runs", "min_ms", "p50_ms", "p95_ms", "max_ms", "mean_ms", "stdev_ms")})
    row["timeout"] = bool(stats.get("timeout"))
    row["samples_ms"] = stats.get("samples_ms")
    return row


def mongo_plan_summary(db, collection, pipeline, indexed):
    """Winning plan stage names and documents examined, from explain executionStats."""
    command = {"aggregate": collection, "pipeline": pipeline, "cursor": {}, **mongo_hint(indexed)}
    explained = db.command("explain", command, verbosity="executionStats", maxTimeMS=TIMEOUT_MS)
    text = json.dumps(explained, default=str)
    stages = [s for s in ("COLLSCAN", "IXSCAN", "DISTINCT_SCAN", "FETCH", "GROUP", "SORT", "CLUSTERED_IXSCAN") if f'"{s}"' in text]

    def find(obj, key):
        """First value for this key anywhere in a nested explain result, or None."""
        if isinstance(obj, dict):
            if key in obj:
                return obj[key]
            for v in obj.values():
                r = find(v, key)
                if r is not None:
                    return r
        if isinstance(obj, list):
            for v in obj:
                r = find(v, key)
                if r is not None:
                    return r
        return None
    # Whether any stage spilled to disk because it outgrew its memory limit (usedDisk or a spill count).
    spilled = '"usedDisk": true' in text or any(int(n) > 0 for n in re.findall(r'"(?:spills|spilledRecords)": (\d+)', text))
    return {"stages": stages, "docs_examined": find(explained, "totalDocsExamined"), "keys_examined": find(explained, "totalKeysExamined"),
            "spilled_to_disk": spilled}
