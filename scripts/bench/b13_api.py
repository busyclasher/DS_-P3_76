"""B-13: end-to-end API latency, and whether the one-second 95th-percentile target holds.

Times the real search and history-chart endpoints over the benchmark databases for the
30, 90 and 365-day windows: search from all five preset destinations, and the chart for the
car park nearest Tiong Bahru. 5 warm-up and 30 timed requests per case.
Run: python -m scripts.bench.b13_api --size full
"""
import argparse
import json
import time
from datetime import datetime
from urllib.parse import urlencode
from urllib.request import urlopen

from app.domain import SG
from app.store import DESTINATIONS
from .common import search_arrival, dataset, nearest_ids, stats, write_csv
from .server import api


def get(url):
    """GET a URL and decode its JSON."""
    with urlopen(url, timeout=60) as response:
        return json.load(response)


def sample(url, warmups=5, runs=30):
    """Timing statistics of a URL after warm-ups, with the last response body."""
    for _ in range(warmups):
        body = get(url)
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        body = get(url)
        times.append((time.perf_counter() - t0) * 1000)
    return stats(times), body


def run(size, at=None):
    """Time search for every destination and the history chart at each window, against the 1 s target."""
    info = dataset(size)
    arrival = search_arrival(at)
    chart_id = nearest_ids(1)[0]
    day = f"{datetime.now(SG):%Y-%m-%d}"
    rows = []
    with api() as base:
        for days in (30, 90, 365):
            search_all = []
            for dest in DESTINATIONS:
                url = base + "/api/search?" + urlencode({"destination": dest["name"], "arrival": arrival, "duration": 120,
                                                          "radius": 1500, "history_days": days})
                st, body = sample(url)
                with_history = sum(1 for r in body["results"] if r["prediction"].get("sample_days", 0) >= 2)
                rows.append({"run_date": day, "size": size, "readings": info["readings"], "endpoint": "/api/search", "case": dest["name"],
                             "history_days": days, "results": len(body["results"]), "results_with_history": with_history, **st,
                             "meets_1s_p95": st["p95_ms"] < 1000})
                search_all.append(st["p95_ms"])
            url = base + f"/api/carparks/{chart_id}/history?" + urlencode({"weekday": datetime.now(SG).weekday(), "history_days": days})
            st, body = sample(url)
            rows.append({"run_date": day, "size": size, "readings": info["readings"], "endpoint": "/api/carparks/{ident}/history",
                         "case": chart_id, "history_days": days, "results": len(body.get("points", [])), **st,
                         "meets_1s_p95": st["p95_ms"] < 1000})
    write_csv("B-13-api", rows)
    for r in rows:
        print(r["endpoint"], "|", r["case"], "|", r["history_days"], "days | results", r["results"], "| p50", r["p50_ms"], "| p95", r["p95_ms"], "| under 1 s:", r["meets_1s_p95"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", required=True)
    parser.add_argument("--arrival", help="search arrival as HH:MM Singapore time (default: one hour from now)")
    args = parser.parse_args()
    run(args.size, args.arrival)
