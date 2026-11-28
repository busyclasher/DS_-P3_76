"""Motorcycle lots, scheduled tariffs, URA parsing and planning areas (no databases)."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import areas, ura
from app.domain import SG, estimate_cost
from app.ingest import LiveFeed, normalize
from app.main import app
from app.vehicle_tariffs import HDB_CENTRAL_AREA, hdb_tariffs


def hdb_payload(*lots, stamp='2026-10-30T18:00:30+08:00', updated='2026-10-30T18:00:00'):
    """An HDB availability payload for car park A1 with the given (lot type, total, free) lots."""
    return {'items': [{'timestamp': stamp, 'carpark_data': [
        {'carpark_number': 'A1', 'update_datetime': updated,
         'carpark_info': [{'lot_type': lot, 'total_lots': '20', 'lots_available': '5'} for lot in lots]}]}]}


def test_hdb_motorcycle_lots_are_stored_as_one_category():
    rows, rejected = normalize(hdb_payload('C', 'Y', 'H'))
    assert sorted(r['lot_type'] for r in rows) == ['C', 'M'] and rejected == 0
    assert [r['lot_type'] for r in normalize(hdb_payload('C', 'Y'), ('M',))[0]] == ['M']
    with pytest.raises(ValueError):                                                # stale sensors still rejected
        normalize(hdb_payload('Y', updated='2026-10-30T17:00:00'))


def quote(rate, arrival, minutes):
    """Estimate a cost and check that the breakdown adds up to the total."""
    cost = estimate_cost(rate, arrival + '+08:00', minutes)
    assert sum(p['amount'] for p in cost['breakdown']) == pytest.approx(cost['amount'])
    assert sum(p['minutes'] for p in cost['breakdown']) == minutes
    return cost


SESSION = {'kind': 'session', 'session_cents': 65, 'label': 'HDB motorcycle'}
BANDS = {'kind': 'bands', 'system': 'electronic', 'label': 'URA', 'bands': [
    {'start': '08:30', 'end': '17:00', 'weekday': [50, 30], 'saturday': [50, 30], 'sunday_ph': None},
    {'start': '17:00', 'end': '22:00', 'weekday': [50, 30], 'saturday': None, 'sunday_ph': None},
    {'start': '22:00', 'end': '08:30', 'weekday': [65, 630], 'saturday': [65, 630], 'sunday_ph': [65, 630]}]}


def test_session_tariff_charges_each_day_or_night_session_once():
    assert quote(SESSION, '2026-11-02T10:00', 120)['amount'] == 0.65
    assert quote(SESSION, '2026-11-02T21:00', 120)['amount'] == 1.30     # day and night sessions
    assert quote(SESSION, '2026-11-02T06:30', 1440)['amount'] == 1.95    # night, day, night
    cost = quote(SESSION, '2026-11-02T10:00', 60)
    assert cost['tariff']['kind'] == 'session' and '$0.65' in cost['tariff']['summary'][0]


def test_electronic_time_bands_charge_per_minute_and_wrap_midnight():
    assert quote(BANDS, '2026-11-02T08:00', 60)['amount'] == 0.53        # 30 night minutes + 30 day minutes
    assert quote(BANDS, '2026-11-02T16:50', 20)['amount'] == 0.33        # across two bands
    assert quote(BANDS, '2026-11-01T10:00', 120)['amount'] == 0.00       # Sunday daytime free
    assert quote(BANDS, '2026-11-02T23:00', 60)['amount'] == round(65 * 60 / 630 / 100, 2)
    assert quote(BANDS, '2026-11-07T18:00', 60)['amount'] == 0.00        # Saturday evening free
    summary = quote(BANDS, '2026-11-02T10:00', 30)['tariff']['summary']
    assert summary[0].startswith('08:30–17:00') and 'Electronic parking' in summary[-1]


def test_coupon_time_bands_charge_per_started_block_across_equal_rates():
    coupon = BANDS | {'system': 'coupon'}
    assert quote(coupon, '2026-11-02T08:30', 31)['amount'] == 1.00       # two coupons
    assert quote(coupon, '2026-11-02T16:50', 20)['amount'] == 0.50       # one coupon across 17:00
    assert quote(coupon, '2026-11-02T21:50', 60)['amount'] == 1.15       # day coupon + night coupon


DAYTIME_ONLY = {'kind': 'bands', 'system': 'coupon', 'label': 'URA street', 'bands': [   # like Temple St
    {'start': '07:00', 'end': '22:30', 'weekday': [60, 30], 'saturday': [60, 30], 'sunday_ph': [0, 30]}]}


def test_hours_outside_published_bands_are_unknown_not_free():
    night = estimate_cost(DAYTIME_ONLY, '2026-11-02T02:36+08:00', 120)
    assert night['amount'] is None and night['unpublished_minutes'] == 120
    assert [p['amount'] for p in night['breakdown']] == [None] and night['breakdown'][0]['unpublished_minutes'] == 120
    assert 'unknown rather than free' in night['caveat']
    partly = estimate_cost(DAYTIME_ONLY, '2026-11-02T22:00+08:00', 60)            # 30 priced + 30 unpublished
    assert partly['amount'] is None and partly['unpublished_minutes'] == 30
    assert [p['amount'] for p in partly['breakdown']] == [0.60, None]           # the published half-hour keeps its price
    sunday = quote(DAYTIME_ONLY, '2026-11-01T10:00', 120)                         # published $0.00 stays free
    assert sunday['amount'] == 0.00 and sunday['unpublished_minutes'] == 0 and sunday['breakdown'][0]['free_minutes'] == 120
    assert quote(DAYTIME_ONLY, '2026-11-02T08:00', 60)['amount'] == 1.20
    assert 'no charge published' in daytime_only_summary()
    assert not any('Outside these hours' in line for line in quote(BANDS, '2026-11-02T10:00', 30)['tariff']['summary'])


def daytime_only_summary():
    """The tariff summary text of the daytime-only band tariff."""
    return ' '.join(estimate_cost(DAYTIME_ONLY, '2026-11-02T10:00+08:00', 30)['tariff']['summary'])


def test_unknown_prices_earn_no_cost_points_and_do_not_set_the_scale():
    from app.domain import rank

    def option(ident, amount):
        return {'id': ident, 'distance_m': 100, 'cost': {'amount': amount}, 'prediction': {'fraction': .5}}
    ranked = {o['id']: o for o in rank([option('A', 2.0), option('B', None), option('C', 3.0)], 'cost')}
    assert ranked['B']['ranking_evidence']['factors']['cost'] == 0 and ranked['B']['ranking_evidence']['cost_missing']
    assert ranked['A']['ranking_evidence']['cost_scale'] == 3.0 and not ranked['A']['ranking_evidence']['cost_missing']
    assert ranked['A']['score'] > ranked['C']['score'] == ranked['B']['score']   # unknown = no advantage over the dearest
    assert rank([option('B', None)], 'balanced')[0]['ranking_evidence']['cost_scale'] == 1


def test_whole_day_band_and_minute_tariffs_are_unchanged():
    whole = {'kind': 'bands', 'system': 'electronic', 'bands': [
        {'start': '00:00', 'end': '00:00', 'weekday': [60, 30], 'saturday': [60, 30], 'sunday_ph': [60, 30]}]}
    assert quote(whole, '2026-11-02T23:30', 60)['amount'] == 1.20
    assert not any('Outside these hours' in line for line in quote(whole, '2026-11-02T10:00', 30)['tariff']['summary'])
    standard = dict(hdb_tariffs()[0][2])
    cost = quote(standard, '2026-11-02T10:00', 60)
    assert cost['amount'] == 1.20 and 'summary' not in cost['tariff']


def test_hdb_tariffs_match_the_published_charges():
    tariffs = {ident: (category, rules) for ident, category, rules in hdb_tariffs()}
    assert quote(tariffs['hdb-standard'][1], '2026-11-02T10:00', 30)['amount'] == 0.60
    assert quote(tariffs['hdb-central'][1], '2026-11-02T10:00', 30)['amount'] == 1.20    # Mon-Sat 7am-5pm
    assert quote(tariffs['hdb-central'][1], '2026-11-01T10:00', 30)['amount'] == 0.60    # Sunday
    assert quote(tariffs['hdb-central'][1], '2026-11-02T22:30', 510)['amount'] == 5.00   # night cap
    assert tariffs['hdb-motorcycle'][0] == 'M' and all(rules['verified'] for _, rules in tariffs.values())
    assert len(HDB_CENTRAL_AREA) == 16 and 'TPM' in HDB_CENTRAL_AREA


def detail(code, start, end, rate='$0.50', vehicle='Car', system='B', capacity=69, coords='31045.6165, 31694.0055'):
    """One URA Car_Park_Details row."""
    return {'ppCode': code, 'ppName': f'STREET {code}', 'vehCat': vehicle, 'startTime': start, 'endTime': end,
            'weekdayRate': rate, 'weekdayMin': '30 mins', 'satdayRate': rate, 'satdayMin': '30mins',
            'sunPHRate': '$0.00', 'sunPHMin': '30 mins', 'parkingSystem': system, 'parkCapacity': capacity,
            'geometries': [{'coordinates': coords}, {'coordinates': '31126.0755, 31564.9876'}]}


def test_ura_details_become_car_parks_shared_tariffs_and_capacity():
    rows = [detail('A0004', '08.30 AM', '05.00 PM'), detail('A0004', '05.00 PM', '10.00 PM'),
            detail('B0001', '05.00 PM', '10.00 PM'), detail('B0001', '08.30 AM', '05.00 PM'),   # same rates, other order
            detail('A0004', '07.00 AM', '10.30 PM', '$0.65', 'Motorcycle', capacity=12),
            detail('H0001', '07.00 AM', '10.30 PM', vehicle='Heavy Vehicle'),
            detail('X0001', 'noon', '05.00 PM')]                                               # unreadable time
    parks, tariffs, links, capacity, skipped = ura.parse_details(rows)
    assert set(parks) == {'URA-A0004', 'URA-B0001'} and skipped == 2
    assert 1.29 < parks['URA-A0004']['lat'] < 1.32 and 103.84 < parks['URA-A0004']['lon'] < 103.87
    assert links[('URA-A0004', 'C')] == links[('URA-B0001', 'C')]              # identical rates share a tariff
    assert links[('URA-A0004', 'M')].startswith('ura-m-') and len(tariffs) == 2
    car = tariffs[links[('URA-A0004', 'C')]][1]
    assert [b['start'] for b in car['bands']] == ['08:30', '17:00'] and car['bands'][0]['sunday_ph'] is None
    assert car['system'] == 'electronic' and car['imported']
    assert capacity == {('URA-A0004', 'C'): 69, ('URA-B0001', 'C'): 69, ('URA-A0004', 'M'): 12}


def test_ura_availability_uses_capacity_and_rejects_impossible_counts():
    now = datetime(2026, 10, 30, 18, 3, 7, 999, tzinfo=SG)
    rows = [{'carparkNo': 'A0004', 'lotType': 'C', 'lotsAvailable': '10'},
            {'carparkNo': 'A0004', 'lotType': 'M', 'lotsAvailable': '13'},     # more than 12 lots
            {'carparkNo': 'Z9999', 'lotType': 'C', 'lotsAvailable': '1'},      # no capacity known
            {'carparkNo': 'A0004', 'lotType': 'H', 'lotsAvailable': '1'}]      # out of scope
    readings, rejected = ura.parse_availability(rows, {('URA-A0004', 'C'): 69, ('URA-A0004', 'M'): 12}, now)
    assert readings == [{'carpark_id': 'URA-A0004', 'timestamp': now.replace(microsecond=0), 'available': 10,
                         'total': 69, 'lot_type': 'C', 'source': 'ura'}] and rejected == 2


def test_ura_parsers():
    assert ura.clock('12.00 AM') == '00:00' and ura.clock('12.30 PM') == '12:30' and ura.clock('05.00 PM') == '17:00'
    assert ura.cents('$1.20') == 120 and ura.cents('') is None and ura.block_minutes('510 mins') == 510
    with pytest.raises(ValueError):
        ura.clock('13.00 PM')


def test_ura_token_is_reused_daily_and_renewed_once_on_rejection():
    calls, tokens = [], iter(['t1', 't2'])

    def opener(url, headers):
        calls.append((url.rsplit('/', 2)[-2:], headers.get('Token')))
        if 'insertNewToken' in url:
            return {'Status': 'Success', 'Result': next(tokens)}
        if headers['Token'] == 't1' and len(calls) > 2:
            return {'Status': 'Failed', 'Message': 'Token expired'}
        return {'Status': 'Success', 'Result': [{'carparkNo': 'A'}]}
    client = ura.UraClient('key', opener)
    assert client.service('Car_Park_Availability') == [{'carparkNo': 'A'}]
    assert client.service('Car_Park_Availability') == [{'carparkNo': 'A'}]
    assert [token for _, token in calls] == [None, 't1', 't1', None, 't2']
    with pytest.raises(ura.UraError):
        ura.UraClient('', opener)


def test_ura_failure_never_blocks_hdb_collection(monkeypatch):
    monkeypatch.setattr('app.ingest.fetch_availability', lambda at=None: hdb_payload('C'))
    feed = LiveFeed()
    feed.ura = SimpleNamespace(readings=lambda: (_ for _ in ()).throw(ura.UraError('down')))
    payload = feed.fetch()
    assert payload['ura'] is None and len(feed.normalize(payload)[0]) == 1
    feed.ura = SimpleNamespace(readings=lambda: ([{'lot_type': 'C'}], 2))
    rows, rejected = feed.normalize(feed.fetch())
    assert len(rows) == 2 and rejected == 2


SQUARE = [[103.8, 1.30], [103.9, 1.30], [103.9, 1.40], [103.8, 1.40], [103.8, 1.30]]
HOLE = [[103.84, 1.34], [103.86, 1.34], [103.86, 1.36], [103.84, 1.36], [103.84, 1.34]]


def feature(props, geometry):
    """A GeoJSON feature."""
    return {'type': 'Feature', 'properties': props, 'geometry': geometry}


def test_planning_areas_parse_both_property_styles_and_respect_holes():
    description = ('<center><table><tr><th>PLN_AREA_N</th> <td>OUTRAM</td></tr><tr><th>PLN_AREA_C</th> '
                   '<td>OT</td></tr><tr><th>REGION_N</th> <td>CENTRAL REGION</td></tr><tr><th>CA_IND</th> <td>Y</td></tr></table></center>')
    text = json.dumps({'type': 'FeatureCollection', 'features': [
        feature({'PLN_AREA_N': 'BUKIT MERAH', 'PLN_AREA_C': 'BM', 'REGION_N': 'CENTRAL REGION', 'CA_IND': 'N'},
                {'type': 'Polygon', 'coordinates': [SQUARE, HOLE]}),
        feature({'Name': 'kml_2', 'Description': description},
                {'type': 'MultiPolygon', 'coordinates': [[HOLE]]})]})
    parsed = areas.parse_planning_areas(text)
    assert [(a['id'], a['name'], a['region'], a['central_area']) for a in parsed] == [
        ('BM', 'Bukit Merah', 'Central Region', False), ('OT', 'Outram', 'Central Region', True)]
    assert areas.locate(103.81, 1.31, parsed)['id'] == 'BM'
    assert areas.locate(103.85, 1.35, parsed)['id'] == 'OT'          # inside BM's hole
    assert areas.locate(104.0, 1.31, parsed) is None
    with pytest.raises(ValueError):
        areas.parse_planning_areas(json.dumps({'features': [feature({'PLN_AREA_N': 'X'}, {'type': 'Polygon', 'coordinates': [SQUARE]})]}))


@pytest.fixture
def client(monkeypatch):
    """Demo-mode API client for the test."""
    monkeypatch.setenv('PARKSMART_MODE', 'demo')
    with TestClient(app) as test_client:
        yield test_client


def search(client, **params):
    """Search for motorcycles at the next 11:00, with the given parameters."""
    # The next 11:00: a two-hour stay then sits inside one motorcycle day session (07:00 to 22:30),
    # so the expected price does not depend on when the tests run.
    now = datetime.now(SG).replace(second=0, microsecond=0)
    arrival = now.replace(hour=11, minute=0)
    if arrival < now:
        arrival += timedelta(days=1)
    return client.get('/api/search', params={'destination': 'Tiong Bahru Market', 'arrival': arrival.isoformat()} | params)


def test_motorcycle_search_lists_only_car_parks_with_motorcycle_tariffs(client):
    cars, bikes = search(client).json(), search(client, vehicle='M').json()
    assert cars['vehicle'] == 'C' and bikes['vehicle'] == 'M'
    car_ids, bike_ids = {p['id'] for p in cars['results']}, {p['id'] for p in bikes['results']}
    assert bike_ids and bike_ids < car_ids
    for park in bikes['results']:
        assert park['cost']['tariff']['kind'] == 'session' and park['cost']['amount'] == 0.65
        assert park['availability']['total'] < 60 and park['prediction']['sample_days'] >= 2
    assert search(client, vehicle='X').status_code == 422


def test_motorcycle_history_availability_and_cost_endpoints(client):
    park = search(client, vehicle='M').json()['results'][0]['id']
    car = client.get(f'/api/carparks/{park}/history', params={'weekday': 0}).json()
    bike = client.get(f'/api/carparks/{park}/history', params={'weekday': 0, 'vehicle': 'M'}).json()
    assert bike['vehicle'] == 'M' and bike['points'] != car['points']
    current = client.get('/api/availability', params={'ids': park, 'vehicle': 'M'}).json()
    assert current['vehicle'] == 'M' and current['availability'][park]['total'] < 60
    arrival = (datetime.now(SG) + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0).isoformat()
    assert client.get(f'/api/carparks/{park}/cost', params={'arrival': arrival, 'vehicle': 'M'}).json()['cost']['amount'] == 0.65
    no_bikes = next(p['id'] for p in search(client).json()['results'] if p['id'] not in
                    {q['id'] for q in search(client, vehicle='M').json()['results']})
    assert client.get('/api/availability', params={'ids': no_bikes, 'vehicle': 'M'}).status_code == 404


def test_motorcycle_destination_can_be_a_car_park_without_motorcycle_lots(client):
    cars = {p['id'] for p in search(client).json()['results']}
    bikes = {p['id'] for p in search(client, vehicle='M').json()['results']}
    target = sorted(cars - bikes)[0]
    response = search(client, destination=target, vehicle='M')
    assert response.status_code == 200 and response.json()['destination']['name']
