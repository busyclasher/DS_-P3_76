"""Run with python -m app.ingest COMMAND. Commands:

init, reference FILE, reference-auto, once, poll, backfill [DIR], summaries,
ura (URA car parks and rates), planning-areas [FILE], tariffs (HDB tariffs).
"""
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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode, urlparse
from .domain import SG, parse_time
from .store import LiveStore
from .monitoring import collect_once, track_job
from . import areas, ura, vehicle_tariffs

API = "https://api.data.gov.sg/v1/transport/carpark-availability"
# A sensor whose last update is this much older than the snapshot has stopped
# reporting; the feed keeps repeating its last value (some date back to 2018).
STALE_MINUTES = 30
BATCH_ROWS = 20000
# HDB lot types: C car, Y motorcycle (stored as M, like URA), H heavy vehicle (not used).
HDB_LOT_TYPES = {"C": "C", "Y": "M"}
VEHICLE_OPTIONS = {"car": ("C",), "motorcycle": ("M",), "all": ("C", "M")}
log = logging.getLogger(__name__)


def fetch_availability(at=None):
    """Fetch the HDB availability snapshot from data.gov.sg, now or for a past time."""
    headers = {"User-Agent": "ParkSmartSG/0.1", "Accept": "application/json"}
    if os.environ.get("DATA_GOV_API_KEY"):
        headers["x-api-key"] = os.environ["DATA_GOV_API_KEY"]
    with urlopen(Request(API + ("?" + urlencode({"date_time": at}) if at else ""), headers=headers), timeout=25, context=ssl.create_default_context(cafile=certifi.where())) as response:
        return json.load(response)


def normalize(payload, lot_types=("C", "M")):
    """Turn an HDB availability response into readings, counting the rows it rejects.

    A row is rejected when it is malformed, has more free lots than its total, is dated in the
    future, or comes from a sensor that stopped updating more than STALE_MINUTES before the snapshot.
    """
    if not isinstance(payload.get("items"), list) or not payload["items"]:
        raise ValueError("Availability response contains no items")
    rows, rejected = [], 0
    for item in payload["items"]:
        snapshot = parse_time(item["timestamp"]) if item.get("timestamp") else None
        for park in item.get("carpark_data", []):
            for info in park.get("carpark_info", []):
                lot_type = HDB_LOT_TYPES.get(info.get("lot_type"))
                if lot_type not in lot_types:
                    continue
                try:
                    available, total = int(info["lots_available"]), int(info["total_lots"])
                    stamp = parse_time(park["update_datetime"])
                    ident = park["carpark_number"]
                    if not ident or not 0 <= available <= total or total <= 0 or stamp > datetime.now(SG) + timedelta(minutes=5):
                        raise ValueError("Invalid availability record")
                    if snapshot and snapshot - stamp > timedelta(minutes=STALE_MINUTES):
                        raise ValueError("Stale sensor reading")
                    rows.append({"carpark_id": ident, "timestamp": stamp, "available": available, "total": total, "lot_type": lot_type, "source": "data.gov.sg"})
                except (KeyError, TypeError, ValueError):
                    rejected += 1
    if not rows:
        raise ValueError("No valid availability records")
    return rows, rejected


class LiveFeed:
    """HDB availability plus, when URA_ACCESS_KEY is set, URA availability.

    URA API failures are optional. SQL capacity failures reach the job monitor."""
    def __init__(self, connect=None):
        """Collect URA availability too when a URA access key is configured."""
        self.ura = None
        if ura.access_key():
            self.ura = ura.UraFeed(connect=connect)
        else:
            log.info("URA_ACCESS_KEY not set; collecting HDB availability only")

    def fetch(self):
        """Fetch HDB availability and, if configured, URA availability; a URA failure only loses the URA part."""
        payload = {"hdb": fetch_availability(), "ura": None}
        if self.ura:
            try:
                payload["ura"] = self.ura.readings()
            except Exception:
                log.exception("URA availability update failed; HDB readings are still stored")
        return payload

    def persist_capacities(self):
        """Run after accepted raw readings are stored; SQL failures reach monitoring."""
        if self.ura:
            self.ura.persist_capacities()

    @staticmethod
    def normalize(payload):
        """Validate the HDB part of a fetched payload and add the already parsed URA readings."""
        rows, rejected = normalize(payload["hdb"])
        if payload.get("ura"):
            extra, extra_rejected = payload["ura"]
            rows, rejected = rows + extra, rejected + extra_rejected
        return rows, rejected


