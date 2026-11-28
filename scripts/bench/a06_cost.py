"""A-06: the parking cost estimate as a PostgreSQL function, checked against app.domain.estimate_cost.

bench.estimate_cost_cents prices every tariff kind the application supports:

  minute rates (HDB cars): the stay is expanded into one row per minute with generate_series,
    each minute is classified as free (Sunday daytime), peak (central car parks, Monday to
    Saturday, 07:00 to 17:00), night (22:30 to 07:00) or standard, the minutes are grouped into
    daytime and overnight periods, each overnight period is capped with LEAST, and the periods
    are summed.
  sessions (HDB motorcycles): one charge for every daytime or overnight session the stay
    touches, counted with count(DISTINCT ...).
  time bands (URA): each minute takes the first band that covers it (a LATERAL lookup over the
    band array). Electronic parking charges a fraction of a block per minute; the fractions are
    summed exactly over a common denominator (an lcm aggregate) and rounded half up per period,
    as the Python estimator does with Fraction. Coupon parking charges per started block over
    each continuous stretch at one rate, found with a gaps-and-islands window query. A minute
    that no band covers makes the cost unknown, so the function returns NULL, as the Python
    estimator returns no amount.

Run: python -m scripts.bench.a06_cost   (every stay must match the Python estimator to the cent)
"""
import random
import time
from collections import Counter
from datetime import datetime, timedelta

from psycopg.types.json import Jsonb

from app.domain import SG, estimate_cost
from app.vehicle_tariffs import hdb_tariffs
from .common import pg, write_json

