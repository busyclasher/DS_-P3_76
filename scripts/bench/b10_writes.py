"""B-10: write speed in both databases, with and without indexes.

Batch test: 30 batches of 2,000 readings (one live poll each), appended in time order.
  PostgreSQL: executemany INSERT, COPY, and INSERT ... ON CONFLICT DO UPDATE (the upsert)
  MongoDB:    insert_many, and bulk_write of UpdateOne upserts (the collector's real write path)
Bulk test: load 1M readings into an empty table or collection, with the index present during
the load, against loading first and building the index afterwards.
"yes" means the unique reading key only, as in earlier runs. When the application declares more
indexes for availability_readings than that key (it declared three from 4 to 8 November 2026),
MongoDB's batch tests also run with the full set (APP_INDEXES), which shows what each extra index
costs the collector; since 8 November the key is the only one, so that case is skipped.
Each test uses its own table or collection, created and removed here.
Run: python -m scripts.bench.b10_writes
"""
import time

from pymongo import UpdateOne

from app.schema_indexes import MONGO_INDEXES
from .common import mongo, pg, stats, write_csv
from . import data

PG_TABLE = ("CREATE TABLE bench.{name} (carpark_id text NOT NULL, lot_type text NOT NULL, ts timestamptz NOT NULL, "
            "available integer NOT NULL, total integer NOT NULL{pk})")
PK = ", PRIMARY KEY (carpark_id, lot_type, ts)"
KEY = [("carpark_id", 1), ("lot_type", 1), ("timestamp", -1)]
APP_INDEXES = "app"   # index state: every index the application declares for availability_readings
EXTRA_APP_INDEXES = MONGO_INDEXES["availability_readings"] != [(KEY, True)]


def readings(count):
    """The first count synthetic readings, as tuples, in time order."""
    parks = data.ordered_carparks()[:29]
    stamps = data.slots()
    values, totals = data.availability(parks, stamps)
    out = []
    for j, ts in enumerate(stamps):
        for k, (cid, _) in enumerate(parks):
            out.append((cid, "C", ts, int(values[k, j]), int(totals[k])))
            if len(out) == count:
                return out
    return out


def pg_reset(conn, name, indexed):
    """Recreate the PostgreSQL test table, with or without its primary key."""
    conn.execute(f"DROP TABLE IF EXISTS bench.{name}")
    conn.execute(PG_TABLE.format(name=name, pk=PK if indexed else ""))
    conn.commit()


def mongo_reset(db, name, indexed):
    """Recreate the MongoDB test collection with no index, the unique key, or the application's indexes."""
    db.drop_collection(name)
    db.create_collection(name)
    if indexed == APP_INDEXES:
        for keys, unique in MONGO_INDEXES["availability_readings"]:
            db[name].create_index(keys, unique=unique)
    elif indexed:
        db[name].create_index(KEY, unique=True)


def docs(batch):
    """The reading tuples as MongoDB documents."""
    return [{"carpark_id": r[0], "lot_type": r[1], "timestamp": r[2], "available": r[3], "total": r[4], "source": "synthetic"} for r in batch]