def download_reference(dataset="d_23f946fa557947f93a8043bbef41dd09"):
    """Download a data.gov.sg dataset file, asking for an export first if none is prepared."""
    endpoint = f"https://api-open.data.gov.sg/v1/public/api/datasets/{dataset}"
    context = ssl.create_default_context(cafile=certifi.where())
    headers = {"User-Agent": "ParkSmartSG/0.1", "Accept": "application/json"}
    if os.environ.get("DATA_GOV_API_KEY"):
        headers["x-api-key"] = os.environ["DATA_GOV_API_KEY"]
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
    """Read the HDB car park information CSV, converting SVY21 coordinates to latitude and longitude."""
    from pyproj import Transformer
    transform = Transformer.from_crs("EPSG:3414", "EPSG:4326", always_xy=True)
    parks = []
    with (io.StringIO(text) if text is not None else open(path, encoding="utf-8-sig", newline="")) as source:
        for row in csv.DictReader(source):
            source_code = row["car_park_no"].strip().upper()
            if not source_code or len(source_code) > 20:
                raise ValueError("Invalid HDB source code")
            lon, lat = transform.transform(float(row["x_coord"]), float(row["y_coord"]))
            if not (1.15 < lat < 1.5 and 103.55 < lon < 104.15):
                raise ValueError(f"Coordinates outside Singapore: {row['car_park_no']}")
            parks.append({"id": row["car_park_no"], "source_code": source_code,
                          "address": row["address"], "lat": lat, "lon": lon,
                          "type": row["car_park_type"], "night_parking": row["night_parking"], "short_term": row["short_term_parking"]})
    if not parks:
        raise ValueError("Reference CSV is empty")
    return parks


def load_backfill(store, root, progress=None, lot_types=("C", "M")):
    """Load saved API snapshots (*.json.gz, as written by scripts/fetch_history.py) into MongoDB.

    Reads local files only; it makes no API requests. Each snapshot goes through
    normalize(), so the same validation applies as for live polling. Safe to
    re-run: readings already stored are skipped by the unique index.
    """
    files = sorted(Path(root).rglob("*.json.gz"))
    if not files:
        raise ValueError(f"No *.json.gz snapshot files found under {root}")
    log.info("Loading %s snapshot files from %s", len(files), root)
    totals = {"inserted": 0, "duplicates": 0, "rejected": 0, "unreadable_files": 0}
    if progress:
        progress(dict(totals, files_processed=0, files_total=len(files)))
    batch, started = [], time.time()

    def flush():
        """Insert the buffered readings and add the counts to the totals."""
        inserted, duplicates = store.insert_readings(batch)
        totals["inserted"] += inserted
        totals["duplicates"] += duplicates
        batch.clear()
    for n, path in enumerate(files, 1):
        try:
            with gzip.open(path, "rt", encoding="utf-8") as source:
                rows, rejected = normalize(json.load(source), lot_types)
            batch.extend(rows)
            totals["rejected"] += rejected
        except (ValueError, OSError, EOFError) as error:
            totals["unreadable_files"] += 1
            log.debug("Skipped %s: %s", path, error)
        if len(batch) >= BATCH_ROWS:
            flush()
        if n % 500 == 0 or n == len(files):
            elapsed = time.time() - started
            log.info("%5.1f%% | %s/%s files | %s inserted, %s already stored, %s rejected | about %.0f min left",
                     100 * n / len(files), n, len(files), totals["inserted"], totals["duplicates"], totals["rejected"],
                     elapsed / n * (len(files) - n) / 60)
            if progress:
                progress(dict(totals, files_processed=n, files_total=len(files)))
    flush()
    if progress:
        progress(dict(totals, files_processed=len(files), files_total=len(files)))
    return totals