FUNCTION = """
CREATE OR REPLACE AGGREGATE bench.lcm_agg(bigint) (SFUNC = lcm, STYPE = bigint, INITCOND = '1');

CREATE OR REPLACE FUNCTION bench.clock_minutes(value text) RETURNS integer LANGUAGE sql IMMUTABLE AS
$$ SELECT split_part(value, ':', 1)::int * 60 + split_part(value, ':', 2)::int $$;

-- One row per minute of the stay in Singapore time, with its daytime or overnight period.
CREATE OR REPLACE FUNCTION bench.stay_minutes(arrival timestamptz, minutes integer)
RETURNS TABLE (i integer, t timestamp, clock integer, night boolean, period_date date, dow integer, day_type text)
LANGUAGE sql STABLE AS $$
  SELECT g, s.t, (extract(hour FROM s.t) * 60 + extract(minute FROM s.t))::int, n.night,
         CASE WHEN n.night AND s.t::time < time '07:00' THEN s.t::date - 1 ELSE s.t::date END,
         extract(isodow FROM s.t)::int,
         CASE extract(isodow FROM s.t)::int WHEN 7 THEN 'sunday_ph' WHEN 6 THEN 'saturday' ELSE 'weekday' END
  FROM generate_series(0, minutes - 1) AS g
  CROSS JOIN LATERAL (SELECT date_trunc('minute', arrival AT TIME ZONE 'Asia/Singapore') + make_interval(mins => g) AS t) s
  CROSS JOIN LATERAL (SELECT (s.t::time >= time '22:30' OR s.t::time < time '07:00') AS night) n
$$;

CREATE OR REPLACE FUNCTION bench.estimate_cost_cents(rules jsonb, arrival timestamptz, minutes integer)
RETURNS bigint LANGUAGE plpgsql STABLE AS $$
DECLARE total bigint;
BEGIN
  IF minutes IS NULL OR minutes < 1 OR minutes > 1440 THEN
    RAISE EXCEPTION 'Duration must be between 1 and 1440 minutes';
  END IF;

  IF rules->>'kind' = 'session' THEN
    SELECT count(DISTINCT (s.night, s.period_date)) * (rules->>'session_cents')::bigint INTO total
    FROM bench.stay_minutes(arrival, minutes) s;
    RETURN total;
  END IF;

  IF rules->>'kind' = 'bands' THEN
    WITH m AS (
      SELECT s.i, s.night, s.period_date, s.day_type, b.idx,
             CASE WHEN jsonb_typeof(b.band -> s.day_type) = 'array'
                       AND (b.band -> s.day_type ->> 0)::numeric > 0 AND (b.band -> s.day_type ->> 1)::numeric > 0
                  THEN b.band -> s.day_type END AS price
      FROM bench.stay_minutes(arrival, minutes) s
      LEFT JOIN LATERAL (
        SELECT x.idx, x.band
        FROM jsonb_array_elements(COALESCE(rules->'bands', '[]'::jsonb)) WITH ORDINALITY AS x(band, idx)
        CROSS JOIN LATERAL (SELECT bench.clock_minutes(x.band->>'start') AS st, bench.clock_minutes(x.band->>'end') AS en) c
        WHERE CASE WHEN c.st = c.en THEN true
                   WHEN c.st < c.en THEN s.clock >= c.st AND s.clock < c.en
                   ELSE s.clock >= c.st OR s.clock < c.en END
        ORDER BY x.idx LIMIT 1) b ON true
    ), priced AS (
      SELECT i, night, period_date, idx, (price->>0)::bigint AS cents, (price->>1)::bigint AS block,
             CASE WHEN price IS NOT NULL THEN concat_ws(':', day_type, price->>0, price->>1) END AS k
      FROM m
    ), runs AS (
      -- Gaps and islands: a new run starts whenever the day type or price changes.
      SELECT *, sum(CASE WHEN k IS NOT DISTINCT FROM prev THEN 0 ELSE 1 END) OVER (ORDER BY i) AS run
      FROM (SELECT *, lag(k) OVER (ORDER BY i) AS prev FROM priced) z
    ), coupon AS (
      SELECT sum((stretch + block - 1) / block * cents) AS cents
      FROM (SELECT run, min(cents) AS cents, min(block) AS block, count(*) AS stretch
            FROM runs WHERE k IS NOT NULL GROUP BY run) r
    ), electronic AS (
      -- Exact sum of cents/block per minute over the period's lcm of block sizes, rounded half up.
      SELECT sum(div(2 * num + den, 2 * den)) AS cents
      FROM (SELECT night, period_date, sum(n * cents * (l / block)) AS num, l AS den
            FROM (SELECT night, period_date, cents, block, count(*) AS n,
                         bench.lcm_agg(block) OVER (PARTITION BY night, period_date) AS l
                  FROM priced WHERE k IS NOT NULL GROUP BY night, period_date, cents, block) g
            GROUP BY night, period_date, l) p
    )
    SELECT CASE WHEN EXISTS (SELECT 1 FROM m WHERE idx IS NULL) THEN NULL
                WHEN rules->>'system' = 'coupon' THEN COALESCE((SELECT cents FROM coupon), 0)
                ELSE COALESCE((SELECT cents FROM electronic), 0) END
    INTO total;
    RETURN total;
  END IF;

  WITH priced AS (
    SELECT s.night, s.period_date,
           CASE
             WHEN COALESCE((rules->>'free_sunday')::boolean, false) AND s.dow = 7 AND NOT s.night THEN 0
             WHEN COALESCE((rules->>'central')::boolean, false) AND s.dow <= 6
                  AND s.t::time >= time '07:00' AND s.t::time < time '17:00'
               THEN COALESCE((rules->>'peak_cents_per_minute')::int, (rules->>'cents_per_minute')::int)
             ELSE (rules->>'cents_per_minute')::int
           END AS cents
    FROM bench.stay_minutes(arrival, minutes) s
  )
  SELECT sum(CASE WHEN night AND rules->>'night_cap_cents' IS NOT NULL
                  THEN least(subtotal, (rules->>'night_cap_cents')::bigint) ELSE subtotal END)
  INTO total
  FROM (SELECT night, period_date, sum(cents) AS subtotal FROM priced GROUP BY night, period_date) periods;
  RETURN total;
END $$;
"""


def install(conn):
    """Create the bench schema and the SQL cost function in it."""
    conn.execute("CREATE SCHEMA IF NOT EXISTS bench")
    conn.execute(FUNCTION)


def random_rules(rng):
    """A random per-minute tariff, sometimes Central Area, with or without a night cap."""
    cents = rng.randint(1, 5)
    rules = {"cents_per_minute": cents, "central": rng.random() < .5, "free_sunday": rng.random() < .3,
             "night_cap_cents": rng.choice([None, 200, 300, 500, 800])}
    if rules["central"]:
        rules["peak_cents_per_minute"] = cents + rng.randint(0, 4)
    return rules


def random_price(rng):
    """A random band price: unpublished, published as free, or cents per block."""
    roll = rng.random()
    if roll < .15:
        return None                     # no charge published for this day type: free
    if roll < .22:
        return [0, 30]                  # published as free
    return [rng.choice([20, 30, 50, 60, 65, 120, 150]), rng.choice([10, 15, 30, 60, 630])]


