"""FastAPI application: the web pages, the public search API and the signed-in and administrator APIs.

Routes stay thin. They validate input, check the session, role and CSRF token, and hand the
work to the feature modules (accounts, plans, tariffs, carparks and so on) or to the store,
which reads PostgreSQL and MongoDB in live mode or synthetic data in demo mode.
"""
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import logging
import re
from uuid import UUID
from typing import Literal
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from psycopg.errors import UndefinedTable
from . import accounts, admin, audit, carparks, favourites, forecast_log, insights, locations, monitoring, onemap, plans, tariffs
from .domain import SG, current_availability, distance_m, forecast_evidence, prediction_from_summary, parse_time, rank
from .history import WINDOWS, analyze_profile, bounds
from .store import DESTINATIONS, get_store

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app):
    """Open the store when the app starts and close it on shutdown; live mode also checks the schema."""
    app.state.store = get_store()
    if app.state.store.mode == "live":
        app.state.store.initialize()
    yield
    app.state.store.close()


app = FastAPI(title="ParkSmart SG", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.exception_handler(Exception)
async def unavailable(request, exc):
    """Turn any unhandled error into a 503 without leaking details, and keep private responses uncached."""
    log.error("Request failed", exc_info=exc)
    return JSONResponse(status_code=503, content={"detail": "Data service is unavailable. Check database connections and try again."},
                        headers={"Cache-Control": "private, no-store"} if request.url.path.startswith(("/api/admin/", "/api/favourites")) else None)


@app.exception_handler(UndefinedTable)
async def missing_table(request, exc):
    """Explain which setup command is missing when a feature's PostgreSQL table does not exist yet."""
    if request.url.path.startswith('/api/favourites'):
        return JSONResponse(status_code=503, content={'detail': 'Favourites require database setup. Ask the operator to check python -m app.schema check and follow the documented backup/migration procedure.'})
    if request.url.path.startswith('/api/admin/'):
        return JSONResponse(status_code=503, content={'detail': 'Administrator tables require setup; after a PostgreSQL backup run python -m app.audit, and python -m app.carparks for car park management'})
    if request.url.path.startswith('/api/plans'):
        return JSONResponse(status_code=503, content={'detail': 'Parking plans require setup; run python -m app.plans after account setup and a PostgreSQL backup'})
    if request.url.path.startswith('/api/locations'):
        return JSONResponse(status_code=503, content={'detail': 'Saved locations require setup; run python -m app.locations after account setup and a PostgreSQL backup'})
    if request.url.path.startswith("/api/account/"):
        return JSONResponse(status_code=503, content={"detail": "Account tables require setup; run python -m app.accounts after a PostgreSQL backup"})
    return JSONResponse(status_code=503, content={"detail": "Data service is unavailable. Check database setup."})


@app.middleware('http')
async def private_admin_responses(request, call_next):
    """Mark administrator and favourites responses as private so no cache stores them."""
    response = await call_next(request)
    if request.url.path.startswith(('/api/admin/', '/api/favourites')):
        response.headers['Cache-Control'] = 'private, no-store'
    return response


@app.get("/")
def index():
    """Serve the search page."""
    return FileResponse(STATIC / "index.html")


@app.get('/admin')
def admin_page():
    """Serve the administrator workspace page."""
    return FileResponse(STATIC / 'admin.html')


@app.get("/admin/tariffs")
def tariff_page():
    """Serve the tariff management page."""
    return FileResponse(STATIC / "tariffs.html")


@app.get('/admin/history')
def audit_page():
    """Serve the change history page."""
    return FileResponse(STATIC / 'audit.html')


@app.get('/admin/monitoring')
def monitoring_page():
    """Serve the ingestion monitoring page."""
    return FileResponse(STATIC / 'monitoring.html')


@app.get('/admin/carparks')
def carpark_page():
    """Serve the car park management page."""
    return FileResponse(STATIC / 'carparks.html')


@app.exception_handler(carparks.CarparkError)
async def carpark_error(request, exc):
    """Return a car park management error with its own status code."""
    return JSONResponse(status_code=exc.status, content={'detail': exc.detail})


@app.exception_handler(tariffs.TariffError)
async def tariff_error(request, exc):
    """Return a tariff management error with its own status code."""
    return JSONResponse(status_code=exc.status, content={"detail": exc.detail})


@app.exception_handler(locations.LocationError)
async def location_error(request, exc):
    """Return a saved location error with its own status code."""
    return JSONResponse(status_code=exc.status, content={'detail': exc.detail})


@app.exception_handler(favourites.FavouriteError)
async def favourite_error(request, exc):
    """Return a favourites error with its own status code."""
    return JSONResponse(status_code=exc.status, content={'detail': exc.detail})


@app.exception_handler(plans.PlanError)
async def plan_error(request, exc):
    """Return a parking plan error with its own status code."""
    return JSONResponse(status_code=exc.status, content={'detail': exc.detail})


@app.get("/api/health")
def health(request: Request):
    """Report the store mode and whether each database and schema part is ready."""
    store = request.app.state.store
    return {"status": "ok", "mode": store.mode, "databases": store.health()}


class Registration(BaseModel):
    """Sign-up form: username, password and display name."""
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=12, max_length=128)
    display_name: str = Field(min_length=1, max_length=60)


