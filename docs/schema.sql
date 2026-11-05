-- Generated from app schema constants; review before use.
BEGIN;

CREATE TABLE IF NOT EXISTS operator (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vehicle_category (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rate_schedule (id TEXT PRIMARY KEY, vehicle_category_id TEXT REFERENCES vehicle_category(id), rules JSONB NOT NULL,
 CONSTRAINT rate_schedule_id_vehicle_category_key UNIQUE (id, vehicle_category_id));
CREATE TABLE IF NOT EXISTS carpark (
 id TEXT PRIMARY KEY, address TEXT NOT NULL, lat DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
 lon DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN -180 AND 180), operator_id TEXT REFERENCES operator(id),
 rate_id TEXT REFERENCES rate_schedule(id), type TEXT NOT NULL, night_parking TEXT NOT NULL, short_term TEXT NOT NULL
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

INSERT INTO rate_schedule (id,vehicle_category_id,rules) VALUES ('standard','C','{"label": "Unverified standard assumption · S$0.02/min", "cents_per_minute": 2, "peak_cents_per_minute": 4, "night_cap_cents": 500, "central": false, "free_sunday": false, "verified": false}'::jsonb) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS app_user (
 id UUID PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
 display_name TEXT NOT NULL CHECK (length(display_name) BETWEEN 1 AND 60),
 role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 failed_logins INTEGER NOT NULL DEFAULT 0, locked_until TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS auth_session (
 token_hash BYTEA PRIMARY KEY, csrf_hash BYTEA NOT NULL,
 user_id UUID NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(), expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_session_user ON auth_session(user_id);


CREATE TABLE IF NOT EXISTS saved_location (
 id UUID PRIMARY KEY,
 user_id UUID NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
 name TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 60),
 lat DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN 1.15 AND 1.5),
 lon DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN 103.55 AND 104.15),
 revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS saved_location_owner_name ON saved_location(user_id, lower(name));


CREATE TABLE IF NOT EXISTS parking_plan (
 id UUID PRIMARY KEY, user_id UUID NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
 name TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 60),
 destination TEXT NOT NULL CHECK (length(btrim(destination)) BETWEEN 1 AND 150),
 lat DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN 1.15 AND 1.5),
 lon DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN 103.55 AND 104.15),
 arrival TIMESTAMPTZ NOT NULL,
 duration INTEGER NOT NULL CHECK (duration BETWEEN 1 AND 1440),
 radius INTEGER NOT NULL CHECK (radius BETWEEN 100 AND 5000),
 preference TEXT NOT NULL CHECK (preference IN ('balanced','availability','cost','distance')),
 history_days INTEGER NOT NULL CHECK (history_days IN (7,30,90,365)),
 revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS parking_plan_owner_name ON parking_plan(user_id,lower(name));


CREATE TABLE IF NOT EXISTS carpark_management (
 carpark_id TEXT PRIMARY KEY REFERENCES carpark(id) ON DELETE CASCADE,
 active BOOLEAN NOT NULL DEFAULT TRUE,
 reference_locked BOOLEAN NOT NULL DEFAULT FALSE,
 revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
 created_by TEXT NOT NULL, updated_by TEXT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);


CREATE TABLE IF NOT EXISTS admin_event (
 id BIGSERIAL PRIMARY KEY,
 occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 actor_id TEXT,
 actor_username TEXT NOT NULL,
 entity_type TEXT NOT NULL CHECK (entity_type IN ('carpark', 'tariff')),
 entity_id TEXT NOT NULL,
 action TEXT NOT NULL CHECK (action IN ('create', 'edit', 'deactivate', 'reactivate', 'archive', 'restore', 'assign_tariff')),
 before_state JSONB,
 after_state JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS admin_event_actor ON admin_event USING btree (actor_username, id DESC);
CREATE INDEX IF NOT EXISTS admin_event_entity ON admin_event USING btree (entity_type, entity_id, id DESC);

CREATE OR REPLACE FUNCTION reject_admin_event_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'Administrator events are append-only'; END;
$$;
CREATE OR REPLACE TRIGGER admin_event_immutable BEFORE DELETE OR UPDATE OR TRUNCATE ON admin_event FOR EACH STATEMENT EXECUTE FUNCTION reject_admin_event_change();


CREATE TABLE IF NOT EXISTS carpark_tariff (
 carpark_id TEXT NOT NULL REFERENCES carpark(id) ON DELETE CASCADE,
 vehicle_category_id TEXT NOT NULL REFERENCES vehicle_category(id),
 rate_id TEXT NOT NULL,
 PRIMARY KEY (carpark_id, vehicle_category_id),
 CONSTRAINT carpark_tariff_rate_fkey FOREIGN KEY (rate_id, vehicle_category_id)
  REFERENCES rate_schedule(id, vehicle_category_id),
 CONSTRAINT carpark_tariff_not_car CHECK (vehicle_category_id <> 'C')
);
CREATE INDEX IF NOT EXISTS carpark_tariff_rate ON carpark_tariff(rate_id);


CREATE TABLE IF NOT EXISTS planning_area (
 id TEXT PRIMARY KEY CHECK (id ~ '^[A-Z0-9]{1,8}$'),
 name TEXT NOT NULL UNIQUE CHECK (length(name) BETWEEN 1 AND 80),
 region TEXT NOT NULL CHECK (length(region) BETWEEN 1 AND 80),
 central_area BOOLEAN NOT NULL DEFAULT FALSE,
 boundary JSONB NOT NULL CHECK (jsonb_typeof(boundary) = 'array' AND jsonb_array_length(boundary) > 0)
);
CREATE TABLE IF NOT EXISTS carpark_area (
 carpark_id TEXT PRIMARY KEY REFERENCES carpark(id) ON DELETE CASCADE,
 planning_area_id TEXT NOT NULL REFERENCES planning_area(id)
);
CREATE INDEX IF NOT EXISTS carpark_area_planning_area ON carpark_area(planning_area_id);

COMMIT;
