-- Atomic relational tariff and vehicle-assignment cutover from the frozen bridge.
-- Metadata is staged between the two phases and verified by exact DTO round-trip.
DROP VIEW IF EXISTS carpark_search;
DROP TRIGGER IF EXISTS rate_schedule_pricing_sync ON rate_schedule;
DROP TRIGGER IF EXISTS tariff_pricing_managed ON tariff_pricing;
DROP TRIGGER IF EXISTS tariff_band_managed ON tariff_band;
DROP TRIGGER IF EXISTS tariff_band_price_managed ON tariff_band_price;
DROP FUNCTION IF EXISTS tariff_sync_rules();
DROP FUNCTION IF EXISTS tariff_guard_projection();
DROP FUNCTION IF EXISTS tariff_project_rules(TEXT);
DROP FUNCTION IF EXISTS tariff_validate_rules(JSONB);
DROP FUNCTION IF EXISTS tariff_rule_integer(JSONB,BOOLEAN);
DROP FUNCTION IF EXISTS tariff_rule_clock(TEXT);
ALTER TABLE rate_schedule RENAME COLUMN rules TO metadata;
ALTER TABLE rate_schedule ALTER COLUMN metadata SET DEFAULT '{}'::jsonb;
ALTER TABLE carpark_tariff DROP CONSTRAINT carpark_tariff_not_car;
INSERT INTO carpark_tariff(carpark_id,vehicle_category_id,rate_id)
 SELECT id,'C',rate_id FROM carpark WHERE rate_id IS NOT NULL;
ALTER TABLE carpark DROP COLUMN rate_id;
-- INSTALL RELATIONAL TARGET