class Credentials(BaseModel):
    """Sign-in form."""
    username: str = Field(max_length=32)
    password: str = Field(max_length=128)


class AccountDeletion(BaseModel):
    """Account deletion form: the password and the username typed again as confirmation."""
    model_config = ConfigDict(extra='forbid')
    password: str = Field(min_length=1, max_length=128)
    confirmation: str = Field(min_length=3, max_length=32)


class ProfileUpdate(BaseModel):
    """Profile edit form."""
    display_name: str = Field(min_length=1, max_length=60)


def account_store(request):
    """Return the store, or 503 in demo mode, which has no accounts."""
    store = request.app.state.store
    if store.mode != "live":
        raise HTTPException(503, "Accounts require the live PostgreSQL mode")
    return store


def same_origin(request):
    """Reject a state-changing request sent from another site."""
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "Cross-origin account changes are not allowed")


def session_token(request):
    """Return the session token from the cookie, if any."""
    return request.cookies.get("parksmart_session")


def require_user(request):
    """Return the signed-in user, or 401 when the session is missing or expired."""
    store = account_store(request)
    user = accounts.current_user(store.connect, session_token(request))
    if user is None:
        raise HTTPException(401, "Sign in to continue")
    return user


def require_admin(request, write=False):
    """Return the signed-in administrator, or 403; with write=True also check the CSRF token."""
    user = require_user(request)
    if user['role'] != 'admin':
        raise HTTPException(403, 'Administrator access required')
    if write:
        require_csrf(request)
    return user


@app.get('/api/admin/overview')
def admin_overview(request: Request):
    """Summary counts for the administrator workspace."""
    user = require_admin(request)
    return admin.overview(account_store(request).connect, user)


@app.get('/api/admin/events')
def admin_events(request: Request, response: Response,
                 entity: Literal['carpark', 'tariff'] | None = None,
                 entity_id: str | None = Query(None, min_length=1, max_length=64),
                 actor: str | None = Query(None, min_length=1, max_length=32),
                 action: Literal['create', 'edit', 'deactivate', 'reactivate', 'archive', 'restore', 'assign_tariff'] | None = None,
                 before: int | None = Query(None, ge=1, le=9223372036854775807),
                 limit: int = Query(50, ge=1, le=100)):
    """Page through the administrator audit trail, newest first, with optional filters."""
    require_admin(request)
    response.headers['Cache-Control'] = 'private, no-store'
    return audit.list_events(account_store(request).connect, entity=entity, entity_id=entity_id,
                             actor=actor, action=action, before=before, limit=limit)


@app.get('/api/admin/monitoring')
def ingestion_monitoring(request: Request, response: Response):
    """Collector checkpoint, recent polls, import jobs and database checks."""
    require_admin(request)
    response.headers['Cache-Control'] = 'private, no-store'
    return monitoring.snapshot(account_store(request))


