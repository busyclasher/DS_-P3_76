"""Typed, transactionally maintained projection of the authoritative tariff JSON.

Applications continue writing ``rate_schedule.rules``. These tables deliberately
have no independent edit API: the source-row trigger validates and replaces the
projection in the same transaction. Metadata and revision fields stay untouched.
"""
import re

TABLES = ("tariff_pricing", "tariff_band", "tariff_band_price")
FUNCTION_NAMES = (
    "tariff_rule_integer", "tariff_rule_clock", "tariff_validate_rules",
    "tariff_project_rules", "tariff_sync_rules", "tariff_guard_projection",
)

SCHEMA = r"""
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

CREATE OR REPLACE FUNCTION tariff_rule_integer(value JSONB, required BOOLEAN DEFAULT FALSE)
RETURNS BIGINT LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    IF value IS NULL OR value = 'null'::jsonb THEN
        IF required THEN RAISE EXCEPTION 'Required tariff integer is missing' USING ERRCODE = '23514'; END IF;
        RETURN NULL;
    END IF;
    IF jsonb_typeof(value) <> 'number' OR value::text !~ '^[0-9]+$'
       OR value::numeric > 9223372036854775807 THEN
        RAISE EXCEPTION 'Tariff prices must be non-negative integers within BIGINT range' USING ERRCODE = '23514';
    END IF;
    RETURN value::text::bigint;
END $$;

CREATE OR REPLACE FUNCTION tariff_rule_clock(value TEXT)
RETURNS SMALLINT LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE h INTEGER; m INTEGER;
BEGIN
    IF value IS NULL OR value !~ '^[0-9]{1,2}:[0-9]{1,2}$' THEN
        RAISE EXCEPTION 'Invalid tariff clock' USING ERRCODE = '23514';
    END IF;
    h := split_part(value, ':', 1)::int; m := split_part(value, ':', 2)::int;
    IF h > 23 OR m > 59 THEN RAISE EXCEPTION 'Invalid tariff clock' USING ERRCODE = '23514'; END IF;
    RETURN (h * 60 + m)::smallint;
END $$;

CREATE OR REPLACE FUNCTION tariff_validate_rules(rules JSONB)
RETURNS VOID LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE kind TEXT; band JSONB; price JSONB; day TEXT; field TEXT; block BIGINT;
BEGIN
    IF rules IS NULL OR jsonb_typeof(rules) <> 'object' THEN
        RAISE EXCEPTION 'Tariff rules must be an object' USING ERRCODE = '23514';
    END IF;
    kind := COALESCE(rules->>'kind', 'minute');
    IF kind = 'minute' THEN
        PERFORM tariff_rule_integer(rules->'cents_per_minute', TRUE);
        PERFORM tariff_rule_integer(rules->'peak_cents_per_minute');
        PERFORM tariff_rule_integer(rules->'night_cap_cents');
        FOREACH field IN ARRAY ARRAY['central', 'free_sunday'] LOOP
            IF rules ? field AND jsonb_typeof(rules->field) NOT IN ('boolean', 'null') THEN
                RAISE EXCEPTION 'Tariff flags must be booleans' USING ERRCODE = '23514';
            END IF;
        END LOOP;
        IF COALESCE((rules->>'central')::boolean, FALSE)
           AND rules ? 'peak_cents_per_minute' AND rules->'peak_cents_per_minute' = 'null'::jsonb THEN
            RAISE EXCEPTION 'Central peak rate cannot be explicitly null' USING ERRCODE = '23514';
        END IF;
    ELSIF kind = 'session' THEN
        PERFORM tariff_rule_integer(rules->'session_cents', TRUE);
    ELSIF kind = 'bands' THEN
        IF rules ? 'system' AND COALESCE(rules->>'system', '') NOT IN ('coupon', 'electronic') THEN
            RAISE EXCEPTION 'Unsupported tariff payment system' USING ERRCODE = '23514';
        END IF;
        IF rules ? 'bands' AND jsonb_typeof(rules->'bands') <> 'array' THEN
            RAISE EXCEPTION 'Tariff bands must be an array' USING ERRCODE = '23514';
        END IF;
        FOR band IN SELECT value FROM jsonb_array_elements(COALESCE(rules->'bands', '[]'::jsonb)) LOOP
            IF jsonb_typeof(band) <> 'object' THEN
                RAISE EXCEPTION 'Tariff band must be an object' USING ERRCODE = '23514';
            END IF;
            PERFORM tariff_rule_clock(band->>'start'); PERFORM tariff_rule_clock(band->>'end');
            FOREACH day IN ARRAY ARRAY['weekday', 'saturday', 'sunday_ph'] LOOP
                price := band->day;
                IF price IS NULL OR price = 'null'::jsonb THEN CONTINUE; END IF;
                IF jsonb_typeof(price) <> 'array' OR jsonb_array_length(price) <> 2 THEN
                    RAISE EXCEPTION 'Tariff band price must be null or [cents, minutes]' USING ERRCODE = '23514';
                END IF;
                PERFORM tariff_rule_integer(price->0, TRUE);
                block := tariff_rule_integer(price->1, TRUE);
                IF block < 1 OR block > 2147483647 THEN
                    RAISE EXCEPTION 'Tariff block minutes must be positive integers within INTEGER range' USING ERRCODE = '23514';
                END IF;
            END LOOP;
        END LOOP;
    ELSE
        RAISE EXCEPTION 'Unsupported tariff kind' USING ERRCODE = '23514';
    END IF;
END $$;

CREATE OR REPLACE FUNCTION tariff_guard_projection()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    -- This is a consistency guard for the application role, not an owner-proof
    -- security boundary. Parent deletion is allowed to cascade naturally.
    IF current_setting('parksmart.tariff_projection', TRUE) = 'on' THEN
        IF TG_OP = 'DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
    END IF;
    IF TG_OP = 'DELETE' AND NOT EXISTS (SELECT 1 FROM rate_schedule WHERE id = OLD.rate_id) THEN RETURN OLD; END IF;
    RAISE EXCEPTION 'Edit rate_schedule.rules; typed tariffs are a managed projection' USING ERRCODE = '23514';
END $$;

CREATE OR REPLACE FUNCTION tariff_project_rules(target_id TEXT)
RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE rules JSONB; kind TEXT; old_guard TEXT;
BEGIN
    SELECT r.rules INTO rules FROM rate_schedule r WHERE r.id = target_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Unknown tariff %', target_id USING ERRCODE = '23503'; END IF;
    PERFORM tariff_validate_rules(rules);
    kind := COALESCE(rules->>'kind', 'minute');
    old_guard := current_setting('parksmart.tariff_projection', TRUE);
    PERFORM set_config('parksmart.tariff_projection', 'on', TRUE);
    DELETE FROM tariff_pricing WHERE rate_id = target_id;
    INSERT INTO tariff_pricing (rate_id, kind, cents_per_minute, peak_cents_per_minute,
                               central, night_cap_cents, free_sunday, session_cents, system)
    VALUES (target_id, kind,
        CASE WHEN kind = 'minute' THEN tariff_rule_integer(rules->'cents_per_minute', TRUE) END,
        CASE WHEN kind = 'minute' THEN tariff_rule_integer(rules->'peak_cents_per_minute') END,
        CASE WHEN kind = 'minute' THEN COALESCE((rules->>'central')::boolean, FALSE) ELSE FALSE END,
        CASE WHEN kind = 'minute' THEN tariff_rule_integer(rules->'night_cap_cents') END,
        CASE WHEN kind = 'minute' THEN COALESCE((rules->>'free_sunday')::boolean, FALSE) ELSE FALSE END,
        CASE WHEN kind = 'session' THEN tariff_rule_integer(rules->'session_cents', TRUE) END,
        CASE WHEN kind = 'bands' THEN COALESCE(rules->>'system', 'electronic') END);
    IF kind = 'bands' THEN
        INSERT INTO tariff_band (rate_id, ordinal, start_minute, end_minute)
        SELECT target_id, (x.ordinality - 1)::integer,
               tariff_rule_clock(x.band->>'start'), tariff_rule_clock(x.band->>'end')
        FROM jsonb_array_elements(COALESCE(rules->'bands', '[]'::jsonb)) WITH ORDINALITY AS x(band, ordinality);
        INSERT INTO tariff_band_price (rate_id, ordinal, day_type, cents, block_minutes)
        SELECT target_id, (x.ordinality - 1)::integer, d.day,
               tariff_rule_integer(x.band->d.day->0), tariff_rule_integer(x.band->d.day->1)::integer
        FROM jsonb_array_elements(COALESCE(rules->'bands', '[]'::jsonb)) WITH ORDINALITY AS x(band, ordinality)
        CROSS JOIN unnest(ARRAY['weekday', 'saturday', 'sunday_ph']) AS d(day);
    END IF;
    PERFORM set_config('parksmart.tariff_projection', COALESCE(old_guard, ''), TRUE);
EXCEPTION WHEN OTHERS THEN
    PERFORM set_config('parksmart.tariff_projection', COALESCE(old_guard, ''), TRUE);
    RAISE;
END $$;

CREATE OR REPLACE FUNCTION tariff_sync_rules()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    PERFORM tariff_project_rules(NEW.id);
    RETURN NEW;
END $$;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = 'rate_schedule'::regclass AND tgname = 'rate_schedule_pricing_sync') THEN
        CREATE TRIGGER rate_schedule_pricing_sync AFTER INSERT OR UPDATE OF rules ON rate_schedule
        FOR EACH ROW EXECUTE FUNCTION tariff_sync_rules();
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = 'tariff_pricing'::regclass AND tgname = 'tariff_pricing_managed') THEN
        CREATE TRIGGER tariff_pricing_managed BEFORE INSERT OR UPDATE OR DELETE ON tariff_pricing
        FOR EACH ROW EXECUTE FUNCTION tariff_guard_projection();
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = 'tariff_band'::regclass AND tgname = 'tariff_band_managed') THEN
        CREATE TRIGGER tariff_band_managed BEFORE INSERT OR UPDATE OR DELETE ON tariff_band
        FOR EACH ROW EXECUTE FUNCTION tariff_guard_projection();
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = 'tariff_band_price'::regclass AND tgname = 'tariff_band_price_managed') THEN
        CREATE TRIGGER tariff_band_price_managed BEFORE INSERT OR UPDATE OR DELETE ON tariff_band_price
        FOR EACH ROW EXECUTE FUNCTION tariff_guard_projection();
    END IF;
END $$;
"""


