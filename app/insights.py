"""Administrator insights that combine both databases.

MongoDB averages every car park's hourly summaries for one weekday and hour, with the
same pipeline search uses for its forecasts. PostgreSQL then joins those averages to
planning areas and lot counts and aggregates them: GROUP BY ROLLUP gives each planning
area, each region and Singapore as a whole in one pass, FILTER keeps only car parks with
enough history in the averages, HAVING drops areas with too few of them, and a window
function ranks the areas from busiest to quietest. A second query summarises tariff use
per vehicle category with GROUP BY, FILTER and HAVING.

Read-only. A car park counts towards an area's expected free lots only when its average
comes from at least two dates (the forecast rule) and its lot count is known.
"""
from psycopg.rows import dict_row

MIN_SAMPLE_DAYS = 2

ELIGIBLE = """
SELECT t.carpark_id
FROM carpark_tariff t
LEFT JOIN carpark_management m ON m.carpark_id = t.carpark_id
WHERE t.vehicle_category_id = %s AND COALESCE(m.active, TRUE)
"""

AREAS = """
WITH typical AS (
  SELECT f.carpark_id, f.fraction, f.sample_days
  FROM unnest(%(ids)s::text[], %(fractions)s::float8[], %(days)s::int[]) AS f(carpark_id, fraction, sample_days)
), parks AS (
  SELECT p.region, p.name AS planning_area, c.id, cc.total_lots,
         (f.sample_days >= %(min_days)s AND cc.total_lots IS NOT NULL) AS counted, f.fraction
  FROM carpark c
  JOIN carpark_tariff t ON t.carpark_id = c.id AND t.vehicle_category_id = %(vehicle)s
  JOIN carpark_area a ON a.carpark_id = c.id
  JOIN planning_area p ON p.id = a.planning_area_id
  LEFT JOIN carpark_management m ON m.carpark_id = c.id
  LEFT JOIN carpark_capacity cc ON cc.carpark_id = c.id AND cc.vehicle_category_id = %(vehicle)s
  LEFT JOIN typical f ON f.carpark_id = c.id
  WHERE COALESCE(m.active, TRUE)
)
SELECT region, planning_area,
       CASE WHEN GROUPING(region) = 1 THEN 'all' WHEN GROUPING(planning_area) = 1 THEN 'region' ELSE 'area' END AS level,
       count(*) AS carparks,
       count(*) FILTER (WHERE counted) AS carparks_with_history,
       sum(total_lots) FILTER (WHERE counted) AS lots_with_history,
       round(sum(total_lots * fraction) FILTER (WHERE counted))::bigint AS expected_free_lots,
       round((100 * sum(total_lots * fraction) FILTER (WHERE counted)
              / NULLIF(sum(total_lots) FILTER (WHERE counted), 0))::numeric, 1) AS expected_free_percent,
       CASE WHEN GROUPING(planning_area) = 0 THEN
         rank() OVER (PARTITION BY GROUPING(region), GROUPING(planning_area)
                      ORDER BY sum(total_lots * fraction) FILTER (WHERE counted)
                               / NULLIF(sum(total_lots) FILTER (WHERE counted), 0) ASC NULLS LAST)
       END AS busiest_rank
FROM parks
GROUP BY ROLLUP (region, planning_area)
HAVING GROUPING(planning_area) = 1 OR count(*) FILTER (WHERE counted) >= %(min_carparks)s
ORDER BY GROUPING(region), region, GROUPING(planning_area) DESC, busiest_rank, planning_area
"""

TARIFFS = """
SELECT t.vehicle_category_id AS vehicle, r.id AS tariff_id, r.metadata->>'label' AS label, tp.kind,
       count(*) AS carparks,
       count(*) FILTER (WHERE p.central_area) AS central_area_carparks,
       count(*) FILTER (WHERE COALESCE(m.active, TRUE)) AS active_carparks,
       round(avg(cc.total_lots))::int AS average_lots
FROM carpark_tariff t
JOIN rate_schedule r ON r.id = t.rate_id
JOIN tariff_pricing tp ON tp.rate_id = r.id
LEFT JOIN carpark_management m ON m.carpark_id = t.carpark_id
LEFT JOIN carpark_area a ON a.carpark_id = t.carpark_id
LEFT JOIN planning_area p ON p.id = a.planning_area_id
LEFT JOIN carpark_capacity cc ON cc.carpark_id = t.carpark_id AND cc.vehicle_category_id = t.vehicle_category_id
GROUP BY t.vehicle_category_id, r.id, tp.kind
HAVING count(*) >= %(min_carparks)s
ORDER BY vehicle, carparks DESC, tariff_id
"""


def report(store, arrival, start, end, vehicle="C", min_carparks=3):
    """Typical free lots per planning area for the arrival's weekday and hour, and tariff use."""
    with store.connect() as conn:
        ids = {row[0] for row in conn.execute(ELIGIBLE, (vehicle,)).fetchall()}
    typical = store.forecast_summary(ids, arrival, start, end, vehicle=vehicle)
    ordered = sorted(typical)
    with store.connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(AREAS, {"ids": ordered, "fractions": [typical[i]["fraction"] for i in ordered],
                            "days": [typical[i]["sample_days"] for i in ordered], "vehicle": vehicle,
                            "min_days": MIN_SAMPLE_DAYS, "min_carparks": min_carparks})
        areas = cur.fetchall()
        cur.execute(TARIFFS, {"min_carparks": 1})
        tariffs = cur.fetchall()
    for row in areas:
        if row["expected_free_percent"] is not None:
            row["expected_free_percent"] = float(row["expected_free_percent"])
    return {
        "vehicle": vehicle,
        "weekday": arrival.isoweekday(),
        "hour": arrival.hour,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "carparks_considered": len(ids),
        "carparks_with_summaries": len(typical),
        "min_sample_days": MIN_SAMPLE_DAYS,
        "min_carparks_per_area": min_carparks,
        "areas": areas,
        "tariffs": tariffs,
    }
