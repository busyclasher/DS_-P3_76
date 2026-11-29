"""URA Data Service: car park list and rates, and car park availability.

Docs: https://eservice.ura.gov.sg/maps/api/  The access key (URA_ACCESS_KEY,
from URA's registration email) generates a token that is valid for one day.

URA car parks are stored as "URA-<ppCode>" so their codes can never clash with
HDB car park numbers. Each car park's rows in Car_Park_Details are time bands
for one vehicle type; they become one "bands" tariff per car park and vehicle,
de-duplicated by content so car parks with identical rates share a tariff.
Car_Park_Availability has no capacity or timestamp, so readings take their
capacity from Car_Park_Details and their time from the poll.
"""
import hashlib
import json
import logging
import os
import re
import ssl
from datetime import datetime, timezone
from urllib.request import Request, urlopen

import certifi

from .domain import SG
from .capacities import CapacitySyncError, from_ura_details, upsert_capacities
from .vehicle_tariffs import active_import_tariffs, lock_for_import, seed_categories

BASE = "https://eservice.ura.gov.sg/uraDataService"
SOURCE = "URA Data Service: Car_Park_Details"
VEHICLE_CODES = {"C": "C", "CAR": "C", "M": "M", "MOTORCYCLE": "M"}
SYSTEMS = {"C": "coupon", "B": "electronic"}
PREFIX = "URA-"
log = logging.getLogger(__name__)


class UraError(RuntimeError):
    """The URA Data Service refused a request or returned an unexpected response."""


def access_key():
    """The configured URA access key, or an empty string."""
    return os.environ.get("URA_ACCESS_KEY", "").strip()


class UraClient:
    """URA Data Service client that keeps the daily token."""
    def __init__(self, key=None, opener=None):
        """Use the given key or URA_ACCESS_KEY; tests pass a fake opener."""
        self.key = key or access_key()
        if not self.key:
            raise UraError("Set URA_ACCESS_KEY in .env to use URA data")
        self.opener = opener or self._open
        self.token, self.token_date = None, None

    def _open(self, url, headers):
        """GET a URL and decode its JSON body."""
        with urlopen(Request(url, headers=headers), timeout=30,
                     context=ssl.create_default_context(cafile=certifi.where())) as response:
            return json.load(response)

    def _headers(self):
        """Request headers with the access key and, once issued, the token."""
        headers = {"AccessKey": self.key, "Accept": "application/json", "User-Agent": "Mozilla/5.0 (ParkSmartSG)"}
        if self.token:
            headers["Token"] = self.token
        return headers

    def refresh_token(self):
        """Request a new daily token."""
        self.token = None
        payload = self.opener(f"{BASE}/insertNewToken/v1", self._headers())
        if str(payload.get("Status", "")).lower() != "success" or not payload.get("Result"):
            raise UraError("URA token request failed: " + str(payload.get("Message") or "no token returned"))
        self.token, self.token_date = payload["Result"], datetime.now(SG).date()

    def service(self, name):
        """Rows from one URA data service, renewing the daily token when needed."""
        for _ in range(2):
            if self.token is None or self.token_date != datetime.now(SG).date():
                self.refresh_token()
            payload = self.opener(f"{BASE}/invokeUraDS/v1?service={name}", self._headers())
            if str(payload.get("Status", "")).lower() == "success" and isinstance(payload.get("Result"), list):
                return payload["Result"]
            self.token = None   # An expired or rejected token: renew once, then give up.
        raise UraError(f"URA {name} request failed: " + str(payload.get("Message") or "unexpected response"))


def cents(value):
    """'$0.50' -> 50; '' or None -> None."""
    text = str(value or "").replace("$", "").replace(",", "").strip()
    if not text:
        return None
    amount = float(text)
    if amount < 0:
        raise ValueError(f"Negative rate {value!r}")
    return round(amount * 100)


