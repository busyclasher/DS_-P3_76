"""Headline results table for docs/benchmarks/README.md, generated from the result CSVs.

  python -m scripts.bench.summary            # print the table
  python -m scripts.bench.summary --readme   # replace the first results table in docs/benchmarks/README.md

Each row picks one headline case per benchmark at the largest size measured; the CSVs hold
every case and the findings explain them.
"""
import argparse
import csv
import json
from datetime import datetime

from app.domain import SG
from .common import RESULTS
from .data import ROOT

HEADER = ["| Date | Task | Database | Data size | Index | Median | p95 | Notes |", "|---|---|---|---|---|---|---|---|"]
ORDER = ["1M", "5M", "20M", "full"]


def rows(name):
    """Rows of a result CSV, or an empty list if it has not been produced."""
    path = RESULTS / f"{name}.csv"
    return list(csv.DictReader(path.open(newline=""))) if path.exists() else []


def largest(table):
    """The largest dataset size in the rows."""
    sizes = {r["size"] for r in table}
    return max(sizes, key=ORDER.index) if sizes else None


def ms(value):
    """Format milliseconds, switching to seconds from one second."""
    if value in (None, ""):
        return "-"
    value = float(value)
    return f"{value / 1000:.1f} s" if value >= 1000 else f"{value:.1f} ms"


def millions(readings):
    """Format a reading count in millions, for example 79.3M."""
    return f"{int(readings) / 1e6:.1f}M"


def pick(found_in, **match):
    """The last row matching every given field; stops with an error if there is none."""
    found = [r for r in found_in if all(r.get(k) == v for k, v in match.items())]
    if not found:
        raise SystemExit(f"no result for {match}")
    return found[-1]