def rebuild_summaries(store, report_progress=None, lot_types=("C", "M")):
    """Rebuild the hourly summaries for each lot type and return the number of car parks summarised."""
    total_parks = 0
    for vehicle in lot_types:
        started, name = time.time(), vehicle_tariffs.VEHICLES[vehicle].lower()

        def progress(n, total):
            """Log progress every 100 car parks and pass it on to the job monitor."""
            if n % 100 == 0 or n == total:
                elapsed = time.time() - started
                log.info("Summaries (%s): %s/%s car parks | about %.0f min left", name, n, total, elapsed / n * (total - n) / 60)
                if report_progress:
                    report_progress(n, total)
        parks = store.rebuild_summaries(progress=progress, vehicle=vehicle)
        log.info("Rebuilt %s hourly summaries for %s car parks in %.0f min", name, parks, (time.time() - started) / 60)
        total_parks += parks
    return total_parks


def apply_tariffs(store):
    """HDB's published tariffs, the Central Area assignment and HDB motorcycle links."""
    motorcycle_ids = store.motorcycle_carparks()
    with store.connect() as conn:
        counts = vehicle_tariffs.apply_hdb_tariffs(conn, motorcycle_ids)
    log.info("HDB tariffs: %s car park tariffs changed, %s motorcycle links added",
             counts["car_tariffs_changed"], counts["motorcycle_links_added"])
    return counts


def place_new_carparks(store):
    """Give newly imported car parks their planning area."""
    with store.connect() as conn:
        counts = areas.place_new_carparks(conn)
    if counts:
        log.info("Planning areas: placed %s new car parks (%s outside every boundary)",
                 counts["carparks_placed"], counts["carparks_unplaced"])


def import_ura(store, job):
    """Import URA car parks, tariffs, motorcycle links and capacities from the URA Data Service."""
    job.update('read_reference')
    details = ura.UraClient().service("Car_Park_Details")
    fetched_at = datetime.now(timezone.utc)
    parks, tariffs, links, capacity, skipped = ura.parse_details(details)
    if not parks:
        raise ValueError("URA returned no usable car parks")
    job.update('write_reference')
    with store.connect() as conn:
        counts = ura.import_details(conn, parks, tariffs, links, capacity=capacity, fetched_at=fetched_at)
    job.update('write_reference', reference_rows=counts["carparks"])
    log.info("URA: %s car parks, %s distinct tariffs, %s motorcycle links; %s rows skipped",
             counts["carparks"], counts["tariffs"], counts["motorcycle_links"], skipped)
    place_new_carparks(store)


def import_planning_areas(store, job, path=None):
    """Load the planning area boundaries from a file or data.gov.sg and place every car park."""
    job.update('read_reference')
    if path:
        with open(path, encoding="utf-8-sig") as source:
            text = source.read()
    else:
        text = download_reference(areas.DATASET)
    parsed = areas.parse_planning_areas(text)
    job.update('write_reference')
    with store.connect() as conn:
        if not areas.areas_ready(conn):
            raise RuntimeError("Planning area tables are missing; run python -m app.schema apply first")
        counts = areas.assign_areas(conn, parsed)
    job.update('write_reference', reference_rows=counts["planning_areas"])
    log.info("Planning areas: %s areas; %s car parks placed, %s outside every boundary",
             counts["planning_areas"], counts["carparks_placed"], counts["carparks_unplaced"])


