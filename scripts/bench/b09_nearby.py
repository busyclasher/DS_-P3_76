"""B-09: nearby search. Python filtering against SQL with and without the index.

Since 4 November 2026 the application takes two paths: a destination given by name reads every
car park (to resolve the name) and filters that list in Python, and a destination given by
coordinates selects a bounding box in SQL (the app's own box: radius plus 150 m) and checks the
exact distance in Python. Both are measured, next to the box and distance done entirely in SQL.

Runs on the real 2,273 HDB car parks and on a 100x scaled copy (227,300 rows, each real car park
jittered within about 500 m), to show at what size the coordinate index starts to matter.
Run: python -m scripts.bench.b09_nearby
"""
import numpy as np

from app.store import DESTINATIONS
from .common import pg, pg_plan, pg_rows, timed, write_csv, write_json
from . import a05_nearby as a05, config as c

SCALED_SQL = a05.SQL.replace("FROM carpark_search", "FROM bench.carpark_scaled")


def build_scaled(conn):
    """Create a copy of the car park table with 100 jittered points per car park; returns its row count."""
    parks = conn.execute("SELECT id, lat, lon FROM carpark ORDER BY id").fetchall()
    rng = np.random.default_rng(c.SEED)
    conn.execute("DROP TABLE IF EXISTS bench.carpark_scaled")
    conn.execute("CREATE TABLE bench.carpark_scaled (id text PRIMARY KEY, lat double precision NOT NULL, lon double precision NOT NULL)")
    with conn.cursor().copy("COPY bench.carpark_scaled (id, lat, lon) FROM STDIN") as copy:
        for pid, lat, lon in parks:
            for k, (dlat, dlon) in enumerate(rng.uniform(-.0045, .0045, (100, 2))):
                copy.write_row((f"{pid}-{k}", lat + dlat, lon + dlon))
    conn.execute("CREATE INDEX carpark_scaled_coordinates ON bench.carpark_scaled (lat, lon)")
    conn.execute("ANALYZE bench.carpark_scaled")
    conn.commit()
    return conn.execute("SELECT count(*) FROM bench.carpark_scaled").fetchone()[0]


def run():
    """Time nearby search in Python and in SQL, with and without the index, on both tables."""
    rows, plans = [], {}
    dest = DESTINATIONS[0]
    with pg() as conn:
        scaled_rows = build_scaled(conn)
        tables = (("real HDB car parks", "SELECT id, lat, lon FROM carpark_search", a05.SQL, 2273),
                  ("100x scaled copy", "SELECT id, lat, lon FROM bench.carpark_scaled", SCALED_SQL, scaled_rows))
        for table, all_sql, near_sql, count in tables:
            for radius in (1500, 5000):
                dlat, dlon = a05.box(dest["lat"], radius)
                params = {"lat0": dest["lat"], "lon0": dest["lon"], "dlat": dlat, "dlon": dlon, "radius": radius}
                python = lambda: a05.python_nearby(pg_rows(conn, all_sql), dest["lat"], dest["lon"], radius)
                sql_idx = lambda: {r[0] for r in pg_rows(conn, near_sql, params, True)}
                sql_off = lambda: {r[0] for r in pg_rows(conn, near_sql, params, False)}
                d = (radius + 150) / 111000.0   # the application's box (app/main.py search)
                app_box = {"lat_lo": dest["lat"] - d, "lat_hi": dest["lat"] + d, "lon_lo": dest["lon"] - d, "lon_hi": dest["lon"] + d}
                box_sql = all_sql + " WHERE lat BETWEEN %(lat_lo)s AND %(lat_hi)s AND lon BETWEEN %(lon_lo)s AND %(lon_hi)s"
                box_python = lambda: a05.python_nearby(pg_rows(conn, box_sql, app_box), dest["lat"], dest["lon"], radius)
                found = python()
                if not (found == sql_idx() == sql_off() == box_python()):
                    raise SystemExit(f"{table} {radius} m: methods disagree")
                case = f"Tiong Bahru, {radius / 1000:g} km"
                for variant, index, fn in (("Python filter over all rows (app, destination by name)", "not used", python),
                                           ("SQL box, then Python distance (app, destination by coordinates)", "yes", box_python),
                                           ("SQL box and Haversine", "yes", sql_idx),
                                           ("SQL box and Haversine", "forced off", sql_off)):
                    st = timed(fn)
                    rows.append({"table": table, "table_rows": count, "case": case, "variant": variant, "index": index,
                                 "found": len(found), **{k: st.get(k) for k in ("runs", "p50_ms", "p95_ms", "mean_ms", "stdev_ms", "samples_ms")}})
                plans[f"{table} | {case}"] = {"index": pg_plan(conn, near_sql, params, True), "forced_off": pg_plan(conn, near_sql, params, False)}
        conn.execute("DROP TABLE bench.carpark_scaled")
        conn.commit()
    write_csv("B-09-nearby", rows)
    write_json("plans/B-09", plans)
    for r in rows:
        print(r["table"], "|", r["case"], "|", r["variant"], "| index", r["index"], "| found", r["found"], "| p50", r["p50_ms"], "| p95", r["p95_ms"])


if __name__ == "__main__":
    run()