CREATE TABLE IF NOT EXISTS operator (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vehicle_category (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rate_schedule (
 id TEXT PRIMARY KEY, vehicle_category_id TEXT REFERENCES vehicle_category(id),
 metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
 CONSTRAINT rate_schedule_metadata_check CHECK (
  jsonb_typeof(metadata) = 'object' AND NOT metadata ?| ARRAY[
   'kind','cents_per_minute','peak_cents_per_minute','central','night_cap_cents',
   'free_sunday','session_cents','system','bands']),
 CONSTRAINT rate_schedule_id_vehicle_category_key UNIQUE (id, vehicle_category_id));
CREATE TABLE IF NOT EXISTS carpark (
 id TEXT PRIMARY KEY, address TEXT NOT NULL, lat DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
 lon DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN -180 AND 180), operator_id TEXT REFERENCES operator(id),
 type TEXT NOT NULL, night_parking TEXT NOT NULL, short_term TEXT NOT NULL,
 source_code VARCHAR(20),
 CONSTRAINT carpark_source_code_check CHECK (source_code IS NULL OR (source_code <> '' AND source_code = btrim(source_code))),
 CONSTRAINT carpark_source_operator_check CHECK (source_code IS NULL OR operator_id IS NOT NULL),
 CONSTRAINT carpark_operator_source_key UNIQUE (operator_id, source_code)
);
CREATE INDEX IF NOT EXISTS carpark_coordinates ON carpark(lat, lon);
-- Indexes on foreign keys, so joins and administrator updates avoid sequential scans.
CREATE INDEX IF NOT EXISTS carpark_operator_id_idx ON carpark(operator_id);
INSERT INTO operator VALUES ('HDB','Housing & Development Board') ON CONFLICT DO NOTHING;
INSERT INTO operator VALUES ('URA','Urban Redevelopment Authority') ON CONFLICT DO NOTHING;
INSERT INTO vehicle_category VALUES ('C','Car') ON CONFLICT DO NOTHING;
INSERT INTO vehicle_category VALUES ('M','Motorcycle') ON CONFLICT DO NOTHING;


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
  REFERENCES rate_schedule(id, vehicle_category_id)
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


CREATE TABLE IF NOT EXISTS carpark_capacity (
 carpark_id TEXT NOT NULL REFERENCES carpark(id) ON DELETE CASCADE,
 vehicle_category_id TEXT NOT NULL REFERENCES vehicle_category(id),
 total_lots INTEGER NOT NULL CHECK (total_lots >= 0),
 observed_at TIMESTAMPTZ NOT NULL,
 source TEXT NOT NULL CHECK (source IN ('hdb_availability','ura_details','legacy_observation')),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY (carpark_id, vehicle_category_id)
);


CREATE TABLE IF NOT EXISTS favourite (
 user_id UUID NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
 carpark_id TEXT NOT NULL REFERENCES carpark(id) ON DELETE CASCADE,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY (user_id, carpark_id)
);
CREATE INDEX IF NOT EXISTS favourite_carpark ON favourite(carpark_id);


CREATE TABLE IF NOT EXISTS tariff_pricing (
    rate_id TEXT PRIMARY KEY REFERENCES rate_schedule(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('minute', 'session', 'bands')),
    cents_per_minute BIGINT CHECK (cents_per_minute >= 0),
    peak_cents_per_minute BIGINT CHECK (peak_cents_per_minute >= 0),
    central BOOLEAN NOT NULL DEFAULT FALSE,
    night_cap_cents BIGINT CHECK (night_cap_cents >= 0),
    free_sunday BOOLEAN NOT NULL DEFAULT FALSE,
    session_cents BIGINT CHECK (session_cents >= 0),
    system TEXT CHECK (system IN ('coupon', 'electronic')),
    CHECK ((kind = 'minute' AND cents_per_minute IS NOT NULL AND session_cents IS NULL AND system IS NULL)
        OR (kind = 'session' AND session_cents IS NOT NULL AND cents_per_minute IS NULL
            AND peak_cents_per_minute IS NULL AND night_cap_cents IS NULL AND NOT central AND NOT free_sunday AND system IS NULL)
        OR (kind = 'bands' AND system IS NOT NULL AND cents_per_minute IS NULL
            AND peak_cents_per_minute IS NULL AND night_cap_cents IS NULL AND NOT central AND NOT free_sunday AND session_cents IS NULL))
);
CREATE TABLE IF NOT EXISTS tariff_band (
    rate_id TEXT NOT NULL REFERENCES tariff_pricing(rate_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    start_minute SMALLINT NOT NULL CHECK (start_minute BETWEEN 0 AND 1439),
    end_minute SMALLINT NOT NULL CHECK (end_minute BETWEEN 0 AND 1439),
    PRIMARY KEY (rate_id, ordinal)
);
CREATE TABLE IF NOT EXISTS tariff_band_price (
    rate_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    day_type TEXT NOT NULL CHECK (day_type IN ('weekday', 'saturday', 'sunday_ph')),
    cents BIGINT CHECK (cents >= 0),
    block_minutes INTEGER CHECK (block_minutes > 0),
    PRIMARY KEY (rate_id, ordinal, day_type),
    FOREIGN KEY (rate_id, ordinal) REFERENCES tariff_band(rate_id, ordinal) ON DELETE CASCADE,
    CHECK ((cents IS NULL) = (block_minutes IS NULL))
);

CREATE OR REPLACE FUNCTION tariff_validate_metadata(value JSONB)
RETURNS VOID LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE hints JSONB; band JSONB; element JSONB; field TEXT;
        fields TEXT[] := ARRAY['kind','cents_per_minute','peak_cents_per_minute','central',
            'night_cap_cents','free_sunday','session_cents','system','bands'];
BEGIN
    IF value IS NULL OR jsonb_typeof(value) <> 'object' OR value ?| fields THEN
        RAISE EXCEPTION 'Tariff metadata must be an object without pricing fields' USING ERRCODE = '23514';
    END IF;
    IF NOT value ? '_wire_format' THEN RETURN; END IF;
    hints := value->'_wire_format';
    IF jsonb_typeof(hints) <> 'object' OR hints->'version' IS DISTINCT FROM '1'::jsonb
       OR NOT hints ?& ARRAY['version','fields','nulls','bands']
       OR (hints - ARRAY['version','fields','nulls','bands']) <> '{}'::jsonb
       OR jsonb_typeof(hints->'fields') <> 'array' OR jsonb_typeof(hints->'nulls') <> 'array'
       OR jsonb_typeof(hints->'bands') <> 'array' THEN
        RAISE EXCEPTION 'Invalid tariff representation hints' USING ERRCODE = '23514';
    END IF;
    FOR element IN SELECT x FROM jsonb_array_elements(hints->'fields') x LOOP
        IF jsonb_typeof(element) <> 'string' OR NOT (element #>> '{}') = ANY(fields) THEN
            RAISE EXCEPTION 'Invalid tariff field hint' USING ERRCODE = '23514';
        END IF;
    END LOOP;
    FOR element IN SELECT x FROM jsonb_array_elements(hints->'nulls') x LOOP
        field := element #>> '{}';
        IF jsonb_typeof(element) <> 'string' OR NOT field = ANY(ARRAY['kind',
            'peak_cents_per_minute','central','night_cap_cents','free_sunday'])
            OR NOT hints->'fields' ? field THEN
            RAISE EXCEPTION 'Invalid tariff null hint' USING ERRCODE = '23514';
        END IF;
    END LOOP;
    FOR band IN SELECT x FROM jsonb_array_elements(hints->'bands') x LOOP
        IF jsonb_typeof(band) <> 'object' OR NOT band ?& ARRAY['fields','widths','extras']
           OR (band - ARRAY['fields','widths','extras']) <> '{}'::jsonb
           OR jsonb_typeof(band->'fields') <> 'array' OR jsonb_typeof(band->'widths') <> 'array'
           OR jsonb_array_length(band->'widths') <> 4 OR jsonb_typeof(band->'extras') <> 'object'
           OR band->'extras' ?| ARRAY['start','end','weekday','saturday','sunday_ph','_wire_format'] THEN
            RAISE EXCEPTION 'Invalid tariff band representation hints' USING ERRCODE = '23514';
        END IF;
        FOR element IN SELECT x FROM jsonb_array_elements(band->'fields') x LOOP
            IF jsonb_typeof(element) <> 'string' OR NOT (element #>> '{}') = ANY(ARRAY['weekday','saturday','sunday_ph']) THEN
                RAISE EXCEPTION 'Invalid tariff band day hint' USING ERRCODE = '23514';
            END IF;
        END LOOP;
        FOR element IN SELECT x FROM jsonb_array_elements(band->'widths') x LOOP
            IF element NOT IN ('1'::jsonb, '2'::jsonb) THEN
                RAISE EXCEPTION 'Invalid tariff clock width hint' USING ERRCODE = '23514';
            END IF;
        END LOOP;
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION tariff_assert_complete(target_id TEXT)
RETURNS VOID LANGUAGE plpgsql STABLE AS $$
DECLARE parent_metadata JSONB; pricing_kind TEXT; n BIGINT; first_ordinal INTEGER; last_ordinal INTEGER;
BEGIN
    SELECT metadata INTO parent_metadata FROM rate_schedule WHERE id = target_id;
    IF NOT FOUND THEN RETURN; END IF;
    PERFORM tariff_validate_metadata(parent_metadata);
    SELECT kind INTO pricing_kind FROM tariff_pricing WHERE rate_id = target_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Tariff % requires exactly one pricing row', target_id USING ERRCODE = '23514';
    END IF;
    SELECT count(*), min(ordinal), max(ordinal) INTO n, first_ordinal, last_ordinal
    FROM tariff_band WHERE rate_id = target_id;
    IF n > 0 AND (pricing_kind <> 'bands' OR first_ordinal <> 0 OR last_ordinal <> n - 1) THEN
        RAISE EXCEPTION 'Tariff % has bands of the wrong kind or non-contiguous ordinals', target_id USING ERRCODE = '23514';
    END IF;
    IF EXISTS (SELECT 1 FROM tariff_band b LEFT JOIN tariff_band_price p
               ON p.rate_id = b.rate_id AND p.ordinal = b.ordinal
               WHERE b.rate_id = target_id GROUP BY b.ordinal HAVING count(p.day_type) <> 3) THEN
        RAISE EXCEPTION 'Each tariff band requires all three day rows' USING ERRCODE = '23514';
    END IF;
END $$;

CREATE OR REPLACE FUNCTION tariff_lock_parent()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE old_id TEXT; new_id TEXT; target_id TEXT;
BEGIN
    IF TG_OP <> 'INSERT' THEN old_id := OLD.rate_id; END IF;
    IF TG_OP <> 'DELETE' THEN new_id := NEW.rate_id; END IF;
    FOR target_id IN SELECT DISTINCT x FROM unnest(ARRAY[old_id,new_id]) x WHERE x IS NOT NULL ORDER BY x LOOP
        -- A row-version touch also makes stale REPEATABLE READ writers fail
        -- serialization. A lock alone cannot refresh their old child snapshot.
        UPDATE rate_schedule SET metadata = metadata WHERE id = target_id;
    END LOOP;
    IF TG_OP = 'DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
END $$;

CREATE OR REPLACE FUNCTION tariff_check_deferred()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE old_id TEXT; new_id TEXT; target_id TEXT;
BEGIN
    IF TG_TABLE_NAME = 'rate_schedule' THEN
        IF TG_OP <> 'INSERT' THEN old_id := OLD.id; END IF;
        IF TG_OP <> 'DELETE' THEN new_id := NEW.id; END IF;
    ELSE
        IF TG_OP <> 'INSERT' THEN old_id := OLD.rate_id; END IF;
        IF TG_OP <> 'DELETE' THEN new_id := NEW.rate_id; END IF;
    END IF;
    FOR target_id IN SELECT DISTINCT x FROM unnest(ARRAY[old_id,new_id]) x WHERE x IS NOT NULL ORDER BY x LOOP
        -- Lock first, then validate in a separate statement with a fresh snapshot.
        -- Child writers use the same parent lock; parent deletion may cascade.
        PERFORM 1 FROM rate_schedule WHERE id = target_id FOR UPDATE;
        PERFORM tariff_assert_complete(target_id);
    END LOOP;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION tariff_reject_truncate()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'TRUNCATE would bypass tariff completeness; use transactional DELETE' USING ERRCODE = '23514';
END $$;

CREATE OR REPLACE FUNCTION tariff_rules(target_id TEXT)
RETURNS JSONB LANGUAGE plpgsql STABLE AS $$
DECLARE metadata JSONB; hints JSONB; fields JSONB; nulls JSONB; output JSONB;
        p tariff_pricing%ROWTYPE; b tariff_band%ROWTYPE; price tariff_band_price%ROWTYPE;
        band_hint JSONB; band_output JSONB; band_outputs JSONB := '[]'::jsonb;
        clock_name TEXT; clock_value INTEGER; width_offset INTEGER; hour_text TEXT; minute_text TEXT;
BEGIN
    SELECT r.metadata INTO metadata FROM rate_schedule r WHERE r.id = target_id;
    IF NOT FOUND THEN RETURN NULL; END IF;
    PERFORM tariff_assert_complete(target_id);
    SELECT * INTO STRICT p FROM tariff_pricing WHERE rate_id = target_id;
    hints := metadata->'_wire_format'; fields := hints->'fields'; nulls := hints->'nulls';
    output := metadata - '_wire_format';
    IF p.kind <> 'minute' OR hints IS NULL OR fields ? 'kind' THEN
        output := output || jsonb_build_object('kind', CASE WHEN p.kind = 'minute' AND nulls ? 'kind'
                                                          THEN NULL ELSE p.kind END);
    END IF;
    IF p.kind = 'minute' THEN
        output := output || jsonb_build_object('cents_per_minute', p.cents_per_minute);
        IF hints IS NULL OR fields ? 'peak_cents_per_minute' OR p.peak_cents_per_minute IS NOT NULL THEN
            output := output || jsonb_build_object('peak_cents_per_minute', p.peak_cents_per_minute);
        END IF;
        IF hints IS NULL OR fields ? 'night_cap_cents' OR p.night_cap_cents IS NOT NULL THEN
            output := output || jsonb_build_object('night_cap_cents', p.night_cap_cents);
        END IF;
        IF hints IS NULL OR fields ? 'central' OR p.central THEN
            output := output || jsonb_build_object('central', CASE WHEN NOT p.central AND nulls ? 'central' THEN NULL ELSE p.central END);
        END IF;
        IF hints IS NULL OR fields ? 'free_sunday' OR p.free_sunday THEN
            output := output || jsonb_build_object('free_sunday', CASE WHEN NOT p.free_sunday AND nulls ? 'free_sunday' THEN NULL ELSE p.free_sunday END);
        END IF;
    ELSIF p.kind = 'session' THEN
        output := output || jsonb_build_object('session_cents', p.session_cents);
    ELSE
        IF hints IS NULL OR fields ? 'system' OR p.system <> 'electronic' THEN
            output := output || jsonb_build_object('system', p.system);
        END IF;
        FOR b IN SELECT * FROM tariff_band WHERE rate_id = target_id ORDER BY ordinal LOOP
            band_hint := hints->'bands'->b.ordinal;
            band_output := COALESCE(band_hint->'extras', '{}'::jsonb);
            FOREACH clock_name IN ARRAY ARRAY['start','end'] LOOP
                clock_value := CASE clock_name WHEN 'start' THEN b.start_minute ELSE b.end_minute END;
                width_offset := CASE clock_name WHEN 'start' THEN 0 ELSE 2 END;
                hour_text := (clock_value / 60)::text; minute_text := (clock_value % 60)::text;
                band_output := band_output || jsonb_build_object(clock_name,
                    lpad(hour_text, greatest(length(hour_text), COALESCE((band_hint->'widths'->>width_offset)::int, 2)), '0') || ':' ||
                    lpad(minute_text, greatest(length(minute_text), COALESCE((band_hint->'widths'->>(width_offset + 1))::int, 2)), '0'));
            END LOOP;
            FOR price IN SELECT * FROM tariff_band_price WHERE rate_id = target_id AND ordinal = b.ordinal ORDER BY day_type LOOP
                IF band_hint IS NULL OR band_hint->'fields' ? price.day_type OR price.cents IS NOT NULL THEN
                    band_output := band_output || jsonb_build_object(price.day_type,
                        CASE WHEN price.cents IS NOT NULL THEN jsonb_build_array(price.cents, price.block_minutes) END);
                END IF;
            END LOOP;
            band_outputs := band_outputs || jsonb_build_array(band_output);
        END LOOP;
        IF hints IS NULL OR fields ? 'bands' OR jsonb_array_length(band_outputs) > 0 THEN
            output := output || jsonb_build_object('bands', band_outputs);
        END IF;
    END IF;
    RETURN output;
END $$;

DO $$ DECLARE table_name TEXT; BEGIN
    FOREACH table_name IN ARRAY ARRAY['rate_schedule','tariff_pricing','tariff_band','tariff_band_price'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = table_name::regclass AND tgname = table_name || '_complete') THEN
            EXECUTE format('CREATE CONSTRAINT TRIGGER %I AFTER INSERT OR UPDATE OR DELETE ON %I DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION tariff_check_deferred()', table_name || '_complete', table_name);
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = table_name::regclass AND tgname = table_name || '_no_truncate') THEN
            EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION tariff_reject_truncate()', table_name || '_no_truncate', table_name);
        END IF;
        IF table_name <> 'rate_schedule' AND NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = table_name::regclass AND tgname = table_name || '_parent_lock') THEN
            EXECUTE format('CREATE TRIGGER %I BEFORE INSERT OR UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION tariff_lock_parent()', table_name || '_parent_lock', table_name);
        END IF;
    END LOOP;
END $$;


CREATE OR REPLACE FUNCTION tariff_lcm(a NUMERIC, b NUMERIC)
RETURNS NUMERIC LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT CASE WHEN a = 0 OR b = 0 THEN 0 ELSE abs(div(a, gcd(a, b)) * b) END
$$;
CREATE OR REPLACE AGGREGATE tariff_lcm_agg(NUMERIC)
    (SFUNC = tariff_lcm, STYPE = NUMERIC, INITCOND = '1');

CREATE OR REPLACE FUNCTION tariff_stay_minutes(arrival TIMESTAMPTZ, minutes INTEGER)
RETURNS TABLE (i INTEGER, t TIMESTAMP, clock INTEGER, night BOOLEAN,
              period_date DATE, dow INTEGER, day_type TEXT)
LANGUAGE sql STABLE AS $$
    SELECT g, s.t, (extract(hour FROM s.t) * 60 + extract(minute FROM s.t))::int,
           n.night, CASE WHEN n.night AND s.t::time < time '07:00' THEN s.t::date - 1 ELSE s.t::date END,
           extract(isodow FROM s.t)::int,
           CASE extract(isodow FROM s.t)::int WHEN 7 THEN 'sunday_ph' WHEN 6 THEN 'saturday' ELSE 'weekday' END
    FROM generate_series(0, minutes - 1) AS g
    CROSS JOIN LATERAL (SELECT date_trunc('minute', arrival AT TIME ZONE 'Asia/Singapore') + make_interval(mins => g) AS t) s
    CROSS JOIN LATERAL (SELECT s.t::time >= time '22:30' OR s.t::time < time '07:00' AS night) n
$$;

CREATE OR REPLACE FUNCTION tariff_cost_periods(target_id TEXT, arrival TIMESTAMPTZ, minutes INTEGER)
RETURNS TABLE (period TEXT, period_start TIMESTAMPTZ, period_end TIMESTAMPTZ,
              minute_count INTEGER, standard_minutes INTEGER, peak_minutes INTEGER,
              free_minutes INTEGER, unpublished_minutes INTEGER, subtotal_cents NUMERIC,
              charged_cents NUMERIC, cap_cents BIGINT)
LANGUAGE plpgsql STABLE AS $$
DECLARE p tariff_pricing%ROWTYPE;
BEGIN
    IF minutes IS NULL OR minutes < 1 OR minutes > 1440 THEN
        RAISE EXCEPTION 'Duration must be between 1 and 1440 minutes' USING ERRCODE = '22023';
    END IF;
    IF arrival IS NULL OR NOT isfinite(arrival) THEN
        RAISE EXCEPTION 'Arrival must be a finite timestamp' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO p FROM tariff_pricing WHERE rate_id = target_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Unknown or incomplete tariff %', target_id USING ERRCODE = '22023'; END IF;
    PERFORM tariff_assert_complete(target_id);

    IF p.kind = 'minute' THEN
        RETURN QUERY
        WITH classified AS (
            SELECT s.*, p.free_sunday AND s.dow = 7 AND NOT s.night AS is_free,
                   p.central AND s.dow <= 6 AND s.clock >= 420 AND s.clock < 1020 AS is_peak
            FROM tariff_stay_minutes(arrival, minutes) s
        ), grouped AS (
            SELECT s.night, min(s.t) AS first_at, max(s.t) + interval '1 minute' AS last_at,
                   count(*)::int AS n,
                   count(*) FILTER (WHERE NOT s.is_free AND NOT s.is_peak)::int AS standard_n,
                   count(*) FILTER (WHERE NOT s.is_free AND s.is_peak)::int AS peak_n,
                   count(*) FILTER (WHERE s.is_free)::int AS free_n,
                   sum(CASE WHEN s.is_free THEN 0 WHEN s.is_peak THEN COALESCE(p.peak_cents_per_minute, p.cents_per_minute)
                            ELSE p.cents_per_minute END)::numeric AS subtotal,
                   CASE WHEN s.night THEN p.night_cap_cents END AS cap
            FROM classified s GROUP BY s.night, s.period_date
        )
        SELECT CASE WHEN g.night THEN 'overnight' ELSE 'daytime' END,
               g.first_at AT TIME ZONE 'Asia/Singapore', g.last_at AT TIME ZONE 'Asia/Singapore',
               g.n, g.standard_n, g.peak_n, g.free_n, 0, g.subtotal,
               CASE WHEN g.cap IS NOT NULL THEN least(g.subtotal, g.cap) ELSE g.subtotal END, g.cap
        FROM grouped g ORDER BY g.first_at;
    ELSIF p.kind = 'session' THEN
        RETURN QUERY
        SELECT CASE WHEN s.night THEN 'overnight' ELSE 'daytime' END,
               min(s.t) AT TIME ZONE 'Asia/Singapore', (max(s.t) + interval '1 minute') AT TIME ZONE 'Asia/Singapore',
               count(*)::int, count(*)::int, 0, 0, 0, p.session_cents::numeric, p.session_cents::numeric, NULL::bigint
        FROM tariff_stay_minutes(arrival, minutes) s GROUP BY s.night, s.period_date ORDER BY min(s.t);
    ELSE
        RETURN QUERY
        WITH priced AS (
            SELECT s.*, b.ordinal,
                   CASE WHEN bp.cents > 0 THEN bp.cents END AS cents,
                   CASE WHEN bp.cents > 0 THEN bp.block_minutes END AS block,
                   CASE WHEN bp.cents > 0 THEN concat_ws(':', s.day_type, bp.cents, bp.block_minutes) END AS k
            FROM tariff_stay_minutes(arrival, minutes) s
            LEFT JOIN LATERAL (
                SELECT tb.ordinal FROM tariff_band tb WHERE tb.rate_id = target_id
                  AND CASE WHEN tb.start_minute = tb.end_minute THEN TRUE
                           WHEN tb.start_minute < tb.end_minute THEN s.clock >= tb.start_minute AND s.clock < tb.end_minute
                           ELSE s.clock >= tb.start_minute OR s.clock < tb.end_minute END
                ORDER BY tb.ordinal LIMIT 1
            ) b ON TRUE
            LEFT JOIN tariff_band_price bp ON bp.rate_id = target_id AND bp.ordinal = b.ordinal AND bp.day_type = s.day_type
        ), runs AS (
            SELECT z.*, sum(CASE WHEN z.k IS NOT DISTINCT FROM z.previous_k THEN 0 ELSE 1 END) OVER (ORDER BY z.i) AS run
            FROM (SELECT m.*, lag(m.k) OVER (ORDER BY m.i) AS previous_k FROM priced m) z
        ), coupons AS (
            -- A continuous equal-price run may cross 22:30 or 07:00. Python
            -- books its entire started-block charge into the first minute's
            -- period, so retain that placement as well as the total.
            SELECT min(r.i) AS first_i, div(count(*)::numeric + min(r.block) - 1, min(r.block)) * min(r.cents) AS charge
            FROM runs r WHERE r.k IS NOT NULL AND p.system = 'coupon' GROUP BY r.run
        ), denominators AS (
            SELECT m.night, m.period_date,
                   CASE WHEN p.system = 'coupon' THEN 1::numeric ELSE tariff_lcm_agg(COALESCE(m.block, 1)::numeric) END AS den
            FROM priced m GROUP BY m.night, m.period_date
        ), grouped AS (
            SELECT m.night, min(m.t) AS first_at, max(m.t) + interval '1 minute' AS last_at,
                   count(*)::int AS n,
                   count(*) FILTER (WHERE m.cents IS NOT NULL)::int AS standard_n,
                   count(*) FILTER (WHERE m.ordinal IS NOT NULL AND m.cents IS NULL)::int AS free_n,
                   count(*) FILTER (WHERE m.ordinal IS NULL)::int AS unknown_n,
                   sum(CASE WHEN p.system = 'coupon' THEN COALESCE(c.charge, 0)
                            WHEN m.cents IS NOT NULL THEN m.cents * div(d.den, m.block) ELSE 0 END) AS num, d.den
            FROM priced m JOIN denominators d ON d.night = m.night AND d.period_date = m.period_date
            LEFT JOIN coupons c ON c.first_i = m.i
            GROUP BY m.night, m.period_date, d.den
        )
        SELECT CASE WHEN g.night THEN 'overnight' ELSE 'daytime' END,
               g.first_at AT TIME ZONE 'Asia/Singapore', g.last_at AT TIME ZONE 'Asia/Singapore',
               g.n, g.standard_n, 0, g.free_n, g.unknown_n,
               div(2 * g.num + g.den, 2 * g.den), div(2 * g.num + g.den, 2 * g.den), NULL::bigint
        FROM grouped g ORDER BY g.first_at;
    END IF;
END $$;

CREATE OR REPLACE FUNCTION tariff_quote(target_id TEXT, arrival TIMESTAMPTZ, minutes INTEGER)
RETURNS JSONB LANGUAGE plpgsql STABLE AS $$
DECLARE p tariff_pricing%ROWTYPE; rules JSONB; output JSONB; detail JSONB; tariff JSONB;
        unknown_n INTEGER; total NUMERIC; summaries JSONB; caveat TEXT; normal_arrival TIMESTAMPTZ;
BEGIN
    -- Validate through the pricing function even when the input tariff is absent.
    SELECT sum(x.charged_cents), sum(x.unpublished_minutes)::int,
           jsonb_agg(jsonb_build_object(
             'period', x.period, 'start', x.period_start, 'end', x.period_end, 'minutes', x.minute_count,
             'standard_minutes', x.standard_minutes, 'peak_minutes', x.peak_minutes, 'free_minutes', x.free_minutes,
             'unpublished_minutes', x.unpublished_minutes,
             'amount_before_cap', CASE WHEN x.unpublished_minutes = 0 THEN x.subtotal_cents / 100 END,
             'amount', CASE WHEN x.unpublished_minutes = 0 THEN x.charged_cents / 100 END,
             'cap_amount', x.cap_cents::numeric / 100, 'cap_applied', x.charged_cents < x.subtotal_cents,
             'cap_savings', (x.subtotal_cents - x.charged_cents) / 100) ORDER BY x.period_start)
    INTO total, unknown_n, detail FROM tariff_cost_periods(target_id, arrival, minutes) x;
    SELECT * INTO p FROM tariff_pricing WHERE rate_id = target_id;
    SELECT tariff_rules(target_id) INTO rules;
    normal_arrival := date_trunc('minute', arrival AT TIME ZONE 'Asia/Singapore') AT TIME ZONE 'Asia/Singapore';
    IF p.kind = 'minute' THEN
        SELECT jsonb_agg(value - 'unpublished_minutes' ORDER BY ordinality) INTO detail
        FROM jsonb_array_elements(detail) WITH ORDINALITY;
        tariff := jsonb_build_object('standard_cents_per_minute', p.cents_per_minute,
            'peak_cents_per_minute', CASE WHEN p.central THEN COALESCE(p.peak_cents_per_minute, p.cents_per_minute) END,
            'night_cap_amount', p.night_cap_cents::numeric / 100, 'free_sunday_daytime', p.free_sunday);
        caveat := 'Estimate only; excludes grace periods and unconfigured holiday or special tariffs.';
    ELSE
        IF p.kind = 'session' THEN
            summaries := jsonb_build_array(
                '$' || to_char(p.session_cents::numeric / 100, 'FM999999999999999990.00') || ' per lot for each day session, 07:00–22:30',
                '$' || to_char(p.session_cents::numeric / 100, 'FM999999999999999990.00') || ' per lot for each night session, 22:30–07:00');
        ELSE
            SELECT COALESCE(jsonb_agg(lines.line ORDER BY lines.ordinal), '[]'::jsonb) INTO summaries FROM (
                SELECT b.ordinal,
                    -- Preserve the source's clock spelling in presentation; all
                    -- charging and coverage uses the typed minute columns.
                    (rules->'bands'->b.ordinal->>'start') || '–' || (rules->'bands'->b.ordinal->>'end') || ': ' ||
                    string_agg(CASE bp.day_type WHEN 'weekday' THEN 'Mon–Fri' WHEN 'saturday' THEN 'Sat' ELSE 'Sun/PH' END ||
                        CASE WHEN bp.cents > 0 THEN ' $' || to_char(bp.cents::numeric / 100, 'FM999999999999999990.00') ||
                            ' per ' || bp.block_minutes::text || ' min' ELSE ' free' END, ', '
                        ORDER BY CASE bp.day_type WHEN 'weekday' THEN 1 WHEN 'saturday' THEN 2 ELSE 3 END) AS line
                FROM tariff_band b JOIN tariff_band_price bp USING (rate_id, ordinal)
                WHERE b.rate_id = target_id GROUP BY b.ordinal
            ) lines;
            IF EXISTS (SELECT 1 FROM generate_series(0, 1439) m WHERE NOT EXISTS (
                SELECT 1 FROM tariff_band b WHERE b.rate_id = target_id
                AND CASE WHEN b.start_minute = b.end_minute THEN TRUE
                         WHEN b.start_minute < b.end_minute THEN m >= b.start_minute AND m < b.end_minute
                         ELSE m >= b.start_minute OR m < b.end_minute END)) THEN
                summaries := summaries || jsonb_build_array('Outside these hours: no charge published, so the cost is shown as unknown');
            END IF;
            summaries := summaries || jsonb_build_array(CASE WHEN p.system = 'coupon' THEN 'Coupon parking: charged per started block'
                                                          ELSE 'Electronic parking: charged per minute' END);
        END IF;
        tariff := jsonb_build_object('kind', p.kind, 'standard_cents_per_minute', NULL, 'peak_cents_per_minute', NULL,
            'night_cap_amount', NULL, 'free_sunday_daytime', FALSE, 'summary', summaries);
        caveat := 'Estimate only; excludes grace periods, public holidays and special tariffs.';
        IF unknown_n > 0 THEN
            caveat := 'The operator publishes no charge for ' || unknown_n::text || ' minute' ||
                CASE WHEN unknown_n = 1 THEN '' ELSE 's' END || ' of this stay, so the total is unknown rather than free. ' || caveat;
        END IF;
    END IF;
    output := jsonb_build_object('amount', CASE WHEN unknown_n = 0 THEN total / 100 END, 'currency', 'SGD',
        'verified', COALESCE(rules->'verified', 'null'::jsonb) NOT IN ('null'::jsonb, 'false'::jsonb, '0'::jsonb, '""'::jsonb, '[]'::jsonb, '{}'::jsonb),
        'basis', CASE WHEN rules ? 'label' THEN rules->'label' ELSE to_jsonb(CASE WHEN p.kind = 'minute' THEN 'Configured minute-based tariff'::text ELSE 'Configured tariff'::text END) END,
        'arrival', normal_arrival, 'departure', normal_arrival + make_interval(mins => minutes), 'duration_minutes', minutes,
        'breakdown', detail, 'tariff', tariff, 'caveat', caveat);
    IF p.kind <> 'minute' THEN output := output || jsonb_build_object('unpublished_minutes', unknown_n); END IF;
    RETURN output;
END $$;


DO $$ BEGIN
 -- Search and cost read model: each car park with its operator name and tariff rules.
 -- Created only when missing, like the tables above; change it with an explicit migration.
 IF to_regclass('carpark_search') IS NULL THEN
  CREATE VIEW carpark_search AS
   SELECT c.id, c.address, c.lat, c.lon, o.name AS operator, c.type, c.night_parking, c.short_term,
          t.rate_id, tariff_rules(t.rate_id) AS rate
   FROM carpark c JOIN operator o ON o.id = c.operator_id
   JOIN carpark_tariff t ON t.carpark_id = c.id AND t.vehicle_category_id = 'C';
 END IF;
END $$;


CREATE TABLE IF NOT EXISTS schema_migration (
 id TEXT PRIMARY KEY,
 checksum TEXT NOT NULL,
 applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE rate_schedule ADD CONSTRAINT rate_schedule_metadata_check CHECK (((jsonb_typeof(metadata) = 'object'::text) AND (NOT (metadata ?| ARRAY['kind'::text, 'cents_per_minute'::text, 'peak_cents_per_minute'::text, 'central'::text, 'night_cap_cents'::text, 'free_sunday'::text, 'session_cents'::text, 'system'::text, 'bands'::text]))));
