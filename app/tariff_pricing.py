"""Authoritative relational tariffs with a lossless legacy API serializer.

The caller owns each write transaction. JSON metadata contains annotations and
representation hints only; all prices, clocks and charging flags live in SQL.
"""
from copy import deepcopy
import re

from psycopg.types.json import Jsonb

TABLES = ("tariff_pricing", "tariff_band", "tariff_band_price")
PRICING_FIELDS = ('kind', 'cents_per_minute', 'peak_cents_per_minute', 'central',
                  'night_cap_cents', 'free_sunday', 'session_cents', 'system', 'bands')
DAYS = ('weekday', 'saturday', 'sunday_ph')
FUNCTION_NAMES = ('tariff_validate_metadata', 'tariff_assert_complete', 'tariff_lock_parent',
                  'tariff_check_deferred', 'tariff_reject_truncate', 'tariff_rules')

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
"""


def validate_rules(rules):
    """Validate the legacy/API shape without writes or database dependencies.

    Raises ValueError without including the rule payload. Typed SQL constraints
    enforce prices and completeness independently of this input check.
    """
    def integer(value, required=False, maximum=9223372036854775807):
        """Reject a price that is not a non-negative integer within range (None is allowed unless required)."""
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


def encode_rules(rules):
    """Split an API tariff without storing a second copy of any pricing value.

    Explicit nulls, absent keys and clock widths affect the existing DTO and
    editor eligibility. Only those representation details are kept as hints.
    Unsupported inactive pricing keys must be reviewed rather than discarded.
    """
    validate_rules(rules)
    if '_wire_format' in rules:
        raise ValueError('The _wire_format metadata key is reserved')
    kind = rules.get('kind') or 'minute'
    active = {'kind'} | {
        'minute': {'cents_per_minute', 'peak_cents_per_minute', 'central', 'night_cap_cents', 'free_sunday'},
        'session': {'session_cents'}, 'bands': {'system', 'bands'},
    }[kind]
    if (set(rules) & set(PRICING_FIELDS)) - active:
        raise ValueError('Inactive tariff pricing fields cannot be migrated losslessly')
    hints = {'version': 1, 'fields': [field for field in PRICING_FIELDS if field in rules],
             'nulls': [field for field in PRICING_FIELDS if field in rules and rules[field] is None],
             'bands': []}
    for band in rules.get('bands', []):
        if '_wire_format' in band:
            raise ValueError('The _wire_format band metadata key is reserved')
        hints['bands'].append({
            'fields': [day for day in DAYS if day in band],
            'widths': [len(part) for clock in ('start', 'end') for part in band[clock].split(':')],
            'extras': deepcopy({key: value for key, value in band.items() if key not in ('start', 'end', *DAYS)}),
        })
    metadata = deepcopy({key: value for key, value in rules.items() if key not in PRICING_FIELDS})
    metadata['_wire_format'] = hints
    pricing, bands, prices = _expected_rows(None, rules)
    return metadata, pricing[1:], [row[1:] for row in bands], [row[1:] for row in prices]


def write_tariff(conn, ident, category, rules, *, insert_only=False):
    """Write one complete tariff in the caller's transaction, taking its parent lock.

    Insert-only imports preserve every existing field and return False for a
    duplicate ID. The ordinary path updates metadata and typed children together;
    audit work can share the transaction and roll everything back on failure.
    """
    metadata, pricing, bands, prices = encode_rules(rules)
    conflict = 'DO NOTHING' if insert_only else (
        'DO UPDATE SET vehicle_category_id=EXCLUDED.vehicle_category_id, metadata=EXCLUDED.metadata')
    row = conn.execute('INSERT INTO rate_schedule (id,vehicle_category_id,metadata) VALUES (%s,%s,%s) '
                       f'ON CONFLICT (id) {conflict} RETURNING id',
                       (ident, category, Jsonb(metadata))).fetchone()
    if row is None:
        return False
    conn.execute('DELETE FROM tariff_pricing WHERE rate_id=%s', (ident,))
    conn.execute('INSERT INTO tariff_pricing (rate_id,kind,cents_per_minute,peak_cents_per_minute,central,'
                 'night_cap_cents,free_sunday,session_cents,system) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                 (ident, *pricing))
    if bands:
        with conn.cursor() as cur:
            cur.executemany('INSERT INTO tariff_band (rate_id,ordinal,start_minute,end_minute) VALUES (%s,%s,%s,%s)',
                            [(ident, *row) for row in bands])
            cur.executemany('INSERT INTO tariff_band_price (rate_id,ordinal,day_type,cents,block_minutes) '
                            'VALUES (%s,%s,%s,%s,%s)', [(ident, *row) for row in prices])
    return True


def load_tariff(conn, ident, *, lock=False):
    """Load the legacy DTO; an editor locks first and reads in a fresh statement."""
    if lock and conn.execute('SELECT id FROM rate_schedule WHERE id=%s FOR UPDATE', (ident,)).fetchone() is None:
        return None
    row = conn.execute('SELECT id,vehicle_category_id,tariff_rules(id) AS rules FROM rate_schedule WHERE id=%s',
                       (ident,)).fetchone()
    if row is None:
        return None
    return (row['id'], row['vehicle_category_id'], row['rules']) if isinstance(row, dict) else tuple(row)


def _has_metadata(conn):
    """Whether rate_schedule has the metadata column of the relational release."""
    return bool(conn.execute("SELECT 1 FROM pg_attribute WHERE attrelid='rate_schedule'::regclass "
                             "AND attname='metadata' AND NOT attisdropped").fetchone())


def _valid_metadata(value):
    """Whether tariff metadata holds only annotations and well-formed formatting hints, never prices."""
    if not isinstance(value, dict) or set(value) & set(PRICING_FIELDS):
        return False
    if '_wire_format' not in value:
        return True
    hints = value['_wire_format']
    if (not isinstance(hints, dict) or set(hints) != {'version', 'fields', 'nulls', 'bands'}
            or type(hints['version']) is not int or hints['version'] != 1
            or any(not isinstance(hints[key], list) for key in ('fields', 'nulls', 'bands'))):
        return False
    if any(not isinstance(field, str) or field not in PRICING_FIELDS for field in hints['fields']):
        return False
    if any(not isinstance(field, str) or field not in ('kind', 'peak_cents_per_minute', 'central',
            'night_cap_cents', 'free_sunday') or field not in hints['fields'] for field in hints['nulls']):
        return False
    for band in hints['bands']:
        if (not isinstance(band, dict) or set(band) != {'fields', 'widths', 'extras'}
                or not isinstance(band['fields'], list) or any(day not in DAYS for day in band['fields'])
                or not isinstance(band['widths'], list) or len(band['widths']) != 4
                or any(type(width) is not int or width not in (1, 2) for width in band['widths'])
                or not isinstance(band['extras'], dict)
                or set(band['extras']) & {'start', 'end', *DAYS, '_wire_format'}):
            return False
    return True


def integrity_errors(conn):
    """Inspect relational completeness without triggering writes or SQL errors."""
    stored = _stored_rows(conn)
    errors = []
    for row in conn.execute('SELECT id,metadata FROM rate_schedule ORDER BY id'):
        ident, metadata = (row['id'], row['metadata']) if isinstance(row, dict) else row
        if not _valid_metadata(metadata):
            errors.append(f'tariff_metadata:{ident}')
        pricing, bands, prices = stored.pop(ident, (None, [], []))
        if pricing is None:
            errors.append(f'tariff_pricing:{ident}:missing')
            continue
        if bands and (pricing[1] != 'bands' or [row[1] for row in bands] != list(range(len(bands)))):
            errors.append(f'tariff_bands:{ident}:kind_or_order')
        expected_days = {(ordinal, day) for _, ordinal, _, _ in bands for day in DAYS}
        if {(row[1], row[2]) for row in prices} != expected_days:
            errors.append(f'tariff_band_prices:{ident}:incomplete')
    errors.extend(f'tariff_pricing:{ident}:orphan' for ident in sorted(stored))
    return errors


def validate_existing(conn):
    """Read-only validation for both historical JSON and the relational target."""
    if _has_metadata(conn):
        return [{'rate_id': error.split(':')[1], 'reason': error} for error in integrity_errors(conn)]
    errors = []
    for row in conn.execute('SELECT id, rules FROM rate_schedule ORDER BY id'):
        ident, rules = (row['id'], row['rules']) if isinstance(row, dict) else row
        try:
            validate_rules(rules)
        except ValueError as exc:
            errors.append({'rate_id': ident, 'reason': str(exc)})
    return errors


def _expected_rows(ident, rules):
    """The typed pricing, band and band-price rows that represent a tariff's JSON rules."""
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
    """The typed rows stored for every tariff, keyed by tariff ID."""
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
    """Inspect the frozen historical bridge, or the relational target's integrity.

    The historical comparison requires all three typed tables. It also detects
    missing/extra band-day rows and changed ordering, not only missing parents.
    """
    if _has_metadata(conn):
        return integrity_errors(conn)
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
    """Support the frozen historical bridge without rewriting target tariffs.

    Historical JSON databases can rebuild their old projection. Once metadata
    replaces rules, this function only validates completeness and returns zero.
    The caller owns commit/rollback throughout the recognised migration path.
    """
    if _has_metadata(conn):
        errors = integrity_errors(conn)
        if errors:
            raise ValueError('Relational tariffs require explicit repair: ' + ', '.join(errors))
        return 0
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
