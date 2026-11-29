"""B-14: throughput with concurrent users, idle and while readings are being written.

1, 5, 10 and 20 simulated users send search requests back to back for 20 seconds each, cycling
through the five preset destinations with the default 30-day window. The "while writing" runs add
a writer that stores 2,000 readings every 5 seconds through the application's own write path
(upserts plus summary refresh), which is 60 times the real collector's rate.
Run: python -m scripts.bench.b14_concurrency --size full
"""
import argparse
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import urlopen

from app.domain import SG
from app.store import DESTINATIONS
from .common import search_arrival, dataset, stats, write_csv
from .server import api
from . import config as c, data

DURATION_S = int(os.environ.get("BENCH_DURATION_S", "20"))


def writer(stop, written):
    """Write a live-sized poll of readings repeatedly until told to stop, counting what was written."""
    os.environ.update({"DATABASE_URL": c.PG_URL, "MONGO_URL": c.MONGO_URL, "MONGO_DATABASE": c.MONGO_DB})
    from app.store import LiveStore
    store = LiveStore()
    parks = data.ordered_carparks()[:2000]
    minute = 0
    try:
        while not stop.is_set():
            stamp = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(seconds=minute)
            minute += 1
            store.write_readings([{"carpark_id": cid, "lot_type": "C", "timestamp": stamp, "available": cap // 2,
                                   "total": cap, "source": "synthetic"} for cid, cap in parks])
            written.append(len(parks))
            stop.wait(5)
    finally:
        store.close()


def load(base, users, arrival):
    """Run this many simulated users issuing searches for DURATION_S; returns their timings and errors."""
    urls = [base + "/api/search?" + urlencode({"destination": d["name"], "arrival": arrival, "duration": 120,
                                                "radius": 1500, "history_days": 30}) for d in DESTINATIONS]
    deadline = time.perf_counter() + DURATION_S

    def user(u):
        """One user's loop of searches across the destinations."""
        times, errors, i = [], 0, u
        while time.perf_counter() < deadline:
            t0 = time.perf_counter()
            try:
                with urlopen(urls[i % len(urls)], timeout=60) as response:
                    response.read()
                times.append((time.perf_counter() - t0) * 1000)
            except OSError:
                errors += 1
            i += 1
        return times, errors
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=users) as pool:
        results = list(pool.map(user, range(users)))
    elapsed = time.perf_counter() - started
    times = [t for r in results for t in r[0]]
    return times, sum(r[1] for r in results), elapsed


def run(size, at=None):
    """Measure throughput and latency for 1 to 20 users, idle and while readings are written."""
    info = dataset(size)
    arrival = search_arrival(at)
    day = f"{datetime.now(SG):%Y-%m-%d}"
    rows = []
    with api() as base:
        load(base, 2, arrival)  # warm-up
        for mode in ("idle", "while writing"):
            for users in (1, 5, 10, 20):
                stop, written = threading.Event(), []
                thread = threading.Thread(target=writer, args=(stop, written), daemon=True) if mode != "idle" else None
                if thread:
                    thread.start()
                    time.sleep(1)
                times, errors, elapsed = load(base, users, arrival)
                if thread:
                    stop.set()
                    thread.join()
                st = stats(times)
                rows.append({"run_date": day, "size": size, "readings": info["readings"], "mode": mode, "users": users,
                             "requests": len(times), "errors": errors, "requests_per_second": round(len(times) / elapsed, 1),
                             "p50_ms": st["p50_ms"], "p95_ms": st["p95_ms"], "max_ms": st["max_ms"],
                             "readings_written": sum(written), "samples_ms": st["samples_ms"]})
                print({k: v for k, v in rows[-1].items() if k != "samples_ms"})
    write_csv("B-14-concurrency", rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", required=True)
    parser.add_argument("--arrival", help="search arrival as HH:MM Singapore time (default: one hour from now)")
    args = parser.parse_args()
    run(args.size, args.arrival)
