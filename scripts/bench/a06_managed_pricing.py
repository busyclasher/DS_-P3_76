"""A-06 (managed pricing): the schema release's SQL pricing against the app's Python estimator, per search.

Since the schema release, PostgreSQL can price car parks itself: app.sql_pricing.quote_carparks
resolves both vehicle categories through carpark_tariff and prices the stay with tariff_quote,
over the authoritative typed tariff tables, in one statement. Live search uses this SQL path;
the Python estimator is a compatibility oracle for this benchmark. For the car
parks one search returns (every preset destination, 1.5 km, cars and motorcycles) and three stays
(a weekday morning, a weekday night with the overnight cap, a Sunday), this checks that both give
the same quote, field for field, and times each: Python over the rows search already holds, against
one SQL round trip. Read-only.

Run inside the api container (live data has the motorcycle tariff links the benchmark data lacks):
  docker cp scripts/bench/a06_managed_pricing.py parksmart-baseline-api-1:/tmp/
  docker exec parksmart-baseline-api-1 python /tmp/a06_managed_pricing.py > A-06-managed-pricing-current.json
Keep the earlier benchmark reports as historical evidence.
"""
import json
import math
import statistics
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, "/app")
from psycopg.rows import dict_row  # noqa: E402

from app import sql_pricing  # noqa: E402
from app.domain import SG, distance_m, estimate_cost  # noqa: E402
from app.store import DESTINATIONS, LiveStore  # noqa: E402

RADIUS, WARMUPS, RUNS = 1500, 5, 30
STAYS = [("weekday 08:30, 2 h", datetime(2026, 11, 16, 8, 30, tzinfo=SG), 120),
         ("weekday 21:00, 10 h (overnight)", datetime(2026, 11, 16, 21, 0, tzinfo=SG), 600),
         ("Sunday 10:00, 3 h", datetime(2026, 11, 15, 10, 0, tzinfo=SG), 180)]


def timed(fn, *, warmups=WARMUPS, runs=RUNS):
    """Median and 95th percentile of a function's run time in milliseconds, after warm-ups."""
    for _ in range(warmups):
        fn()
    samples = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000)
    ordered = sorted(samples)
    return {"p50_ms": round(statistics.median(ordered), 3),
            "p95_ms": round(ordered[math.ceil(len(ordered) * .95) - 1], 3)}


def benchmark(store, *, warmups=WARMUPS, runs=RUNS):
    """Price each destination's candidates with SQL and Python, check they match, and time both."""
    if runs < 1 or warmups < 0:
        raise ValueError('Require positive timed runs and non-negative warm-ups')
    out = {"run": datetime.now(timezone.utc).isoformat(), "radius_m": RADIUS, "runs": runs,
           "warmups": warmups, "cases": [], "no_candidates": []}
    with store.connect() as conn:
        conn.row_factory = dict_row
        tariffs = conn.execute("SELECT count(*) AS n FROM tariff_pricing").fetchone()["n"]
        out["authoritative_tariffs"] = tariffs
        for vehicle in ("C", "M"):
            parks = store.carparks(vehicle)
            for dest in DESTINATIONS:
                rows = [p for p in parks if distance_m(dest["lat"], dest["lon"], p["lat"], p["lon"]) <= RADIUS]
                ids = [p["id"] for p in rows]
                if not rows:   # no car park within the radius has a tariff for this vehicle
                    out["no_candidates"].append({"destination": dest["name"], "vehicle": vehicle})
                    continue
                for label, arrival, minutes in STAYS:
                    python = [estimate_cost(p["rate"], arrival, minutes) for p in rows]
                    managed = sql_pricing.quote_carparks(conn, ids, vehicle, arrival, minutes)
                    mismatches = [p["id"] for p, a, b in zip(rows, python, managed)
                                  if b['carpark_id'] != p['id'] or b["status"] != "ok" or b["cost"] != a]
                    if len(managed) != len(rows):
                        mismatches.append('quote_count_mismatch')
                    out["cases"].append({
                        "destination": dest["name"], "vehicle": vehicle, "stay": label, "car_parks": len(rows),
                        "identical": not mismatches, "mismatches": mismatches[:5],
                        "python": timed(lambda: [estimate_cost(p["rate"], arrival, minutes) for p in rows],
                                        warmups=warmups, runs=runs),
                        "sql": timed(lambda: sql_pricing.quote_carparks(conn, ids, vehicle, arrival, minutes),
                                     warmups=warmups, runs=runs)})
                    conn.rollback()
    out["all_identical"] = bool(out['cases']) and all(c["identical"] for c in out["cases"])
    out["quotes_compared"] = sum(c["car_parks"] for c in out["cases"])
    return out


def main():
    """Run the benchmark on the live stack and print the result; exits 1 if any quote differs."""
    store = LiveStore()
    try:
        out = benchmark(store)
    finally:
        store.close()
    print(json.dumps(out, indent=2, default=str))
    return 0 if out['all_identical'] else 1


if __name__ == "__main__":
    raise SystemExit(main())
