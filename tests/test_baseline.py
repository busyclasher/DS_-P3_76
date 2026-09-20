from datetime import datetime, timedelta
import pytest
from fastapi.testclient import TestClient
from app.domain import SG, distance_m, estimate_cost, forecast, rank
from app.ingest import normalize, load_reference
from app.main import app, permits
from app.store import DEFAULT_RATE

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('PARKSMART_MODE','demo')
    with TestClient(app) as client: yield client

def test_cost_boundaries():
    assert estimate_cost(DEFAULT_RATE, '2026-09-21T10:00', 120)['amount'] == 2.4
    assert estimate_cost(DEFAULT_RATE, '2026-09-21T22:30', 510)['amount'] == 5
    assert estimate_cost(DEFAULT_RATE, '2026-09-21T22:00', 600)['amount'] == 6.8
    rate = dict(DEFAULT_RATE, central=True, free_sunday=True)
    assert estimate_cost(rate, '2026-09-21T16:30', 60)['amount'] == 1.8
    assert estimate_cost(rate, '2026-09-20T21:30', 120)['amount'] == 1.2
    assert estimate_cost(DEFAULT_RATE, '2026-09-21T12:00', 1440)['amount'] == 23.6

def test_timezone_and_duration():
    assert estimate_cost(DEFAULT_RATE, '2026-09-21T14:30:00Z', 510)['amount'] == 5
    with pytest.raises(ValueError): estimate_cost(DEFAULT_RATE, '2026-09-21', 0)

def reading(stamp, available=50, total=100):
    return {'timestamp':stamp, 'available':available, 'total':total}

def test_history_equal_day_weighting_and_fallback():
    now = datetime(2026,9,21,12,tzinfo=SG)
    rows = [reading(now-timedelta(days=7,minutes=-m),10) for m in range(20)]
    rows += [reading(now-timedelta(days=14),90), reading(now,30)]
    result = forecast(rows,now,now)
    assert result['available'] == 43
    assert result['sample_days'] == 3
    assert forecast([reading(now)],now,now)['method']=='latest-reading fallback'
    assert forecast([reading(now-timedelta(hours=1))],now,now)['available'] is None
    assert forecast([reading(now+timedelta(hours=1))],now,now)['available'] is None
    assert forecast([],now,now)['confidence']=='unknown'

def test_distance_and_ranking():
    assert distance_m(1.3,103.8,1.3,103.8)==0
    assert 110 < distance_m(1.3,103.8,1.301,103.8)<112
    options=[{'id':'A','distance_m':100,'cost':{'amount':5},'prediction':{'fraction':.9}},
             {'id':'B','distance_m':1000,'cost':{'amount':1},'prediction':{'fraction':.1}}]
    assert rank(options,'availability')[0]['id']=='A'
    assert rank(options,'cost')[0]['id']=='B'
    assert rank([])==[]

def test_parking_restrictions():
    p={'short_term':'7AM-10.30PM','night_parking':'NO'}
    assert permits(p,datetime(2026,9,21,7,tzinfo=SG),60)
    assert not permits(p,datetime(2026,9,21,22,tzinfo=SG),60)
    assert not permits(dict(p,short_term='NO'),datetime(2026,9,21,12,tzinfo=SG),60)
    assert not permits(dict(p,short_term='UNKNOWN'),datetime(2026,9,21,12,tzinfo=SG),60)

def test_ingestion_normalizes_rejects_invalid_and_other_vehicles():
    payload={'items':[{'carpark_data':[{'carpark_number':'A1','update_datetime':'2026-01-01T12:00:00','carpark_info':[
        {'lot_type':'C','lots_available':'5','total_lots':'10'},
        {'lot_type':'M','lots_available':'9','total_lots':'10'},
        {'lot_type':'C','lots_available':'-1','total_lots':'10'}]}]}]}
    rows,bad=normalize(payload)
    assert len(rows)==1 and bad==1
    assert rows[0]['timestamp'].utcoffset()==timedelta(hours=8)
    with pytest.raises(ValueError): normalize({'items':[]})

def test_reference_coordinate_conversion(tmp_path):
    path=tmp_path/'reference.csv'
    path.write_text('car_park_no,address,x_coord,y_coord,car_park_type,night_parking,short_term_parking\nA1,TEST,28001.642,38744.572,SURFACE CAR PARK,YES,WHOLE DAY\n')
    row=load_reference(path)[0]
    assert 1.3<row['lat']<1.5 and 103.7<row['lon']<103.9

def params(**kwargs):
    return {'destination':'Tiong Bahru Market','arrival':(datetime.now(SG)+timedelta(hours=1)).isoformat(),**kwargs}

def test_search_and_history(client):
    assert client.get('/').status_code==200
    assert client.get('/api/health').json()['mode']=='demo'
    result=client.get('/api/search',params=params()).json()
    assert result['mode']=='demo' and len(result['results'])>=5
    assert all(p['cost']['amount']>0 for p in result['results'])
    assert result['results'][0]['score']>=result['results'][-1]['score']
    ident=result['results'][0]['id']
    history=client.get(f'/api/carparks/{ident}/history').json()
    assert len(history['points'])==24
    assert all(p['sample_days']>=4 for p in history['points'])

@pytest.mark.parametrize('overrides,status', [({'duration':0},422),({'duration':1441},422),({'radius':0},422),({'arrival':'bad'},422),({'arrival':'2000-01-01T12:00'},422),({'preference':'other'},422),({'destination':'missing'},404),({'destination':'NaN, NaN'},422),({'lat':1.3},422)])
def test_invalid_search(client,overrides,status):
    assert client.get('/api/search',params=params(**overrides)).status_code==status

def test_empty_results_and_coordinate_search(client):
    response=client.get('/api/search',params=params(destination='1.45, 104.1',radius=100))
    assert response.status_code==200 and response.json()['results']==[]
    assert client.get('/api/destinations',params={'q':'Tiong'}).json()
    assert client.get('/api/carparks/missing/history').status_code==404
    assert client.get('/api/carparks/DEMO-11/history?weekday=9').status_code==422