def table(date):
    """The headline results table as Markdown rows, one or more per task, each starting with its date."""
    out = []
    line = lambda *cells, on=date: out.append("| " + " | ".join([on, *cells]) + " |")
    dated = lambda iso: f"{datetime.fromisoformat(iso).astimezone(SG):%-d %b %Y}" if "T" in iso else \
        f"{datetime.fromisoformat(iso):%-d %b %Y}"   # results taken after the full run carry their own date

    path = RESULTS / "A-06-managed-pricing.json"
    if path.exists():
        a06 = json.loads(path.read_text())
        for stay in ("weekday 08:30, 2 h", "weekday 21:00, 10 h (overnight)"):
            case = max((c for c in a06["cases"] if c["vehicle"] == "C" and c["stay"] == stay), key=lambda c: c["car_parks"])
            line("A-06", "PostgreSQL", f"{case['car_parks']} car parks", "-", ms(case["sql"]["p50_ms"]), ms(case["sql"]["p95_ms"]),
                 f"Managed SQL pricing for one search: {case['destination']}, {stay}; Python estimator "
                 f"{ms(case['python']['p50_ms'])}; {a06['quotes_compared']:,} quotes "
                 f"{'identical' if a06['all_identical'] else 'NOT identical'}", on=dated(a06["run"]))

    path = RESULTS / "B-05-benchmark-history.json"
    if path.exists():
        b05 = json.loads(path.read_text())
        most = max(b05["results"]["365"]["forecast"], key=int)
        forecast = b05["results"]["365"]["forecast"][most]
        line("B-05", "MongoDB", b05["size"], "yes", ms(forecast["summary"]["p50_ms"]), ms(forecast["summary"]["p95_ms"]),
             f"Summaries, {most} car parks, 365-day forecast; raw strategy {ms(forecast['raw']['p50_ms'])}")

    t = rows("B-06-history")
    size = largest(t)
    for database in ("PostgreSQL", "MongoDB"):
        r = pick(t, size=size, case="1 car park, 365 days", database=database, index="yes")
        line("B-06", database, millions(r["readings"]), "yes", ms(r["p50_ms"]), ms(r["p95_ms"]), "History, 1 car park, 365 days")

    t = rows("B-07-aggregation")
    size = largest(t)
    for database, variant in (("PostgreSQL", "GROUP BY on raw readings"), ("PostgreSQL", "materialized view"),
                              ("MongoDB", "pipeline on raw readings"), ("MongoDB", "pipeline on hourly summaries")):
        r = pick(t, size=size, case="20 car parks, 365 days", database=database, variant=variant, index="yes")
        line("B-07", database, millions(r["readings"]), "yes", ms(r["p50_ms"]), ms(r["p95_ms"]),
             f"Weekday and hour profile, 20 car parks, 365 days: {variant}")

    t = rows("B-08-latest")
    size = largest(t)
    # 70 car parks, or the most a small dataset has.
    case = max({r["case"] for r in t if r["size"] == size}, key=lambda c: int(c.split()[0]))
    for database, variant in (("PostgreSQL", "distinct_on"), ("PostgreSQL", "lateral"), ("MongoDB", "LiveStore.latest (current app)"),
                              ("MongoDB", "find_one per car park (app, 4 to 8 Nov)")):
        r = pick(t, size=size, case=case, database=database, variant=variant, index="yes")
        line("B-08", database, millions(r["readings"]), "yes", ms(r["p50_ms"]), ms(r["p95_ms"]),
             f"Latest reading, {case}: {variant}")

    t = rows("B-09-nearby")
    for name in dict.fromkeys(r["table"] for r in t):
        for variant, index in (("Python filter over all rows (app, destination by name)", "not used"),
                               ("SQL box, then Python distance (app, destination by coordinates)", "yes"),
                               ("SQL box and Haversine", "yes")):
            r = pick(t, table=name, case="Tiong Bahru, 1.5 km", variant=variant, index=index)
            line("B-09", "PostgreSQL", f"{int(r['table_rows']):,} car parks", index, ms(r["p50_ms"]), ms(r["p95_ms"]),
                 f"Nearby search, 1.5 km: {variant}")

    for r in rows("B-10-writes"):
        if r["test"].startswith("30 batches") and (r["index"] == "yes" or r["index"].startswith("application's")):
            index = "yes" if r["index"] == "yes" else "all app indexes"
            line("B-10", r["database"], "2,000 per batch", index, ms(r["p50_ms"]), ms(r["p95_ms"]),
                 f"{r['method']}: {int(r['rows_per_second']):,} rows/s")

    capacity = {(r["path"], r["part"]): r for r in rows("B-10-capacity-sync")}
    for path, write in (("collector poll (write_readings)", "MongoDB upsert"), ("backfill batch (insert_readings)", "MongoDB insert_many")):
        if (path, "capacity sync") in capacity:
            sync, whole, mongo_part = capacity[path, "capacity sync"], capacity[path, "whole call"], capacity[path, write]
            line("B-10", "Both", f"{int(sync['rows_per_call']):,} per call", "all app indexes", ms(sync["p50_ms"]), ms(sync["p95_ms"]),
                 f"Capacity sync in a {path.split(' (')[0]}; whole call {ms(whole['p50_ms'])}, {write} {ms(mongo_part['p50_ms'])}",
                 on=dated(sync["run_date"]))

    t = rows("B-11-storage")
    size = largest(t)
    if size:
        r = pick(t, size=size)
        line("B-11", "Both", millions(r["readings"]), "yes", "-", "-",
             f"Storage: PostgreSQL {r['postgres_bytes_per_reading']} bytes per reading ({r['postgres_total_mb']} MB), "
             f"MongoDB {r['mongo_bytes_per_reading']} ({r['mongo_total_mb']} MB)")

    t = rows("B-12-timeseries")
    size = largest(t)
    for database, variant in (("PostgreSQL", "B-tree on ts"), ("PostgreSQL", "BRIN on ts"),
                              ("MongoDB", "normal collection + timestamp index"), ("MongoDB", "native time-series collection")):
        r = pick(t, size=size, case="all car parks, 1 day", database=database, variant=variant)
        line("B-12", database, millions(r["readings"]), "yes", ms(r["p50_ms"]), ms(r["p95_ms"]), f"All car parks, one day: {variant}")

    t = [r for r in rows("B-13-api") if r["endpoint"] == "/api/search"]
    if t:
        size = largest(t)
        r = max((r for r in t if r["size"] == size), key=lambda r: float(r["p95_ms"]))
        met = all(r2["meets_1s_p95"] == "True" for r2 in rows("B-13-api") if r2["size"] == size)
        line("B-13", "Both", millions(r["readings"]), "yes", ms(r["p50_ms"]), ms(r["p95_ms"]),
             f"Slowest search ({r['case']}, {r['history_days']} days); one-second target {'met' if met else 'not met'}",
             on=dated(r["run_date"]) if r.get("run_date") else date)

    t = rows("B-14-concurrency")
    if t:
        size = largest(t)
        for mode in ("idle", "while writing"):
            r = pick(t, size=size, mode=mode, users="20")
            line("B-14", "Both", millions(r["readings"]), "yes", ms(r["p50_ms"]), ms(r["p95_ms"]),
                 f"20 users, {mode}: {r['requests_per_second']} requests/s, {int(r['errors']):,} errors",
                 on=dated(r["run_date"]) if r.get("run_date") else date)
    return HEADER + out


def run_date():
    """The date the run's manifest was written, in Singapore time."""
    path = RESULTS / "manifest.json"
    stamp = datetime.fromisoformat(json.loads(path.read_text())["written"]) if path.exists() else datetime.now(SG)
    return f"{stamp.astimezone(SG):%-d %b %Y}"


def write_readme(lines):
    """Replace the results table in docs/benchmarks/README.md with these rows."""
    path = ROOT / "docs" / "benchmarks" / "README.md"
    text = path.read_text().split("\n")
    start = next(i for i, l in enumerate(text) if l.startswith("| Date | Task |"))
    end = start
    while end < len(text) and text[end].startswith("|"):
        end += 1
    path.write_text("\n".join(text[:start] + lines + text[end:]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--readme", action="store_true", help="replace the first results table in docs/benchmarks/README.md")
    lines = table(run_date())
    if parser.parse_args().readme:
        write_readme(lines)
    print("\n".join(lines))
