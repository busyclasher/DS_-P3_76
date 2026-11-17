import base64
import json
import logging
from datetime import datetime
from urllib.error import HTTPError, URLError

import pytest
from fastapi.testclient import TestClient

from app import geocode
from app.geocode import OneMap, places, token_expiry
from app.domain import SG
from app.main import app

NOW = 1_800_000_000.0
VIVO = {"SEARCHVAL": "VIVOCITY", "BUILDING": "VIVOCITY", "POSTAL": "098585",
        "ADDRESS": "1 HARBOURFRONT WALK VIVOCITY SINGAPORE 098585",
        "LATITUDE": "1.264293167839738", "LONGITUDE": "103.8223046936493"}


def jwt(exp):
    claims = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"header.{claims}.signature"


class Provider:
    """Scripted OneMap stand-in recording each call."""

    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, url, data=None, headers=None):
        self.calls.append((url, data, headers))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def client_with(provider, token=None, email=None, password=None, clock=lambda: NOW):
    return OneMap(token, email, password, http=provider, clock=clock)


def searches(provider):
    return [c for c in provider.calls if c[0].startswith(geocode.SEARCH_URL)]


def test_matches_become_singapore_coordinates_with_postal_identity():
    provider = Provider((200, {"found": 1, "results": [VIVO]}))
    result = client_with(provider, jwt(NOW + 3600)).search("  vivo   city ")
    assert result["status"] == "ok"
    [place] = result["results"]
    assert place == {"name": "VIVOCITY, Singapore 098585", "value": "VIVOCITY, Singapore 098585",
                     "label": "1 HARBOURFRONT WALK VIVOCITY SINGAPORE 098585 · OneMap",
                     "lat": 1.264293, "lon": 103.822305, "postal": "098585", "kind": "place"}
    url, _, headers = provider.calls[0]
    assert "searchVal=vivo+city" in url and "returnGeom=Y" in url
    assert headers["Authorization"] == jwt(NOW + 3600)


def test_unusable_rows_are_rejected_not_guessed():
    rows = [{**VIVO, "LATITUDE": "NIL"}, {**VIVO, "LONGITUDE": None}, {**VIVO, "LATITUDE": "40.7", "LONGITUDE": "-74"},
            {**VIVO, "SEARCHVAL": "", "BUILDING": ""}, "not a row", VIVO, dict(VIVO)]
    assert [p["value"] for p in places(rows)] == ["VIVOCITY, Singapore 098585"]
    assert places([{**VIVO, "POSTAL": "NIL"}])[0]["value"] == "VIVOCITY"
    assert len(places([{**VIVO, "SEARCHVAL": f"P{i}"} for i in range(25)])) == geocode.MAX_RESULTS


def test_short_queries_and_missing_credentials_make_no_provider_call():
    provider = Provider()
    assert client_with(provider, jwt(NOW + 3600)).search(" ab ") == {"status": "too_short", "results": []}
    assert client_with(provider).search("vivocity") == {"status": "unavailable", "results": []}
    assert provider.calls == []


def test_no_matches_and_invalid_response_are_distinct():
    token = jwt(NOW + 3600)
    assert client_with(Provider((200, {"found": 0, "results": []})), token).search("zzqqxx")["status"] == "no_matches"
    assert client_with(Provider((200, {"found": 1, "results": [{**VIVO, "LATITUDE": "x"}]})), token).search("vivo")["status"] == "no_matches"
    assert client_with(Provider((200, {"unexpected": True})), token).search("vivo")["status"] == "error"
    assert client_with(Provider((200, ["not", "an", "object"])), token).search("vivo")["status"] == "error"


def test_body_auth_error_without_credentials_is_unavailable_even_with_results():
    provider = Provider((200, {"error": "Invalid authentication token.", "results": [VIVO]}))
    assert client_with(provider, jwt(NOW + 3600)).search("vivo") == {"status": "unavailable", "results": []}
    assert len(provider.calls) == 1


def test_rejected_token_refreshes_once_then_succeeds():
    provider = Provider((200, {"error": "Invalid authentication token."}),
                        (200, {"access_token": "fresh", "expiry_timestamp": str(NOW + 86400)}),
                        (200, {"results": [VIVO]}))
    lookup = client_with(provider, jwt(NOW + 3600), "team@example.test", "pw")
    assert lookup.search("vivo")["status"] == "ok"
    assert provider.calls[1] == (geocode.TOKEN_URL, {"email": "team@example.test", "password": "pw"}, None)
    assert provider.calls[2][2]["Authorization"] == "fresh"


def test_refresh_stops_after_one_attempt_when_still_rejected():
    provider = Provider((200, {"error": "bad"}), (200, {"access_token": "fresh"}), (200, {"error": "bad"}))
    lookup = client_with(provider, jwt(NOW + 3600), "team@example.test", "pw")
    assert lookup.search("vivo")["status"] == "unavailable"
    assert len(provider.calls) == 3


