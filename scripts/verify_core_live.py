"""Read-only API evidence for ParkSmart SG's six core parking functions.

Requires an already-running live stack. It never starts services or writes data.
This is a functional smoke check, not a latency or forecast-accuracy benchmark.
"""
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, quote
from urllib.request import urlopen
from zoneinfo import ZoneInfo

SG = ZoneInfo("Asia/Singapore")
DESTINATIONS = ("Tiong Bahru Market", "Chinatown", "Toa Payoh Central",
                "Tampines Central", "Jurong East")
WINDOWS = (7, 30, 90, 365)


def get_json(base, path):
    """GET an API path and decode its JSON."""
    with urlopen(base.rstrip("/") + path, timeout=90) as response:
        return json.load(response)


def search_path(destination, arrival, days):
    """The search URL for a destination, arrival and history window."""
    return "/api/search?" + urlencode({"destination": destination,
        "arrival": arrival.isoformat(), "duration": 120, "radius": 1500,
        "history_days": days})


def summarize_search(data):
    """How many results have a current reading, a historical forecast and a known cost."""
    results = data["results"]
    latest = sum(row["availability"]["available"] is not None for row in results)
    historical = sum(row["prediction"]["sample_days"] >= 2 for row in results)
    costs = sum(isinstance(row["cost"]["amount"], (int, float))
                and row["cost"]["amount"] >= 0 for row in results)
    return {"results": len(results), "with_latest_availability": latest,
            "with_cost_estimate": costs, "with_two_or_more_forecast_sample_days": historical,
            "with_verified_tariff": sum(bool(row["cost"].get("verified")) for row in results),
            "ranked_by_descending_score": all(results[i]["score"] >= results[i + 1]["score"]
                                              for i in range(len(results) - 1)),
            "within_requested_radius": all(row["distance_m"] <= 1500 for row in results),
            "has_fresh_latest_reading": any(row["availability"]["available"] is not None
                                            and not row["availability"]["stale"] for row in results)}


def inspect(base, now=None):
    """Check the six core functions against a running live API and return the evidence."""
    now = now or datetime.now(timezone.utc)
    arrival = now.astimezone(SG) + timedelta(hours=1)
    health = get_json(base, "/api/health")
    if health.get("mode") != "live":
        raise RuntimeError("The API is not in live mode; synthetic demo data cannot verify live requirements")
    searches = {}
    selected = None
    for destination in DESTINATIONS:
        data = get_json(base, search_path(destination, arrival, 30))
        if data.get("mode") != "live" or data.get("history_days") != 30:
            raise AssertionError("Unexpected search mode or window")
        searches[destination] = summarize_search(data)
        if selected is None and data["results"]:
            selected = (destination, data["results"][0]["id"])
    windows, charts = {}, {}
    if selected:
        destination, ident = selected
        for days in WINDOWS:
            search = get_json(base, search_path(destination, arrival, days))
            if search.get("history_days") != days:
                raise AssertionError("Search returned the wrong history window")
            windows[str(days)] = summarize_search(search)
            chart = get_json(base, "/api/carparks/" + quote(ident, safe="") +
                             "/history?" + urlencode({"weekday": arrival.weekday(),
                                                       "history_days": days}))
            if chart.get("history_days") != days or len(chart.get("points", [])) != 24:
                raise AssertionError("History chart did not return 24 points for the requested window")
            charts[str(days)] = {"carpark_id": ident,
                "hours_with_observations": sum(point["available_percent"] is not None
                                                for point in chart["points"]),
                "maximum_sample_days_at_an_hour": max(point["sample_days"]
                                                      for point in chart["points"])}
    summaries = list(searches.values())
    evidence = {
        "nearby_search": any(row["results"] > 0 and row["within_requested_radius"]
                             for row in summaries),
        "current_availability": any(row["has_fresh_latest_reading"] for row in summaries),
        "cost_estimation": any(row["with_cost_estimate"] > 0 for row in summaries),
        "historical_analysis": any(row["hours_with_observations"] > 0 for row in charts.values()),
        "arrival_forecast_from_history": any(
            row["with_two_or_more_forecast_sample_days"] > 0 for row in summaries),
        "ranking": any(row["results"] > 1 and row["ranked_by_descending_score"]
                       for row in summaries),
    }
    return {"checked_at_utc": now.isoformat(), "mode": "live",
            "scope": "read-only functional smoke check; no accuracy or p95 claim",
            "searches_30_days": searches, "selected_carpark": selected[1] if selected else None,
            "selected_destination_windows": windows, "history_charts": charts,
            "six_function_evidence": evidence,
            "status": "ALL SIX OBSERVED" if all(evidence.values()) else "EVIDENCE GAPS",
            "gaps": [name for name, observed in evidence.items() if not observed],
            "limitations": ["A returned forecast is not proof of prediction accuracy.",
                            "One run is not a latency benchmark or evidence of complete history.",
                            "Unverified tariffs remain estimates."]}


def main():
    """Print the evidence report for the given API, exiting non-zero on failure."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base", default="http://localhost:8765")
    args = parser.parse_args()
    try:
        report = inspect(args.api_base)
    except Exception as exc:
        print(json.dumps({"status": "UNVERIFIED", "error": type(exc).__name__ + ": " + str(exc)}, indent=2))
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "ALL SIX OBSERVED" else 1


if __name__ == "__main__":
    sys.exit(main())
