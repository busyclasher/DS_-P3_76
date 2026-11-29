"""Build the benchmark datasets: identical synthetic readings in PostgreSQL and MongoDB.

Run:
  python -m scripts.bench.data setup        # app schema and official HDB reference data
  python -m scripts.bench.data load --size 1M
  python -m scripts.bench.data import-archive --raw-dir /path/to/raw   # once, for real data
  python -m scripts.bench.data load --size 1M --source real

The readings are synthetic, because the one-year archive is not in Git. They follow
the real dataset's shape: real HDB car park IDs and capacities, one reading every
15 minutes for 365 days ending now, and a daily availability cycle with noise.
Every size is rebuilt from scratch and written in time order, as live polling writes
it. Both databases receive exactly the same rows, and secondary indexes are built
after loading in both, so neither engine is handicapped by the load method.
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import psycopg
from pymongo import MongoClient

from app.domain import distance_m
from app.schema_indexes import ensure_indexes
from app.store import DESTINATIONS
from . import config as c

ROOT = Path(__file__).resolve().parents[2]
CAPACITIES = Path(__file__).with_name("capacities.csv")
SLOT = timedelta(minutes=15)


def bench_env():
    """Environment that points the application code at the benchmark databases."""
    return os.environ | {"DATABASE_URL": c.PG_URL, "MONGO_URL": c.MONGO_URL, "MONGO_DATABASE": c.MONGO_DB,
                         "PARKSMART_MODE": "live", "PYTHONPATH": str(ROOT)}


def setup():
    """Install the app schema and the reference data the app's own setup loads into the bench databases:
    the official HDB car park file (which also installs HDB's published tariffs) and URA's planning
    areas. URA car parks are not loaded, because that import needs a URA access key.
    `migrate` rather than `apply`: it installs a fresh schema the same way, and also upgrades bench
    databases set up before the schema release, which `apply` reports as blocked."""
    for args in (["-m", "app.schema", "migrate"], ["-m", "app.ingest", "reference-auto"],
                 ["-m", "app.ingest", "planning-areas"]):
        result = subprocess.run([sys.executable, *args], cwd=ROOT, env=bench_env(), capture_output=True, text=True)
        if result.returncode != 0:
            sys.exit(f"{' '.join(args)} failed:\n{result.stdout}\n{result.stderr}")
    with psycopg.connect(c.PG_URL) as conn:
        print("reference car parks:", conn.execute("SELECT count(*) FROM carpark").fetchone()[0])
        print("car tariffs:", dict(conn.execute("SELECT t.rate_id,count(*) FROM carpark c "
              "LEFT JOIN carpark_tariff t ON t.carpark_id=c.id AND t.vehicle_category_id='C' "
              "GROUP BY t.rate_id").fetchall()))
        print("car parks in a planning area:", conn.execute("SELECT count(*) FROM carpark_area").fetchone()[0])


def ordered_carparks():
    """The 70 car parks nearest Tiong Bahru Market first, then the rest in a fixed shuffled order.

    Every size is a prefix of this list, so smaller sizes are subsets of larger ones and the
    query targets (the nearest car parks) exist at every size."""
    capacity = {row["carpark_id"]: int(row["total"]) for row in csv.DictReader(CAPACITIES.open())}
    with psycopg.connect(c.PG_URL) as conn:
        parks = conn.execute("SELECT id, lat, lon FROM carpark ORDER BY id").fetchall()
    parks = [p for p in parks if p[0] in capacity]
    target = DESTINATIONS[0]
    parks.sort(key=lambda p: (distance_m(target["lat"], target["lon"], p[1], p[2]), p[0]))
    nearest, rest = parks[:70], parks[70:]
    np.random.default_rng(c.SEED).shuffle(rest)
    return [(p[0], capacity[p[0]]) for p in nearest + rest]


def slots():
    """A year of 15-minute reading times ending now."""
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    end -= timedelta(minutes=end.minute % 15)
    start = end - timedelta(days=365)
    return [start + SLOT * i for i in range(c.SLOTS_PER_YEAR)]


def availability(parks, stamps):
    """Deterministic availability per car park: a daily cycle, a weekend shift and smoothed noise."""
    rng = np.random.default_rng(c.SEED)
    n = len(parks)
    local = [s.astimezone(timezone(timedelta(hours=8))) for s in stamps]
    hours = np.array([t.hour + t.minute / 60 for t in local])
    weekend = np.array([t.weekday() >= 5 for t in local])
    base, amp = rng.uniform(.25, .75, n), rng.uniform(.10, .30, n)
    phase, shift = rng.uniform(-2, 2, n), rng.uniform(-.15, .15, n)
    kernel = np.exp(-np.arange(12) / 4)
    kernel /= kernel.sum()
    totals = np.array([cap for _, cap in parks])
    out = np.empty((n, len(stamps)), dtype=np.int32)
    for k in range(n):
        noise = np.convolve(rng.normal(0, .06, len(stamps) + 11), kernel, mode="valid")
        frac = base[k] + amp[k] * np.cos(2 * np.pi * (hours - 13 - phase[k]) / 24) + weekend * shift[k] + noise
        out[k] = np.rint(np.clip(frac, 0, 1) * totals[k])
    return out, totals


def load(size, source="synthetic"):
    """Load one dataset size into both databases, synthetic by default or from the real readings."""
    if source == "real":
        return load_real(size)
    count = c.SIZES[size]
    parks = ordered_carparks()[:count]
    if len(parks) < count:
        sys.exit(f"only {len(parks)} car parks available; run setup first")
    stamps = slots()
    values, totals = availability(parks, stamps)
    ids = [p[0] for p in parks]
    rows = count * len(stamps)
    print(f"{size}: {count} car parks x {len(stamps)} slots = {rows:,} readings")
    report = {"size": size, "source": "synthetic", "carparks": count, "readings": rows,
              "start": stamps[0].isoformat(), "end": stamps[-1].isoformat()}

    def stream():
        """Yield (car park, time, free lots, total) for every synthetic reading, day by day."""
        for day in range(0, len(stamps), 96):
            block = values[:, day:day + 96].T.tolist()
            for j, row in enumerate(block):
                ts = stamps[day + j]
                for k, value in enumerate(row):
                    yield ids[k], ts, value, int(totals[k])
    write_both(report, stream, rows)


def write_both(report, stream, expected):
    """Write the same readings, in stream order, to PostgreSQL bench.readings and MongoDB, then verify."""

    # PostgreSQL: heap first in time order, then the primary key, then VACUUM ANALYZE.
    t0 = time.perf_counter()
    with psycopg.connect(c.PG_URL) as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS bench")
        conn.execute("DROP TABLE IF EXISTS bench.readings CASCADE")
        conn.execute("CREATE TABLE bench.readings (carpark_id text NOT NULL, lot_type text NOT NULL, "
                     "ts timestamptz NOT NULL, available integer NOT NULL, total integer NOT NULL)")
        with conn.cursor().copy("COPY bench.readings (carpark_id, lot_type, ts, available, total) FROM STDIN") as copy:
            for cid, ts, value, total in stream():
                copy.write_row((cid, "C", ts, value, total))
        report["pg_copy_s"] = round(time.perf_counter() - t0, 1)
        t1 = time.perf_counter()
        conn.execute("ALTER TABLE bench.readings ADD PRIMARY KEY (carpark_id, lot_type, ts)")
        report["pg_index_s"] = round(time.perf_counter() - t1, 1)
    with psycopg.connect(c.PG_URL, autocommit=True) as conn:
        t1 = time.perf_counter()
        conn.execute("VACUUM (ANALYZE) bench.readings")
        report["pg_vacuum_s"] = round(time.perf_counter() - t1, 1)
        pg_count = conn.execute("SELECT count(*), sum(available), min(ts), max(ts), count(DISTINCT carpark_id) "
                                "FROM bench.readings").fetchone()

    # MongoDB: same rows in the same order, then the application's own indexes.
    client = MongoClient(c.MONGO_URL, tz_aware=True)
    db = client[c.MONGO_DB]
    db.availability_readings.drop()
    db.hourly_summaries.drop()
    t0 = time.perf_counter()
    batch = []
    for cid, ts, value, total in stream():
        batch.append({"carpark_id": cid, "lot_type": "C", "timestamp": ts, "available": value,
                      "total": total, "source": report["source"]})
        if len(batch) >= 50_000:
            db.availability_readings.insert_many(batch, ordered=False)
            batch = []
    if batch:
        db.availability_readings.insert_many(batch, ordered=False)
    report["mongo_insert_s"] = round(time.perf_counter() - t0, 1)
    t1 = time.perf_counter()
    db.create_collection("hourly_summaries")
    ensure_indexes(db.availability_readings)
    ensure_indexes(db.hourly_summaries)
    report["mongo_index_s"] = round(time.perf_counter() - t1, 1)
    mongo_count = list(db.availability_readings.aggregate([
        {"$group": {"_id": None, "n": {"$sum": 1}, "available": {"$sum": "$available"},
                    "first": {"$min": "$timestamp"}, "last": {"$max": "$timestamp"}}}], allowDiskUse=True))[0]
    client.close()

    report["pg_rows"], report["mongo_rows"] = pg_count[0], mongo_count["n"]
    # Observed coverage, read back from the database: first and last timestamp and car parks present.
    report["observed"] = {"first": pg_count[2].isoformat(), "last": pg_count[3].isoformat(), "carparks": pg_count[4],
                          "mongo_first": mongo_count["first"].isoformat(), "mongo_last": mongo_count["last"].isoformat()}
    report["identical"] = (pg_count[0] == mongo_count["n"] == expected and pg_count[1] == mongo_count["available"]
                           and pg_count[2] == mongo_count["first"] and pg_count[3] == mongo_count["last"])
    if not report["identical"]:
        sys.exit(f"datasets differ: {report}")
    Path(c.RESULTS).mkdir(parents=True, exist_ok=True)
    with open(Path(c.RESULTS) / "datasets.jsonl", "a") as out:
        out.write(json.dumps(report) + "\n")
    print(json.dumps(report))


ARCHIVE_DB = os.environ.get("BENCH_ARCHIVE_DB", "parksmart_archive")
# The archive is stored roughly in time order, so one car park's readings are scattered: reading
# a size through the unique (car park, lot type, time) index is random I/O (about 2,000 readings
# a second). This index reads every size in time order instead, which is close to sequential and
# also writes each size in time order, as the synthetic loader does (B-12's BRIN index needs it).
TIME_ORDER = "archive_time_order"


def import_archive(raw_dir):
    """Load the real one-year snapshot archive once, with the app's own backfill, into its own database."""
    env = bench_env() | {"MONGO_DATABASE": ARCHIVE_DB}
    setup = subprocess.run([sys.executable, "-m", "app.schema", "migrate"],
                           cwd=ROOT, env=env, capture_output=True, text=True)
    if setup.returncode != 0:
        sys.exit(f"archive schema setup failed:\n{setup.stdout}\n{setup.stderr}")
    result = subprocess.run([sys.executable, "-m", "app.ingest", "backfill", raw_dir, "--no-summaries"],
                            cwd=ROOT, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"backfill failed:\n{result.stdout}\n{result.stderr}")
    client = MongoClient(c.MONGO_URL, tz_aware=True)
    readings = client[ARCHIVE_DB].availability_readings
    readings.create_index([("lot_type", 1), ("timestamp", 1), ("carpark_id", 1)], name=TIME_ORDER)
    print("archive readings:", readings.estimated_document_count())
    client.close()


def load_real(size):
    """Build a size from the real archive: the same car-park ordering, natural (time) order, both databases.

    The application's windows end now, but the archive ends earlier, so every timestamp is moved
    forward by a whole number of weeks. That keeps every weekday and hour pattern unchanged; the
    shift is recorded with the dataset."""
    client = MongoClient(c.MONGO_URL, tz_aware=True)
    archive = client[ARCHIVE_DB].availability_readings
    present = set(archive.distinct("carpark_id", {"lot_type": "C"}))
    if not present:
        sys.exit(f"the {ARCHIVE_DB} database has no readings; run import-archive first")
    ids = [cid for cid, _ in ordered_carparks() if cid in present][:c.SIZES[size]]
    newest = next(archive.find({"lot_type": "C"}, {"timestamp": 1}).sort("timestamp", -1).limit(1))["timestamp"]
    oldest = next(archive.find({"lot_type": "C"}, {"timestamp": 1}).sort("timestamp", 1).limit(1))["timestamp"]
    weeks = (datetime.now(timezone.utc) - newest) // timedelta(days=7)
    shift = timedelta(days=7 * weeks)
    query = {"carpark_id": {"$in": ids}, "lot_type": "C", "total": {"$gt": 0}}
    ordered = TIME_ORDER in archive.index_information()
    expected = archive.count_documents(query, **({"hint": TIME_ORDER} if ordered else {}))
    client.close()
    report = {"size": size, "source": "real", "carparks": len(ids), "readings": expected,
              "start": (oldest + shift).isoformat(), "end": (newest + shift).isoformat(), "shifted_days": shift.days}
    print(f"{size} (real): {len(ids)} car parks, {expected:,} readings, shifted {shift.days} days")

    def stream():
        """Yield every selected real reading, shifted forward by whole weeks to end near today."""
        reader = MongoClient(c.MONGO_URL, tz_aware=True)
        try:
            cursor = reader[ARCHIVE_DB].availability_readings.find(query, {"_id": 0}, batch_size=10_000)
            if ordered:
                cursor = cursor.sort([("lot_type", 1), ("timestamp", 1)]).hint(TIME_ORDER)
            for d in cursor:
                yield d["carpark_id"], d["timestamp"] + shift, d["available"], d["total"]
        finally:
            reader.close()
    write_both(report, stream, expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("setup", "load", "import-archive"))
    parser.add_argument("--size", choices=tuple(c.SIZES), default="1M")
    parser.add_argument("--source", choices=("synthetic", "real"), default="synthetic")
    parser.add_argument("--raw-dir", help="import-archive: folder of saved snapshot files")
    args = parser.parse_args()
    if args.command == "setup":
        setup()
    elif args.command == "import-archive":
        import_archive(args.raw_dir or sys.exit("--raw-dir is required"))
    else:
        load(args.size, args.source)
