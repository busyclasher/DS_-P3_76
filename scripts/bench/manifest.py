"""Run manifest and schema inventories: the evidence that goes with every benchmark run.

  python -m scripts.bench.manifest write --sizes 1M 5M 20M full   # results/manifest.json
  python -m scripts.bench.manifest inventory before               # results/inventory-before.json
  python -m scripts.bench.manifest inventory after                # results/inventory-after.json, compared with before

The manifest records the commit, machine, container limits, database versions, the memory
settings each server actually reports, the run parameters, the datasets (provenance, counts and
observed time span), the car parks and windows the queries use, and every index definition.

The inventory records the application's schema in both environments: the benchmark databases
(the app schema in PostgreSQL's public schema and the app's MongoDB collections) and, when it is
running, the local live stack started by docker compose. Only definitions are recorded (tables,
columns, constraints, indexes, views, functions, collections and their indexes), never data.
Benchmark objects live in the bench schema and are listed separately. "after" is compared with
"before", which shows the run left the application schema as it found it.
"""
import argparse
import json
import os
import platform
import subprocess
import sys
from datetime import datetime

from app.domain import SG
from app.store import DESTINATIONS
from . import config as c, data
from .common import RESULTS, TIMEOUT_MS, mongo, nearest_ids, pg

LIVE_PG, LIVE_MONGO = "parksmart-baseline-postgres-1", "parksmart-baseline-mongo-1"
LIVE_PG_USER, LIVE_DB = os.environ.get("LIVE_PG_USER", "parksmart"), os.environ.get("LIVE_DB", "parksmart")

PG_SETTINGS = ("shared_buffers", "work_mem", "hash_mem_multiplier", "maintenance_work_mem", "effective_cache_size",
               "max_connections",
               "max_worker_processes", "max_parallel_workers", "max_parallel_workers_per_gather", "jit",
               "random_page_cost", "huge_pages", "shared_memory_type", "server_version")

MEMORY_NOTE = ("Both engines get the same container (CPU and memory limit) and the same 1 GB main cache: PostgreSQL "
               "shared_buffers and MongoDB's WiredTiger cache. That does not make total memory equal. PostgreSQL "
               "work_mem is a limit per sort operation (hash operations may use hash_mem_multiplier times it), per "
               "worker, not per server, so one query can use several multiples of it and concurrent queries add up. "
               "MongoDB has its own per-stage limits (100 MB for blocking $sort and $group stages before they spill, "
               "with allowDiskUse). Both also use the operating "
               "system's file cache inside the same container memory limit, which is where most of the remaining "
               "memory goes.")


def sh(*cmd):
    """Run a command and return its output, or an empty string if it fails or times out."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


CODE_PATHS = ("app", "scripts", "tests", "compose.yaml", "Dockerfile", "requirements.txt", "pyproject.toml")


def git():
    """The commit, and whether any code differs from it. Other changed files are listed, not counted."""
    root = str(data.ROOT)
    code = sh("git", "-C", root, "status", "--porcelain", "--", *CODE_PATHS)
    other = sh("git", "-C", root, "status", "--porcelain", "--", ".", ":!docs/benchmarks", *(f":!{p}" for p in CODE_PATHS))
    return {"commit": sh("git", "-C", root, "rev-parse", "HEAD"), "branch": sh("git", "-C", root, "branch", "--show-current"),
            "uncommitted_code_changes": bool(code),
            "other_uncommitted_files": [line.split(None, 1)[1] for line in other.splitlines() if line.strip()]}


def machine():
    """The host's model, CPU, memory, OS, Python and Docker versions."""
    return {"model": sh("sysctl", "-n", "hw.model"), "cpu": sh("sysctl", "-n", "machdep.cpu.brand_string"),
            "logical_cpus": os.cpu_count(), "memory_gb": round(int(sh("sysctl", "-n", "hw.memsize") or 0) / 2**30, 1),
            "os": platform.platform(), "python": platform.python_version(),
            "docker": sh("docker", "version", "--format", "{{.Server.Version}}")}


