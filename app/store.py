"""PostgreSQL reference data + MongoDB history, or an explicit synthetic demo."""
import logging
import math
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from .domain import SG, estimate_cost
from .carparks import lock_changes, management_ready
from .schema_indexes import ensure_indexes
from .history import (
    SUMMARY_COLLECTION,
    SUMMARY_COLLECTIONS,
    forecast_summary,
    history_profile,
    hour_start,
    profile_points,
    summary_build_pipeline,
    summary_forecast_pipeline,
    summary_profile_pipeline,
)

log = logging.getLogger(__name__)

DEFAULT_RATE = {
    "label": "Unverified standard assumption · S$0.02/min",
    "cents_per_minute": 2,
    "peak_cents_per_minute": 4,
    "night_cap_cents": 500,
    "central": False,
    "free_sunday": False,
    "verified": False,
}
DESTINATIONS = [
    {"name": "Tiong Bahru Market", "lat": 1.2847, "lon": 103.8324},
    {"name": "Chinatown", "lat": 1.2838, "lon": 103.8436},
    {"name": "Toa Payoh Central", "lat": 1.3321, "lon": 103.8475},
    {"name": "Tampines Central", "lat": 1.3525, "lon": 103.9450},
    {"name": "Jurong East", "lat": 1.3331, "lon": 103.7420},
]

DEMO_MOTORCYCLE_RATE = {
    "kind": "session",
    "label": "Synthetic demo motorcycle tariff · $0.65 per day or night",
    "session_cents": 65,
    "verified": False,
}


