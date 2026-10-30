"""PostgreSQL reference data + MongoDB history, or an explicit synthetic demo."""
import logging
import math
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from .domain import SG
from .carparks import lock_changes, management_ready
from .schema_indexes import ensure_indexes
from .history import (SUMMARY_COLLECTION, forecast_summary, history_profile, hour_start, profile_points,
                      summary_build_pipeline, summary_forecast_pipeline, summary_profile_pipeline)

log = logging.getLogger(__name__)

DEFAULT_RATE = {"label": "Unverified standard assumption · S$0.02/min", "cents_per_minute": 2,
                "peak_cents_per_minute": 4, "night_cap_cents": 500, "central": False,
                "free_sunday": False, "verified": False}
DESTINATIONS = [
    {"name": "Tiong Bahru Market", "lat": 1.2847, "lon": 103.8324},
    {"name": "Chinatown", "lat": 1.2838, "lon": 103.8436},
    {"name": "Toa Payoh Central", "lat": 1.3321, "lon": 103.8475},
    {"name": "Tampines Central", "lat": 1.3525, "lon": 103.9450},
    {"name": "Jurong East", "lat": 1.3331, "lon": 103.7420},
]

class DemoStore:
    mode = "demo"
    def __init__(self):
        self.parks, self.readings = [], []
        now = datetime.now(SG).replace(second=0, microsecond=0)
        for area, dest in enumerate(DESTINATIONS):
            for n in range(5):
                ident = f"DEMO-{area+1}{n+1}"
                total = 120 + n*65
                rate = dict(DEFAULT_RATE, cents_per_minute=2 if n%3 else 3,
                            label="Synthetic demo tariff", night_cap_cents=500)
                park = {"id": ident, "address": f"{dest['name']} · {['Market Street','Neighbourhood Centre','Garden Residences','Community Hub','Parkside'][n]}",
                        "lat": dest["lat"]+(n-2)*.0022, "lon": dest["lon"]+(n%3-1)*.003,
                        "operator": "HDB (demo)", "type": "MULTI-STOREY CAR PARK" if n%2 else "SURFACE CAR PARK",
                        "night_parking": "YES", "short_term": "WHOLE DAY", "rate": rate}
                self.parks.append(park)
                for hours in range(24*35, -1, -1):
                    stamp = now-timedelta(hours=hours)
                    fraction = max(.03, min(.92, .42+n*.08 + .20*math.cos((stamp.hour+n)*math.pi/12) - (.1 if stamp.weekday()<5 else 0)))
                    self.readings.append({"carpark_id": ident, "timestamp": stamp, "available": round(total*fraction), "total": total, "lot_type": "C"})
    def carparks(self): return self.parks
    def has_carpark(self, ident): return any(p["id"] == ident for p in self.parks)
    def forecast_summary(self, ids, arrival, start, end):
        return forecast_summary(self.readings, ids, arrival, start, end)
    def history_profile(self, ident, weekday, start, end):
        return history_profile(self.readings, ident, weekday, start, end)
    def latest(self, ids, now):
        result = {}
        for r in self.readings:
            if r["carpark_id"] not in ids or r["timestamp"] > now: continue
            if r["carpark_id"] not in result or r["timestamp"] > result[r["carpark_id"]]["timestamp"]:
                result[r["carpark_id"]] = r
        return result
    def health(self): return {"reference": "synthetic", "history": "synthetic"}
    def close(self): pass