def containers():
    """Image, command and resource limits of both benchmark containers."""
    out = {}
    for name in (c.PG_CONTAINER, c.MONGO_CONTAINER):
        raw = sh("docker", "inspect", name)
        if not raw:
            continue
        info = json.loads(raw)[0]
        host = info["HostConfig"]
        out[name] = {"image": info["Config"]["Image"], "image_id": info["Image"], "command": info["Config"].get("Cmd"),
                     "cpus": host.get("NanoCpus", 0) / 1e9, "memory_gb": round(host.get("Memory", 0) / 2**30, 2),
                     "shm_gb": round(host.get("ShmSize", 0) / 2**30, 2)}
    return out


def server_settings():
    """The PostgreSQL and MongoDB settings that affect timings."""
    with pg() as conn:
        settings = {name: conn.execute(f"SHOW {name}").fetchone()[0] for name in PG_SETTINGS}
        role = conn.execute("SELECT setconfig FROM pg_db_role_setting s JOIN pg_roles r ON r.oid = s.setrole "
                            "WHERE r.rolname = current_user").fetchone()
    client, db = mongo()
    try:
        status = db.command("serverStatus")
        mongo_settings = {"version": status["version"],
                          "wiredtiger_cache_bytes": status["wiredTiger"]["cache"]["maximum bytes configured"],
                          "ttl_monitor_enabled": client.admin.command("getParameter", 1, ttlMonitorEnabled=1)["ttlMonitorEnabled"],
                          "sort_stage_memory_limit_bytes": client.admin.command(
                              "getParameter", 1, internalQueryMaxBlockingSortMemoryUsageBytes=1)
                          .get("internalQueryMaxBlockingSortMemoryUsageBytes"),
                          "group_stage_memory_limit_bytes": client.admin.command(
                              "getParameter", 1, internalDocumentSourceGroupMaxMemoryBytes=1)
                          .get("internalDocumentSourceGroupMaxMemoryBytes")}
    finally:
        client.close()
    return {"postgres": settings | {"bench_role_settings": role[0] if role else None}, "mongodb": mongo_settings}


def index_definitions():
    """Every index in both benchmark databases."""
    with pg() as conn:
        pg_indexes = [dict(zip(("schema", "table", "name", "definition"), r)) for r in conn.execute(
            "SELECT schemaname, tablename, indexname, indexdef FROM pg_indexes "
            "WHERE schemaname IN ('public', 'bench') ORDER BY 1, 2, 3").fetchall()]
    client, db = mongo()
    try:
        mongo_indexes = {name: [{"name": i["name"], "key": dict(i["key"]), "unique": bool(i.get("unique"))}
                                for i in db[name].list_indexes()]
                         for name in sorted(db.list_collection_names())}
    finally:
        client.close()
    return {"postgres": pg_indexes, "mongodb": mongo_indexes}


def datasets():
    """Every dataset loaded in this run, in load order (a size loaded twice appears twice)."""
    path = RESULTS / "datasets.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def selection():
    """Which destinations, car parks and windows each task uses."""
    out = {"destinations": DESTINATIONS, "nearest_carparks": {n: nearest_ids(n) for n in (1, 20, 70)}}
    out["windows"] = ("Every window ends at the hour after the last reading of the dataset loaded for that step (its "
                      "observed last timestamp in datasets). B-06: 30, 90 and 365 "
                      "days for 1, 20 and 70 car parks. B-07: 365 days for 1 and 20 car parks. B-08: latest reading for "
                      "1, 20 and 70 car parks. B-12: all car parks over 1 hour and 1 day starting 10 days before the "
                      "end, and 1 car park over 30 days. B-13: search at 30, 90 and 365 days of history for the five "
                      "destinations, arrival one hour after the run starts, 120 minutes, 1.5 km.")
    return out


