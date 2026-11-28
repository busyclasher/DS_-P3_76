"""Hourly summary pipelines: Singapore hours, validation, query windows and incremental refresh."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from app.domain import SG
from app.history import (SUMMARY_COLLECTION, hour_start, summary_build_pipeline,
                         summary_forecast_pipeline, summary_profile_pipeline)
from app.store import LiveStore


def test_hour_start_uses_singapore_time():
    assert hour_start('2026-09-07T18:44:59') == datetime(2026, 9, 7, 18, tzinfo=SG)
    assert hour_start(datetime(2026, 9, 7, 10, 30, tzinfo=timezone.utc)) == datetime(2026, 9, 7, 18, tzinfo=SG)


def test_build_pipeline_validates_readings_and_merges_by_hour():
    start = datetime(2026, 9, 7, 10, tzinfo=timezone.utc)
    pipeline = summary_build_pipeline({'B', 'A'}, start, start + timedelta(hours=1))
    match = pipeline[0]['$match']
    assert match['carpark_id'] == {'$in': ['A', 'B']} and match['lot_type'] == 'C'
    assert match['total'] == {'$gt': 0} and match['available'] == {'$gte': 0}
    assert pipeline[1] == {'$match': {'$expr': {'$lte': ['$available', '$total']}}}
    merge = pipeline[-1]['$merge']
    assert merge['into'] == SUMMARY_COLLECTION and merge['on'] == ['carpark_id', 'hour_start']


def test_query_pipelines_select_weekday_hour_and_window():
    start, end = datetime(2025, 10, 23, tzinfo=timezone.utc), datetime(2026, 10, 23, tzinfo=timezone.utc)
    arrival = datetime(2026, 10, 26, 19, 30, tzinfo=SG)  # Monday
    match = summary_forecast_pipeline({'A'}, arrival, start, end)[0]['$match']
    assert (match['weekday'], match['hour']) == (1, 19)
    assert match['hour_start'] == {'$gte': start, '$lt': end}
    profile = summary_profile_pipeline('A', 6, start, end)
    assert profile[0]['$match']['weekday'] == 7 and profile[1]['$group']['_id'] == '$hour'


def test_refresh_rebuilds_each_touched_hour_once():
    calls = []
    fake = SimpleNamespace(collection=SimpleNamespace(aggregate=lambda pipeline, **kw: calls.append(pipeline)))
    t = datetime(2026, 9, 7, 18, 5, tzinfo=SG)
    rows = [{'carpark_id': 'A', 'timestamp': t, 'lot_type': 'C'},
            {'carpark_id': 'B', 'timestamp': t + timedelta(minutes=50), 'lot_type': 'C'},
            {'carpark_id': 'A', 'timestamp': t + timedelta(minutes=58), 'lot_type': 'C'},
            {'carpark_id': 'A', 'timestamp': t, 'lot_type': 'M'},
            {'carpark_id': 'A', 'timestamp': t, 'lot_type': 'H'}]   # Unsupported lot types are ignored.
    LiveStore.refresh_summaries(fake, rows)
    windows = sorted((p[0]['$match']['lot_type'], p[0]['$match']['timestamp']['$gte'],
                      tuple(p[0]['$match']['carpark_id']['$in']), p[-1]['$merge']['into']) for p in calls)
    assert windows == [('C', datetime(2026, 9, 7, 18, tzinfo=SG), ('A', 'B'), 'hourly_summaries'),
                       ('C', datetime(2026, 9, 7, 19, tzinfo=SG), ('A',), 'hourly_summaries'),
                       ('M', datetime(2026, 9, 7, 18, tzinfo=SG), ('A',), 'hourly_summaries_motorcycle')]