def block_minutes(value):
    """'30 mins', '30mins' or '510 mins' -> minutes."""
    match = re.search(r"(\d+)", str(value or ""))
    return int(match.group(1)) if match else None


def clock(value):
    """'08.30 AM' -> '08:30'."""
    match = re.fullmatch(r"\s*(\d{1,2})[.:](\d{2})\s*([AP]M)\s*", str(value or ""), re.I)
    if not match:
        raise ValueError(f"Unrecognised URA time {value!r}")
    hour, minute, half = int(match.group(1)), int(match.group(2)), match.group(3).upper()
    if not (1 <= hour <= 12 and minute < 60):
        raise ValueError(f"Unrecognised URA time {value!r}")
    return f"{hour % 12 + (12 if half == 'PM' else 0):02d}:{minute:02d}"


def price(row, rate_key, minutes_key):
    """A band's [cents, block minutes] for one day type, or None when it is free or blank."""
    amount, minutes = cents(row.get(rate_key)), block_minutes(row.get(minutes_key))
    return [amount, minutes] if amount and minutes else None


def centroid(geometries):
    """Average of a car park's SVY21 points, or None when it has none."""
    points = []
    for item in geometries or []:
        parts = str(item.get("coordinates", "")).split(",")
        if len(parts) == 2:
            points.append((float(parts[0]), float(parts[1])))
    if not points:
        return None
    return sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)


def tariff_id(vehicle, rules):
    """A stable ID derived from the tariff's content, so car parks with the same rates share it."""
    digest = hashlib.sha256(json.dumps({"system": rules["system"], "bands": rules["bands"]},
                                       sort_keys=True).encode()).hexdigest()[:12]
    return f"ura-{vehicle.lower()}-{digest}"


def parse_details(rows):
    """Car_Park_Details rows -> (parks, tariffs, links, capacity, skipped).

    parks: car park records keyed by ID; tariffs: {tariff_id: (vehicle, rules)};
    links: {(carpark_id, vehicle): tariff_id}; capacity: {(carpark_id, vehicle): lots}.
    """
    from pyproj import Transformer
    transform = Transformer.from_crs("EPSG:3414", "EPSG:4326", always_xy=True)
    grouped, parks, skipped = {}, {}, 0
    for row in rows:
        try:
            code = str(row["ppCode"] or "").strip().upper()
            vehicle = VEHICLE_CODES.get(str(row.get("vehCat", "")).strip().upper())
            if not code or len(code) > 20 or vehicle is None:
                skipped += 1   # Heavy vehicles and unknown categories are out of scope.
                continue
            ident = PREFIX + code
            band = {"start": clock(row["startTime"]), "end": clock(row["endTime"]),
                    "weekday": price(row, "weekdayRate", "weekdayMin"),
                    "saturday": price(row, "satdayRate", "satdayMin"),
                    "sunday_ph": price(row, "sunPHRate", "sunPHMin")}
            if ident not in parks:
                point = centroid(row.get("geometries"))
                if point is None:
                    raise ValueError("No coordinates")
                lon, lat = transform.transform(*point)
                if not (1.15 < lat < 1.5 and 103.55 < lon < 104.15):
                    raise ValueError("Coordinates outside Singapore")
                system = SYSTEMS.get(str(row.get("parkingSystem", "")).strip().upper(), "electronic")
                parks[ident] = {"id": ident, "source_code": code,
                                "address": str(row.get("ppName") or code).strip(), "lat": lat, "lon": lon,
                                "type": "URA " + ("COUPON PARKING" if system == "coupon" else "ELECTRONIC PARKING"),
                                "night_parking": "YES", "short_term": "WHOLE DAY", "system": system}
            entry = grouped.setdefault((ident, vehicle), {"bands": [], "capacity": None})
            if band not in entry["bands"]:
                entry["bands"].append(band)
            if row.get("parkCapacity") not in (None, ""):
                total = int(row["parkCapacity"])
                if not 0 <= total <= 2147483647:
                    raise ValueError("Invalid capacity")
                entry["capacity"] = total if entry["capacity"] is None else max(entry["capacity"], total)
        except (KeyError, TypeError, ValueError):
            skipped += 1
    tariffs, links, capacity = {}, {}, {}
    names = {"C": "Car", "M": "Motorcycle"}
    for (ident, vehicle), entry in grouped.items():
        rules = {"kind": "bands", "system": parks[ident]["system"],
                 "bands": sorted(entry["bands"], key=lambda b: (b["start"], b["end"]))}
        ident_tariff = tariff_id(vehicle, rules)
        count = len(rules["bands"])
        tariffs[ident_tariff] = (vehicle, rules | {
            "label": f"URA {names[vehicle].lower()} · {rules['system']} parking · {count} charging band{'s' if count != 1 else ''}",
            "imported": True, "verified": True, "verification_source": SOURCE,
            "verification_notes": "Imported from URA's daily car park rates list; updated by re-running the URA import."})
        links[(ident, vehicle)] = ident_tariff
        if entry["capacity"] is not None:
            capacity[(ident, vehicle)] = entry["capacity"]
    return parks, tariffs, links, capacity, skipped


