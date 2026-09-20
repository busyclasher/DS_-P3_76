"""Run with python -m app.ingest init|reference FILE|once|poll."""
import argparse
import io
import csv
import json
import logging
import os
import time
import ssl
import certifi
from datetime import datetime, timedelta
from urllib.request import Request, urlopen
from urllib.parse import urlencode, urlparse
from .domain import SG, parse_time
from .store import LiveStore

API = "https://api.data.gov.sg/v1/transport/carpark-availability"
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
        for park in item.get("carpark_data", []):
            for info in park.get("carpark_info", []):
                if info.get("lot_type") != "C": continue
                try:
                    available, total = int(info["lots_available"]), int(info["total_lots"])
                    stamp = parse_time(park["update_datetime"])
                    ident = park["carpark_number"]
                    if not ident or not 0 <= available <= total or total <= 0 or stamp > datetime.now(SG)+timedelta(minutes=5):
                        raise ValueError("Invalid availability record")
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

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "reference", "reference-auto", "once", "poll"])
    parser.add_argument("file", nargs="?")
    parser.add_argument("--at", help="Historical Singapore ISO timestamp; only with once")
    args = parser.parse_args()
    if args.at and args.command != "once": parser.error("--at requires once")
    if args.at:
        try: args.at = parse_time(args.at).strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError: parser.error("--at must be an ISO timestamp")
    store = LiveStore()
    try:
        store.initialize()
        if args.command == "init": return
        if args.command in {"reference", "reference-auto"}:
            if args.command == "reference" and not args.file: parser.error("reference requires the official HDB CSV path")
            rows = load_reference(text=download_reference()) if args.command == "reference-auto" else load_reference(args.file)
            store.upsert_parks(rows)
            log.info("Imported %s carparks", len(rows))
            return
        interval = max(60, int(os.environ.get("POLL_SECONDS", "60")))
        failures = 0
        while True:
            try:
                rows, rejected = normalize(fetch_availability(args.at))
                store.write_readings(rows)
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
