"""A-02: aggregate query with GROUP BY and HAVING over the real HDB reference data.

Breaks the active car parks down by car park type and tariff verification status,
reading from the carpark_search view. HAVING keeps only groups of 10 or more car parks,
and FILTER clauses count night parking and whole-day short-term parking per group.
Run: python -m scripts.bench.a02_carpark_mix
"""
from .common import RESULTS, pg, write_csv

QUERY = """
SELECT v.type AS carpark_type,
       COALESCE((v.rate->>'verified')::boolean, false) AS tariff_verified,
       count(*) AS carparks,
       count(*) FILTER (WHERE v.night_parking = 'YES') AS with_night_parking,
       round(100.0 * count(*) FILTER (WHERE v.short_term = 'WHOLE DAY') / count(*), 1) AS whole_day_short_term_pct
FROM carpark_search v
LEFT JOIN carpark_management m ON m.carpark_id = v.id
WHERE COALESCE(m.active, TRUE)
GROUP BY v.type, tariff_verified
HAVING count(*) >= 10
ORDER BY carparks DESC, carpark_type
"""


def main():
    with pg() as conn:
        cur = conn.execute(QUERY)
        names = [d.name for d in cur.description]
        rows = [dict(zip(names, row)) for row in cur.fetchall()]
        total = conn.execute("SELECT count(*) FROM carpark_search").fetchone()[0]
        # Groups that HAVING removes, to show the filter is doing real work.
        dropped = conn.execute("SELECT count(*), COALESCE(sum(n), 0) FROM (SELECT count(*) AS n FROM carpark_search "
                               "GROUP BY type, COALESCE((rate->>'verified')::boolean, false)) g WHERE n < 10").fetchone()
    path = RESULTS / "A-02-carpark-mix.csv"
    if path.exists(): path.unlink()
    write_csv("A-02-carpark-mix", rows)
    covered = sum(r["carparks"] for r in rows)
    print(f"{len(rows)} groups with 10 or more car parks, covering {covered} of {total} car parks; "
          f"HAVING removed {dropped[0]} smaller groups holding {dropped[1]} car parks")
    for r in rows:
        print(r)


if __name__ == "__main__":
    main()