@app.get('/api/admin/forecast-accuracy')
def admin_forecast_accuracy(request: Request, response: Response, days: int = Query(7, ge=1, le=90)):
    """How far logged search forecasts were from the readings that followed them."""
    require_admin(request)
    response.headers['Cache-Control'] = 'private, no-store'
    store = account_store(request)
    if not getattr(store, 'forecast_log_ready', False):
        raise HTTPException(503, "The forecast log is not set up; run python -m app.schema apply")
    return forecast_log.accuracy(store.db, days)


@app.get('/api/admin/insights')
def admin_insights(request: Request, response: Response, arrival: str | None = Query(None, max_length=40),
                   history_days: int = Query(30), vehicle: str = Query("C", pattern="^(C|M)$"),
                   min_carparks: int = Query(3, ge=1, le=50)):
    """Typical free lots per planning area and region for one weekday and hour, and tariff use."""
    require_admin(request)
    response.headers['Cache-Control'] = 'private, no-store'
    if history_days not in WINDOWS:
        raise HTTPException(422, "Choose a 7, 30, 90 or 365-day history window")
    store = account_store(request)
    now = datetime.now(SG)
    when = arrival_time(arrival) if arrival else now.replace(minute=0, second=0, microsecond=0)
    start, end = bounds(now.astimezone(timezone.utc), history_days)
    return insights.report(store, when, start, end, vehicle=vehicle, min_carparks=min_carparks)


@app.get('/api/admin/tariffs')
def tariff_list(request: Request):
    """List the per-minute car tariffs with how many car parks use each."""
    require_admin(request)
    return tariffs.list_tariffs(account_store(request).connect)


@app.get('/api/admin/tariffs/{ident}')
def tariff_detail(request: Request, ident: str):
    """Return one tariff with its bands and prices."""
    require_admin(request)
    return tariffs.get_tariff(account_store(request).connect, ident)


@app.post('/api/admin/tariffs', status_code=201)
def tariff_create(request: Request, payload: tariffs.TariffCreate):
    """Create a tariff and record the change in the audit trail."""
    user = require_admin(request, write=True)
    return tariffs.create_tariff(account_store(request).connect, payload, user)


@app.put('/api/admin/tariffs/{ident}')
def tariff_update(request: Request, ident: str, payload: tariffs.TariffUpdate):
    """Edit a tariff; the revision number guards against lost updates."""
    user = require_admin(request, write=True)
    return tariffs.update_tariff(account_store(request).connect, ident, payload, user)


@app.patch('/api/admin/tariffs/{ident}/archive')
def tariff_archive(request: Request, ident: str, payload: tariffs.ArchiveUpdate):
    """Archive or restore a tariff."""
    user = require_admin(request, write=True)
    return tariffs.archive_tariff(account_store(request).connect, ident, payload, user)


@app.get('/api/admin/carparks')
def admin_carparks(request: Request, full: bool = Query(False)):
    """List car parks for the tariff page, or with full=true the management fields too."""
    require_admin(request)
    if full:
        return carparks.list_carparks(account_store(request).connect)
    return tariffs.list_carparks(account_store(request).connect)


@app.get('/api/admin/carparks/{ident}')
def carpark_detail(request: Request, ident: str):
    """Return one car park with its management fields."""
    require_admin(request)
    return carparks.get_carpark(account_store(request).connect, ident)


@app.post('/api/admin/carparks', status_code=201)
def carpark_create(request: Request, payload: carparks.CarparkCreate):
    """Create a car park."""
    user = require_admin(request, write=True)
    return carparks.create_carpark(account_store(request).connect, payload, user)


@app.put('/api/admin/carparks/{ident}')
def carpark_update(request: Request, ident: str, payload: carparks.CarparkUpdate):
    """Edit a car park; its version token guards against lost updates."""
    user = require_admin(request, write=True)
    return carparks.update_carpark(account_store(request).connect, ident, payload, user)


@app.patch('/api/admin/carparks/{ident}/status')
def carpark_status(request: Request, ident: str, payload: carparks.StatusUpdate):
    """Deactivate or reactivate a car park."""
    user = require_admin(request, write=True)
    return carparks.set_active(account_store(request).connect, ident, payload, user)