def write(sizes, source, extra=None):
    """Write manifest.json describing this run: code version, machine, containers, settings and parameters."""
    now = datetime.now(SG)   # Singapore time, as everywhere else in the project
    manifest = {"run_id": now.strftime("%Y%m%d-%H%M") + "-" + git()["commit"][:7], "written": now.isoformat(), "git": git(), "machine": machine(),
                "containers": containers(), "servers": server_settings(), "memory_note": MEMORY_NOTE,
                "parameters": {"sizes": sizes, "source": source, "carparks_per_size": c.SIZES,
                               "slots_per_carpark": c.SLOTS_PER_YEAR, "seed": c.SEED,
                               "warmups": 5, "timed_runs": 30,
                               "slow_rule": "slower than 2 s: 1 warm-up and 5 runs; slower than 30 s: the single run",
                               "query_time_limit_ms": TIMEOUT_MS,
                               "index_forced_off": "PostgreSQL enable_indexscan, enable_bitmapscan and "
                                                   "enable_indexonlyscan off; MongoDB hint {$natural: 1}",
                               "prepared_statements": "off (psycopg prepare_threshold=None)"},
                "datasets": datasets(), "selection": selection(), "indexes": index_definitions()}
    if extra:
        manifest.update(extra)
    path = RESULTS / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2, default=str) + "\n")
    return manifest


# ---------------------------------------------------------------------------
# Inventories
# ---------------------------------------------------------------------------

def catalogue_sql(schema):
    """One query returning the schema's definitions as JSON. schema is a fixed identifier from this file."""
    assert schema in ("public", "bench")
    return f"""
SELECT json_build_object(
 'relations', (SELECT COALESCE(json_agg(json_build_object(
     'name', c.relname, 'kind', CASE c.relkind WHEN 'r' THEN 'table' WHEN 'v' THEN 'view'
                                               WHEN 'm' THEN 'materialized view' ELSE c.relkind::text END,
     'columns', (SELECT json_agg(json_build_object('name', a.attname, 'type', format_type(a.atttypid, a.atttypmod),
                                                   'not_null', a.attnotnull) ORDER BY a.attnum)
                 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped),
     'definition', CASE WHEN c.relkind IN ('v', 'm') THEN pg_get_viewdef(c.oid) END) ORDER BY c.relname), '[]')
   FROM pg_class c WHERE c.relnamespace = '{schema}'::regnamespace AND c.relkind IN ('r', 'v', 'm', 'p')),
 'constraints', (SELECT COALESCE(json_agg(json_build_object('table', conrelid::regclass::text, 'name', conname,
                                                            'definition', pg_get_constraintdef(oid))
                                          ORDER BY conrelid::regclass::text, conname), '[]')
   FROM pg_constraint WHERE connamespace = '{schema}'::regnamespace),
 'indexes', (SELECT COALESCE(json_agg(json_build_object('table', tablename, 'name', indexname, 'definition', indexdef)
                                      ORDER BY tablename, indexname), '[]')
   FROM pg_indexes WHERE schemaname = '{schema}'),
 'functions', (SELECT COALESCE(json_agg(p.oid::regprocedure::text ORDER BY p.oid::regprocedure::text), '[]')
   FROM pg_proc p WHERE p.pronamespace = '{schema}'::regnamespace))
"""


MONGO_JS = ("EJSON.stringify(db.getCollectionInfos().map(c => ({name: c.name, type: c.type, "
            "indexes: c.type === 'collection' ? db.getCollection(c.name).getIndexes().map(i => ({name: i.name, key: i.key, "
            "unique: !!i.unique, expireAfterSeconds: i.expireAfterSeconds})) : []})).sort((a, b) => a.name < b.name ? -1 : 1))")


def mongo_catalogue(db):
    """Collections and their indexes in a MongoDB database."""
    out = []
    for info in sorted(db.list_collections(), key=lambda i: i["name"]):
        indexes = [{"name": i["name"], "key": dict(i["key"]), "unique": bool(i.get("unique")),
                    "expireAfterSeconds": i.get("expireAfterSeconds")}
                   for i in db[info["name"]].list_indexes()] if info.get("type") == "collection" else []
        out.append({"name": info["name"], "type": info.get("type"), "indexes": indexes})
    return out


