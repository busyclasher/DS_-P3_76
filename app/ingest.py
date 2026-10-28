"""Run with python -m app.ingest init|reference FILE|reference-auto|once|poll|backfill [DIR]|summaries."""
import argparse
import io
import csv
import gzip
import json
import logging
import os
import time
import ssl
import certifi
from datetime import datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode, urlparse
from .domain import SG, parse_time
from .store import LiveStore
from .monitoring import collect_once, track_job

API = "https://api.data.gov.sg/v1/transport/carpark-availability"
# A sensor whose last update is this much older than the snapshot has stopped
# reporting; the feed keeps repeating its last value (some date back to 2018).
STALE_MINUTES = 30
BATCH_ROWS = 20000
log = logging.getLogger(__name__)

def fetch_availability(at=None):
    headers = {"User-Agent": "ParkSmartSG/0.1", "Accept": "application/json"}
    if os.environ.get("DATA_GOV_API_KEY"): headers["x-api-key"] = os.environ["DATA_GOV_API_KEY"]
    with urlopen(Request(API + ("?" + urlencode({"date_time": at}) if at else ""), headers=headers), timeout=25, context=ssl.create_default_context(cafile=certifi.where())) as response:
        return json.load(response)

def normalize(payload):
    if not isinstance(payload.get("items"), list) or not payload["items"]:
        raise ValueError("Availability response contains no items")
    rows, rejected = [], 0
    for item in payload["items"]:
        snapshot = parse_time(item["timestamp"]) if item.get("timestamp") else None
        for park in item.get("carpark_data", []):
            for info in park.get("carpark_info", []):
                if info.get("lot_type") != "C": continue
                try:
                    available, total = int(info["lots_available"]), int(info["total_lots"])
                    stamp = parse_time(park["update_datetime"])
                    ident = park["carpark_number"]
                    if not ident or not 0 <= available <= total or total <= 0 or stamp > datetime.now(SG)+timedelta(minutes=5):
                        raise ValueError("Invalid availability record")
                    if snapshot and snapshot - stamp > timedelta(minutes=STALE_MINUTES):
                        raise ValueError("Stale sensor reading")
                    rows.append({"carpark_id": ident, "timestamp": stamp, "available": available, "total": total, "lot_type": "C", "source": "data.gov.sg"})
                except (KeyError, TypeError, ValueError): rejected += 1
    if not rows: raise ValueError("No valid car availability records")
    return rows, rejected

def download_reference():
    endpoint = "https://api-open.data.gov.sg/v1/public/api/datasets/d_23f946fa557947f93a8043bbef41dd09"
    context = ssl.create_default_context(cafile=certifi.where())
    headers = {"User-Agent": "ParkSmartSG/0.1", "Accept": "application/json"}
    if os.environ.get("DATA_GOV_API_KEY"): headers["x-api-key"] = os.environ["DATA_GOV_API_KEY"]
    # Reuse the public prepared export when available; initiate only if needed.
    for attempt in range(6):
        with urlopen(Request(endpoint + "/poll-download", headers=headers), timeout=25, context=context) as response:
            result = json.load(response).get("data", {})
        if result.get("url"):
            url = result["url"]
            parsed = urlparse(url)
            if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".amazonaws.com"):
                raise ValueError("Unexpected reference download host")
            with urlopen(url, timeout=60, context=context) as response:
                return response.read().decode("utf-8-sig")
        if attempt == 0:
            with urlopen(Request(endpoint + "/initiate-download", headers=headers), timeout=25, context=context) as response:
                json.load(response)
        time.sleep(20)
    raise RuntimeError("Reference download not ready; try again later")

def load_reference(path=None, text=None):
    from pyproj import Transformer
    transform = Transformer.from_crs("EPSG:3414", "EPSG:4326", always_xy=True)
    parks = []
    with (io.StringIO(text) if text is not None else open(path, encoding="utf-8-sig", newline="")) as source:
        for row in csv.DictReader(source):
            lon, lat = transform.transform(float(row["x_coord"]), float(row["y_coord"]))
            if not (1.15 < lat < 1.5 and 103.55 < lon < 104.15):
                raise ValueError(f"Coordinates outside Singapore: {row['car_park_no']}")
            parks.append({"id": row["car_park_no"], "address": row["address"], "lat": lat, "lon": lon,
                          "type": row["car_park_type"], "night_parking": row["night_parking"], "short_term": row["short_term_parking"]})
    if not parks: raise ValueError("Reference CSV is empty")
    return parks