@app.patch('/api/admin/carparks/{ident}/import-protection')
def carpark_import_protection(request: Request, ident: str, payload: carparks.ImportProtectionUpdate):
    """Turn on or off the protection that stops reference imports overwriting a car park."""
    user = require_admin(request, write=True)
    return carparks.set_import_protection(account_store(request).connect, ident, payload, user)


@app.put('/api/admin/carparks/{ident}/tariff')
def tariff_assignment(request: Request, ident: str, payload: tariffs.Assignment):
    """Assign a tariff to a car park for one vehicle type."""
    actor = require_admin(request, write=True)
    return tariffs.assign_tariff(account_store(request).connect, ident, payload, actor)


def require_csrf(request):
    """Check the CSRF header against the cookie and the token stored for the session."""
    same_origin(request)
    supplied = request.headers.get("x-csrf-token")
    if not supplied or supplied != request.cookies.get("parksmart_csrf"):
        raise HTTPException(403, "Invalid CSRF token")
    if not accounts.valid_csrf(account_store(request).connect, session_token(request), supplied):
        raise HTTPException(403, "Invalid CSRF token")


class FavouriteInput(BaseModel):
    """Request body for adding a favourite car park."""
    model_config = ConfigDict(extra='forbid')
    carpark_id: str = Field(min_length=1, max_length=100)


@app.get('/api/favourites')
def favourite_list(request: Request):
    """List the user's favourite car parks with their details."""
    user = require_user(request)
    return favourites.favourite_details(account_store(request).connect, user['id'])


@app.post('/api/favourites')
def favourite_add(request: Request, payload: FavouriteInput):
    """Add a car park to the user's favourites."""
    user = require_user(request)
    require_csrf(request)
    return favourites.add_favourite(account_store(request).connect, user['id'], payload.carpark_id)


@app.delete('/api/favourites/{ident}', status_code=204)
def favourite_remove(request: Request, ident: str):
    """Remove a car park from the user's favourites."""
    user = require_user(request)
    require_csrf(request)
    favourites.remove_favourite(account_store(request).connect, user['id'], ident)
    return Response(status_code=204)


@app.get('/api/locations')
def saved_location_list(request: Request, response: Response):
    """List the user's saved locations."""
    user = require_user(request)
    response.headers['Cache-Control'] = 'private, no-store'
    return locations.list_locations(account_store(request).connect, user['id'])


@app.post('/api/locations', status_code=201)
def saved_location_create(request: Request, payload: locations.LocationInput):
    """Save a new location for the user."""
    user = require_user(request)
    require_csrf(request)
    return locations.create_location(account_store(request).connect, user['id'], payload)


@app.get('/api/locations/{ident}')
def saved_location_detail(request: Request, ident: UUID, response: Response):
    """Return one of the user's saved locations."""
    user = require_user(request)
    response.headers['Cache-Control'] = 'private, no-store'
    return locations.get_location(account_store(request).connect, user['id'], ident)


@app.put('/api/locations/{ident}')
def saved_location_update(request: Request, ident: UUID, payload: locations.LocationUpdate):
    """Edit a saved location; the revision number guards against lost updates."""
    user = require_user(request)
    require_csrf(request)
    return locations.update_location(account_store(request).connect, user['id'], ident, payload)


@app.delete('/api/locations/{ident}', status_code=204)
def saved_location_delete(request: Request, ident: UUID, revision: int = Query(..., ge=1)):
    """Delete a saved location at the given revision."""
    user = require_user(request)
    require_csrf(request)
    locations.delete_location(account_store(request).connect, user['id'], ident, revision)
    return Response(status_code=204)


@app.get('/api/plans')
def parking_plan_list(request: Request, response: Response):
    """List the user's parking plans."""
    user = require_user(request)
    response.headers['Cache-Control'] = 'private, no-store'
    return plans.list_plans(account_store(request).connect, user['id'])


@app.post('/api/plans', status_code=201)
def parking_plan_create(request: Request, payload: plans.PlanInput):
    """Save a new parking plan for the user."""
    user = require_user(request)
    require_csrf(request)
    return plans.create_plan(account_store(request).connect, user['id'], payload)