def schema_check(env):
    """Status reported by python -m app.schema check against the given databases."""
    result = subprocess.run([sys.executable, "-m", "app.schema", "check"], cwd=data.ROOT, env=env,
                            capture_output=True, text=True)
    try:
        return json.loads(result.stdout)["status"]
    except (ValueError, KeyError):
        return f"failed: {result.stderr.strip()[-300:]}"


def bench_inventory():
    """Application schema and collections in the benchmark databases."""
    with pg() as conn:
        app = conn.execute(catalogue_sql("public")).fetchone()[0]
        bench = conn.execute(catalogue_sql("bench")).fetchone()[0]
    client, db = mongo()
    try:
        collections = mongo_catalogue(db)
    finally:
        client.close()
    return {"app_schema_check": schema_check(data.bench_env()), "postgres_app_schema": app,
            "mongodb_collections": collections, "postgres_bench_schema": bench}


def live_inventory():
    """Application schema and collections in the local live stack, if it is running."""
    running = sh("docker", "ps", "--format", "{{.Names}}").split()
    if LIVE_PG not in running or LIVE_MONGO not in running:
        return {"status": "live stack not running"}
    app = sh("docker", "exec", LIVE_PG, "psql", "-U", LIVE_PG_USER, "-d", LIVE_DB, "-At", "-c", catalogue_sql("public"))
    collections = sh("docker", "exec", LIVE_MONGO, "mongosh", "--quiet", LIVE_DB, "--eval", MONGO_JS)
    check = sh("docker", "compose", "-f", str(data.ROOT / "compose.yaml"), "exec", "-T", "api", "python", "-m", "app.schema", "check")
    try:
        status = json.loads(check)["status"]
    except (ValueError, KeyError):
        status = "unavailable"
    return {"app_schema_check": status, "postgres_app_schema": json.loads(app) if app else None,
            "mongodb_collections": json.loads(collections) if collections else None}


def compare(before, after):
    """Which parts of the application schema differ between two inventories."""
    out = {}
    for env in ("benchmark_databases", "live_stack"):
        a, b = before.get(env, {}), after.get(env, {})
        if "postgres_app_schema" not in a or "postgres_app_schema" not in b:
            out[env] = "not compared (missing from one inventory)"
            continue
        differences = [part for part in ("postgres_app_schema", "app_schema_check") if a[part] != b[part]]
        # The benchmark loads create the reading collection; compare collections present both times.
        ma, mb = {x["name"]: x for x in a["mongodb_collections"] or []}, {x["name"]: x for x in b["mongodb_collections"] or []}
        changed = sorted(n for n in set(ma) & set(mb) if ma[n]["indexes"] != mb[n]["indexes"])
        out[env] = {"unchanged": not differences and not changed, "differences": differences + changed,
                    "collections_added": sorted(set(mb) - set(ma)), "collections_removed": sorted(set(ma) - set(mb))}
    return out


def inventory(label):
    """Record an inventory before or after a run; the after one is compared with the before one."""
    record = {"label": label, "taken": datetime.now(SG).isoformat(), "git": git(),
              "benchmark_databases": bench_inventory(), "live_stack": live_inventory()}
    path = RESULTS / f"inventory-{label}.json"
    if label == "after" and (RESULTS / "inventory-before.json").exists():
        record["compared_with_before"] = compare(json.loads((RESULTS / "inventory-before.json").read_text()), record)
    path.write_text(json.dumps(record, indent=2, default=str) + "\n")
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("write")
    w.add_argument("--sizes", nargs="+", choices=tuple(c.SIZES), default=list(c.SIZES))
    w.add_argument("--source", choices=("synthetic", "real"), default="synthetic")
    i = sub.add_parser("inventory")
    i.add_argument("label", choices=("before", "after"))
    args = parser.parse_args()
    if args.command == "write":
        print(json.dumps(write(args.sizes, args.source)["servers"], indent=2))
    else:
        result = inventory(args.label)
        print(json.dumps(result.get("compared_with_before", {k: result[k].get("app_schema_check", result[k].get("status"))
                                                             for k in ("benchmark_databases", "live_stack")}), indent=2))
