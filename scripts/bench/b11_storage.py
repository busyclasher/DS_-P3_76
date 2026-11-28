"""B-11: storage size of the same readings in PostgreSQL and MongoDB.

PostgreSQL: heap, indexes and total for bench.readings (after VACUUM).
MongoDB: uncompressed data size, compressed storage size and index size for availability_readings.
Run: python -m scripts.bench.b11_storage --size 1M
"""
import argparse

from .common import dataset, mongo, pg, write_csv

MB = 2 ** 20


def run(size):
    """Record table, index and total sizes in both engines for this dataset size."""
    readings = dataset(size)["readings"]
    with pg() as conn:
        heap, indexes, total = conn.execute(
            "SELECT pg_relation_size('bench.readings'), pg_indexes_size('bench.readings'), "
            "pg_total_relation_size('bench.readings')").fetchone()
    client, db = mongo()
    s = db.command("collStats", "availability_readings")
    client.close()
    mongo_total = s["storageSize"] + s["totalIndexSize"]
    row = {"size": size, "readings": readings,
           "postgres_heap_mb": round(heap / MB, 1), "postgres_index_mb": round(indexes / MB, 1),
           "postgres_total_mb": round(total / MB, 1), "postgres_bytes_per_reading": round(total / readings, 1),
           "mongo_data_uncompressed_mb": round(s["size"] / MB, 1), "mongo_storage_compressed_mb": round(s["storageSize"] / MB, 1),
           "mongo_index_mb": round(s["totalIndexSize"] / MB, 1),
           "mongo_id_index_mb": round(s["indexSizes"].get("_id_", 0) / MB, 1),
           "mongo_total_mb": round(mongo_total / MB, 1), "mongo_bytes_per_reading": round(mongo_total / readings, 1),
           "mongo_avg_document_bytes": s.get("avgObjSize")}
    write_csv("B-11-storage", [row])
    print(row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", required=True)
    run(parser.parse_args().size)
