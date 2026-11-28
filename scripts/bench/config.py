"""Shared settings for the benchmark suite. Override any value with an environment variable."""
import os

CPUS = os.environ.get("BENCH_CPUS", "4")
MEMORY = os.environ.get("BENCH_MEMORY", "3g")
ENGINE_CACHE_GB = os.environ.get("BENCH_CACHE_GB", "1")

PG_CONTAINER, MONGO_CONTAINER = "pb-postgres", "pb-mongo"
PG_PORT, MONGO_PORT = int(os.environ.get("BENCH_PG_PORT", "55432")), int(os.environ.get("BENCH_MONGO_PORT", "57017"))
PG_URL = os.environ.get("BENCH_PG_URL", f"postgresql://bench:bench-only@127.0.0.1:{PG_PORT}/parksmart_bench")
MONGO_URL = os.environ.get("BENCH_MONGO_URL", f"mongodb://127.0.0.1:{MONGO_PORT}/")
MONGO_DB = os.environ.get("BENCH_MONGO_DB", "parksmart_bench")

# Nested data sizes, cut by car park over the same 365-day span (35,040 slots of 15 minutes each).
SLOTS_PER_YEAR = 365 * 96
SIZES = {"1M": 29, "5M": 143, "20M": 571, "full": 1909}
SEED = 2003

# The real-data run keeps its own folders (results-real, charts-real) so it does not replace these.
RESULTS = os.environ.get("BENCH_RESULTS", os.path.join(os.path.dirname(__file__), "..", "..", "docs", "benchmarks", "results"))
CHARTS = os.environ.get("BENCH_CHARTS", os.path.join(os.path.dirname(__file__), "..", "..", "docs", "benchmarks", "charts"))