def load_backfill(store, root, progress=None):
    """Load saved API snapshots (*.json.gz, as written by backfill.py) into MongoDB.

    Reads local files only; it makes no API requests. Each snapshot goes through
    normalize(), so the same validation applies as for live polling. Safe to
    re-run: readings already stored are skipped by the unique index.
    """
    files = sorted(Path(root).rglob("*.json.gz"))
    if not files: raise ValueError(f"No *.json.gz snapshot files found under {root}")
    log.info("Loading %s snapshot files from %s", len(files), root)
    totals = {"inserted": 0, "duplicates": 0, "rejected": 0, "unreadable_files": 0}
    if progress: progress(dict(totals, files_processed=0, files_total=len(files)))
    batch, started = [], time.time()
    def flush():
        inserted, duplicates = store.insert_readings(batch)
        totals["inserted"] += inserted
        totals["duplicates"] += duplicates
        batch.clear()
    for n, path in enumerate(files, 1):
        try:
            with gzip.open(path, "rt", encoding="utf-8") as source:
                rows, rejected = normalize(json.load(source))
            batch.extend(rows)
            totals["rejected"] += rejected
        except (ValueError, OSError, EOFError) as error:
            totals["unreadable_files"] += 1
            log.debug("Skipped %s: %s", path, error)
        if len(batch) >= BATCH_ROWS: flush()
        if n % 500 == 0 or n == len(files):
            elapsed = time.time() - started
            log.info("%5.1f%% | %s/%s files | %s inserted, %s already stored, %s rejected | about %.0f min left",
                     100*n/len(files), n, len(files), totals["inserted"], totals["duplicates"], totals["rejected"],
                     elapsed/n*(len(files)-n)/60)
            if progress: progress(dict(totals, files_processed=n, files_total=len(files)))
    flush()
    if progress: progress(dict(totals, files_processed=len(files), files_total=len(files)))
    return totals

def rebuild_summaries(store, report_progress=None):
    started = time.time()
    def progress(n, total):
        if n % 100 == 0 or n == total:
            elapsed = time.time() - started
            log.info("Summaries: %s/%s car parks | about %.0f min left", n, total, elapsed/n*(total-n)/60)
            if report_progress: report_progress(n, total)
    parks = store.rebuild_summaries(progress=progress)
    log.info("Rebuilt hourly summaries for %s car parks in %.0f min", parks, (time.time()-started)/60)
    return parks


def run_managed_job(store, args):
    with track_job(store, args.command.replace('-', '_')) as job:
        if args.command == 'backfill':
            job.update('load_files', summaries_skipped=args.no_summaries)
            totals = load_backfill(store, args.file or '/data/raw',
                                  progress=lambda counts: job.update('load_files', **counts))
            job.update('load_files', **totals)
            log.info('Backfill done: %s inserted, %s already stored, %s rejected rows, %s unreadable files',
                     totals['inserted'], totals['duplicates'], totals['rejected'], totals['unreadable_files'])
            if args.no_summaries: return
        if args.command in {'backfill', 'summaries'}:
            job.update('summaries')
            parks = rebuild_summaries(store, report_progress=lambda n, total:
                                      job.update('summaries', carparks_processed=n, carparks_total=total))
            job.update('summaries', carparks_processed=parks, carparks_total=parks)
        else:
            job.update('read_reference')
            rows = load_reference(text=download_reference()) if args.command == 'reference-auto' else load_reference(args.file)
            job.update('write_reference')
            store.upsert_parks(rows)
            job.update('write_reference', reference_rows=len(rows))
            log.info('Imported %s carparks', len(rows))

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "reference", "reference-auto", "once", "poll", "backfill", "summaries"])
    parser.add_argument("file", nargs="?", help="reference: HDB CSV path; backfill: folder of snapshots (default /data/raw)")
    parser.add_argument("--no-summaries", action="store_true", help="backfill: skip rebuilding hourly summaries afterwards")
    parser.add_argument("--at", help="Historical Singapore ISO timestamp; only with once")
    args = parser.parse_args()
    if args.at and args.command != "once": parser.error("--at requires once")
    if args.command == 'reference' and not args.file: parser.error('reference requires the official HDB CSV path')
    if args.at:
        try: args.at = parse_time(args.at).strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError: parser.error("--at must be an ISO timestamp")
    store = LiveStore()
    try:
        store.initialize()
        if args.command == "init": return
        if args.command in {'backfill', 'summaries', 'reference', 'reference-auto'}:
            run_managed_job(store, args)
            return
        interval = max(60, int(os.environ.get("POLL_SECONDS", "60")))
        failures = 0
        while True:
            try:
                if args.at:
                    rows, rejected = normalize(fetch_availability(args.at))
                    store.write_readings(rows)
                else:
                    rows, rejected = collect_once(store, fetch_availability, normalize)
                log.info("Upserted %s readings; skipped %s invalid rows", len(rows), rejected)
                failures = 0
            except Exception:
                log.exception("Availability update failed; existing readings retained")
                if args.command == "once": raise
                failures += 1
            if args.command == "once": break
            time.sleep(min(900, interval*2**min(failures, 4)))
    finally: store.close()

if __name__ == "__main__": main()
