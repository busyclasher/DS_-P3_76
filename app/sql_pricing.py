"""Managed PostgreSQL pricing over typed tariffs, with the existing quote shape.

This is an explicit integration point for the API team. Existing routes keep
their Python estimator until that team adopts and validates this adapter.
"""
from .domain import parse_time

FUNCTION_NAMES = ('tariff_lcm', 'tariff_lcm_agg', 'tariff_stay_minutes',
                  'tariff_cost_periods', 'tariff_quote')
AGGREGATE_NAMES = ('tariff_lcm_agg',)

SCHEMA = r"""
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
    IF NOT FOUND THEN RAISE EXCEPTION 'Unknown or unprojected tariff %', target_id USING ERRCODE = '22023'; END IF;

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
    SELECT r.rules INTO rules FROM rate_schedule r WHERE r.id = target_id;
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
"""


def decode_quote(quote):
    """Only decode timestamps; the database supplies every price and count."""
    quote = dict(quote)
    quote['arrival'] = parse_time(quote['arrival'])
    quote['departure'] = parse_time(quote['departure'])
    quote['breakdown'] = [dict(period, start=parse_time(period['start']), end=parse_time(period['end']))
                          for period in quote['breakdown']]
    return quote


def quote_tariff(conn, rate_id, arrival, minutes):
    """Price one tariff. Unknown IDs and invalid durations raise database errors."""
    row = conn.execute('SELECT tariff_quote(%s, %s, %s) AS quote',
                       (rate_id, parse_time(arrival), minutes)).fetchone()
    return decode_quote(row['quote'] if isinstance(row, dict) else row[0])


def quote_tariffs(conn, rate_ids, arrival, minutes):
    """Price a batch in one SQL statement; return quotes in input order.

    Duplicate IDs are retained, an empty batch returns [], and an invalid ID
    fails the whole request. There is no silent fallback to a different tariff.
    """
    ids = list(rate_ids)
    if not ids:
        return []
    rows = conn.execute('SELECT tariff_quote(x.id, %s, %s) AS quote FROM unnest(%s::text[]) '
                        'WITH ORDINALITY AS x(id, position) ORDER BY x.position',
                        (parse_time(arrival), minutes, ids)).fetchall()
    return [decode_quote(row['quote'] if isinstance(row, dict) else row[0]) for row in rows]


def quote_carparks(conn, carpark_ids, vehicle, arrival, minutes):
    """Resolve C/M assignments and price them in one SQL statement.

    Returns one record per input ID, including duplicates, in input order:
    ``{carpark_id, vehicle_category, rate_id, status, cost}``. Status is ``ok``,
    ``missing_carpark`` or ``missing_assignment``; missing results have no cost.
    Cars use ``carpark.rate_id`` and motorcycles use ``carpark_tariff``. There is
    no default-tariff fallback. A broken/missing projection raises a database
    error, rather than presenting it as an unassigned or free car park.
    """
    if vehicle not in ('C', 'M'):
        raise ValueError('Vehicle category must be C or M')
    ids = list(carpark_ids)
    if not ids:
        return []
    rows = conn.execute('''
        WITH resolved AS (
            SELECT x.id AS carpark_id, x.position, p.id IS NOT NULL AS found,
                   CASE WHEN %s = 'C' THEN p.rate_id ELSE ct.rate_id END AS rate_id
            FROM unnest(%s::text[]) WITH ORDINALITY AS x(id, position)
            LEFT JOIN carpark p ON p.id = x.id
            LEFT JOIN carpark_tariff ct ON ct.carpark_id = p.id AND ct.vehicle_category_id = %s
        )
        SELECT r.carpark_id, r.rate_id,
               CASE WHEN NOT r.found THEN 'missing_carpark'
                    WHEN r.rate_id IS NULL THEN 'missing_assignment' ELSE 'ok' END AS status,
               CASE WHEN r.rate_id IS NOT NULL THEN tariff_quote(r.rate_id, %s, %s) END AS cost
        FROM resolved r ORDER BY r.position
        ''', (vehicle, ids, vehicle, parse_time(arrival), minutes)).fetchall()
    result = []
    for row in rows:
        record = dict(row) if isinstance(row, dict) else dict(zip(('carpark_id', 'rate_id', 'status', 'cost'), row))
        record['vehicle_category'] = vehicle
        if record['cost'] is not None:
            record['cost'] = decode_quote(record['cost'])
        result.append(record)
    return result
