"""The live core-function check script, run against canned API responses."""
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from scripts import verify_core_live


def test_live_core_evidence_distinguishes_six_functions(monkeypatch):
    def fake_get(_base, path):
        if path == '/api/health':
            return {'mode': 'live'}
        query = parse_qs(urlparse(path).query)
        days = int(query['history_days'][0])
        if '/history?' in path:
            return {'history_days': days, 'points': [
                {'hour': hour, 'available_percent': 50 if hour == 12 else None,
                 'sample_days': 2 if hour == 12 else 0} for hour in range(24)]}
        rows = [
            {'id': ident, 'distance_m': distance, 'score': score,
             'availability': {'available': 20, 'stale': False},
             'cost': {'amount': 2.40, 'verified': False},
             'prediction': {'sample_days': 2}}
            for ident, distance, score in [('A', 100, 90), ('B', 200, 80)]]
        return {'mode': 'live', 'history_days': days, 'results': rows}
    monkeypatch.setattr(verify_core_live, 'get_json', fake_get)
    report = verify_core_live.inspect('http://example.test', datetime(2026, 10, 22, tzinfo=timezone.utc))
    assert report['status'] == 'ALL SIX OBSERVED'
    assert set(report['selected_destination_windows']) == {'7', '30', '90', '365'}
    assert report['searches_30_days']['Tiong Bahru Market']['with_verified_tariff'] == 0


def test_demo_cannot_claim_live_verification(monkeypatch):
    monkeypatch.setattr(verify_core_live, 'get_json', lambda *_: {'mode': 'demo'})
    with pytest.raises(RuntimeError, match='not in live mode'):
        verify_core_live.inspect('http://example.test')
