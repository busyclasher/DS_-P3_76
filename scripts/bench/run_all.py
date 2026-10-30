"""B-16: run the whole benchmark suite with one command and regenerate every result.

  python -m scripts.bench.run_all                 # all sizes, then the application benchmarks
  python -m scripts.bench.run_all --sizes 1M 5M   # quicker partial run
  python -m scripts.bench.run_all --skip-app      # database benchmarks only
  python -m scripts.bench.run_all --source real --raw-dir /path/to/raw   # the real one-year archive

Order: start the databases, install the schema and reference data, then for each size load
the data from scratch and run B-06, B-07, B-08, B-11 and B-12. After the last size it runs the
size-independent B-09 and B-10, then B-13 and B-14 at the largest size. Last, it reloads the
harness size (5M by default) and runs B-05, the team's benchmark_history.py. That harness insists
on 30 timed runs of every strategy and a 60-second limit per MongoDB aggregation, and at full size
its raw-reading strategies exceed that limit on this resource budget (B-07 measured 45 s for 20
car parks; the harness uses 70), so it cannot complete there. Previous B results are replaced;
the A parity results are left as they are.
"""
import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime

from . import b06_history, b07_aggregation, b08_latest, b09_nearby, b10_writes, b11_storage, b12_timeseries
from . import a07_matview, b13_api, b14_concurrency, config as c, data, infra
from .common import RESULTS
from .server import api

PER_SIZE = (("B-06", b06_history.run), ("B-07", b07_aggregation.run), ("B-08", b08_latest.run),
            ("B-11", b11_storage.run), ("B-12", b12_timeseries.run))


def log(message):
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


def clear():
    for path in RESULTS.glob("B-*"):
        if path.name.startswith("B-01"):
            continue
        path.unlink()
    shutil.rmtree(RESULTS / "plans", ignore_errors=True)
    (RESULTS / "datasets.jsonl").unlink(missing_ok=True)


def harness(size):
    """B-05: the team's benchmark_history.py with its API option, against the benchmark databases."""
    with api() as base:
        result = subprocess.run([sys.executable, "-m", "scripts.benchmark_history", "--api-base", base],
                                cwd=data.ROOT, env=data.bench_env(), capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit("benchmark_history.py failed:\n" + result.stderr[-3000:])
    output = json.loads(result.stdout)
    output["size"] = size
    (RESULTS / "B-05-benchmark-history.json").write_text(json.dumps(output, indent=2, default=str) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sizes", nargs="+", choices=tuple(c.SIZES), default=list(c.SIZES))
    parser.add_argument("--skip-app", action="store_true", help="skip B-05, B-13 and B-14")
    parser.add_argument("--source", choices=("synthetic", "real"), default="synthetic",
                        help="synthetic readings (default) or the real archive, once it has been imported")
    parser.add_argument("--raw-dir", help="with --source real: import this snapshot folder first")
    parser.add_argument("--harness-size", choices=tuple(c.SIZES), default="5M",
                        help="dataset size for B-05, the team harness (it cannot finish at full size)")
    args = parser.parse_args()
    timings, started = {}, time.perf_counter()

    def step(name, fn, *a):
        log(f"{name} ...")
        t0 = time.perf_counter(); fn(*a); timings[name] = round(time.perf_counter() - t0, 1)
        log(f"{name} done in {timings[name]} s")

    infra.up()
    step("setup", data.setup)
    if args.source == "real" and args.raw_dir:
        step("import archive", data.import_archive, args.raw_dir)
    clear()
    for size in args.sizes:
        step(f"load {size}", data.load, size, args.source)
        for name, fn in PER_SIZE:
            step(f"{name} {size}", fn, size)
    step("B-09", b09_nearby.run)
    step("B-10", b10_writes.run)
    if not args.skip_app:
        largest = args.sizes[-1]
        step(f"B-13 {largest}", b13_api.run, largest)
        step(f"B-14 {largest}", b14_concurrency.run, largest)
        size = args.harness_size
        step(f"load {size} for B-05", data.load, size, args.source)
        step(f"summaries {size}", a07_matview.mongo_rebuild_seconds)
        step(f"B-05 {size}", harness, size)
    timings["total"] = round(time.perf_counter() - started, 1)
    (RESULTS / "B-16-run-log.json").write_text(json.dumps({"finished": datetime.now().isoformat(), "sizes": args.sizes,
                                                           "source": args.source,
                                                           "step_seconds": timings}, indent=2) + "\n")
    log(f"all benchmarks finished in {timings['total'] / 60:.1f} min")


if __name__ == "__main__":
    main()