def batch_tests(conn, db, rows):
    """Time 30 batches of 2,000 readings with each write method, index setting and engine."""
    batches = [rows[i:i + 2000] for i in range(0, 60_000, 2000)]
    out = []

    def pg_executemany(t, b):
        """Insert a batch with executemany."""
        conn.cursor().executemany(f"INSERT INTO bench.{t} VALUES (%s, %s, %s, %s, %s)", b)

    def pg_copy(t, b):
        """Insert a batch with COPY."""
        with conn.cursor().copy(f"COPY bench.{t} FROM STDIN") as copy:
            for r in b:
                copy.write_row(r)

    def pg_upsert(t, b):
        """Upsert a batch with INSERT ... ON CONFLICT."""
        conn.cursor().executemany(f"INSERT INTO bench.{t} VALUES (%s, %s, %s, %s, %s) ON CONFLICT (carpark_id, lot_type, ts) "
                                  "DO UPDATE SET available = EXCLUDED.available, total = EXCLUDED.total", b)

    def mongo_insert(t, b):
        """Insert a batch with insert_many."""
        db[t].insert_many(docs(b), ordered=False)

    def mongo_upsert(t, b):
        """Upsert a batch with bulk_write, as the collector does."""
        db[t].bulk_write([UpdateOne({"carpark_id": d["carpark_id"], "lot_type": d["lot_type"], "timestamp": d["timestamp"]},
                                    {"$set": d}, upsert=True) for d in docs(b)], ordered=False)
    methods = [("PostgreSQL", "executemany INSERT", pg_executemany, (True, False)),
               ("PostgreSQL", "COPY", pg_copy, (True, False)),
               ("PostgreSQL", "INSERT ... ON CONFLICT DO UPDATE (upsert)", pg_upsert, (True,)),
               ("MongoDB", "insert_many", mongo_insert, (True, False) + ((APP_INDEXES,) if EXTRA_APP_INDEXES else ())),
               ("MongoDB", "bulk_write UpdateOne upserts (collector path)", mongo_upsert,
                (True,) + ((APP_INDEXES,) if EXTRA_APP_INDEXES else ()))]
    label = lambda indexed: (f"application's indexes ({len(MONGO_INDEXES['availability_readings'])})"
                             if indexed == APP_INDEXES else "yes" if indexed else "none")
    for database, method, fn, index_states in methods:
        for indexed in index_states:
            name = "write_batch"
            if database == "PostgreSQL":
                pg_reset(conn, name, indexed)
            else:
                mongo_reset(db, name, indexed)
            times = []
            for b in batches:
                t0 = time.perf_counter()
                fn(name, b)
                if database == "PostgreSQL":
                    conn.commit()
                times.append((time.perf_counter() - t0) * 1000)
            st = stats(times)
            out.append({"test": "30 batches of 2,000 readings", "database": database, "method": method,
                        "index": label(indexed), "rows": 60_000, **{k: st[k] for k in ("p50_ms", "p95_ms", "mean_ms")},
                        "rows_per_second": round(2000 / (st["p50_ms"] / 1000)), "samples_ms": st["samples_ms"]})
    conn.execute("DROP TABLE IF EXISTS bench.write_batch")
    conn.commit()
    db.drop_collection("write_batch")
    return out


def bulk_tests(conn, db, rows):
    """Time a bulk load of all readings, building the index during or after the load."""
    out = []
    for indexed_during in (True, False):
        pg_reset(conn, "write_bulk", indexed_during)
        t0 = time.perf_counter()
        with conn.cursor().copy("COPY bench.write_bulk FROM STDIN") as copy:
            for r in rows:
                copy.write_row(r)
        conn.commit()
        load = time.perf_counter() - t0
        t1 = time.perf_counter()
        if not indexed_during:
            conn.execute("ALTER TABLE bench.write_bulk ADD PRIMARY KEY (carpark_id, lot_type, ts)")
            conn.commit()
        index = time.perf_counter() - t1 if not indexed_during else 0.0
        out.append({"test": "bulk load of 1M readings", "database": "PostgreSQL", "method": "COPY",
                    "index": "present during load" if indexed_during else "built after load", "rows": len(rows),
                    "load_s": round(load, 2), "index_s": round(index, 2), "total_s": round(load + index, 2),
                    "rows_per_second": round(len(rows) / (load + index))})
        mongo_reset(db, "write_bulk", indexed_during)
        all_docs = docs(rows)
        t0 = time.perf_counter()
        for i in range(0, len(all_docs), 50_000):
            db.write_bulk.insert_many(all_docs[i:i + 50_000], ordered=False)
        load = time.perf_counter() - t0
        t1 = time.perf_counter()
        if not indexed_during:
            db.write_bulk.create_index(KEY, unique=True)
        index = time.perf_counter() - t1 if not indexed_during else 0.0
        out.append({"test": "bulk load of 1M readings", "database": "MongoDB", "method": "insert_many in 50,000-document batches",
                    "index": "present during load" if indexed_during else "built after load", "rows": len(rows),
                    "load_s": round(load, 2), "index_s": round(index, 2), "total_s": round(load + index, 2),
                    "rows_per_second": round(len(rows) / (load + index))})
    conn.execute("DROP TABLE IF EXISTS bench.write_bulk")
    conn.commit()
    db.drop_collection("write_bulk")
    return out


def run():
    """Run both write tests and save the results."""
    rows = readings(1_000_000)
    client, db = mongo()
    with pg() as conn:
        results = batch_tests(conn, db, rows) + bulk_tests(conn, db, rows)
    client.close()
    write_csv("B-10-writes", results)
    for r in results:
        print(r)


if __name__ == "__main__":
    run()