def test_expired_token_refreshes_before_searching_or_is_unavailable_without_credentials():
    expired = jwt(NOW - 10)
    provider = Provider((200, {"access_token": "fresh", "expiry_timestamp": NOW + 86400}), (200, {"results": [VIVO]}))
    assert client_with(provider, expired, "team@example.test", "pw").search("vivo")["status"] == "ok"
    assert provider.calls[0][0] == geocode.TOKEN_URL
    idle = Provider()
    assert client_with(idle, expired).search("vivo")["status"] == "unavailable"
    assert idle.calls == []
    nearly = Provider((200, {"access_token": "fresh"}), (200, {"results": [VIVO]}))
    client_with(nearly, jwt(NOW + 60), "team@example.test", "pw").search("vivo")
    assert nearly.calls[0][0] == geocode.TOKEN_URL


def test_bad_refresh_credentials_are_unavailable():
    error = HTTPError(geocode.TOKEN_URL, 401, "Unauthorized", {}, None)
    assert client_with(Provider(error), None, "team@example.test", "wrong").search("vivo")["status"] == "unavailable"
    assert client_with(Provider((200, {"message": "nope"})), None, "team@example.test", "wrong").search("vivo")["status"] == "unavailable"


@pytest.mark.parametrize("failure, status", [
    (HTTPError(geocode.SEARCH_URL, 429, "Too Many Requests", {}, None), "busy"),
    (HTTPError(geocode.SEARCH_URL, 403, "Forbidden", {}, None), "unavailable"),
    (HTTPError(geocode.SEARCH_URL, 503, "Unavailable", {}, None), "error"),
    (URLError("down"), "error"),
    (TimeoutError(), "error"),
    (ValueError("bad json"), "error"),
])
def test_provider_failures_follow_the_lookup_contract(failure, status):
    provider = Provider(failure)
    assert client_with(provider, jwt(NOW + 3600)).search("vivo") == {"status": status, "results": []}
    assert len(provider.calls) == 1  # no automatic retry loop


def test_server_budget_reports_busy_without_calling_provider():
    clock = [NOW]
    provider = Provider(*[(200, {"results": []})] * (geocode.BUDGET_PER_MINUTE + 1))
    lookup = client_with(provider, jwt(NOW + 86400), clock=lambda: clock[0])
    for _ in range(geocode.BUDGET_PER_MINUTE):
        lookup.search("vivo")
    assert lookup.search("vivo")["status"] == "busy"
    assert len(provider.calls) == geocode.BUDGET_PER_MINUTE
    clock[0] += 60
    assert lookup.search("vivo")["status"] == "no_matches"


def test_tokens_and_passwords_never_reach_logs(caplog):
    secret = jwt(NOW + 3600)
    caplog.set_level(logging.DEBUG)
    client_with(Provider(URLError(f"failed with {secret}")), secret).search("vivo")
    client_with(Provider(HTTPError(geocode.TOKEN_URL, 401, "secret-pw", {}, None)), None, "a@b.test", "secret-pw").search("vivo")
    assert secret not in caplog.text and "secret-pw" not in caplog.text


def test_token_expiry_reads_exp_and_tolerates_garbage():
    assert token_expiry(jwt(1795137677)) == 1795137677
    assert token_expiry("not-a-jwt") is None and token_expiry("a.%%%.c") is None


def test_from_env_reads_names_without_exposing_values(monkeypatch):
    for name in ("ONEMAP_TOKEN", "ONEMAP_ACCESS_TOKEN", "ONEMAP_EMAIL", "ONEMAP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    assert not OneMap.from_env().configured
    monkeypatch.setenv("ONEMAP_ACCESS_TOKEN", jwt(NOW))
    assert OneMap.from_env().configured
    monkeypatch.delenv("ONEMAP_ACCESS_TOKEN")
    monkeypatch.setenv("ONEMAP_EMAIL", "a@b.test")
    assert not OneMap.from_env().configured
    monkeypatch.setenv("ONEMAP_PASSWORD", "pw")
    assert OneMap.from_env().configured


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("PARKSMART_MODE", "demo")
    with TestClient(app) as client:
        yield client


def test_places_endpoint_returns_lookup_outcome_without_credentials_or_caching(client):
    provider = Provider((200, {"results": [VIVO]}))
    client.app.state.geocoder = client_with(provider, jwt(NOW + 3600), clock=lambda: NOW)
    response = client.get("/api/places", params={"q": "vivocity"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == "ok" and body["results"][0]["lat"] == 1.264293
    assert jwt(NOW + 3600) not in response.text


def test_places_endpoint_is_unavailable_when_unconfigured_and_validates_length(client):
    client.app.state.geocoder = OneMap(http=Provider())
    assert client.get("/api/places", params={"q": "vivocity"}).json() == {"status": "unavailable", "results": []}
    assert client.get("/api/places", params={"q": "x" * 151}).status_code == 422


def test_selected_place_coordinates_drive_search_and_local_lookup_is_unchanged(client):
    response = client.get("/api/search", params={"destination": "VIVOCITY, Singapore 098585",
                                                 "lat": 1.264293, "lon": 103.822305,
                                                 "arrival": datetime.now(SG).isoformat()})
    assert response.status_code == 200
    destination = response.json()["destination"]
    assert (destination["name"], destination["lat"], destination["lon"]) == ("VIVOCITY, Singapore 098585", 1.264293, 103.822305)
    assert all(item["kind"] != "place" for item in client.get("/api/destinations", params={"q": "vivo"}).json())

