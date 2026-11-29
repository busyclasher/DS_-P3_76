"""Ranking explanations, unknown values, tie-breaking and the priority ordering."""
from copy import deepcopy
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.domain import SG, rank
from app.main import app


def option(ident, fraction=.5, cost=2, distance=100):
    """A search result with only the fields ranking reads."""
    return {"id": ident, "prediction": {"fraction": fraction},
            "cost": {"amount": cost}, "distance_m": distance}


@pytest.mark.parametrize("preference,weights", [
    ("balanced", (.45, .30, .25)), ("availability", (.70, .15, .15)),
    ("cost", (.20, .65, .15)), ("distance", (.20, .15, .65)),
])
def test_explanation_reconciles_with_existing_ranking(preference, weights):
    rows = [option("A", .8, 2, 100), option("B", .2, 4, 400)]
    result = rank(deepcopy(rows), preference)
    for row in result:
        evidence = row["ranking_evidence"]
        wa, wc, wd = weights
        expected = round(100 * (wa * row["prediction"]["fraction"]
                               + wc * (1 - row["cost"]["amount"] / 4)
                               + wd * (1 - row["distance_m"] / 400)), 1)
        assert row["score"] == expected
        # Preserve the original arithmetic/rounding order at half-decimal ties.
        assert abs(sum(evidence["points"].values()) - expected) <= .050001
        for key in evidence["points"]:
            assert evidence["points"][key] == pytest.approx(
                100 * evidence["weights"][key] * evidence["factors"][key])
        assert tuple(evidence["weights"].values()) == weights
        assert evidence["preference"] == preference
        assert evidence["cost_scale"] == 4 and evidence["distance_scale_m"] == 400
        assert evidence["factors"]["cost"] == 1 - row["cost"]["amount"] / 4
        assert evidence["factors"]["distance"] == 1 - row["distance_m"] / 400
    assert result == sorted(result, key=lambda row: (-row["score"], row["distance_m"], row["id"]))


def test_unknown_differs_from_observed_zero_and_all_free_zero_distance_is_finite():
    result = rank([option("unknown", None, 0, 0), option("full", 0, 0, 0)])
    for row in result:
        evidence = row["ranking_evidence"]
        assert evidence["availability_missing"] == (row["id"] == "unknown")
        assert evidence["points"]["availability"] == 0
        assert evidence["cost_scale"] == evidence["distance_scale_m"] == 1
        assert row["score"] == 55


def test_ties_use_displayed_score_then_distance_then_id():
    result = rank([option("Z", .5001, 1, 50), option("B", .5, 1, 50),
                   option("A", .5, 1, 50), option("near", .4, 1, 41)])
    # The first three raw scores differ slightly but round to the same score.
    assert [row["id"] for row in result if row["distance_m"] == 50] == ["A", "B", "Z"]
    assert result[0]["id"] == "near"
    assert result[0]["ranking_evidence"]["tie_break"] == ["score_desc", "distance_m_asc", "id_asc"]
    assert rank([]) == []
    with pytest.raises(ValueError):
        rank([], "invalid")


def test_relative_scores_change_when_search_options_change():
    single = rank([option("A")])[0]
    wider = rank([option("A"), option("B", cost=10, distance=1000)])
    updated = next(row for row in wider if row["id"] == "A")
    assert updated["score"] > single["score"]
    assert single["ranking_evidence"]["cost_scale"] == 2
    assert updated["ranking_evidence"]["cost_scale"] == 10


@pytest.mark.parametrize('preference,rows,expected', [
    ('cost', [option('unknown', 1, None, 0), option('paid', 1, 1, 0), option('free', 0, 0, 5000)],
     ['free', 'paid', 'unknown']),
    ('distance', [option('far', 1, 0, 5000), option('near', 0, 100, 1)], ['near', 'far']),
    ('availability', [option('unknown', None, 0, 0), option('full', 0, 100, 5000),
                      option('available', .01, 100, 5000)], ['available', 'full', 'unknown']),
])
def test_priority_first_orders_by_selected_metric_and_keeps_unknowns_last(preference, rows, expected):
    result = rank(deepcopy(rows), preference, 'priority')
    assert [row['id'] for row in result] == expected
    assert {row['id'] for row in result} == {row['id'] for row in rows}
    recommended = {row['id']: row['score'] for row in rank(deepcopy(rows), preference)}
    assert all(row['score'] == recommended[row['id']] for row in result)
    assert all(row['ranking_evidence']['primary_sort'] == preference for row in result)