def run_managed_job(store, args):
    """Run an import, backfill or summary rebuild as a job the monitoring page can follow."""
    with track_job(store, args.command.replace('-', '_')) as job:
        lot_types = VEHICLE_OPTIONS[getattr(args, 'vehicle', 'all')]
        if args.command == 'ura':
            import_ura(store, job)
            return
        if args.command == 'planning-areas':
            import_planning_areas(store, job, args.file)
            return
        if args.command == 'tariffs':
            job.update('write_reference')
            apply_tariffs(store)
            return
        if args.command == 'backfill':
            job.update('load_files', summaries_skipped=args.no_summaries)
            totals = load_backfill(store, args.file or '/data/raw',
                                  progress=lambda counts: job.update('load_files', **counts),
                                  **({} if lot_types == ("C", "M") else {"lot_types": lot_types}))
            job.update('load_files', **totals)
            log.info('Backfill done: %s inserted, %s already stored, %s rejected rows, %s unreadable files',
                     totals['inserted'], totals['duplicates'], totals['rejected'], totals['unreadable_files'])
            if 'M' in lot_types:
                apply_tariffs(store)   # Link HDB car parks that report motorcycle lots.
            if args.no_summaries:
                return
        if args.command in {'backfill', 'summaries'}:
            job.update('summaries')
            parks = rebuild_summaries(store, report_progress=lambda n, total:
                                      job.update('summaries', carparks_processed=n, carparks_total=total),
                                      **({} if lot_types == ("C", "M") else {"lot_types": lot_types}))
            job.update('summaries', carparks_processed=parks, carparks_total=parks)
        else:
            job.update('read_reference')
            rows = load_reference(text=download_reference()) if args.command == 'reference-auto' else load_reference(args.file)
            job.update('write_reference')
            store.upsert_parks(rows)
            job.update('write_reference', reference_rows=len(rows))
            log.info('Imported %s carparks', len(rows))
            apply_tariffs(store)
            place_new_carparks(store)


def main():
    """Command line entry point for the collector and the import commands.

    'once' stores one snapshot and 'poll' keeps polling, backing off after failures. The other
    commands run as tracked jobs.
    """
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "reference", "reference-auto", "once", "poll", "backfill", "summaries",
                                            "ura", "planning-areas", "tariffs"])
    parser.add_argument("file", nargs="?", help="reference: HDB CSV path; backfill: folder of snapshots (default /data/raw); "
                                                "planning-areas: optional GeoJSON file instead of downloading")
    parser.add_argument("--vehicle", choices=sorted(VEHICLE_OPTIONS), default="all",
                        help="backfill/summaries: which lot types to load and summarise (default all)")
    parser.add_argument("--no-summaries", action="store_true", help="backfill: skip rebuilding hourly summaries afterwards")
    parser.add_argument("--at", help="Historical Singapore ISO timestamp; only with once")
    args = parser.parse_args()
    if args.at and args.command != "once":
        parser.error("--at requires once")
    if args.command == 'reference' and not args.file:
        parser.error('reference requires the official HDB CSV path')
    if args.at:
        try:
            args.at = parse_time(args.at).strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            parser.error("--at must be an ISO timestamp")
    store = LiveStore()
    try:
        store.initialize()
        if args.command == "init":
            return
        if args.command in {'backfill', 'summaries', 'reference', 'reference-auto', 'ura', 'planning-areas', 'tariffs'}:
            run_managed_job(store, args)
            return
        interval = max(60, int(os.environ.get("POLL_SECONDS", "60")))
        failures, feed = 0, None if args.at else LiveFeed(connect=store.connect)
        while True:
            try:
                if args.at:
                    rows, rejected = normalize(fetch_availability(args.at))
                    store.write_readings(rows)
                else:
                    rows, rejected = collect_once(store, feed.fetch, feed.normalize,
                                                   after_write=feed.persist_capacities)
                log.info("Upserted %s readings; skipped %s invalid rows", len(rows), rejected)
                failures = 0
            except Exception:
                log.exception("Availability update failed; existing readings retained")
                if args.command == "once":
                    raise
                failures += 1
            if args.command == "once":
                break
            time.sleep(min(900, interval * 2**min(failures, 4)))
    finally:
        store.close()


if __name__ == "__main__":
    main()
