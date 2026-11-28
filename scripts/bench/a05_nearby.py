"""A-05: nearby search in SQL, compared with the application's Python distance filter.

The SQL version narrows the search with a bounding box on the indexed (lat, lon) columns,
then applies the same Haversine formula as app.domain.distance_m, written term by term in
the same order so both give identical distances.
Run: python -m scripts.bench.a05_nearby   (checks SQL and Python return the same car parks)
"""
from math import cos, radians

from app.domain import distance_m
from app.store import DESTINATIONS
from .common import pg, write_json

METRES_PER_DEGREE = 6371000 * 3.141592653589793 / 180

SQL = """
SELECT id FROM carpark_search
WHERE lat BETWEEN %(lat0)s - %(dlat)s AND %(lat0)s + %(dlat)s
  AND lon BETWEEN %(lon0)s - %(dlon)s AND %(lon0)s + %(dlon)s
  AND 6371000 * 2 * asin(least(1, sqrt(
        power(sin((radians(lat) - radians(%(lat0)s)) / 2), 2)
        + cos(radians(%(lat0)s)) * cos(radians(lat)) * power(sin(radians(lon - %(lon0)s) / 2), 2)))) <= %(radius)s
"""


def box(lat0, radius):
    """Half-widths in degrees, padded 5 per cent so the box never cuts off a car park inside the radius."""
    dlat = radius / METRES_PER_DEGREE * 1.05
    return dlat, dlat / cos(radians(abs(lat0) + dlat))


def sql_nearby(conn, lat0, lon0, radius):
    """IDs within the radius, found in SQL with a bounding box and the haversine formula."""
    dlat, dlon = box(lat0, radius)
    rows = conn.execute(SQL, {"lat0": lat0, "lon0": lon0, "dlat": dlat, "dlon": dlon, "radius": radius}).fetchall()
    return {r[0] for r in rows}


def all_carparks(conn):
    """Every car park's ID and coordinates."""
    return conn.execute("SELECT id, lat, lon FROM carpark_search").fetchall()


def python_nearby(parks, lat0, lon0, radius):
    """IDs within the radius, found with the application's Python distance."""
    return {p[0] for p in parks if distance_m(lat0, lon0, p[1], p[2]) <= radius}


def main():
    """Check that SQL and Python find the same car parks for every destination and radius."""
    checks = []
    with pg() as conn:
        parks = all_carparks(conn)
        for dest in DESTINATIONS:
            for radius in (500, 1500, 5000):
                sql, py = sql_nearby(conn, dest["lat"], dest["lon"], radius), python_nearby(parks, dest["lat"], dest["lon"], radius)
                checks.append({"destination": dest["name"], "radius_m": radius, "found": len(py), "identical": sql == py})
        dest = DESTINATIONS[0]
        dlat, dlon = box(dest["lat"], 1500)
        plan = [r[0] for r in conn.execute("EXPLAIN " + SQL, {"lat0": dest["lat"], "lon0": dest["lon"], "dlat": dlat,
                                                              "dlon": dlon, "radius": 1500}).fetchall()]
    ok = all(ch["identical"] for ch in checks)
    write_json("A-05-nearby-parity", {"all_match": ok, "carparks": len(parks), "checks": checks,
                                      "plan_tiong_bahru_1500m": plan,
                                      "uses_coordinate_index": any("carpark_coordinates" in line for line in plan)})
    for ch in checks:
        print(ch)
    print("ALL MATCH" if ok else "MISMATCH")
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