@pytest.mark.parametrize('preference', ['cost', 'distance', 'availability'])
def test_priority_ties_use_score_then_distance_and_id(preference):
    rows = [option('Z', .5, 2, 100), option('A', .5, 2, 100), option('better', .9, 0, 1)]
    if preference == 'cost':
        for row in rows:
            row['cost']['amount'] = 2
    elif preference == 'distance':
        for row in rows:
            row['distance_m'] = 100
    else:
        for row in rows:
            row['prediction']['fraction'] = .5
    assert [row['id'] for row in rank(rows, preference, 'priority')] == ['better', 'A', 'Z']


def test_balanced_priority_preserves_recommended_order_and_validates_empty_input():
    rows = [option('A'), option('B', cost=1, distance=200)]
    recommended = rank(deepcopy(rows))
    priority = rank(deepcopy(rows), 'balanced', 'priority')
    assert [row['id'] for row in priority] == [row['id'] for row in recommended]
    assert all(row['ranking_evidence']['primary_sort'] == 'score' for row in priority)
    assert rank([], 'cost', 'priority') == []
    with pytest.raises(ValueError, match='ordering'):
        rank([], 'cost', 'invalid')


@pytest.mark.parametrize("preference", ["balanced", "availability", "cost", "distance"])
@pytest.mark.parametrize('ordering', ['recommended', 'priority'])
def test_search_exposes_ranking_without_additional_storage_reads(monkeypatch, preference, ordering):
    monkeypatch.setenv("PARKSMART_MODE", "demo")
    with TestClient(app) as client:
        store = client.app.state.store
        calls = {name: 0 for name in ("carparks", "latest", "forecast_summary", "costs")}
        park_queries, batch_ids = [], {}
        for name in calls:
            original = getattr(store, name)

            def counted(*args, _name=name, _original=original, **kwargs):
                calls[_name] += 1
                if _name == 'carparks':
                    park_queries.append(kwargs)
                elif _name == 'costs':
                    batch_ids[_name] = {park['id'] for park in args[0]}
                else:
                    batch_ids[_name] = set(args[0])
                return _original(*args, **kwargs)
            monkeypatch.setattr(store, name, counted)
        response = client.get("/api/search", params={
            "destination": "Tiong Bahru Market", "preference": preference, 'ordering': ordering,
            "arrival": (datetime.now(SG) + timedelta(hours=1)).isoformat(),
        })
        assert response.status_code == 200
        rows = response.json()["results"]
        assert rows and calls == {'carparks': 1, 'latest': 1, 'forecast_summary': 1, 'costs': 1}
        assert response.json()['ordering'] == ordering
        assert park_queries == [{}]
        assert batch_ids['latest'] == batch_ids['forecast_summary'] == {row['id'] for row in rows}
        for row in rows:
            evidence = row["ranking_evidence"]
            assert evidence["preference"] == preference
            assert evidence['ordering'] == ordering
            assert abs(sum(evidence["points"].values()) - row["score"]) <= .050001
            assert evidence["availability_missing"] == (row["prediction"]["fraction"] is None)


def test_search_rejects_invalid_ordering_before_store_reads(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as client:
        def unexpected(*_, **__):
            raise AssertionError('Invalid ordering queried storage')
        monkeypatch.setattr(client.app.state.store, 'carparks', unexpected)
        response = client.get('/api/search', params={'destination': 'Tiong Bahru Market',
                              'ordering': 'invalid', 'arrival': datetime.now(SG).isoformat()})
        assert response.status_code == 422