def validate_rules(rules):
    """Read-only preflight before the SQL validation functions are installed.

    Raises ValueError without including the rule payload. SQL repeats validation
    inside the write transaction, so this check is never the integrity boundary.
    """
    def integer(value, required=False, maximum=9223372036854775807):
        if value is None and not required:
            return
        if type(value) is not int or not 0 <= value <= maximum:
            raise ValueError('Tariff prices must be non-negative integers within range')

    if not isinstance(rules, dict):
        raise ValueError('Tariff rules must be an object')
    kind = 'minute' if rules.get('kind') is None else rules['kind']
    if kind == 'minute':
        integer(rules.get('cents_per_minute'), True)
        integer(rules.get('peak_cents_per_minute'))
        integer(rules.get('night_cap_cents'))
        for flag in ('central', 'free_sunday'):
            if rules.get(flag) is not None and type(rules[flag]) is not bool:
                raise ValueError('Tariff flags must be booleans')
        if rules.get('central') and 'peak_cents_per_minute' in rules and rules['peak_cents_per_minute'] is None:
            raise ValueError('Central peak rate cannot be explicitly null')
    elif kind == 'session':
        integer(rules.get('session_cents'), True)
    elif kind == 'bands':
        if 'system' in rules and rules['system'] not in ('coupon', 'electronic'):
            raise ValueError('Unsupported tariff payment system')
        bands = rules.get('bands', [])
        if not isinstance(bands, list):
            raise ValueError('Tariff bands must be an array')
        for band in bands:
            if not isinstance(band, dict):
                raise ValueError('Tariff band must be an object')
            for clock in ('start', 'end'):
                value = band.get(clock)
                if not isinstance(value, str) or not re.fullmatch(r'\d{1,2}:\d{1,2}', value, re.ASCII):
                    raise ValueError('Invalid tariff clock')
                h, m = map(int, value.split(':'))
                if h > 23 or m > 59:
                    raise ValueError('Invalid tariff clock')
            for day in ('weekday', 'saturday', 'sunday_ph'):
                price = band.get(day)
                if price is None:
                    continue
                if not isinstance(price, list) or len(price) != 2:
                    raise ValueError('Tariff band price must be null or [cents, minutes]')
                integer(price[0], True)
                integer(price[1], True, 2147483647)
                if price[1] == 0:
                    raise ValueError('Tariff block minutes must be positive')
    else:
        raise ValueError('Unsupported tariff kind')


