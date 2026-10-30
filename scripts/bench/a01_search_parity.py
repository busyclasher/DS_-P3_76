"""A-01: search through the carpark_search view returns exactly what main's direct joins return.

Two checks on a live database:
  1. carparks(): the store's query (the view for cars, the tariff junction for motorcycles)
     against main's direct join, row for row, for cars and motorcycles.
  2. /api/search: a server running main's code (the reference) against a server running this
     branch (the candidate), on the same database, for every preset destination, cars and
     motorcycles, 30 and 365 days of history. Only each response's own clock fields differ.

Stop the collector first so both servers read the same data. Run inside the api container,
with main's app folder served on another port:
  git archive origin/main app | docker exec -i parksmart-baseline-api-1 sh -c 'mkdir -p /tmp/main && tar -x -C /tmp/main'
  docker exec -d parksmart-baseline-api-1 sh -c 'cd /tmp/main && python -m uvicorn app.main:app --port 8001'
  docker cp scripts/bench/a01_search_parity.py parksmart-baseline-api-1:/tmp/
  docker exec parksmart-baseline-api-1 python /tmp/a01_search_parity.py > docs/benchmarks/results/A-01-search-parity.json
"""
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import urlopen

sys.path.insert(0, "/app")
from app.domain import SG  # noqa: E402
from app.store import DESTINATIONS, LiveStore  # noqa: E402

VOLATILE = {"generated_at", "window_start", "window_end"}   # the request's own clock time

MAIN_SQL = ("SELECT c.id,c.address,c.lat,c.lon,o.name AS operator,c.type,c.night_parking,c.short_term,r.rules AS rate,"
            "p.name AS planning_area FROM carpark c JOIN operator o ON o.id=c.operator_id {tariff} "
            "LEFT JOIN carpark_area a ON a.carpark_id=c.id LEFT JOIN planning_area p ON p.id=a.planning_area_id "
            "LEFT JOIN carpark_management m ON m.carpark_id=c.id WHERE COALESCE(m.active,TRUE)")
TARIFF = {"C": "JOIN rate_schedule r ON r.id=c.rate_id",
          "M": "JOIN carpark_tariff t ON t.carpark_id=c.id AND t.vehicle_category_id='M' JOIN rate_schedule r ON r.id=t.rate_id"}


def stable(value):
    if isinstance(value, dict):
        return {k: stable(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [stable(v) for v in value]
    return value


def get(base, path, params):
    with urlopen(f"{base}{path}?{urlencode(params)}", timeout=60) as response:
        return stable(json.load(response))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reference", default="http://127.0.0.1:8001", help="server running main's code")
    parser.add_argument("--candidate", default="http://127.0.0.1:8000", help="server running this branch")
    args = parser.parse_args()
    from psycopg.rows import dict_row
    out = {"run": datetime.now(timezone.utc).isoformat(), "query_level": {}, "api": []}
    store = LiveStore()
    for vehicle in ("C", "M"):
        candidate = sorted(store.carparks(vehicle), key=lambda r: r["id"])
        with store.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(MAIN_SQL.format(tariff=TARIFF[vehicle]))
            reference = sorted(cur.fetchall(), key=lambda r: r["id"])
        out["query_level"][vehicle] = {"rows": len(candidate), "identical": candidate == reference}
    store.close()
    arrival = (datetime.now(SG) + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0).isoformat()
    for dest in DESTINATIONS:
        for vehicle in ("C", "M"):
            for days in (30, 365):
                params = {"destination": dest["name"], "arrival": arrival, "duration": 120, "radius": 1500,
                          "history_days": days, "vehicle": vehicle}
                # Windows start at request time, so two requests a few ms apart can differ at the window's
                # oldest edge. Up to 3 attempts; the control compares the candidate with itself.
                for attempt in range(1, 4):
                    a, b = get(args.reference, "/api/search", params), get(args.candidate, "/api/search", params)
                    if a == b:
                        break
                control = get(args.candidate, "/api/search", params) == get(args.candidate, "/api/search", params)
                out["api"].append({"destination": dest["name"], "vehicle": vehicle, "history_days": days,
                                   "results": len(b["results"]), "identical": a == b, "attempts": attempt,
                                   "control_candidate_vs_itself_identical": control})
    out["arrival"] = arrival
    out["ignored_fields"] = sorted(VOLATILE)
    out["all_identical"] = all(v["identical"] for v in out["query_level"].values()) and all(r["identical"] for r in out["api"])
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
