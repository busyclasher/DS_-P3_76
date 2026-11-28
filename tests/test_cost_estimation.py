"""Per-minute cost estimates: peak boundaries, overnight caps, Sunday rules and the cost endpoint."""
from datetime import datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from app.domain import SG, estimate_cost
from app.main import app
from app.store import DEFAULT_RATE


def test_peak_boundary_breakdown_reconciles_to_total():
    cost = estimate_cost(dict(DEFAULT_RATE, central=True), '2026-09-21T16:30', 60)
    assert cost['amount'] == 1.80
    assert len(cost['breakdown']) == 1
    period = cost['breakdown'][0]
    assert (period['peak_minutes'], period['standard_minutes'], period['free_minutes']) == (30, 30, 0)
    assert period['amount'] == period['amount_before_cap'] == 1.8
    assert cost['departure'] == datetime(2026, 9, 21, 17, 30, tzinfo=SG)


def test_overnight_cap_is_shared_across_midnight():
    cost = estimate_cost(DEFAULT_RATE, '2026-09-21T22:30', 510)
    assert cost['amount'] == 5
    assert len(cost['breakdown']) == 1
    period = cost['breakdown'][0]
    assert period['period'] == 'overnight'
    assert period['minutes'] == 510
    assert period['amount_before_cap'] == 10.2
    assert period['cap_applied'] is True
    assert period['cap_savings'] == 5.2
    assert period['end'] == datetime(2026, 9, 22, 7, tzinfo=SG)


def test_separate_nights_have_separate_caps_and_complete_minute_accounting():
    cost = estimate_cost(DEFAULT_RATE, '2026-09-21T22:45', 1440)
    assert cost['amount'] == 23.9
    assert [row['period'] for row in cost['breakdown']] == ['overnight', 'daytime', 'overnight']
    assert [row['amount'] for row in cost['breakdown']] == [5, 18.6, .3]
    assert sum(row['minutes'] for row in cost['breakdown']) == 1440
    assert sum(Decimal(str(row['amount'])) for row in cost['breakdown']) == Decimal(str(cost['amount']))
    for row in cost['breakdown']:
        assert row['standard_minutes'] + row['peak_minutes'] + row['free_minutes'] == row['minutes']


def test_sunday_exemption_does_not_make_overnight_free():
    cost = estimate_cost(dict(DEFAULT_RATE, free_sunday=True), '2026-09-20T21:30', 120)
    assert cost['amount'] == 1.2
    assert cost['breakdown'][0]['free_minutes'] == 60
    assert cost['breakdown'][0]['amount'] == 0
    assert cost['breakdown'][1]['standard_minutes'] == 60
    assert cost['tariff']['free_sunday_daytime'] is True


def test_uncapped_tariff_and_timezone_produce_same_quote():
    rate = dict(DEFAULT_RATE, night_cap_cents=None, verified=True)
    local = estimate_cost(rate, '2026-09-21T22:30:00+08:00', 510)
    utc = estimate_cost(rate, '2026-09-21T14:30:00Z', 510)
    assert local == utc
    assert local['amount'] == 10.2
    assert local['verified'] is True
    assert local['breakdown'][0]['cap_applied'] is False
    assert local['tariff']['night_cap_amount'] is None


def test_cost_endpoint_matches_search_and_validates_interval(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    arrival = (datetime.now(SG) + timedelta(hours=1)).isoformat()
    params = {'arrival': arrival, 'duration': 120}
    with TestClient(app) as client:
        search = client.get('/api/search', params=dict(params, destination='Tiong Bahru Market')).json()
        park = search['results'][0]
        url = f"/api/carparks/{park['id']}/cost"
        response = client.get(url, params=params)
        assert response.status_code == 200
        assert response.json() == {'carpark_id': park['id'], 'mode': 'demo', 'cost': park['cost']}
        for overrides in ({'duration': 0}, {'duration': 1441}, {'arrival': 'bad'},
                          {'arrival': '2000-01-01T12:00'}, {'arrival': '9999-12-31T23:59:59-12:00'}):
            assert client.get(url, params=params | overrides).status_code == 422
        assert client.get('/api/carparks/missing/cost', params=params).status_code == 404
        source = next(p for p in client.app.state.store.parks if p['id'] == park['id'])
        source['short_term'] = 'NO'
        assert client.get(url, params=params).status_code == 422
