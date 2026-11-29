"""Live route pricing dispatch, batching and failure behaviour without databases."""
from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import sql_pricing
from app.domain import SG, estimate_cost
from app.main import app
from app.store import LiveStore


@pytest.fixture
def pricing_client(monkeypatch):
    """API client whose store records each pricing call and returns canned quotes."""
    monkeypatch.setenv("PARKSMART_MODE", "demo")
    with TestClient(app, raise_server_exceptions=False) as client:
        store = client.app.state.store
        calls = []
        connection = object()
        live = SimpleNamespace(connect=lambda: nullcontext(connection))

        def quotes(conn, ids, vehicle, arrival, minutes):
            assert conn is connection
            calls.append((list(ids), vehicle, arrival, minutes))
            # Deliberately distinct from the demo's tariffs to detect fallback.
            return [dict(carpark_id=ident, status="ok", cost=estimate_cost(
                {"cents_per_minute": 7, "label": "SQL test quote"}, arrival, minutes))
                    for ident in ids]

        monkeypatch.setattr(sql_pricing, "quote_carparks", quotes)
        monkeypatch.setattr(store, "costs", lambda parks, arrival, minutes, vehicle="C":
                            LiveStore.costs(live, parks, arrival, minutes, vehicle))
        yield client, store, calls


def params(**extra):
    """Cost or search parameters for an arrival an hour from now, with extras."""
    return {"arrival": (datetime.now(SG) + timedelta(hours=1)).isoformat(),
            "duration": 61, **extra}


@pytest.mark.parametrize("vehicle", ["C", "M"])
def test_search_batches_all_eligible_quotes_and_cost_route_matches(pricing_client, vehicle):
    client, store, calls = pricing_client
    query = params(destination="Tiong Bahru Market", vehicle=vehicle)
    response = client.get("/api/search", params=query)
    assert response.status_code == 200
    rows = response.json()["results"]
    assert len(rows) >= 5 and len(calls) == 1
    assert set(calls[0][0]) == {row["id"] for row in rows}
    assert calls[0][1] == vehicle and calls[0][3] == 61
    for row in rows:
        assert row["cost"]["amount"] == 4.27
        assert row["cost"]["basis"] == "SQL test quote"
    result = client.get(f'/api/carparks/{rows[0]["id"]}/cost', params=query)
    assert result.status_code == 200
    assert result.json()["cost"] == rows[0]["cost"]
    assert calls[1][0] == [rows[0]["id"]] and calls[1][1] == vehicle


def test_empty_search_and_ineligible_cost_do_not_price(pricing_client, monkeypatch):
    client, store, calls = pricing_client
    assert client.get("/api/search", params=params(lat=1.15, lon=103.55, radius=100)).json()["results"] == []
    assert not calls
    park = store.parks[0]
    monkeypatch.setitem(park, "short_term", "NO")
    assert client.get(f'/api/carparks/{park["id"]}/cost', params=params()).status_code == 422
    assert client.get('/api/carparks/missing/cost', params=params()).status_code == 404
    assert not calls


def test_unknown_amount_is_retained_in_search_and_cost(pricing_client, monkeypatch):
    client, store, calls = pricing_client
    original = sql_pricing.quote_carparks

    def unknown(*args):
        rows = original(*args)
        for row in rows:
            row["cost"]["amount"] = None
            row["cost"]["unpublished_minutes"] = 61
        return rows

    monkeypatch.setattr(sql_pricing, "quote_carparks", unknown)
    rows = client.get("/api/search", params=params(destination="Tiong Bahru Market")).json()["results"]
    assert rows and all(row["cost"]["amount"] is None for row in rows)
    assert all(row["ranking_evidence"]["cost_missing"] for row in rows)
    quote = client.get(f'/api/carparks/{rows[0]["id"]}/cost', params=params()).json()["cost"]
    assert quote["amount"] is None and quote["unpublished_minutes"] == 61


@pytest.mark.parametrize("failure", ["missing_carpark", "missing_assignment", "incomplete", "wrong_id", "database"])
def test_sql_failure_returns_503_without_python_quote(pricing_client, monkeypatch, failure):
    client, store, calls = pricing_client
    original = sql_pricing.quote_carparks

    def broken(*args):
        if failure == "database":
            raise RuntimeError("pricing projection unavailable")
        rows = original(*args)
        if failure == "incomplete":
            return []
        if failure == "wrong_id":
            rows[0]["carpark_id"] = "unexpected"
        else:
            rows[0].update(status=failure, cost=None)
        return rows

    monkeypatch.setattr(sql_pricing, "quote_carparks", broken)
    for path in ("/api/search", f'/api/carparks/{store.parks[0]["id"]}/cost'):
        response = client.get(path, params=params(destination="Tiong Bahru Market"))
        assert response.status_code == 503
        assert "cost" not in response.json()


def test_empty_live_batch_does_not_connect():
    def unexpected():
        raise AssertionError("Empty pricing batch opened a connection")
    assert LiveStore.costs(SimpleNamespace(connect=unexpected), [], datetime.now(SG), 60) == {}