@app.get('/api/plans/{ident}')
def parking_plan_detail(request: Request, ident: UUID, response: Response):
    """Return one of the user's parking plans."""
    user = require_user(request)
    response.headers['Cache-Control'] = 'private, no-store'
    return plans.get_plan(account_store(request).connect, user['id'], ident)


@app.put('/api/plans/{ident}')
def parking_plan_update(request: Request, ident: UUID, payload: plans.PlanUpdate):
    """Edit a parking plan; the revision number guards against lost updates."""
    user = require_user(request)
    require_csrf(request)
    return plans.update_plan(account_store(request).connect, user['id'], ident, payload)


@app.delete('/api/plans/{ident}', status_code=204)
def parking_plan_delete(request: Request, ident: UUID, revision: int = Query(..., ge=1)):
    """Delete a parking plan at the given revision."""
    user = require_user(request)
    require_csrf(request)
    plans.delete_plan(account_store(request).connect, user['id'], ident, revision)
    return Response(status_code=204)


def set_session(response, request, token, csrf):
    """Set the HttpOnly session cookie and the CSRF cookie the page sends back as a header."""
    secure = request.url.scheme == "https"
    response.set_cookie("parksmart_session", token, max_age=accounts.SESSION_SECONDS,
                        httponly=True, secure=secure, samesite="strict", path="/")
    response.set_cookie("parksmart_csrf", csrf, max_age=accounts.SESSION_SECONDS,
                        httponly=False, secure=secure, samesite="strict", path="/")


@app.post("/api/account/register", status_code=201)
def register(request: Request, response: Response, payload: Registration):
    """Create an ordinary user account and sign it in."""
    same_origin(request)
    store = account_store(request)
    try:
        user, token, csrf = accounts.register(store.connect, payload.username, payload.password, payload.display_name)
    except ValueError as exc:
        raise HTTPException(409 if "taken" in str(exc) else 422, str(exc)) from exc
    set_session(response, request, token, csrf)
    return user


@app.post("/api/account/login")
def login(request: Request, response: Response, payload: Credentials):
    """Sign in and start a session; repeated failures lock the account for a while."""
    same_origin(request)
    store = account_store(request)
    result = accounts.login(store.connect, payload.username, payload.password)
    if result is None:
        raise HTTPException(401, "Invalid username or password")
    user, token, csrf = result
    set_session(response, request, token, csrf)
    return user


@app.get("/api/account/me")
def me(request: Request):
    """Return the signed-in user's profile."""
    return require_user(request)


@app.patch("/api/account/me")
def edit_profile(request: Request, payload: ProfileUpdate):
    """Change the signed-in user's display name."""
    user = require_user(request)
    require_csrf(request)
    try:
        return accounts.update_profile(account_store(request).connect, user["id"], payload.display_name)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.delete('/api/account/me', status_code=204)
def delete_own_account(request: Request, response: Response, payload: AccountDeletion):
    """Delete the signed-in account after checking the password and typed username."""
    user = require_user(request)
    require_csrf(request)
    outcome = accounts.delete_account(account_store(request).connect, user['id'], session_token(request),
                                     request.headers.get('x-csrf-token'), payload.password, payload.confirmation)
    if outcome == 'unauthenticated':
        raise HTTPException(401, 'Sign in again before deleting your account')
    if outcome == 'confirmation_mismatch':
        raise HTTPException(422, 'Type your exact username to confirm deletion')
    if outcome != 'deleted':
        raise HTTPException(403, 'Password could not be confirmed. Repeated failures temporarily lock account authentication.')
    response.delete_cookie('parksmart_session', path='/')
    response.delete_cookie('parksmart_csrf', path='/')
    response.headers['Cache-Control'] = 'private, no-store'


@app.post("/api/account/logout", status_code=204)
def logout(request: Request, response: Response):
    """End the session and clear its cookies."""
    require_user(request)
    require_csrf(request)
    accounts.logout(account_store(request).connect, session_token(request))
    response.delete_cookie("parksmart_session", path="/")
    response.delete_cookie("parksmart_csrf", path="/")