def validate_existing(conn):
    """Return invalid source identifiers and reasons, with no writes or DDL."""
    errors = []
    for row in conn.execute('SELECT id, rules FROM rate_schedule ORDER BY id'):
        ident, rules = (row['id'], row['rules']) if isinstance(row, dict) else row
        try:
            validate_rules(rules)
        except ValueError as exc:
            errors.append({'rate_id': ident, 'reason': str(exc)})
    return errors


def _expected_rows(ident, rules):
    kind = 'minute' if rules.get('kind') is None else rules['kind']
    pricing = (ident, kind, rules['cents_per_minute'] if kind == 'minute' else None,
               rules.get('peak_cents_per_minute') if kind == 'minute' else None,
               bool(rules.get('central')) if kind == 'minute' else False,
               rules.get('night_cap_cents') if kind == 'minute' else None,
               bool(rules.get('free_sunday')) if kind == 'minute' else False,
               rules['session_cents'] if kind == 'session' else None,
               rules.get('system', 'electronic') if kind == 'bands' else None)
    bands, prices = [], []
    if kind == 'bands':
        for ordinal, band in enumerate(rules.get('bands', [])):
            clock = lambda value: int(value.split(':')[0]) * 60 + int(value.split(':')[1])
            bands.append((ident, ordinal, clock(band['start']), clock(band['end'])))
            for day in ('weekday', 'saturday', 'sunday_ph'):
                cents, block = band.get(day) or (None, None)
                prices.append((ident, ordinal, day, cents, block))
    return pricing, sorted(bands), sorted(prices)