class DemoStore:
    mode = "demo"

    def costs(self, parks, arrival, minutes, vehicle="C"):
        return {park["id"]: estimate_cost(park["rate"], arrival, minutes) for park in parks}

    def __init__(self):
        self.parks, self.readings = [], []
        now = datetime.now(SG).replace(second=0, microsecond=0)
        for area, dest in enumerate(DESTINATIONS):
            for n in range(5):
                ident = f"DEMO-{area+1}{n+1}"
                total = 120 + n * 65
                rate = dict(
                    DEFAULT_RATE,
                    cents_per_minute=2 if n % 3 else 3,
                    label="Synthetic demo tariff",
                    night_cap_cents=500,
                )
                park = {
                    "id": ident,
                    "address": f"{dest['name']} · {['Market Street','Neighbourhood Centre','Garden Residences','Community Hub','Parkside'][n]}",
                    "lat": dest["lat"] + (n - 2) * 0.0022,
                    "lon": dest["lon"] + (n % 3 - 1) * 0.003,
                    "operator": "HDB (demo)",
                    "type": "MULTI-STOREY CAR PARK" if n % 2 else "SURFACE CAR PARK",
                    "night_parking": "YES",
                    "short_term": "WHOLE DAY",
                    "rate": rate,
                }
                self.parks.append(park)
                for hours in range(24 * 35, -1, -1):
                    stamp = now - timedelta(hours=hours)
                    fraction = max(
                        0.03,
                        min(
                            0.92,
                            0.42
                            + n * 0.08
                            + 0.20 * math.cos((stamp.hour + n) * math.pi / 12)
                            - (0.1 if stamp.weekday() < 5 else 0),
                        ),
                    )
                    self.readings.append({
                        "carpark_id": ident,
                        "timestamp": stamp,
                        "available": round(total * fraction),
                        "total": total,
                        "lot_type": "C",
                    })
                    if n % 2 == 0:
                        bikes = 20 + n * 5
                        self.readings.append({
                            "carpark_id": ident,
                            "timestamp": stamp,
                            "available": round(bikes * min(0.95, fraction + 0.1)),
                            "total": bikes,
                            "lot_type": "M",
                        })
        self.motorcycle_ids = {p["id"] for n, p in enumerate(self.parks) if n % 5 % 2 == 0}

    def carparks(self, vehicle="C", bbox=None):
        parks = (
            self.parks
            if vehicle == "C"
            else [dict(p, rate=DEMO_MOTORCYCLE_RATE) for p in self.parks if p["id"] in self.motorcycle_ids]
        )
        if bbox:
            min_lat, max_lat, min_lon, max_lon = bbox
            parks = [p for p in parks if min_lat <= p["lat"] <= max_lat and min_lon <= p["lon"] <= max_lon]
        return parks

    def has_carpark(self, ident):
        return any(p["id"] == ident for p in self.parks)

    def forecast_summary(self, ids, arrival, start, end, vehicle="C"):
        return forecast_summary(self.readings, ids, arrival, start, end, vehicle)

    def history_profile(self, ident, weekday, start, end, vehicle="C"):
        return history_profile(self.readings, ident, weekday, start, end, vehicle)

    def latest(self, ids, now, vehicle="C"):
        result = {}
        for r in self.readings:
            if r["carpark_id"] not in ids or r["timestamp"] > now or r["lot_type"] != vehicle:
                continue
            if r["carpark_id"] not in result or r["timestamp"] > result[r["carpark_id"]]["timestamp"]:
                result[r["carpark_id"]] = r
        return result

    def health(self):
        return {"reference": "synthetic", "history": "synthetic"}

    def close(self):
        pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS operator (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vehicle_category (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rate_schedule (id TEXT PRIMARY KEY, vehicle_category_id TEXT REFERENCES vehicle_category(id), rules JSONB NOT NULL,
 CONSTRAINT rate_schedule_id_vehicle_category_key UNIQUE (id, vehicle_category_id));
CREATE TABLE IF NOT EXISTS carpark (
 id TEXT PRIMARY KEY, address TEXT NOT NULL, lat DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
 lon DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN -180 AND 180), operator_id TEXT REFERENCES operator(id),
 rate_id TEXT REFERENCES rate_schedule(id), type TEXT NOT NULL, night_parking TEXT NOT NULL, short_term TEXT NOT NULL,
 source_code VARCHAR(20),
 CONSTRAINT carpark_source_code_check CHECK (source_code IS NULL OR (source_code <> '' AND source_code = btrim(source_code))),
 CONSTRAINT carpark_source_operator_check CHECK (source_code IS NULL OR operator_id IS NOT NULL),
 CONSTRAINT carpark_operator_source_key UNIQUE (operator_id, source_code)
);
CREATE INDEX IF NOT EXISTS carpark_coordinates ON carpark(lat, lon);
-- Indexes on foreign keys, so joins and administrator updates avoid sequential scans.
CREATE INDEX IF NOT EXISTS carpark_operator_id_idx ON carpark(operator_id);
CREATE INDEX IF NOT EXISTS carpark_rate_id_idx ON carpark(rate_id);
INSERT INTO operator VALUES ('HDB','Housing & Development Board') ON CONFLICT DO NOTHING;
INSERT INTO operator VALUES ('URA','Urban Redevelopment Authority') ON CONFLICT DO NOTHING;
INSERT INTO vehicle_category VALUES ('C','Car') ON CONFLICT DO NOTHING;
INSERT INTO vehicle_category VALUES ('M','Motorcycle') ON CONFLICT DO NOTHING;
DO $$ BEGIN
 -- Search and cost read model: each car park with its operator name and tariff rules.
 -- Created only when missing, like the tables above; change it with an explicit migration.
 IF to_regclass('carpark_search') IS NULL THEN
  CREATE VIEW carpark_search AS
   SELECT c.id, c.address, c.lat, c.lon, o.name AS operator, c.type, c.night_parking, c.short_term,
          c.rate_id, r.rules AS rate
   FROM carpark c JOIN operator o ON o.id = c.operator_id JOIN rate_schedule r ON r.id = c.rate_id;
 END IF;
END $$;
"""


class LiveStore:
    mode = "live"

    def __init__(self):
        import psycopg
        from pymongo import MongoClient

        self.pg_url = os.environ.get(
            "DATABASE_URL", "postgresql://parksmart:local-dev-only@localhost:5432/parksmart"
        )
        self.mongo = MongoClient(
            os.environ.get("MONGO_URL", "mongodb://localhost:27017"),
            serverSelectionTimeoutMS=5000,
            tz_aware=True,
        )
        self.db = self.mongo[os.environ.get("MONGO_DATABASE", "parksmart")]
        self.collection = self.db.availability_readings
        self.summaries = self.db[SUMMARY_COLLECTION]
        self.connect = lambda: psycopg.connect(self.pg_url, connect_timeout=5)

    @property
    def summary_collections(self):
        database = self.collection.database
        return {vehicle: database[name] for vehicle, name in SUMMARY_COLLECTIONS.items()}

    def initialize(self):
        from psycopg.types.json import Jsonb

        with self.connect() as conn:
            if conn.execute("SELECT to_regclass('carpark')").fetchone()[0] is not None:
                if not conn.execute("SELECT 1 FROM pg_attribute WHERE attrelid='carpark'::regclass "
                                    "AND attname='source_code' AND NOT attisdropped").fetchone():
                    raise RuntimeError('Schema migration required: run python -m app.schema migrate --dry-run, '
                                       'then python -m app.schema migrate before starting writers')
            conn.execute(SCHEMA)
            conn.execute(
                "INSERT INTO rate_schedule VALUES ('standard','C',%s) ON CONFLICT DO NOTHING",
                (Jsonb(DEFAULT_RATE),),
            )

        if any("expireAfterSeconds" in index for index in self.collection.list_indexes()):
            raise RuntimeError(
                "Availability TTL index is active; preserve and migrate the live volume before starting"
            )
        for collection in (self.collection, *self.summary_collections.values()):
            ensure_indexes(collection)
        if self.summaries.estimated_document_count() == 0 and self.collection.estimated_document_count() > 0:
            log.warning(
                "Hourly summaries are empty; forecasts and charts show no history until "
                "'python -m app.ingest summaries' has been run"
            )

    def carparks(self, vehicle="C", bbox=None):
        """Active car parks with the tariff for this vehicle category, with optional bounding-box pruning.

        Cars use carpark.rate_id through the carpark_search view; other vehicles use the
        carpark_tariff junction, so only car parks with a tariff for that vehicle are returned."""
        from psycopg.rows import dict_row
        from .areas import areas_ready
        from .vehicle_tariffs import links_ready

        with self.connect() as conn:
            managed = management_ready(conn)
            if vehicle != "C" and not links_ready(conn):
                return []
            area = areas_ready(conn)
            # Cars read the carpark_search view; other vehicles take their tariff from carpark_tariff,
            # in a derived table of the same shape, so both share the area, management and box filters.
            source = (
                "carpark_search v"
                if vehicle == "C"
                else "(SELECT c.id,c.address,c.lat,c.lon,o.name AS operator,c.type,c.night_parking,c.short_term,r.rules AS rate"
                " FROM carpark c JOIN operator o ON o.id=c.operator_id"
                " JOIN carpark_tariff t ON t.carpark_id=c.id AND t.vehicle_category_id=%(vehicle)s"
                " JOIN rate_schedule r ON r.id=t.rate_id) v"
            )

            params = {}
            if vehicle != "C":
                params["vehicle"] = vehicle

            bbox_clause = ""
            if bbox:
                min_lat, max_lat, min_lon, max_lon = bbox
                bbox_clause = " AND v.lat BETWEEN %(min_lat)s AND %(max_lat)s AND v.lon BETWEEN %(min_lon)s AND %(max_lon)s"
                params.update(min_lat=min_lat, max_lat=max_lat, min_lon=min_lon, max_lon=max_lon)

            where_clause = " WHERE COALESCE(m.active,TRUE)" if managed else " WHERE TRUE"
            where_clause += bbox_clause

            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT v.id,v.address,v.lat,v.lon,v.operator,v.type,v.night_parking,v.short_term,v.rate"
                    + (",p.name AS planning_area" if area else "")
                    + " FROM "
                    + source
                    + (
                        " LEFT JOIN carpark_area a ON a.carpark_id=v.id LEFT JOIN planning_area p ON p.id=a.planning_area_id"
                        if area
                        else ""
                    )
                    + (" LEFT JOIN carpark_management m ON m.carpark_id=v.id" if managed else "")
                    + where_clause,
                    params,
                )
                return cur.fetchall()

    def has_carpark(self, ident):
        with self.connect() as conn:
            return conn.execute("SELECT EXISTS (SELECT 1 FROM carpark WHERE id=%s)", (ident,)).fetchone()[0]

    def costs(self, parks, arrival, minutes, vehicle="C"):
        """Price eligible candidates in one SQL batch, without Python fallback."""
        from .sql_pricing import quote_carparks

        ids = [park["id"] for park in parks]
        if not ids:
            return {}
        with self.connect() as conn:
            quotes = quote_carparks(conn, ids, vehicle, arrival, minutes)
        if len(quotes) != len(ids) or any(
            quote["carpark_id"] != ident or quote["status"] != "ok" or quote["cost"] is None
            for ident, quote in zip(ids, quotes)
        ):
            raise RuntimeError("Car-park pricing assignments changed; retry the request")
        return {quote["carpark_id"]: quote["cost"] for quote in quotes}

    def forecast_summary(self, ids, arrival, start, end, vehicle="C"):
        if not ids:
            return {}
        rows = self.summary_collections[vehicle].aggregate(
            summary_forecast_pipeline(ids, arrival, start, end), maxTimeMS=15000
        )
        return {row["_id"]: {"fraction": row["fraction"], "sample_days": row["sample_days"]} for row in rows}

    def history_profile(self, ident, weekday, start, end, vehicle="C"):
        rows = self.summary_collections[vehicle].aggregate(
            summary_profile_pipeline(ident, weekday, start, end), maxTimeMS=15000
        )
        return profile_points(rows)

    def refresh_summaries(self, rows):
        hours = {}
        for row in rows:
            if row["lot_type"] in SUMMARY_COLLECTIONS:
                hours.setdefault((row["lot_type"], hour_start(row["timestamp"])), set()).add(row["carpark_id"])
        for (vehicle, start), ids in hours.items():
            self.collection.aggregate(
                summary_build_pipeline(ids, start, start + timedelta(hours=1), SUMMARY_COLLECTIONS[vehicle], vehicle)
            )

    def rebuild_summaries(self, ids=None, workers=4, progress=None, vehicle="C"):
        ids = (
            sorted(ids)
            if ids is not None
            else sorted(self.collection.distinct("carpark_id", {"lot_type": vehicle}))
        )
        start, end = datetime(2000, 1, 1, tzinfo=timezone.utc), datetime.now(timezone.utc) + timedelta(days=1)

        def build(ident):
            self.collection.aggregate(
                summary_build_pipeline({ident}, start, end, SUMMARY_COLLECTIONS[vehicle], vehicle),
                allowDiskUse=True,
            )

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for n, _ in enumerate(pool.map(build, ids), 1):
                if progress:
                    progress(n, len(ids))
        return len(ids)

    def latest(self, ids, now, vehicle="C"):
        """Latest reading at or before `now` for each car park, in one round trip.

        The $sort matches the unique (carpark_id, lot_type, timestamp DESC) index, so MongoDB
        reads only the first index entry per car park (a DISTINCT_SCAN), not its whole history.
        One find_one per car park gives the same rows but costs one round trip each (B-08).
        """
        if not ids:
            return {}
        rows = self.collection.aggregate([
            {"$match": {"carpark_id": {"$in": sorted(ids)}, "lot_type": vehicle, "timestamp": {"$lte": now}}},
            {"$sort": {"carpark_id": 1, "lot_type": 1, "timestamp": -1}},
            {"$group": {"_id": "$carpark_id", "row": {"$first": "$$ROOT"}}},
        ], maxTimeMS=15000)
        return {r["_id"]: {k: v for k, v in r["row"].items() if k != "_id"} for r in rows}

    def upsert_parks(self, parks):
        with self.connect() as conn:
            managed = management_ready(conn)
            if managed:
                lock_changes(conn)
                conn.execute("SELECT id FROM rate_schedule WHERE id='standard' FOR KEY SHARE")
            with conn.cursor() as cur:
                cur.executemany(
                    """INSERT INTO carpark (id,address,lat,lon,operator_id,rate_id,type,night_parking,short_term,source_code)
                    VALUES (%(id)s,%(address)s,%(lat)s,%(lon)s,'HDB','standard',%(type)s,%(night_parking)s,%(short_term)s,%(source_code)s)
                    ON CONFLICT (id) DO UPDATE SET address=EXCLUDED.address,lat=EXCLUDED.lat,lon=EXCLUDED.lon,
                    type=EXCLUDED.type,night_parking=EXCLUDED.night_parking,short_term=EXCLUDED.short_term,
                    source_code=COALESCE(EXCLUDED.source_code,carpark.source_code)"""
                    + (
                        " WHERE NOT EXISTS (SELECT 1 FROM carpark_management m WHERE m.carpark_id=carpark.id AND m.reference_locked)"
                        if managed
                        else ""
                    ),
                    [park | {"source_code": park.get("source_code")} for park in parks],
                )

    def insert_readings(self, rows):
        from pymongo.errors import BulkWriteError

        if not rows:
            return 0, 0
        try:
            inserted, duplicates = len(self.collection.insert_many(rows, ordered=False).inserted_ids), 0
        except BulkWriteError as error:
            details = error.details
            if details.get("writeConcernErrors") or any(e["code"] != 11000 for e in details["writeErrors"]):
                raise
            inserted, duplicates = details["nInserted"], len(details["writeErrors"])
        self._sync_capacities(rows, stored=True)
        return inserted, duplicates

    def _sync_capacities(self, rows, *, stored=False):
        from .capacities import CapacitySyncError, from_readings, upsert_capacities

        # Collapse before probing so historical batches do not cause a SQL write
        # per reading. Duplicate inserts must use the original persisted totals.
        candidates = from_readings(rows)
        if stored and candidates:
            persisted = [self.collection.find_one({"carpark_id": row["carpark_id"],
                "lot_type": row["vehicle_category_id"], "timestamp": row["observed_at"]}) for row in candidates]
            candidates = from_readings([row for row in persisted if row is not None])
        if not candidates:
            return
        try:
            with self.connect() as conn:
                result = upsert_capacities(conn, candidates)
            self.last_capacity_sync = result
            if any(result[key] for key in ('unknown_carparks', 'unknown_categories', 'operator_mismatch')):
                log.warning('Capacity synchronisation skipped unmatched references: %s', result)
            if result['conflicts']:
                raise CapacitySyncError('Conflicting capacities at the same observation timestamp')
        except Exception as exc:
            raise CapacitySyncError('MongoDB readings saved; current SQL capacities need reconciliation') from exc

    def write_readings(self, rows):
        from pymongo import UpdateOne

        if rows:
            self.collection.bulk_write(
                [
                    UpdateOne(
                        {"carpark_id": r["carpark_id"], "lot_type": r["lot_type"], "timestamp": r["timestamp"]},
                        {"$set": r},
                        upsert=True,
                    )
                    for r in rows
                ],
                ordered=False,
            )
            self.refresh_summaries(rows)
            self._sync_capacities(rows)

    def motorcycle_carparks(self):
        return set(self.collection.distinct("carpark_id", {"lot_type": "M"}))

    def health(self):
        with self.connect() as conn:
            accounts_ready = (
                conn.execute(
                    "SELECT to_regclass('public.app_user') IS NOT NULL AND to_regclass('public.auth_session') IS NOT NULL"
                ).fetchone()[0]
            )
            locations_ready = conn.execute("SELECT to_regclass('public.saved_location') IS NOT NULL").fetchone()[0]
            audit_ready = conn.execute("SELECT to_regclass('public.admin_event') IS NOT NULL").fetchone()[0]
            plans_ready = conn.execute("SELECT to_regclass('public.parking_plan') IS NOT NULL").fetchone()[0]
            carparks_ready = management_ready(conn)
            from .areas import areas_ready
            from .vehicle_tariffs import links_ready

            vehicle_tariffs_ready, areas_ready_now = links_ready(conn), areas_ready(conn)
        self.db.command("ping")
        summaries_ready = (
            self.summaries.estimated_document_count() > 0 or self.collection.estimated_document_count() == 0
        )
        return {
            "reference": "PostgreSQL",
            "history": "MongoDB",
            "accounts": "ready" if accounts_ready else "setup required",
            "locations": "ready" if locations_ready else "setup required",
            "plans": "ready" if plans_ready else "setup required",
            "admin_history": "ready" if audit_ready else "setup required",
            "carpark_management": "ready" if carparks_ready else "setup required",
            "summaries": "ready" if summaries_ready else "build required",
            "vehicle_tariffs": "ready" if vehicle_tariffs_ready else "setup required",
            "planning_areas": "ready" if areas_ready_now else "setup required",
        }

    def close(self):
        self.mongo.close()


def get_store():
    mode = os.environ.get("PARKSMART_MODE", "demo")
    if mode not in {"demo", "live"}:
        raise ValueError("PARKSMART_MODE must be demo or live")
    return DemoStore() if mode == "demo" else LiveStore()
