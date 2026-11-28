"""Forecast evidence: sample support, freshness rules and invalid inputs never produce an estimate."""
from datetime import datetime, timedelta
import pytest
from fastapi.testclient import TestClient
from app.domain import SG, forecast_evidence, prediction_from_summary
from app.main import app

NOW = datetime(2026, 10, 26, 23, 30, tzinfo=SG)
ARRIVAL = '2026-10-26T17:15:00Z'  # Tuesday 01:15 in Singapore.


def reading(age=0, available=40, total=100):
    """A reading this many seconds old."""
    return {'available': available, 'total': total, 'timestamp': NOW - timedelta(seconds=age)}


def evidence(summary, latest, mode='live'):
    """The prediction and its evidence for a summary and latest reading."""
    prediction = prediction_from_summary(summary, latest, NOW)
    return prediction, forecast_evidence(prediction, latest, ARRIVAL, NOW, NOW - timedelta(days=30), NOW, 30, mode)


@pytest.mark.parametrize('days,expected', [(0, 'latest'), (1, 'latest'), (2, 'historical'), (12, 'historical')])
def test_support_counts_match_source_without_accuracy_claims(days, expected):
    prediction, context = evidence({'sample_days': days, 'fraction': .5}, reading())
    assert context['source'] == expected and context['sample_days'] == days
    assert context['minimum_sample_days'] == 2 and context['capacity_total'] == 100
    assert prediction['available'] == (50 if days >= 2 else 40)
    assert any('not measured forecast accuracy' in warning for warning in context['warnings'])
    assert 'confidence_interval' not in context and 'probability' not in prediction


def test_context_uses_singapore_weekday_hour_and_exact_search_window():
    _, context = evidence({'sample_days': 3, 'fraction': .5}, reading())
    assert (context['matching_weekday'], context['matching_hour'], context['lead_minutes']) == (1, 1, 105)
    assert context['window_start'] == NOW - timedelta(days=30) and context['window_end'] == NOW
    assert context['window_basis'] == 'hour_start' and context['generated_at'] == NOW


def test_historical_capacity_can_be_stale_but_is_explicitly_flagged():
    prediction, context = evidence({'sample_days': 2, 'fraction': .5}, reading(601))
    assert prediction['available'] == 50 and context['capacity_stale']
    assert context['capacity_updated_at'] == reading(601)['timestamp']
    assert any('capacity reading is stale' in warning for warning in context['warnings'])


@pytest.mark.parametrize('age,available,source', [(600, 0, 'latest'), (601, None, 'unavailable')])
def test_fallback_freshness_boundary_and_zero_distinct_from_unknown(age, available, source):
    prediction, context = evidence(None, reading(age, available=0))
    assert prediction['available'] == available and context['source'] == source
    if source == 'latest':
        assert 'does not predict changes before arrival' in context['explanation']


@pytest.mark.parametrize('latest', [None, reading(-1), reading(total=0, available=0), reading(available=101), reading(available=-1),
    reading(total=float('inf')), reading(available=float('nan')), reading(available=True)])
def test_invalid_or_future_capacity_cannot_support_historical_estimate(latest):
    prediction, context = evidence({'sample_days': 2, 'fraction': .5}, latest)
    assert prediction['available'] is None and context['source'] == 'unavailable'
    assert context['capacity_total'] is None
    assert any('unknown does not mean' in warning for warning in context['warnings'])


@pytest.mark.parametrize('fraction', [float('nan'), float('inf'), -.1, 1.1, None, True])
def test_invalid_summary_fractions_use_fresh_fallback_instead_of_impossible_estimates(fraction):
    result = prediction_from_summary({'sample_days': 3, 'fraction': fraction}, reading(), NOW)
    assert result['method'] == 'latest-reading fallback' and result['available'] == 40


@pytest.mark.parametrize('days', [-1, None, True, 1.5])
def test_invalid_sample_counts_do_not_create_historical_estimates(days):
    result = prediction_from_summary({'sample_days': days, 'fraction': .5}, reading(), NOW)
    assert result['sample_days'] == 0 and result['method'] == 'latest-reading fallback'


def test_demo_context_is_explicitly_synthetic():
    _, context = evidence({'sample_days': 4, 'fraction': .5}, reading(), mode='demo')
    assert context['synthetic'] and context['window_basis'] == 'reading_timestamp'
    assert any('synthetic' in warning for warning in context['warnings'])


@pytest.mark.parametrize('mode', ['demo', 'live'])
@pytest.mark.parametrize('days', [7, 30, 90, 365])
def test_search_embeds_evidence_with_no_extra_store_queries(monkeypatch, mode, days):
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as client:
        store = client.app.state.store
        store.mode = mode
        calls = {'carparks': 0, 'summary': 0, 'latest': 0}
        original = store.carparks
        park_queries, batch_ids = [], {}

        def parks(*args, **kwargs):
            calls['carparks'] += 1
            park_queries.append(kwargs)
            return original(*args, **kwargs)

        def summaries(ids, when, start, end):
            calls['summary'] += 1
            batch_ids['summary'] = set(ids)
            return {ident: {'sample_days': 3, 'fraction': .5} for ident in ids if ident not in {'DEMO-12', 'DEMO-13'}}

        def latest(ids, now):
            calls['latest'] += 1
            batch_ids['latest'] = set(ids)
            return {ident: {'available': 0 if ident == 'DEMO-12' else 40, 'total': 100,
                           'timestamp': now - timedelta(seconds=601 if ident in {'DEMO-11', 'DEMO-13'} else 10)}
                    for ident in ids if ident != 'DEMO-14'}
        monkeypatch.setattr(store, 'carparks', parks)
        monkeypatch.setattr(store, 'forecast_summary', summaries)
        monkeypatch.setattr(store, 'latest', latest)
        arrival = datetime.now(SG) + timedelta(hours=2)
        response = client.get('/api/search', params={'destination': 'Tiong Bahru Market', 'arrival': arrival.isoformat(), 'history_days': days})
        assert response.status_code == 200
        data = response.json()
        results = {row['id']: row['prediction'] for row in data['results']}
        assert calls == {'carparks': 1, 'summary': 1, 'latest': 1}
        assert park_queries == [{}]
        assert batch_ids['summary'] == batch_ids['latest'] == set(results)
        assert results['DEMO-11']['evidence']['source'] == 'historical' and results['DEMO-11']['evidence']['capacity_stale']
        assert results['DEMO-12']['evidence']['source'] == 'latest' and results['DEMO-12']['available'] == 0
        assert results['DEMO-13']['evidence']['source'] == 'unavailable' and results['DEMO-13']['available'] is None
        assert results['DEMO-14']['evidence']['capacity_total'] is None
        for prediction in results.values():
            context = prediction['evidence']
            assert context['history_days'] == days and context['generated_at'] == data['generated_at']
            assert context['arrival'] == data['arrival'] and context['sample_days'] == prediction['sample_days']
            assert context['synthetic'] == (mode == 'demo')
            assert context['window_basis'] == ('hour_start' if mode == 'live' else 'reading_timestamp')
