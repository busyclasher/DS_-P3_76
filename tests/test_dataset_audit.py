"""The read-only dataset audit: half-open windows, Singapore dates and empty coverage."""
from datetime import datetime, timezone

from scripts.audit_dataset import coverage_pipeline, destination_coverage, sample_day_pipeline, window_report


def test_window_inventory_uses_half_open_bounds_and_singapore_days():
    start = datetime(2026, 10, 14, 17, tzinfo=timezone.utc)
    end = datetime(2026, 10, 16, 15, tzinfo=timezone.utc)
    match, facet = coverage_pipeline(start, end)
    assert match == {"$match": {"lot_type": "C", "timestamp": {"$gte": start, "$lt": end}}}
    expression = facet["$facet"]["local_days"][0]["$group"]["_id"]["$dateTrunc"]
    assert expression["timezone"] == "Asia/Singapore"
    rows = {"span": [{"readings": 3, "oldest": start, "newest": end}],
            "local_days": [{"_id": datetime(2026, 10, 14, 16, tzinfo=timezone.utc), "readings": 3}],
            "carparks": [{"_id": "A", "readings": 2}, {"_id": "X", "readings": 1}]}
    report, ids = window_report(rows, start, end, {"A", "B"})
    assert report["car_lot_readings"] == 3
    assert report["local_dates_touched"] == 2
    assert report["local_dates_with_any_reading"] == 1
    assert report["missing_local_dates_sample"] == ["2026-10-16"]
    assert report["ids_matching_postgresql"] == 1
    assert report["ids_missing_from_postgresql"] == 1
    assert report["postgresql_carparks_without_readings"] == 1
    assert ids == {"A", "X"}
    assert report["readings_without_string_carpark_id"] == 0


def test_empty_window_and_destination_coverage_are_explicit():
    start = datetime(2026, 10, 21, tzinfo=timezone.utc)
    end = datetime(2026, 10, 22, tzinfo=timezone.utc)
    report, ids = window_report({"span": [], "local_days": [], "carparks": []},
                                start, end, {"A"})
    assert report["car_lot_readings"] == 0
    assert report["local_dates_without_reading"] == report["local_dates_touched"]
    assert ids == set()
    parks = [{"id": "A", "lat": 1.2847, "lon": 103.8324}]
    places = destination_coverage(parks, set())
    assert places[0]["carparks_with_joined_rate"] == 1
    assert places[0]["carparks_with_30_day_readings"] == 0
    sample = sample_day_pipeline({"A", "B"}, start, end)
    assert sample[0]["$match"]["carpark_id"] == {"$in": ["A", "B"]}
    assert sample[1]["$group"]["_id"]["local_day"]["$dateTrunc"]["timezone"] == "Asia/Singapore"
