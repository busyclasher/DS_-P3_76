"""OneMap place lookup follows the 10 November contract (docs/PLAN.md) against a simulated server."""
import io
import json
from datetime import datetime, timedelta
from urllib.error import HTTPError, URLError

import pytest
from fastapi.testclient import TestClient

from app import main, onemap
from app.domain import SG

PLACE = {"SEARCHVAL": "CHINATOWN POINT", "ADDRESS": "133 NEW BRIDGE ROAD CHINATOWN POINT SINGAPORE 059413",
         "POSTAL": "059413", "LATITUDE": "1.28488", "LONGITUDE": "103.84452"}


class Response(io.BytesIO):
    """Fake HTTP response with a status code and a JSON or raw body."""
    def __init__(self, status, body):
        super().__init__(json.dumps(body).encode() if not isinstance(body, bytes) else body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class Server:
    """Answers token and search calls from a script; records every request."""
    def __init__(self, token_replies=None, search_replies=None, accepts='bearer'):
        self.token_replies = list(token_replies or [(200, {'access_token': 'tok1', 'expiry_timestamp': '9999999999'})])
        self.search_replies = list(search_replies or [])
        self.accepts, self.calls = accepts, []

    def __call__(self, request, timeout):
        self.calls.append(request)
        if request.full_url == onemap.TOKEN_URL:
            status, body = self.token_replies.pop(0) if self.token_replies else (200, {'access_token': 'tokN', 'expiry_timestamp': '9999999999'})
        else:
            header = request.get_header('Authorization') or ''
            right = ((self.accepts == 'bearer' and header.startswith('Bearer ')) or
                     (self.accepts == 'bare' and bool(header) and not header.startswith('Bearer ')))
            reply = self.search_replies.pop(0) if self.search_replies else (200, {'found': 1, 'results': [PLACE]})
            if isinstance(reply, Exception):
                raise reply
            status, body = reply if right or reply[0] == 429 else (401, {'message': 'Unauthorized'})
        if status >= 400:
            raise HTTPError(request.full_url, status, 'error', {}, io.BytesIO(json.dumps(body).encode()))
        return Response(status, body)

    def searches(self):
        return [c for c in self.calls if c.full_url != onemap.TOKEN_URL]

    def tokens(self):
        return [c for c in self.calls if c.full_url == onemap.TOKEN_URL]


def client_for(server, clock=lambda: 1000.0):
    """A OneMap client with test credentials that talks to the simulated server."""
    return onemap.OneMap(email='team@example.com', password='not-a-real-password', opener=server, clock=clock)


def test_search_parses_places_keeps_singapore_only_and_caches():
    server = Server(search_replies=[(200, {'found': 3, 'results': [
        PLACE, {'SEARCHVAL': 'FAR AWAY', 'LATITUDE': '40.7', 'LONGITUDE': '-74.0'},
        {'SEARCHVAL': 'NO COORDINATES', 'LATITUDE': 'NIL', 'LONGITUDE': ''}]})])
    lookup = client_for(server)
    places = lookup.search('  chinatown   point ')
    assert places == [{'name': 'CHINATOWN POINT', 'address': PLACE['ADDRESS'], 'postal': '059413',
                       'lat': 1.28488, 'lon': 103.84452}]
    assert 'searchVal=chinatown+point' in server.searches()[0].full_url
    assert lookup.search('Chinatown Point') == places            # cached, case-insensitively
    assert len(server.searches()) == 1 and len(server.tokens()) == 1
    token_body = json.loads(server.tokens()[0].data)
    assert set(token_body) == {'email', 'password'}


def test_the_accepted_authorisation_form_is_found_once_and_remembered():
    server = Server(accepts='bare')
    lookup = client_for(server)
    lookup.search('chinatown point')
    assert [c.get_header('Authorization') for c in server.searches()] == ['Bearer tok1', 'tok1']
    lookup.search('somewhere else')
    assert server.searches()[-1].get_header('Authorization') == 'tok1'
    assert len(server.searches()) == 3


def test_an_expired_or_rejected_token_is_refreshed_once():
    now = [1000.0]
    server = Server(token_replies=[(200, {'access_token': 'old', 'expiry_timestamp': '2000'}),
                                   (200, {'access_token': 'new', 'expiry_timestamp': '9999999999'})])
    lookup = client_for(server, clock=lambda: now[0])
    lookup.search('first place')
    now[0] = 1800.0                                               # within five minutes of expiry
    lookup.search('second place')
    assert len(server.tokens()) == 2
    assert server.searches()[-1].get_header('Authorization') == 'Bearer new'
    # A token rejected only in the response body (HTTP 200) also triggers one refresh.
    server.search_replies = [(200, {'error': 'Your token has expired'})]
    assert lookup.search('third place')[0]['name'] == 'CHINATOWN POINT'
    assert len(server.tokens()) == 3


def test_authentication_that_still_fails_after_one_refresh_stops():
    server = Server(accepts='neither')
    lookup = client_for(server)
    with pytest.raises(onemap.PlaceLookupError) as raised:
        lookup.search('chinatown point')
    assert raised.value.status == 503 and 'failed' in raised.value.detail
    assert len(server.tokens()) == 2                              # the first token, then one refresh
    assert len(server.searches()) == 4                            # both forms, twice; no loop


@pytest.mark.parametrize('reply, words', [
    ((429, {'error': 'Too many requests'}), 'temporarily busy'),
    (URLError('timed out'), 'failed'),
    ((500, {'error': 'boom'}), 'failed'),
    ((200, b'<html>not json</html>'), 'failed'),
    ((200, {'found': 0}), 'failed'),                              # no results list: rejected, not guessed
])
def test_busy_failing_and_invalid_providers_are_reported_without_retrying(reply, words):
    server = Server(search_replies=[reply])
    with pytest.raises(onemap.PlaceLookupError) as raised:
        client_for(server).search('chinatown point')
    assert raised.value.status == 503 and words in raised.value.detail
    assert len(server.searches()) == 1


def test_token_refusal_and_missing_credentials():
    refused = Server(token_replies=[(400, {'error': 'Your password is incorrect.'})])
    with pytest.raises(onemap.PlaceLookupError) as raised:
        client_for(refused).search('chinatown point')
    assert raised.value.status == 503 and not refused.searches()
    unconfigured = onemap.OneMap(email='', password='', opener=Server())
    assert unconfigured.configured is False
    with pytest.raises(onemap.PlaceLookupError):
        unconfigured.search('chinatown point')


@pytest.fixture
def api(monkeypatch):
    """Demo-mode API client and an arrival time for searches."""
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    arrival = (datetime.now(SG) + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0).isoformat()
    with TestClient(main.app) as client:
        yield client, arrival


def use(monkeypatch, lookup):
    """Make the application use this OneMap client."""
    monkeypatch.setattr(onemap, '_client', lookup)


def test_search_without_credentials_keeps_the_existing_destination_rules(api, monkeypatch):
    client, arrival = api
    use(monkeypatch, onemap.OneMap(email='', password='', opener=Server()))
    response = client.get('/api/search', params={'destination': 'Chinatown Point', 'arrival': arrival})
    assert response.status_code == 404 and 'Destination not found' in response.json()['detail']


def test_search_near_a_onemap_place_and_its_failures(api, monkeypatch):
    client, arrival = api
    use(monkeypatch, client_for(Server()))
    response = client.get('/api/search', params={'destination': 'Chinatown Point', 'arrival': arrival})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['destination'] == {'name': 'CHINATOWN POINT', 'lat': 1.28488, 'lon': 103.84452, 'source': 'OneMap'}
    assert body['results'] and all(r['distance_m'] <= 1500 for r in body['results'])
    use(monkeypatch, client_for(Server(search_replies=[(200, {'found': 0, 'results': []})])))
    response = client.get('/api/search', params={'destination': '  Nowhere   Plaza ', 'arrival': arrival})
    assert response.status_code == 404 and 'No places found for "Nowhere Plaza"' in response.json()['detail']
    use(monkeypatch, client_for(Server(search_replies=[(429, {'error': 'Too many requests'})])))
    response = client.get('/api/search', params={'destination': 'Busy Place', 'arrival': arrival})
    assert response.status_code == 503 and 'temporarily busy' in response.json()['detail']
    # Presets still resolve locally, without calling OneMap.
    quiet = Server()
    use(monkeypatch, client_for(quiet))
    assert client.get('/api/search', params={'destination': 'Chinatown', 'arrival': arrival}).status_code == 200
    assert quiet.calls == []


def test_suggestions_add_onemap_places_after_local_matches_and_survive_failures(api, monkeypatch):
    client, _ = api
    use(monkeypatch, client_for(Server()))
    items = client.get('/api/destinations', params={'q': 'chinatown point'}).json()
    assert items[-1] == {'name': 'CHINATOWN POINT', 'lat': 1.28488, 'lon': 103.84452, 'value': 'CHINATOWN POINT',
                         'label': f"CHINATOWN POINT · {PLACE['ADDRESS']}", 'kind': 'place'}
    use(monkeypatch, client_for(Server(search_replies=[URLError('down')])))
    response = client.get('/api/destinations', params={'q': 'chinatown point'})
    assert response.status_code == 200 and all(item['kind'] != 'place' for item in response.json())
    counting = Server()
    use(monkeypatch, client_for(counting))
    client.get('/api/destinations', params={'q': 'chi'})            # too short: no OneMap call
    assert counting.calls == []


def test_an_exact_or_leading_name_match_outranks_onemaps_order():
    places = [{'name': n, 'address': '', 'postal': '', 'lat': 1.3, 'lon': 103.8} for n in
              ('NATIONAL INSTITUTE OF EDUCATION (LIBRARY)', 'NATIONAL LIBRARY BUILDING', 'NATIONAL LIBRARY', 'OTHER')]
    assert [p['name'] for p in onemap.ranked(places, '  national   library ')] == [
        'NATIONAL LIBRARY', 'NATIONAL LIBRARY BUILDING', 'NATIONAL INSTITUTE OF EDUCATION (LIBRARY)', 'OTHER']
    assert onemap.ranked(places, 'nowhere')[0]['name'] == 'NATIONAL INSTITUTE OF EDUCATION (LIBRARY)'
