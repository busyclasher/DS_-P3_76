"""A-06: the parking cost estimate as a PostgreSQL function, checked against app.domain.estimate_cost.

bench.estimate_cost_cents expands the stay into one row per minute with generate_series,
classifies each minute as free (Sunday daytime), peak (central car parks, Monday to Saturday,
07:00 to 17:00), night (22:30 to 07:00) or standard, groups the minutes into daytime and
overnight periods, caps each overnight period with LEAST, and sums the result.
Run: python -m scripts.bench.a06_cost   (1,000 random stays plus boundary cases must match to the cent)
"""
import random
import time
from datetime import datetime, timedelta

from psycopg.types.json import Jsonb

from app.domain import SG, estimate_cost
from .common import pg, write_json

FUNCTION = """
CREATE OR REPLACE FUNCTION bench.estimate_cost_cents(rules jsonb, arrival timestamptz, minutes integer)
RETURNS bigint LANGUAGE plpgsql STABLE AS $$
DECLARE total bigint;
BEGIN
  IF minutes IS NULL OR minutes < 1 OR minutes > 1440 THEN
    RAISE EXCEPTION 'Duration must be between 1 and 1440 minutes';
  END IF;
  WITH stay AS (
    SELECT date_trunc('minute', arrival AT TIME ZONE 'Asia/Singapore') + make_interval(mins => g) AS t
    FROM generate_series(0, minutes - 1) AS g
  ), classified AS (
    SELECT t, (t::time >= time '22:30' OR t::time < time '07:00') AS night, extract(isodow FROM t)::int AS dow
    FROM stay
  ), priced AS (
    SELECT night,
           CASE WHEN night AND t::time < time '07:00' THEN t::date - 1 ELSE t::date END AS period_date,
           CASE
             WHEN COALESCE((rules->>'free_sunday')::boolean, false) AND dow = 7 AND NOT night THEN 0
             WHEN COALESCE((rules->>'central')::boolean, false) AND dow <= 6
                  AND t::time >= time '07:00' AND t::time < time '17:00'
               THEN COALESCE((rules->>'peak_cents_per_minute')::int, (rules->>'cents_per_minute')::int)
             ELSE (rules->>'cents_per_minute')::int
           END AS cents
    FROM classified
  )
  SELECT sum(CASE WHEN night AND rules->>'night_cap_cents' IS NOT NULL
                  THEN least(subtotal, (rules->>'night_cap_cents')::bigint) ELSE subtotal END)
  INTO total
  FROM (SELECT night, period_date, sum(cents) AS subtotal FROM priced GROUP BY night, period_date) periods;
  RETURN total;
END $$;
"""


def install(conn):
    conn.execute("CREATE SCHEMA IF NOT EXISTS bench")
    conn.execute(FUNCTION)


def random_rules(rng):
    cents = rng.randint(1, 5)
    rules = {"cents_per_minute": cents, "central": rng.random() < .5, "free_sunday": rng.random() < .3,
             "night_cap_cents": rng.choice([None, 200, 300, 500, 800])}
    if rules["central"]:
        rules["peak_cents_per_minute"] = cents + rng.randint(0, 4)
    return rules


def cases(n=1000, seed=2003):
    rng = random.Random(seed)
    out = []
    base = datetime(2026, 1, 1, tzinfo=SG)
    for _ in range(n):
        arrival = base + timedelta(seconds=rng.randint(0, 364 * 86400))
        out.append((random_rules(rng), arrival, rng.randint(1, 1440)))
    # Boundary cases: night start and end, peak start and end, a Sunday, midnight, the longest stay.
    sunday = datetime(2026, 11, 1, tzinfo=SG)
    central = {"cents_per_minute": 2, "peak_cents_per_minute": 4, "central": True, "free_sunday": True, "night_cap_cents": 500}
    for hh, mm in ((22, 29), (22, 30), (6, 59), (7, 0), (16, 59), (17, 0), (0, 0), (23, 59)):
        for day in (sunday, sunday + timedelta(days=1), sunday - timedelta(days=1)):
            for minutes in (1, 2, 61, 1440):
                out.append((central, day.replace(hour=hh, minute=mm, second=37), minutes))
    return out


def python_cents(rules, arrival, minutes):
    return int(round(estimate_cost(rules, arrival, minutes)["amount"] * 100))


def main():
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
        batch = conn.execute("SELECT bench.estimate_cost_cents(r, a, m) FROM unnest(%s::jsonb[], %s::timestamptz[], %s::int[]) "
                             "WITH ORDINALITY AS x(r, a, m, i) ORDER BY i",
                             ([Jsonb(c[0]) for c in sample], [c[1] for c in sample], [c[2] for c in sample])).fetchall()
        batch_ms = (time.perf_counter() - t0) * 1000
        conn.commit()
    mismatches = [(i, e, a) for i, (e, a) in enumerate(zip(expected, actual)) if e != a]
    batch_ok = [row[0] for row in batch] == expected
    ok = not mismatches and batch_ok
    write_json("A-06-cost-parity", {"all_match": ok, "cases": len(sample), "random_cases": 1000,
                                     "boundary_cases": len(sample) - 1000, "mismatches": mismatches[:10],
                                     "set_based_matches": batch_ok,
                                     "timing_ms": {"python_total": round(python_ms, 1), "sql_one_call_per_stay": round(sql_ms, 1),
                                                   "sql_one_query_for_all": round(batch_ms, 1)}})
    print(f"{len(sample)} stays: {len(mismatches)} mismatches, set-based query matches: {batch_ok}")
    print(f"python {python_ms:.0f} ms | sql one call per stay {sql_ms:.0f} ms | sql one query for all {batch_ms:.0f} ms")
    print("ALL MATCH" if ok else "MISMATCH")
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