def _stored_rows(conn):
    result = {}
    columns = (('tariff_pricing', 'rate_id, kind, cents_per_minute, peak_cents_per_minute, central, '
                                'night_cap_cents, free_sunday, session_cents, system'),
               ('tariff_band', 'rate_id, ordinal, start_minute, end_minute'),
               ('tariff_band_price', 'rate_id, ordinal, day_type, cents, block_minutes'))
    for table, names in columns:
        for row in conn.execute(f'SELECT {names} FROM {table}'):
            values = tuple(row[name.strip()] for name in names.split(',')) if isinstance(row, dict) else tuple(row)
            entry = result.setdefault(values[0], [None, [], []])
            if table == 'tariff_pricing':
                entry[0] = values
            else:
                entry[1 if table == 'tariff_band' else 2].append(values)
    return {ident: (rows[0], sorted(rows[1]), sorted(rows[2])) for ident, rows in result.items()}


def projection_errors(conn):
    """Read-only comparison of every typed row with its authoritative rules.

    Call only after all three projection tables exist. This also detects
    missing/extra band-day rows and changed ordering, not only missing parents.
    """
    stored = _stored_rows(conn)
    errors = []
    for row in conn.execute('SELECT id, rules FROM rate_schedule ORDER BY id'):
        ident, rules = (row['id'], row['rules']) if isinstance(row, dict) else row
        try:
            validate_rules(rules)
            expected = _expected_rows(ident, rules)
            if stored.pop(ident, None) != expected:
                errors.append(f'tariff_projection:{ident}')
        except ValueError:
            errors.append(f'tariff_rules:{ident}')
    errors.extend(f'tariff_projection:{ident}:orphan' for ident in sorted(stored))
    return errors


def backfill(conn):
    """Rebuild projections in the caller's transaction; preserve source records.

    Repeating this operation produces identical rows. Sorting and locking the
    source rows keeps concurrent editors/importers from racing the projection.
    The caller owns commit/rollback, including installation of the DDL above.
    """
    rows = conn.execute('SELECT id, rules FROM rate_schedule ORDER BY id FOR UPDATE').fetchall()
    stored = _stored_rows(conn)
    changed = 0
    for row in rows:
        ident, rules = (row['id'], row['rules']) if isinstance(row, dict) else row
        validate_rules(rules)
        if stored.get(ident) != _expected_rows(ident, rules):
            conn.execute('SELECT tariff_project_rules(%s)', (ident,))
            changed += 1
    return changed
