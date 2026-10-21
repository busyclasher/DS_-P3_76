from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import logging
import re
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from .domain import SG, distance_m, estimate_cost, prediction_from_summary, parse_time, rank
from .history import WINDOWS, bounds
from .store import DESTINATIONS, get_store

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"

@asynccontextmanager
async def lifespan(app):
    app.state.store = get_store()
    if app.state.store.mode == "live": app.state.store.initialize()
    yield
    app.state.store.close()

app = FastAPI(title="ParkSmart SG", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

@app.exception_handler(Exception)
async def unavailable(request, exc):
    log.error("Request failed", exc_info=exc)
    return JSONResponse(status_code=503, content={"detail": "Data service is unavailable. Check database connections and try again."})

@app.get("/")
def index(): return FileResponse(STATIC / "index.html")

@app.get("/api/health")
def health(request: Request):
    store = request.app.state.store
    return {"status": "ok", "mode": store.mode, "databases": store.health()}

@app.get("/api/destinations")
def destinations(request: Request, q: str = Query("", max_length=150)):
    query = q.strip().lower()
    values = [d for d in DESTINATIONS if query in d["name"].lower()]
    if query:
        values += [{"name": p["address"], "lat": p["lat"], "lon": p["lon"]} for p in request.app.state.store.carparks() if query in p["address"].lower() or query == p["id"].lower()]
    return values[:15]

def resolve_destination(parks, destination, lat, lon):
    if lat is not None and lon is not None:
        return {"name": destination or "Selected coordinates", "lat": lat, "lon": lon}
    if lat is not None or lon is not None: raise HTTPException(422, "Both latitude and longitude are required")
    query = destination.strip().lower()
    if not query: raise HTTPException(422, "Enter a destination")
    try:
        a, b = [float(x.strip()) for x in query.split(",")]
        if not (1.15 <= a <= 1.5 and 103.55 <= b <= 104.15): raise HTTPException(422, "Use coordinates within Singapore")
        return {"name": destination, "lat": a, "lon": b}
    except ValueError: pass
    matches = [d for d in DESTINATIONS if d["name"].lower() == query]
    if not matches:
        matches = [{"name": p["address"], "lat": p["lat"], "lon": p["lon"]} for p in parks if query == p["id"].lower() or query == p["address"].lower()]
    if not matches: raise HTTPException(404, "Destination not found. Choose a suggestion or enter latitude, longitude.")
    return matches[0]

def permits(park, arrival, minutes):
    restriction = park["short_term"].upper().replace(" ", "")
    if restriction in {"NO", "NONE"}: return False
    window = None
    if restriction != "WHOLEDAY":
        match = re.fullmatch(r"(\d{1,2})(?:\.(\d{2}))?(AM|PM)-(\d{1,2})(?:\.(\d{2}))?(AM|PM)", restriction)
        if not match: return False  # Unknown schedules are not assumed accessible.
        a, b, c, d, e, f = match.groups()
        window = ((int(a)%12+(12 if c=="PM" else 0))*60+int(b or 0), (int(d)%12+(12 if f=="PM" else 0))*60+int(e or 0))
    for n in range(minutes):
        current = arrival+timedelta(minutes=n)
        minute = current.hour*60+current.minute
        if park["night_parking"].upper() != "YES" and (minute < 420 or minute >= 1350): return False
        if window:
            start, end = window
            if not (start <= minute < end if start <= end else minute >= start or minute < end): return False
    return True

@app.get("/api/search")
def search(request: Request, destination: str = Query("", max_length=150), arrival: str = Query(..., max_length=40),
           duration: int = Query(120, ge=1, le=1440), radius: int = Query(1500, ge=100, le=5000),
           preference: str = Query("balanced", pattern="^(balanced|availability|cost|distance)$"),
           history_days: int = Query(30),
           lat: float | None = Query(None, ge=1.15, le=1.5), lon: float | None = Query(None, ge=103.55, le=104.15)):
    if history_days not in WINDOWS: raise HTTPException(422, "Choose a 7, 30, 90 or 365-day history window")
    try: when = parse_time(arrival)
    except (ValueError, TypeError): raise HTTPException(422, "Use a valid ISO arrival date and time")
    now = datetime.now(SG)
    if not now-timedelta(minutes=5) <= when <= now+timedelta(days=7):
        raise HTTPException(422, "Arrival must be between now and seven days ahead")
    store = request.app.state.store
    parks = store.carparks()
    target = resolve_destination(parks, destination, lat, lon)
    nearby = []
    for park in parks:
        distance = distance_m(target["lat"], target["lon"], park["lat"], park["lon"])
        if distance <= radius and permits(park, when, duration): nearby.append(dict(park, distance_m=round(distance)))
    ids = {p["id"] for p in nearby}
    start, end = bounds(now.astimezone(timezone.utc), history_days)
    summaries = store.forecast_summary(ids, when, start, end) if ids else {}
    latest = store.latest(ids, end) if ids else {}
    results = []
    for park in nearby:
        reading = latest.get(park["id"])
        prediction = prediction_from_summary(summaries.get(park["id"]), reading, now)
        age = max(0, int((now-parse_time(reading["timestamp"])).total_seconds())) if reading else None
        results.append({k:v for k,v in park.items() if k != "rate"} | {
            "cost": estimate_cost(park["rate"], when, duration), "prediction": prediction,
            "availability": {"available": reading["available"] if reading else None, "total": reading["total"] if reading else None,
                             "updated_at": reading["timestamp"] if reading else None, "age_seconds": age, "stale": age is None or age > 600}})
    return {"mode": store.mode, "destination": target, "arrival": when, "duration": duration,
            "history_days": history_days,
            "distance_basis": "Straight-line distance; not a walking route", "results": rank(results, preference),
            "ranking": "Availability fraction, relative cost and relative distance; missing availability scores zero.",
            "generated_at": now}

@app.get("/api/carparks/{ident}/history")
def history(request: Request, ident: str, weekday: int = Query(0, ge=0, le=6), history_days: int = Query(30)):
    if history_days not in WINDOWS: raise HTTPException(422, "Choose a 7, 30, 90 or 365-day history window")
    store = request.app.state.store
    if not store.has_carpark(ident): raise HTTPException(404, "Car park not found")
    start, end = bounds(datetime.now(timezone.utc), history_days)
    points = store.history_profile(ident, weekday, start, end)
    return {"carpark_id": ident, "mode": store.mode, "weekday": weekday,
            "history_days": history_days, "points": points}
