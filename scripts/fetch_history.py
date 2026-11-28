"""Save historical HDB availability snapshots from data.gov.sg for the backfill command.

data.gov.sg serves the car park availability snapshot for any past time
(`?date_time=`). This saves one snapshot per step as
`<out>/YYYY-MM-DD/HH/snapshot-YYYY-MM-DDTHH-MM.json.gz`, the layout
`python -m app.ingest backfill` reads, so every reading still goes through the
same validation as live polling (stale sensors, bad counts) when it is loaded.

Resumable: existing files are skipped. Rate limits (HTTP 429) and server errors
back off and retry; a snapshot that still fails is reported and left for a re-run.
Set DATA_GOV_API_KEY for higher rate limits.

  python -m scripts.fetch_history --start 2026-10-01T00:00 --end 2026-11-26T00:00 --out raw
"""
import argparse
import gzip
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError

from app.domain import SG
from app.ingest import fetch_availability


def stamps(start, end, step):
    """Every snapshot time from start up to, but not including, end."""
    t = start
    while t < end:
        yield t
        t += step


def target(out, t):
    """Where the snapshot for time t is saved: <out>/YYYY-MM-DD/HH/snapshot-...json.gz."""
    return out / f"{t:%Y-%m-%d}" / f"{t:%H}" / f"snapshot-{t:%Y-%m-%dT%H-%M}.json.gz"


def fetch_one(out, t, attempts=6):
    """Download and save one snapshot unless it is already on disk.

    Rate limits and server errors are retried with a doubling delay. Returns 'saved', 'skipped',
    'empty' or a failure reason.
    """
    path = target(out, t)
    if path.exists():
        return "skipped"
    delay = 5
    for _ in range(attempts):
        try:
            payload = fetch_availability(f"{t:%Y-%m-%dT%H:%M:%S}")
            items = payload.get("items") if isinstance(payload, dict) else None
            if not items or not items[0].get("carpark_data"):
                return "empty"          # no snapshot for that time: nothing to save
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix(".part")
            with gzip.open(partial, "wt", encoding="utf-8") as sink:
                json.dump(payload, sink)
            partial.replace(path)
            return "saved"
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504):
                return f"failed HTTP {exc.code}"
        except (URLError, TimeoutError, OSError, ValueError):
            pass
        time.sleep(delay)
        delay = min(delay * 2, 120)
    return "failed after retries"


def main(argv=None):
    """Command line: download every snapshot in the range in parallel and print the totals."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--start", required=True, help="First snapshot, Singapore time (ISO)")
    parser.add_argument("--end", required=True, help="Exclusive end, Singapore time (ISO)")
    parser.add_argument("--step-minutes", type=int, default=15)
    parser.add_argument("--out", default="raw")
    parser.add_argument("--workers", type=int, default=2, help="Parallel requests, at most 8 (be gentle; default 2)")
    args = parser.parse_args(argv)
    start = datetime.fromisoformat(args.start).replace(tzinfo=SG)
    end = datetime.fromisoformat(args.end).replace(tzinfo=SG)
    if end > datetime.now(SG):
        end = datetime.now(SG)
    out = Path(args.out)
    todo = list(stamps(start, end, timedelta(minutes=args.step_minutes)))
    counts, began = {}, time.time()
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 8))) as pool:
        futures = {pool.submit(fetch_one, out, t): t for t in todo}
        for n, future in enumerate(as_completed(futures), 1):
            result = future.result()
            counts[result] = counts.get(result, 0) + 1
            if result.startswith("failed"):
                print(f"{futures[future]:%Y-%m-%d %H:%M} {result}", file=sys.stderr, flush=True)
            if n % 200 == 0 or n == len(todo):
                rate = n / max(time.time() - began, 1)
                print(f"{n}/{len(todo)} {counts} ~{(len(todo) - n) / rate / 60:.0f} min left", file=sys.stderr, flush=True)
    print(json.dumps({"snapshots": len(todo), **counts}))
    return 0 if not any(key.startswith("failed") for key in counts) else 1


if __name__ == "__main__":
    raise SystemExit(main())