def parse_availability(rows, capacity, now=None):
    """Car_Park_Availability rows -> (readings, rejected). Capacity comes from parse_details."""
    now = (now or datetime.now(SG)).replace(microsecond=0)
    readings, rejected = [], 0
    for row in rows:
        try:
            ident = PREFIX + str(row["carparkNo"]).strip().upper()
            vehicle = VEHICLE_CODES.get(str(row.get("lotType", "")).strip().upper())
            if vehicle is None:
                continue
            available, total = int(row["lotsAvailable"]), capacity.get((ident, vehicle))
            if not total or not 0 <= available <= total:
                raise ValueError("No capacity or impossible count")
            readings.append({"carpark_id": ident, "timestamp": now, "available": available, "total": total,
                             "lot_type": vehicle, "source": "ura"})
        except (KeyError, TypeError, ValueError):
            rejected += 1
    return readings, rejected


def import_details(conn, parks, tariffs, links, *, capacity=None, fetched_at=None):
    """Write URA car parks, relational tariffs and per-vehicle links. Returns counts.

    Imported tariffs are content-addressed and inserted only when new. A car
    park's tariff is replaced only while it is still an imported URA tariff, so
    an administrator's reassignment is kept; protected car parks are skipped.
    Car parks that disappear from URA's list are left for administrators.
    """
    from .tariff_pricing import write_tariff

    managed = lock_for_import(conn, set(tariffs) | set(links.values()))
    seed_categories(conn)
    for ident, (vehicle, rules) in sorted(tariffs.items()):
        write_tariff(conn, ident, vehicle,
                     rules | {"created_at": datetime.now(timezone.utc).isoformat()}, insert_only=True)
    active = active_import_tariffs(conn, set(links.values()))
    conn.execute("SELECT id FROM carpark WHERE id=ANY(%s) ORDER BY id FOR UPDATE",
                 (sorted(set(parks) | {ident for ident, _ in links}),))
    unlocked = (" WHERE NOT EXISTS (SELECT 1 FROM carpark_management m WHERE m.carpark_id=carpark.id "
                "AND m.reference_locked)") if managed else ""
    records = [park | {"source_code": park.get("source_code")}
               for ident, park in sorted(parks.items())]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO carpark (id,address,lat,lon,operator_id,type,night_parking,short_term,source_code) "
            "VALUES (%(id)s,%(address)s,%(lat)s,%(lon)s,'URA',%(type)s,%(night_parking)s,%(short_term)s,%(source_code)s) "
            "ON CONFLICT (id) DO UPDATE SET address=EXCLUDED.address,lat=EXCLUDED.lat,lon=EXCLUDED.lon,"
            "type=EXCLUDED.type,night_parking=EXCLUDED.night_parking,short_term=EXCLUDED.short_term,"
            "source_code=COALESCE(EXCLUDED.source_code,carpark.source_code)" + unlocked, records)
    added = 0
    unlocked_links = (" AND NOT EXISTS (SELECT 1 FROM carpark_management m WHERE m.carpark_id=%s "
                      "AND m.reference_locked)") if managed else ""
    with conn.cursor() as cur:
        # Preserve the former car-column behaviour: a missing incoming car
        # tariff removes an imported assignment, but never a custom assignment.
        for ident in sorted(parks):
            if (ident, "C") not in links:
                cur.execute("DELETE FROM carpark_tariff WHERE carpark_id=%s AND vehicle_category_id='C' "
                            "AND rate_id LIKE 'ura-%%'" + unlocked_links,
                            (ident,) + ((ident,) if managed else ()))
        for (ident, vehicle), rate in sorted(links.items()):
            if rate not in active or (vehicle == "C" and ident not in parks):
                continue
            cur.execute("INSERT INTO carpark_tariff (carpark_id,vehicle_category_id,rate_id) "
                        "SELECT %s,%s,%s WHERE EXISTS (SELECT 1 FROM carpark WHERE id=%s)" + unlocked_links +
                        " ON CONFLICT (carpark_id,vehicle_category_id) DO UPDATE SET rate_id=EXCLUDED.rate_id "
                        "WHERE carpark_tariff.rate_id LIKE 'ura-%%'",
                        (ident, vehicle, rate, ident) + ((ident,) if managed else ()))
            if vehicle != "C":
                added += cur.rowcount
    if capacity is not None:
        result = upsert_capacities(conn, from_ura_details(capacity, fetched_at))
        if result['conflicts']:
            raise CapacitySyncError('Conflicting URA capacities at the same fetch timestamp')
        if any(result[key] for key in ('unknown_carparks', 'unknown_categories', 'operator_mismatch')):
            log.warning('URA capacity import skipped unmatched references: %s', result)
    return {"carparks": len(parks), "tariffs": len(tariffs), "motorcycle_links": added}