def random_bands(rng):
    """1 to 4 bands on a 30-minute grid: some cover the whole day, some leave unpublished gaps,
    some wrap past midnight, and neighbours often share a price (one continuous coupon stretch)."""
    count = rng.randint(1, 4)
    clock = lambda m: f"{m // 60 % 24:02d}:{m % 60:02d}"
    if rng.random() < .1:
        cuts = [rng.randrange(0, 1440, 30)] * 2                 # start equal to end: the whole day
        count = 1
    else:
        cuts = sorted(rng.sample(range(0, 1440, 30), count + 1))
        if rng.random() < .5:
            cuts[-1] = cuts[0] + 1440                           # close the loop: no gaps, last band wraps
    bands, previous = [], None
    for k in range(count):
        band = {"start": clock(cuts[k]), "end": clock(cuts[k + 1])}
        for day in ("weekday", "saturday", "sunday_ph"):
            band[day] = previous[day] if previous and rng.random() < .3 else random_price(rng)
        bands.append(band)
        previous = band
    if rng.random() < .3:                                       # an overlapping band: the first match wins
        start, length = rng.randrange(0, 1440, 30), rng.randrange(60, 1440, 30)
        bands.insert(rng.randint(0, len(bands)), {"start": clock(start), "end": clock(start + length),
                                                  **{day: random_price(rng) for day in ("weekday", "saturday", "sunday_ph")}})
    return {"kind": "bands", "system": rng.choice(["electronic", "coupon"]), "bands": bands}


FIXTURES = [   # the band and session tariffs used in the application's own tests
    {"kind": "session", "session_cents": 65},
    {"kind": "bands", "system": "electronic", "bands": [
        {"start": "08:30", "end": "17:00", "weekday": [50, 30], "saturday": [50, 30], "sunday_ph": None},
        {"start": "17:00", "end": "22:00", "weekday": [50, 30], "saturday": None, "sunday_ph": None},
        {"start": "22:00", "end": "08:30", "weekday": [65, 630], "saturday": [65, 630], "sunday_ph": [65, 630]}]},
    {"kind": "bands", "system": "coupon", "bands": [
        {"start": "08:30", "end": "17:00", "weekday": [50, 30], "saturday": [50, 30], "sunday_ph": None},
        {"start": "17:00", "end": "22:00", "weekday": [50, 30], "saturday": None, "sunday_ph": None},
        {"start": "22:00", "end": "08:30", "weekday": [65, 630], "saturday": [65, 630], "sunday_ph": [65, 630]}]},
    {"kind": "bands", "system": "coupon", "bands": [
        {"start": "07:00", "end": "22:30", "weekday": [60, 30], "saturday": [60, 30], "sunday_ph": [0, 30]}]},
    {"kind": "bands", "system": "electronic", "bands": [
        {"start": "00:00", "end": "00:00", "weekday": [60, 30], "saturday": [60, 30], "sunday_ph": [60, 30]}]},
]


def kind(rules):
    """The tariff kind used to group results: minute, session or bands with its system."""
    return rules.get("kind", "minute") if rules.get("kind") != "bands" else f"bands ({rules.get('system')})"


def cases(n=1000, seed=2003):
    """Random and boundary test cases (tariff, arrival, minutes) covering every tariff kind."""
    rng = random.Random(seed)
    out = []
    base = datetime(2026, 1, 1, tzinfo=SG)
    stay = lambda: (base + timedelta(seconds=rng.randint(0, 364 * 86400)), rng.randint(1, 1440))
    for _ in range(n):
        arrival = base + timedelta(seconds=rng.randint(0, 364 * 86400))
        out.append((random_rules(rng), arrival, rng.randint(1, 1440)))
    # Boundary cases: night start and end, peak start and end, a Sunday, midnight, the longest stay.
    sunday = datetime(2026, 11, 1, tzinfo=SG)
    central = {"cents_per_minute": 2, "peak_cents_per_minute": 4, "central": True, "free_sunday": True, "night_cap_cents": 500}
    edges = ((22, 29), (22, 30), (6, 59), (7, 0), (16, 59), (17, 0), (0, 0), (23, 59))
    for hh, mm in edges:
        for day in (sunday, sunday + timedelta(days=1), sunday - timedelta(days=1)):
            for minutes in (1, 2, 61, 1440):
                out.append((central, day.replace(hour=hh, minute=mm, second=37), minutes))
    # Session and time-band tariffs, added with the motorcycle and URA tariffs.
    for _ in range(300):
        out.append(({"kind": "session", "session_cents": rng.choice([50, 65, 80, 120])}, *stay()))
    for _ in range(n):
        out.append((random_bands(rng), *stay()))
    # The real HDB tariffs and the application's test fixtures, at every edge and weekday.
    real = [dict(rules) for _, _, rules in hdb_tariffs()]
    for rules in real + FIXTURES:
        for hh, mm in edges + ((8, 29), (8, 30), (21, 59), (22, 0)):
            for day in (sunday - timedelta(days=1), sunday, sunday + timedelta(days=1)):
                for minutes in (1, 31, 125, 1440):
                    out.append((rules, day.replace(hour=hh, minute=mm), minutes))
    return out