@app.get("/api/destinations")
def destinations(request: Request, q: str = Query("", max_length=150)):
    """Suggest destinations for the search box.

    Presets come first, then car parks whose address or number matches, then OneMap places when
    OneMap is configured and the local matches are few.
    """
    query = q.strip().casefold()
    values = [dict(d, value=d["name"], label=d["name"], kind="preset")
              for d in DESTINATIONS if query in d["name"].casefold()]
    if query:
        values += [park_destination(p) for p in request.app.state.store.carparks()
                   if query in p["address"].casefold() or query in p["id"].casefold()]

    def priority(value):
        """Sort key: exact number, exact name, prefix match, then any other match."""
        name, identifier = value["name"].casefold(), value["value"].casefold()
        relevance = (0 if identifier == query else 1 if name == query else
                     2 if identifier.startswith(query) or name.startswith(query) else 3)
        return relevance, name, identifier
    local = sorted(values, key=priority)[:15]
    lookup = onemap.client()
    if lookup.configured and len(query) >= 4 and len(local) < 5:
        # Places from OneMap, after the local matches; a lookup problem never blocks suggestions.
        try:
            known = {item["name"].casefold() for item in local}
            places = [p for p in onemap.ranked(lookup.search(q), q) if p["name"].casefold() not in known][:15 - len(local)]
            local += [{"name": p["name"], "lat": p["lat"], "lon": p["lon"], "value": p["name"],
                       "label": f'{p["name"]} · {p["address"]}' if p["address"] else p["name"], "kind": "place"}
                      for p in places]
        except onemap.PlaceLookupError:
            pass
    return local


def park_destination(park):
    """Describe a car park as a destination suggestion."""
    return {"name": park["address"], "lat": park["lat"], "lon": park["lon"],
            "value": park["id"], "label": f'{park["address"]} ({park["id"]})',
            "kind": "carpark", "carpark_id": park["id"]}


VEHICLE = Query("C", pattern="^(C|M)$", description="C for car lots, M for motorcycle lots")


def by_vehicle(vehicle):
    """Store keyword arguments for a vehicle type; cars are the default and need none."""
    return {} if vehicle == "C" else {"vehicle": vehicle}


@app.get("/api/availability")
def availability(request: Request, ids: str = Query(..., min_length=1, max_length=10000), vehicle: str = VEHICLE):
    """Current free lots for up to 100 car parks, used by the page's 60-second refresh."""
    identifiers = {ident.strip() for ident in ids.split(",") if ident.strip()}
    if not 1 <= len(identifiers) <= 100:
        raise HTTPException(422, "Request between 1 and 100 car park IDs")
    store = request.app.state.store
    known = {park["id"] for park in store.carparks(**by_vehicle(vehicle))}
    if identifiers - known:
        raise HTTPException(404, "Car park not found")
    now = datetime.now(SG)
    readings = store.latest(identifiers, now, **by_vehicle(vehicle))
    return {"mode": store.mode, "generated_at": now, "vehicle": vehicle,
            "availability": {ident: current_availability(readings.get(ident), now)
                             for ident in sorted(identifiers)}}


def resolve_destination(parks, destination, lat, lon):
    """Turn the search input into a named point.

    Accepts explicit coordinates, "lat, lon" text, a car park number, a preset or an exact
    car park address, and falls back to OneMap for any other place when it is configured.
    """
    if lat is not None and lon is not None:
        return {"name": destination or "Selected coordinates", "lat": lat, "lon": lon}
    if lat is not None or lon is not None:
        raise HTTPException(422, "Both latitude and longitude are required")
    query = destination.strip().casefold()
    if not query:
        raise HTTPException(422, "Enter a destination")
    try:
        a, b = [float(x.strip()) for x in query.split(",")]
        if not (1.15 <= a <= 1.5 and 103.55 <= b <= 104.15):
            raise HTTPException(422, "Use coordinates within Singapore")
        return {"name": destination, "lat": a, "lon": b}
    except ValueError:
        pass
    identifiers = [p for p in parks if p["id"].casefold() == query]
    if identifiers:
        return park_destination(identifiers[0])
    matches = [d for d in DESTINATIONS if d["name"].casefold() == query]
    if not matches:
        matches = [park_destination(p) for p in parks if query == p["address"].casefold()]
    if len(matches) > 1:
        raise HTTPException(409, "Multiple car parks share this address. Choose a specific car park ID from suggestions.")
    if not matches:
        lookup = onemap.client()
        if not lookup.configured:
            raise HTTPException(404, "Destination not found. Choose a suggestion or enter latitude, longitude.")
        try:
            places = lookup.search(destination)
        except onemap.PlaceLookupError as exc:
            raise HTTPException(exc.status, exc.detail) from None
        if not places:
            raise HTTPException(404, onemap.not_found(" ".join(destination.split())).detail)
        place = onemap.ranked(places, destination)[0]
        return {"name": place["name"], "lat": place["lat"], "lon": place["lon"], "source": "OneMap"}
    return matches[0]


