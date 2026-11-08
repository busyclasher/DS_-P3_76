"""B-10 (capacity sync): what the schema release's capacity synchronisation adds to each write.

Since the schema release, the application's two MongoDB write paths also update PostgreSQL:
  collector poll (LiveStore.write_readings): upsert the poll's readings, refresh the hourly
    summaries, then upsert each car park's current capacity into carpark_capacity.
  backfill batch (LiveStore.insert_readings): insert the batch, then read each car park's latest
    stored reading back from MongoDB (one find_one per car park and lot type) and upsert those
    capacities.
This test runs the application's own code against the benchmark containers and times each part.
A poll is one reading per car park: the 2,005 benchmark car parks for cars plus 208 of them for
motorcycles (2,213 readings, about what one live poll stores), at 5-minute steps. A backfill batch
is the loader's BATCH_ROWS readings (20,000: nine polls). The first call fills an empty capacity
table, so it is reported apart from the steady state.
Isolation: PostgreSQL uses a temporary schema holding the application's DDL and a copy of the
bench car parks (public.carpark); MongoDB uses its own database. Both are removed afterwards.
Run: python -m scripts.bench.b10_capacity
"""
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from app import schema
from app.domain import SG
from app.ingest import BATCH_ROWS
from app.schema_indexes import MONGO_INDEXES
from app.store import LiveStore
from . import config as c
from .common import mongo, pg, stats, write_csv
from .data import ordered_carparks

POLLS, BATCHES, MOTORCYCLE_PARKS = 30, 10, 208
START = datetime(2026, 10, 1, tzinfo=timezone.utc)


def poll(parks, n):
    ts = START + timedelta(minutes=5 * n)
    rows = [{"carpark_id": cid, "lot_type": "C", "timestamp": ts, "available": (n * 7 + k) % (total + 1),
             "total": total, "source": "data.gov.sg"} for k, (cid, total) in enumerate(parks)]
    rows += [{"carpark_id": cid, "lot_type": "M", "timestamp": ts, "available": (n + k) % 21, "total": 20,
              "source": "data.gov.sg"} for k, (cid, _) in enumerate(parks[:MOTORCYCLE_PARKS])]
    return rows


class Timed:
    """Wrap one LiveStore method and keep the time of each call."""
    def __init__(self, store, name):
        self.original, self.calls = getattr(store, name), []
        setattr(store, name, self)

    def __call__(self, *args, **kwargs):
        t0 = time.perf_counter()
        try:
            return self.original(*args, **kwargs)
        finally:
            self.calls.append((time.perf_counter() - t0) * 1000)


def install(namespace):
    with pg() as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(namespace)))
        schema.configure(conn, namespace)
        for ddl in schema.DDL:
            conn.execute(ddl)
        conn.execute("INSERT INTO rate_schedule (id, vehicle_category_id, rules) VALUES ('standard', 'C', %s)",
                     (Jsonb(schema.DEFAULT_RATE),))
        conn.execute("INSERT INTO carpark (id, address, lat, lon, operator_id, rate_id, type, night_parking, short_term) "
                     "SELECT id, address, lat, lon, 'HDB', 'standard', type, night_parking, short_term FROM public.carpark "
                     "WHERE operator_id = 'HDB'")


def fresh(store, db):
    for name in db.list_collection_names():
        db.drop_collection(name)
    for collection, specs in MONGO_INDEXES.items():
        for keys, unique in specs:
            db[collection].create_index(keys, unique=unique)
    with store.connect() as conn:
        conn.execute("TRUNCATE carpark_capacity")


def summarise(path, rows_per_call, parts, extra):
    out = []
    for part, calls in parts.items():
        st = stats(calls[1:])
        out.append({"run_date": f"{datetime.now(SG):%Y-%m-%d}", "path": path, "part": part,
                    "rows_per_call": rows_per_call, "calls": len(calls),
                    "first_call_ms": round(calls[0], 2), **{k: st[k] for k in ("p50_ms", "p95_ms", "mean_ms")},
                    **extra, "samples_ms": [round(x, 3) for x in calls]})
    return out


def run():
    parks = ordered_carparks()
    namespace, database = "capacity_bench_" + uuid4().hex[:8], "capacity_bench"
    install(namespace)
    store = LiveStore.__new__(LiveStore)   # the app's class, pointed at the isolated schema and database
    client, _ = mongo()
    db = client[database]
    store.mongo, store.db = client, db
    store.collection, store.summaries = db.availability_readings, db["hourly_summaries"]
    store.connect = lambda: psycopg.connect(c.PG_URL, connect_timeout=5, options=f"-c search_path={namespace}")
    results = []
    try:
        # Collector poll: write_readings = bulk upsert + summary refresh + capacity sync.
        fresh(store, db)
        summaries, sync = Timed(store, "refresh_summaries"), Timed(store, "_sync_capacities")
        totals = []
        for n in range(POLLS):
            rows = poll(parks, n)
            t0 = time.perf_counter()
            store.write_readings(rows)
            totals.append((time.perf_counter() - t0) * 1000)
        upsert = [t - s - y for t, s, y in zip(totals, summaries.calls, sync.calls)]
        with store.connect() as conn:
            stored = conn.execute("SELECT count(*) FROM carpark_capacity").fetchone()[0]
        results += summarise("collector poll (write_readings)", len(rows),
                             {"MongoDB upsert": upsert, "summary refresh": summaries.calls, "capacity sync": sync.calls,
                              "whole call": totals}, {"capacities_stored": stored})
        store.refresh_summaries, store._sync_capacities = summaries.original, sync.original

        # Backfill batch: insert_readings = insert_many + read-back + capacity sync.
        fresh(store, db)
        sync = Timed(store, "_sync_capacities")
        polls_per_batch = BATCH_ROWS // len(rows)
        totals = []
        for b in range(BATCHES):
            batch = [r for n in range(b * polls_per_batch, (b + 1) * polls_per_batch) for r in poll(parks, n)]
            t0 = time.perf_counter()
            store.insert_readings(batch)
            totals.append((time.perf_counter() - t0) * 1000)
        insert = [t - y for t, y in zip(totals, sync.calls)]
        with store.connect() as conn:
            stored = conn.execute("SELECT count(*) FROM carpark_capacity").fetchone()[0]
        results += summarise("backfill batch (insert_readings)", len(batch),
                             {"MongoDB insert_many": insert, "capacity sync": sync.calls, "whole call": totals},
                             {"capacities_stored": stored})
    finally:
        client.drop_database(database)
        client.close()
        with pg() as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(namespace)))
    write_csv("B-10-capacity-sync", results)
    for r in results:
        print({k: v for k, v in r.items() if k != "samples_ms"})


if __name__ == "__main__":
    run()