class UraFeed:
    """Live availability for the collector, with capacity refreshed once a day."""
    def __init__(self, client=None, connect=None):
        """Start with no capacities; they are fetched with the first readings."""
        self.client = client or UraClient()
        self.connect = connect
        self.capacity, self.capacity_date = {}, None
        self.capacity_fetched_at = None
        self.capacity_pending = False

    def readings(self, now=None):
        """Fetch current URA availability, refreshing capacities from Car_Park_Details once a day."""
        fetched_at = now or datetime.now(timezone.utc)
        today = fetched_at.astimezone(SG).date()
        if not self.capacity or self.capacity_date != today:
            details = self.client.service("Car_Park_Details")
            fetched_at = now or datetime.now(timezone.utc)
            _, _, _, capacity, _ = parse_details(details)
            self.capacity, self.capacity_fetched_at = capacity, fetched_at
            self.capacity_date = today
            self.capacity_pending = True
        return parse_availability(self.client.service("Car_Park_Availability"), self.capacity, now)

    def persist_capacities(self):
        """Persist fetched details only after the collector saves accepted raw readings.

        A failed SQL write remains pending. Retrying never substitutes the next
        poll's timestamp for the original details-fetch timestamp.
        """
        if not self.capacity_pending or self.connect is None:
            return
        try:
            with self.connect() as conn:
                result = upsert_capacities(conn, from_ura_details(self.capacity, self.capacity_fetched_at))
                if result['conflicts']:
                    raise CapacitySyncError('Conflicting URA capacities at the same fetch timestamp')
            self.last_capacity_sync = result
            if any(result[key] for key in ('unknown_carparks', 'unknown_categories', 'operator_mismatch')):
                log.warning('URA capacity refresh skipped unmatched references: %s', result)
        except Exception as exc:
            raise CapacitySyncError('MongoDB readings saved; URA capacities need reconciliation') from exc
        self.capacity_pending = False