def permits(park, arrival, minutes):
    """Whether the car park allows short-term (and, where needed, night) parking for every minute of the stay."""
    restriction = park["short_term"].upper().replace(" ", "")
    if restriction in {"NO", "NONE"}:
        return False
    window = None
    if restriction != "WHOLEDAY":
        match = re.fullmatch(r"(\d{1,2})(?:\.(\d{2}))?(AM|PM)-(\d{1,2})(?:\.(\d{2}))?(AM|PM)", restriction)
        if not match:
            return False
        a, b, c, d, e, f = match.groups()
        window = ((int(a) % 12 + (12 if c == "PM" else 0)) * 60 + int(b or 0), (int(d) % 12 + (12 if f == "PM" else 0)) * 60 + int(e or 0))
    for n in range(minutes):
        current = arrival + timedelta(minutes=n)
        minute = current.hour * 60 + current.minute
        if park["night_parking"].upper() != "YES" and (minute < 420 or minute >= 1350):
            return False
        if window:
            start, end = window
            if not (start <= minute < end if start <= end else minute >= start or minute < end):
                return False
    return True


def arrival_time(value):
    """Parse the arrival time, which must fall between five minutes ago and seven days ahead."""
    try:
        when = parse_time(value)
    except (ValueError, TypeError, OverflowError):
        raise HTTPException(422, "Use a valid ISO arrival date and time") from None
    now = datetime.now(SG)
    if not now - timedelta(minutes=5) <= when <= now + timedelta(days=7):
        raise HTTPException(422, "Arrival must be between now and seven days ahead")
    return when


@app.get("/api/carparks/{ident}/cost")
def cost(request: Request, ident: str, arrival: str = Query(..., max_length=40),
         duration: int = Query(120, ge=1, le=1440), vehicle: str = VEHICLE):
    """Price a stay at one car park, with the breakdown by charging period."""
    when = arrival_time(arrival)
    store = request.app.state.store
    park = next((park for park in store.carparks(**by_vehicle(vehicle)) if park["id"] == ident), None)
    if park is None:
        raise HTTPException(404, "Car park not found")
    if not permits(park, when, duration):
        raise HTTPException(422, "Car park does not permit parking for the requested interval")
    costs = store.costs([park], when, duration, **by_vehicle(vehicle))
    return {"carpark_id": ident, "mode": store.mode, "cost": costs[ident]}


