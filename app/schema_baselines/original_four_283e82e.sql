-- Pinned historical schema: 283e82ed20dff1fffaf98586aacbd0209925ace6
-- Source: app/store.py (SCHEMA plus initialise standard seed)
-- Never regenerate this snapshot from the current application DDL.
BEGIN;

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
INSERT INTO rate_schedule VALUES ('standard','C','{"label": "Unverified standard assumption · S$0.02/min", "cents_per_minute": 2, "peak_cents_per_minute": 4, "night_cap_cents": 500, "central": false, "free_sunday": false, "verified": false}'::jsonb) ON CONFLICT DO NOTHING;
COMMIT;