SCHEMA = """
CREATE TABLE IF NOT EXISTS operator (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vehicle_category (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rate_schedule (id TEXT PRIMARY KEY, vehicle_category_id TEXT REFERENCES vehicle_category(id), rules JSONB NOT NULL);
CREATE TABLE IF NOT EXISTS carpark (
 id TEXT PRIMARY KEY, address TEXT NOT NULL, lat DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
 lon DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN -180 AND 180), operator_id TEXT REFERENCES operator(id),
 rate_id TEXT REFERENCES rate_schedule(id), type TEXT NOT NULL, night_parking TEXT NOT NULL, short_term TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS carpark_coordinates ON carpark(lat, lon);
INSERT INTO operator VALUES ('HDB','Housing & Development Board') ON CONFLICT DO NOTHING;
INSERT INTO vehicle_category VALUES ('C','Car') ON CONFLICT DO NOTHING;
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
        self.pg_url = os.environ.get("DATABASE_URL", "postgresql://parksmart:local-dev-only@localhost:5432/parksmart")
        self.mongo = MongoClient(os.environ.get("MONGO_URL", "mongodb://localhost:27017"), serverSelectionTimeoutMS=5000, tz_aware=True)
        self.db = self.mongo[os.environ.get("MONGO_DATABASE", "parksmart")]
        self.collection = self.db.availability_readings
        self.summaries = self.db[SUMMARY_COLLECTION]
        self.connect = lambda: psycopg.connect(self.pg_url, connect_timeout=5)
    def initialize(self):
        from psycopg.types.json import Jsonb
        with self.connect() as conn:
            conn.execute(SCHEMA)
            conn.execute("INSERT INTO rate_schedule VALUES ('standard','C',%s) ON CONFLICT DO NOTHING", (Jsonb(DEFAULT_RATE),))
        # Existing live volumes need a verified backup and an approved TTL migration.
        # Never recreate the old deletion rule or silently serve incomplete 365-day history.
        if any("expireAfterSeconds" in index for index in self.collection.list_indexes()):
            raise RuntimeError("Availability TTL index is active; preserve and migrate the live volume before starting")
        for collection in (self.collection, self.summaries):
            ensure_indexes(collection)
        if self.summaries.estimated_document_count() == 0 and self.collection.estimated_document_count() > 0:
            log.warning("Hourly summaries are empty; forecasts and charts show no history until "
                        "'python -m app.ingest summaries' has been run")
    def carparks(self):
        from psycopg.rows import dict_row
        with self.connect() as conn:
            managed = management_ready(conn)
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT v.id,v.address,v.lat,v.lon,v.operator,v.type,v.night_parking,v.short_term,v.rate FROM carpark_search v" +
                            (" LEFT JOIN carpark_management m ON m.carpark_id=v.id WHERE COALESCE(m.active,TRUE)" if managed else ""))
                return cur.fetchall()
    def has_carpark(self, ident):
        with self.connect() as conn:
            return conn.execute("SELECT EXISTS (SELECT 1 FROM carpark WHERE id=%s)", (ident,)).fetchone()[0]
    def forecast_summary(self, ids, arrival, start, end):
        if not ids: return {}
        rows = self.summaries.aggregate(summary_forecast_pipeline(ids, arrival, start, end), maxTimeMS=15000)
        return {row["_id"]: {"fraction": row["fraction"], "sample_days": row["sample_days"]} for row in rows}
    def history_profile(self, ident, weekday, start, end):
        rows = self.summaries.aggregate(summary_profile_pipeline(ident, weekday, start, end), maxTimeMS=15000)
        return profile_points(rows)
    def refresh_summaries(self, rows):
        """Recompute the summaries for every car park and hour these readings fall in."""
        hours = {}
        for row in rows:
            hours.setdefault(hour_start(row["timestamp"]), set()).add(row["carpark_id"])
        for start, ids in hours.items():
            self.collection.aggregate(summary_build_pipeline(ids, start, start + timedelta(hours=1)))
    def rebuild_summaries(self, ids=None, workers=4, progress=None):
        """Rebuild all summaries from raw readings, one car park at a time.

        Each car park is a separate aggregation that uses the readings index, so
        memory stays small and several run in parallel. Existing summaries for a
        car park are replaced; summaries for car parks no longer present are kept."""
        ids = sorted(ids) if ids is not None else sorted(self.collection.distinct("carpark_id", {"lot_type": "C"}))
        start, end = datetime(2000, 1, 1, tzinfo=timezone.utc), datetime.now(timezone.utc) + timedelta(days=1)
        def build(ident):
            self.collection.aggregate(summary_build_pipeline({ident}, start, end), allowDiskUse=True)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for n, _ in enumerate(pool.map(build, ids), 1):
                if progress: progress(n, len(ids))
        return len(ids)
    def latest(self, ids, now):
        if not ids: return {}
        rows = self.collection.aggregate([
            {"$match": {"carpark_id": {"$in": sorted(ids)}, "lot_type": "C", "timestamp": {"$lte": now}}},
            {"$sort": {"carpark_id": 1, "lot_type": 1, "timestamp": -1}},
            {"$group": {"_id": "$carpark_id", "row": {"$first": "$$ROOT"}}}
        ], maxTimeMS=15000)
        return {r["_id"]: {k:v for k,v in r["row"].items() if k != "_id"} for r in rows}
    def upsert_parks(self, parks):
        with self.connect() as conn:
            managed = management_ready(conn)
            if managed:
                lock_changes(conn)
                # Match the tariff-before-carpark lock order used by assignments.
                conn.execute("SELECT id FROM rate_schedule WHERE id='standard' FOR KEY SHARE")
            with conn.cursor() as cur:
                cur.executemany("""INSERT INTO carpark (id,address,lat,lon,operator_id,rate_id,type,night_parking,short_term)
                    VALUES (%(id)s,%(address)s,%(lat)s,%(lon)s,'HDB','standard',%(type)s,%(night_parking)s,%(short_term)s)
                    ON CONFLICT (id) DO UPDATE SET address=EXCLUDED.address,lat=EXCLUDED.lat,lon=EXCLUDED.lon,
                    type=EXCLUDED.type,night_parking=EXCLUDED.night_parking,short_term=EXCLUDED.short_term""" +
                    (" WHERE NOT EXISTS (SELECT 1 FROM carpark_management m WHERE m.carpark_id=carpark.id AND m.reference_locked)" if managed else ""), parks)
    def insert_readings(self, rows):
        """Bulk insert for the backfill. Returns (inserted, duplicates skipped).

        Unlike write_readings, existing readings are never overwritten."""
        from pymongo.errors import BulkWriteError
        if not rows: return 0, 0
        try:
            return len(self.collection.insert_many(rows, ordered=False).inserted_ids), 0
        except BulkWriteError as error:
            details = error.details
            if any(e["code"] != 11000 for e in details["writeErrors"]): raise
            return details["nInserted"], len(details["writeErrors"])
    def write_readings(self, rows):
        from pymongo import UpdateOne
        if rows:
            self.collection.bulk_write([UpdateOne({"carpark_id": r["carpark_id"], "lot_type": r["lot_type"], "timestamp": r["timestamp"]}, {"$set": r}, upsert=True) for r in rows], ordered=False)
            # Keep the affected hourly summaries current, so live readings reach forecasts.
            self.refresh_summaries([r for r in rows if r["lot_type"] == "C"])
    def health(self):
        with self.connect() as conn:
            accounts_ready = conn.execute("SELECT to_regclass('public.app_user') IS NOT NULL AND to_regclass('public.auth_session') IS NOT NULL").fetchone()[0]
            locations_ready = conn.execute("SELECT to_regclass('public.saved_location') IS NOT NULL").fetchone()[0]
            audit_ready = conn.execute("SELECT to_regclass('public.admin_event') IS NOT NULL").fetchone()[0]
            plans_ready = conn.execute("SELECT to_regclass('public.parking_plan') IS NOT NULL").fetchone()[0]
            carparks_ready = management_ready(conn)
        self.db.command("ping")
        summaries_ready = self.summaries.estimated_document_count() > 0 or self.collection.estimated_document_count() == 0
        return {"reference": "PostgreSQL", "history": "MongoDB", "accounts": "ready" if accounts_ready else "setup required",
                "locations": "ready" if locations_ready else "setup required",
                "plans": "ready" if plans_ready else "setup required",
                "admin_history": "ready" if audit_ready else "setup required",
                "carpark_management": "ready" if carparks_ready else "setup required",
                "summaries": "ready" if summaries_ready else "build required"}
    def close(self): self.mongo.close()

def get_store():
    mode = os.environ.get("PARKSMART_MODE", "demo")
    if mode not in {"demo", "live"}: raise ValueError("PARKSMART_MODE must be demo or live")
    return DemoStore() if mode == "demo" else LiveStore()
