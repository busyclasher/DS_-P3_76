"""Destination suggestions and resolution: duplicate addresses, car park IDs, presets and coordinates."""
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.domain import SG
from app.main import app, resolve_destination


def park(ident, address="SHARED ADDRESS", lat=1.3, lon=103.8):
    """A minimal car park record."""
    return {"id": ident, "address": address, "lat": lat, "lon": lon}


@pytest.fixture
def client(monkeypatch):
    """Demo-mode API client for the test."""
    monkeypatch.setenv("PARKSMART_MODE", "demo")
    with TestClient(app) as client:
        yield client


def test_duplicate_addresses_offer_distinct_values_and_coordinates(client, monkeypatch):
    rows = [park("B", lat=1.31), park("A", lat=1.32)]
    monkeypatch.setattr(client.app.state.store, "carparks", lambda: rows)
    result = client.get("/api/destinations", params={"q": " shared "}).json()
    assert [entry["value"] for entry in result] == ["A", "B"]
    assert [entry["label"] for entry in result] == ["SHARED ADDRESS (A)", "SHARED ADDRESS (B)"]
    for entry in result:
        assert entry["name"] == "SHARED ADDRESS" and entry["kind"] == "carpark"
        selected = resolve_destination(rows, entry["value"], None, None)
        assert selected == entry


def test_exact_id_wins_over_address_collision_and_suggestion_limit(client, monkeypatch):
    rows = [park(f"X-{n:02d}", "TARGET") for n in range(30)] + [park("TARGET", "ZZZ PARK", lat=1.34)]
    monkeypatch.setattr(client.app.state.store, "carparks", lambda: rows)
    result = client.get("/api/destinations", params={"q": " target "}).json()
    assert len(result) == 15 and result[0]["carpark_id"] == "TARGET"
    assert resolve_destination(rows, "tArGeT", None, None)["lat"] == 1.34


def test_suggestions_are_stable_across_store_order_and_support_partial_ids(client, monkeypatch):
    rows = [park("AA-2", "SECOND"), park("AA-1", "FIRST"), park("X", "AA-ROAD")]
    monkeypatch.setattr(client.app.state.store, "carparks", lambda: rows)
    first = client.get("/api/destinations", params={"q": "aa-"}).json()
    monkeypatch.setattr(client.app.state.store, "carparks", lambda: list(reversed(rows)))
    assert client.get("/api/destinations", params={"q": "aa-"}).json() == first
    assert {entry["value"] for entry in first} == {"AA-1", "AA-2", "X"}


def test_empty_query_presets_need_no_store_read_and_preserve_names(client, monkeypatch):
    def unexpected():
        raise AssertionError("Empty query must not read car parks")
    monkeypatch.setattr(client.app.state.store, "carparks", unexpected)
    result = client.get("/api/destinations", params={"q": "  "}).json()
    assert len(result) == 5
    assert all(entry["name"] == entry["label"] == entry["value"] for entry in result)
    assert all(entry["kind"] == "preset" for entry in result)


def test_ambiguous_address_is_rejected_before_reading_history(client, monkeypatch):
    store = client.app.state.store
    rows = [dict(store.carparks()[0]), dict(store.carparks()[1])]
    for entry in rows:
        entry["address"] = "SHARED ADDRESS"
    monkeypatch.setattr(store, "carparks", lambda: rows)

    def unexpected(*args):
        raise AssertionError("Ambiguous search must not read history or availability")
    monkeypatch.setattr(store, "latest", unexpected)
    monkeypatch.setattr(store, "forecast_summary", unexpected)
    response = client.get("/api/search", params={"destination": " shared address ",
        "arrival": (datetime.now(SG) + timedelta(hours=1)).isoformat()})
    assert response.status_code == 409
    assert "specific car park ID" in response.json()["detail"]


def test_id_search_returns_the_selected_coordinates_and_identity(client, monkeypatch):
    store = client.app.state.store
    rows = [dict(store.carparks()[0]), dict(store.carparks()[1])]
    for entry in rows:
        entry["address"] = "SHARED ADDRESS"

    def carparks(*, bbox=None):
        if bbox is None:
            return rows
        low_lat, high_lat, low_lon, high_lon = bbox
        return [row for row in rows if low_lat <= row['lat'] <= high_lat
                and low_lon <= row['lon'] <= high_lon]
    monkeypatch.setattr(store, "carparks", carparks)
    selected = rows[1]
    response = client.get("/api/search", params={"destination": selected["id"].lower(),
        "arrival": (datetime.now(SG) + timedelta(hours=1)).isoformat()})
    assert response.status_code == 200
    target = response.json()["destination"]
    assert target["lat"] == selected["lat"] and target["lon"] == selected["lon"]
    assert target["carpark_id"] == selected["id"]
    assert target["label"] == f'SHARED ADDRESS ({selected["id"]})'


def test_unique_address_presets_and_explicit_saved_coordinates_still_resolve():
    rows = [park("A")]
    assert resolve_destination(rows, "SHARED ADDRESS", None, None)["carpark_id"] == "A"
    assert resolve_destination(rows, " Chinatown ", None, None)["name"] == "Chinatown"
    assert resolve_destination(rows, "1.31, 103.81", None, None)["lat"] == 1.31
    duplicates = rows + [park("B")]
    assert resolve_destination(duplicates, "SHARED ADDRESS", 1.35, 103.85)["lat"] == 1.35
    with pytest.raises(HTTPException) as exc:
        resolve_destination(duplicates, "SHARED ADDRESS", None, None)
    assert exc.value.status_code == 409


def test_missing_and_oversized_queries_have_existing_empty_validation_behavior(client):
    assert client.get("/api/destinations", params={"q": "No such destination 98495"}).json() == []
    assert client.get("/api/destinations", params={"q": "a" * 151}).status_code == 422