# Deliberate faults: each must make the parity check fail, which shows the cases can catch them.
MUTATIONS = {"coupon blocks rounded down": ("(stretch + block - 1) / block", "stretch / block"),
             "electronic periods truncated": ("div(2 * num + den, 2 * den)", "div(num, den)"),
             "last matching band used": ("ORDER BY x.idx LIMIT 1", "ORDER BY x.idx DESC LIMIT 1"),
             "coupon stretches ignore the day type": ("concat_ws(':', day_type, price->>0, price->>1)",
                                                      "concat_ws(':', price->>0, price->>1)"),
             "night cap ignored": ("least(subtotal, (rules->>'night_cap_cents')::bigint)", "subtotal")}
BATCH = ("SELECT bench.estimate_cost_cents(r, a, m) FROM unnest(%s::jsonb[], %s::timestamptz[], %s::int[]) "
         "WITH ORDINALITY AS x(r, a, m, i) ORDER BY i")


def python_cents(rules, arrival, minutes):
    """The application's Python estimate in cents, or None when the cost is unknown."""
    amount = estimate_cost(rules, arrival, minutes)["amount"]
    return None if amount is None else int(round(amount * 100))


def main():
    """Compare the SQL function with the Python estimator on every case, then check that each deliberate fault is caught."""
    sample = cases()
    with pg() as conn:
        install(conn)
        t0 = time.perf_counter()
        expected = [python_cents(*case) for case in sample]
        python_ms = (time.perf_counter() - t0) * 1000
        t0 = time.perf_counter()
        actual = [conn.execute("SELECT bench.estimate_cost_cents(%s, %s, %s)", (Jsonb(r), a, m)).fetchone()[0]
                  for r, a, m in sample]
        sql_ms = (time.perf_counter() - t0) * 1000
        # Set-based: every estimate in a single query.
        t0 = time.perf_counter()
        arrays = ([Jsonb(c[0]) for c in sample], [c[1] for c in sample], [c[2] for c in sample])
        batch = conn.execute(BATCH, arrays).fetchall()
        batch_ms = (time.perf_counter() - t0) * 1000
        conn.commit()
        caught = {}
        for name, (old, new) in MUTATIONS.items():
            conn.execute(FUNCTION.replace(old, new))     # inside a transaction that is rolled back
            caught[name] = sum(e != row[0] for e, row in zip(expected, conn.execute(BATCH, arrays).fetchall()))
            conn.rollback()
    mismatches = [(i, kind(sample[i][0]), e, a) for i, (e, a) in enumerate(zip(expected, actual)) if e != a]
    batch_ok = [row[0] for row in batch] == expected
    ok = not mismatches and batch_ok and all(caught.values())
    kinds = Counter(kind(r) for r, _, _ in sample)
    unknown = Counter(kind(sample[i][0]) for i, e in enumerate(expected) if e is None)
    write_json("A-06-cost-parity", {"all_match": ok, "cases": len(sample), "cases_by_tariff_kind": dict(kinds),
                                     "unknown_cost_cases_by_kind": dict(unknown),
                                     "random_minute_rate_cases": 1000, "minute_rate_boundary_cases": 96,
                                     "real_hdb_tariffs": [i for i, _, _ in hdb_tariffs()],
                                     "mismatches": mismatches[:10], "set_based_matches": batch_ok,
                                     "deliberate_faults_mismatches": caught,
                                     "timing_ms": {"python_total": round(python_ms, 1), "sql_one_call_per_stay": round(sql_ms, 1),
                                                   "sql_one_query_for_all": round(batch_ms, 1)}})
    print(f"{len(sample)} stays {dict(kinds)}: {len(mismatches)} mismatches, set-based query matches: {batch_ok}")
    print(f"unknown cost (unpublished minutes): {dict(unknown)}")
    print(f"deliberate faults, mismatches each causes: {caught}")
    print(f"python {python_ms:.0f} ms | sql one call per stay {sql_ms:.0f} ms | sql one query for all {batch_ms:.0f} ms")
    print("ALL MATCH" if ok else "MISMATCH " + str(mismatches[:5]))
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
