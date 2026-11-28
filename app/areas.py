"""URA Master Plan 2019 planning areas, and the planning area of each car park.

planning_area holds the 55 planning areas; carpark_area gives each car park at
most one planning area (the same zero-or-one extension pattern as
carpark_management), so the existing carpark table needs no new column.
Boundaries are kept as JSONB polygons so later car park imports can place new
car parks by testing their coordinates against them, without a GIS extension.
"""
import json
import re

DATASET = "d_4765db0e87b9c86336792efe8a1f7a66"   # Master Plan 2019 Planning Area Boundary (No Sea)

AREA_SCHEMA = """
CREATE TABLE IF NOT EXISTS planning_area (
 id TEXT PRIMARY KEY CHECK (id ~ '^[A-Z0-9]{1,8}$'),
 name TEXT NOT NULL UNIQUE CHECK (length(name) BETWEEN 1 AND 80),
 region TEXT NOT NULL CHECK (length(region) BETWEEN 1 AND 80),
 central_area BOOLEAN NOT NULL DEFAULT FALSE,
 boundary JSONB NOT NULL CHECK (jsonb_typeof(boundary) = 'array' AND jsonb_array_length(boundary) > 0)
);
CREATE TABLE IF NOT EXISTS carpark_area (
 carpark_id TEXT PRIMARY KEY REFERENCES carpark(id) ON DELETE CASCADE,
 planning_area_id TEXT NOT NULL REFERENCES planning_area(id)
);
CREATE INDEX IF NOT EXISTS carpark_area_planning_area ON carpark_area(planning_area_id);
"""


def areas_ready(conn):
    """Whether both planning area tables exist."""
    return conn.execute("SELECT to_regclass('planning_area') IS NOT NULL AND "
                        "to_regclass('carpark_area') IS NOT NULL").fetchone()[0]


def properties(feature):
    """Feature attributes, either as plain properties or inside the KML-style HTML description."""
    props = dict(feature.get("properties") or {})
    if "PLN_AREA_N" not in props and props.get("Description"):
        props.update(re.findall(r"<th>\s*([A-Z_.]+)\s*</th>\s*<td>\s*(.*?)\s*</td>", props["Description"], re.S))
    return props


def polygons(geometry):
    """List of polygons, each a list of rings of (lon, lat) points; the first ring is the outline."""
    kind, coords = geometry.get("type"), geometry.get("coordinates")
    shapes = [coords] if kind == "Polygon" else coords if kind == "MultiPolygon" else []
    return [[[(float(p[0]), float(p[1])) for p in ring] for ring in shape] for shape in shapes]


def parse_planning_areas(text):
    """Parse the Master Plan GeoJSON into planning areas, rejecting incomplete or out-of-Singapore features."""
    data = json.loads(text)
    areas = []
    for feature in data.get("features", []):
        props = properties(feature)
        name, code = (props.get("PLN_AREA_N") or "").strip(), (props.get("PLN_AREA_C") or "").strip().upper()
        region = (props.get("REGION_N") or "").strip()
        shapes = polygons(feature.get("geometry") or {})
        if not (name and code and region and shapes):
            raise ValueError("Planning area feature is missing its name, code, region or boundary")
        points = [p for shape in shapes for p in shape[0]]
        if not all(103.5 < lon < 104.2 and 1.1 < lat < 1.5 for lon, lat in points):
            raise ValueError(f"Planning area {name} has coordinates outside Singapore")
        areas.append(with_bbox({"id": code, "name": name.title(), "region": region.title(),
                                "central_area": str(props.get("CA_IND", "")).strip().upper() == "Y",
                                "polygons": shapes}))
    if not areas:
        raise ValueError("Planning area file contains no features")
    if len({a["id"] for a in areas}) != len(areas):
        raise ValueError("Planning area codes are not unique")
    return areas


def with_bbox(area):
    """Add the bounding box of the area's outlines, used to skip most point-in-polygon tests."""
    points = [p for shape in area["polygons"] for p in shape[0]]
    return area | {"bbox": (min(p[0] for p in points), min(p[1] for p in points),
                            max(p[0] for p in points), max(p[1] for p in points))}


def inside_ring(lon, lat, ring):
    """Ray casting: is the point inside this closed ring?"""
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        (xi, yi), (xj, yj) = ring[i], ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def locate(lon, lat, areas):
    """The planning area containing the point, or None (e.g. a point just offshore)."""
    for area in areas:
        west, south, east, north = area["bbox"]
        if not (west <= lon <= east and south <= lat <= north):
            continue
        for shape in area["polygons"]:
            if inside_ring(lon, lat, shape[0]) and not any(inside_ring(lon, lat, hole) for hole in shape[1:]):
                return area
    return None


def assign_areas(conn, areas):
    """Upsert the planning areas and place every car park. Returns counts."""
    from psycopg.types.json import Jsonb
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO planning_area (id,name,region,central_area,boundary) VALUES (%s,%s,%s,%s,%s) "
                        "ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name,region=EXCLUDED.region,"
                        "central_area=EXCLUDED.central_area,boundary=EXCLUDED.boundary",
                        [(a["id"], a["name"], a["region"], a["central_area"], Jsonb(a["polygons"])) for a in areas])
    return place_carparks(conn, areas)


def load_areas(conn):
    """Read the stored planning areas and their boundaries."""
    rows = conn.execute("SELECT id,name,region,central_area,boundary FROM planning_area ORDER BY id").fetchall()
    return [with_bbox({"id": r[0], "name": r[1], "region": r[2], "central_area": r[3],
                       "polygons": [[[tuple(p) for p in ring] for ring in shape] for shape in r[4]]}) for r in rows]


def place_new_carparks(conn):
    """Place car parks without a planning area, using stored boundaries. No-op before setup/import."""
    if not areas_ready(conn):
        return None
    areas = load_areas(conn)
    if not areas:
        return None
    ids = [row[0] for row in conn.execute(
        "SELECT c.id FROM carpark c LEFT JOIN carpark_area a ON a.carpark_id=c.id WHERE a.carpark_id IS NULL").fetchall()]
    return place_carparks(conn, areas, ids)


def place_carparks(conn, areas, ids=None):
    """Link each car park (or only the given IDs) to the planning area that contains it. Returns counts."""
    query = "SELECT id,lat,lon FROM carpark" + (" WHERE id = ANY(%s)" if ids is not None else "")
    rows = conn.execute(query, (sorted(ids),) if ids is not None else ()).fetchall()
    placed, unplaced = [], []
    for ident, lat, lon in rows:
        area = locate(lon, lat, areas)
        (placed if area else unplaced).append((ident, area["id"]) if area else ident)
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO carpark_area (carpark_id,planning_area_id) VALUES (%s,%s) "
                        "ON CONFLICT (carpark_id) DO UPDATE SET planning_area_id=EXCLUDED.planning_area_id",
                        placed)
        if unplaced:
            cur.execute("DELETE FROM carpark_area WHERE carpark_id = ANY(%s)", (unplaced,))
    return {"planning_areas": len(areas), "carparks_placed": len(placed), "carparks_unplaced": len(unplaced)}