@app.get("/api/search")
def search(request: Request, background_tasks: BackgroundTasks,
           destination: str = Query("", max_length=150), arrival: str = Query(..., max_length=40),
           duration: int = Query(120, ge=1, le=1440), radius: int = Query(1500, ge=100, le=5000),
           preference: str = Query("balanced", pattern="^(balanced|availability|cost|distance)$"),
           ordering: str = Query("recommended", pattern="^(recommended|priority)$"),
           history_days: int = Query(30), vehicle: str = VEHICLE,
           lat: float | None = Query(None, ge=1.15, le=1.5), lon: float | None = Query(None, ge=103.55, le=104.15)):
    """Rank the car parks near a destination for an arrival time and stay.

    Resolves the destination, keeps the car parks inside the radius that allow parking for the
    whole stay, prices them in PostgreSQL, forecasts free lots at arrival from the MongoDB hourly
    summaries, then scores and ranks them. Forecasts are logged after the response is sent.
    """
    if history_days not in WINDOWS:
        raise HTTPException(422, "Choose a 7, 30, 90 or 365-day history window")
    when = arrival_time(arrival)
    now = datetime.now(SG)
    store = request.app.state.store

    # 1. Resolve destination
    if lat is not None and lon is not None:
        target = resolve_destination([], destination, lat, lon)
    else:
        parks = store.carparks(**by_vehicle(vehicle))
        places = parks if vehicle == "C" else parks + [p for p in store.carparks() if p["id"] not in {q["id"] for q in parks}]
        target = resolve_destination(places, destination, lat, lon)

    # 2. Optimized spatial bounding-box pruning via indexed lat/lon
    d_deg = (radius + 150) / 111000.0
    bbox = (target["lat"] - d_deg, target["lat"] + d_deg, target["lon"] - d_deg, target["lon"] + d_deg)
    if lat is not None and lon is not None:
        candidates = store.carparks(**by_vehicle(vehicle), bbox=bbox)
    else:
        # The car parks were already read to resolve the destination; prune that list with the
        # same box rather than reading them again.
        min_lat, max_lat, min_lon, max_lon = bbox
        candidates = [p for p in parks if min_lat <= p["lat"] <= max_lat and min_lon <= p["lon"] <= max_lon]

    # 3. Precise Haversine distance verification and eligibility filter
    nearby = []
    for park in candidates:
        distance = distance_m(target["lat"], target["lon"], park["lat"], park["lon"])
        if distance <= radius and permits(park, when, duration):
            nearby.append(dict(park, distance_m=round(distance)))

    ids = {p["id"] for p in nearby}
    costs = store.costs(nearby, when, duration, **by_vehicle(vehicle)) if ids else {}
    start, end = bounds(now.astimezone(timezone.utc), history_days)
    summaries = store.forecast_summary(ids, when, start, end, **by_vehicle(vehicle)) if ids else {}
    latest = store.latest(ids, end, **by_vehicle(vehicle)) if ids else {}
    results = []
    for park in nearby:
        reading = latest.get(park["id"])
        prediction = prediction_from_summary(summaries.get(park["id"]), reading, now)
        prediction["evidence"] = forecast_evidence(prediction, reading, when, now, start, end, history_days, store.mode)
        results.append({k: v for k, v in park.items() if k != "rate"} | {
            "cost": costs[park["id"]], "prediction": prediction,
            "availability": current_availability(reading, now)})
    if getattr(store, "forecast_log_ready", False):
        # Recorded after the response is sent, so logging adds nothing to search time.
        background_tasks.add_task(forecast_log.record, store.db,
                                  forecast_log.entries(results, when, now, history_days, vehicle))
    return {"mode": store.mode, "destination": target, "arrival": when, "duration": duration,
            "history_days": history_days, "vehicle": vehicle, "ordering": ordering,
            "distance_basis": "Straight-line distance; not a walking route", "results": rank(results, preference, ordering),
            "ranking": "Availability fraction, relative cost and relative distance; missing availability scores zero.",
            "generated_at": now}


@app.get("/api/carparks/{ident}/history")
def history(request: Request, ident: str, weekday: int = Query(0, ge=0, le=6), history_days: int = Query(30),
            vehicle: str = VEHICLE):
    """Typical free lots by hour for one car park and weekday over the chosen history window."""
    if history_days not in WINDOWS:
        raise HTTPException(422, "Choose a 7, 30, 90 or 365-day history window")
    store = request.app.state.store
    if not store.has_carpark(ident):
        raise HTTPException(404, "Car park not found")
    start, end = bounds(datetime.now(timezone.utc), history_days)
    points = store.history_profile(ident, weekday, start, end, **by_vehicle(vehicle))
    return {"carpark_id": ident, "mode": store.mode, "weekday": weekday,
            "history_days": history_days, "vehicle": vehicle,
            **analyze_profile(points, weekday, start, end, hour_start_window=store.mode == "live")}
