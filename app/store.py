"""PostgreSQL reference data + MongoDB history, or an explicit synthetic demo."""
import math
import os
from datetime import datetime, timedelta
from .domain import SG
from .history import forecast_pipeline, forecast_summary, history_profile, profile_pipeline, profile_points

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
        self.collection.create_index([("carpark_id", 1), ("lot_type", 1), ("timestamp", -1)], unique=True)
    def carparks(self):
        from psycopg.rows import dict_row
        with self.connect() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT c.id,c.address,c.lat,c.lon,o.name AS operator,c.type,c.night_parking,c.short_term,r.rules AS rate FROM carpark c JOIN operator o ON o.id=c.operator_id JOIN rate_schedule r ON r.id=c.rate_id")
                return cur.fetchall()
    def has_carpark(self, ident):
        with self.connect() as conn:
            return conn.execute("SELECT EXISTS (SELECT 1 FROM carpark WHERE id=%s)", (ident,)).fetchone()[0]
    def forecast_summary(self, ids, arrival, start, end):
        if not ids: return {}
        rows = self.collection.aggregate(forecast_pipeline(ids, arrival, start, end), maxTimeMS=15000)
        return {row["_id"]: {"fraction": row["fraction"], "sample_days": row["sample_days"]} for row in rows}
    def history_profile(self, ident, weekday, start, end):
        rows = self.collection.aggregate(profile_pipeline(ident, weekday, start, end), maxTimeMS=15000)
        return profile_points(rows)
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
            with conn.cursor() as cur:
                cur.executemany("""INSERT INTO carpark (id,address,lat,lon,operator_id,rate_id,type,night_parking,short_term)
                    VALUES (%(id)s,%(address)s,%(lat)s,%(lon)s,'HDB','standard',%(type)s,%(night_parking)s,%(short_term)s)
                    ON CONFLICT (id) DO UPDATE SET address=EXCLUDED.address,lat=EXCLUDED.lat,lon=EXCLUDED.lon,
                    type=EXCLUDED.type,night_parking=EXCLUDED.night_parking,short_term=EXCLUDED.short_term""", parks)
    def write_readings(self, rows):
        from pymongo import UpdateOne
        if rows:
            self.collection.bulk_write([UpdateOne({"carpark_id": r["carpark_id"], "lot_type": r["lot_type"], "timestamp": r["timestamp"]}, {"$set": r}, upsert=True) for r in rows], ordered=False)
    def health(self):
        with self.connect() as conn:
            accounts_ready = conn.execute("SELECT to_regclass('public.app_user') IS NOT NULL AND to_regclass('public.auth_session') IS NOT NULL").fetchone()[0]
        self.db.command("ping")
        return {"reference": "PostgreSQL", "history": "MongoDB", "accounts": "ready" if accounts_ready else "setup required"}
    def close(self): self.mongo.close()

def get_store():
    mode = os.environ.get("PARKSMART_MODE", "demo")
    if mode not in {"demo", "live"}: raise ValueError("PARKSMART_MODE must be demo or live")
    return DemoStore() if mode == "demo" else LiveStore()
