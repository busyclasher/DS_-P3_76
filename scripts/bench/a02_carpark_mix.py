"""A-02: aggregate queries with GROUP BY and HAVING over the real HDB reference data.

Both read active car parks from the carpark_search view (a car park is active unless
carpark_management says otherwise).

1. Tariff usage: car parks by type and tariff, with the tariff's verification status.
   HAVING keeps groups of 10 or more car parks; FILTER counts night parking and
   whole-day short-term parking per group.
2. Planning areas: car parks per URA region and planning area, with region subtotals
   and a grand total from GROUP BY ROLLUP. HAVING keeps planning areas with 10 or more
   car parks (subtotals always pass), and FILTER counts the Central Area tariff.
Run: python -m scripts.bench.a02_carpark_mix
"""
from .common import RESULTS, pg, write_csv

ACTIVE = """
FROM carpark_search v
LEFT JOIN carpark_management m ON m.carpark_id = v.id
WHERE COALESCE(m.active, TRUE)
"""

TARIFF_USAGE = """
SELECT v.type AS carpark_type, v.rate_id AS tariff,
       COALESCE((v.rate->>'verified')::boolean, false) AS tariff_verified,
       count(*) AS carparks,
       count(*) FILTER (WHERE v.night_parking = 'YES') AS with_night_parking,
       round(100.0 * count(*) FILTER (WHERE v.short_term = 'WHOLE DAY') / count(*), 1) AS whole_day_short_term_pct
""" + ACTIVE + """
GROUP BY v.type, v.rate_id, tariff_verified
HAVING count(*) >= 10
ORDER BY carparks DESC, carpark_type, tariff
"""

PLANNING_AREAS = """
SELECT CASE WHEN GROUPING(p.region) = 1 THEN 'All regions' ELSE p.region END AS region,
       CASE WHEN GROUPING(p.name) = 1 THEN 'All planning areas' ELSE p.name END AS planning_area,
       count(*) AS carparks,
       count(*) FILTER (WHERE v.rate_id = 'hdb-central') AS central_area_tariff,
       count(*) FILTER (WHERE v.night_parking = 'YES') AS with_night_parking,
       round(100.0 * count(*) FILTER (WHERE v.type = 'MULTI-STOREY CAR PARK') / count(*), 1) AS multi_storey_pct
FROM carpark_search v
JOIN carpark_area a ON a.carpark_id = v.id
JOIN planning_area p ON p.id = a.planning_area_id
LEFT JOIN carpark_management m ON m.carpark_id = v.id
WHERE COALESCE(m.active, TRUE)
GROUP BY ROLLUP (p.region, p.name)
HAVING count(*) >= 10 OR GROUPING(p.name) = 1
ORDER BY GROUPING(p.region), p.region, GROUPING(p.name), carparks DESC, p.name
"""


def rows_of(cur):
    """The cursor's rows as dictionaries."""
    names = [d.name for d in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def main():
    """Run the tariff-usage and planning-area queries and record what HAVING filters out."""
    with pg() as conn:
        usage = rows_of(conn.execute(TARIFF_USAGE))
        areas = rows_of(conn.execute(PLANNING_AREAS))
        total = conn.execute("SELECT count(*)" + ACTIVE).fetchone()[0]
        # Groups that HAVING removes, to show the filter is doing real work.
        usage_dropped = conn.execute("SELECT count(*), COALESCE(sum(n), 0) FROM (SELECT count(*) AS n" + ACTIVE +
                                     "GROUP BY v.type, v.rate_id, COALESCE((v.rate->>'verified')::boolean, false)) g "
                                     "WHERE n < 10").fetchone()
        area_dropped = conn.execute("SELECT count(*), COALESCE(sum(n), 0) FROM (SELECT count(*) AS n FROM carpark_search v "
                                    "JOIN carpark_area a ON a.carpark_id = v.id LEFT JOIN carpark_management m "
                                    "ON m.carpark_id = v.id WHERE COALESCE(m.active, TRUE) GROUP BY a.planning_area_id) g "
                                    "WHERE n < 10").fetchone()
        unplaced = conn.execute("SELECT count(*)" + ACTIVE + "AND NOT EXISTS (SELECT 1 FROM carpark_area a "
                                "WHERE a.carpark_id = v.id)").fetchone()[0]
    for name, rows in (("A-02-carpark-mix", usage), ("A-02-planning-areas", areas)):
        (RESULTS / f"{name}.csv").unlink(missing_ok=True)
        write_csv(name, rows)
    covered = sum(r["carparks"] for r in usage)
    print(f"tariff usage: {len(usage)} groups with 10 or more car parks, covering {covered} of {total}; "
          f"HAVING removed {usage_dropped[0]} smaller groups holding {usage_dropped[1]} car parks")
    for r in usage:
        print(" ", r)
    kept = [r for r in areas if r["planning_area"] != "All planning areas"]
    print(f"planning areas: {len(kept)} areas with 10 or more car parks, plus region subtotals and the total; "
          f"HAVING removed {area_dropped[0]} areas holding {area_dropped[1]} car parks; "
          f"{unplaced} car parks are outside every planning area")
    for r in areas:
        if r["planning_area"] == "All planning areas":
            print(" ", r)


if __name__ == "__main__":
    main()
