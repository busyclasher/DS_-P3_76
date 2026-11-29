"""Start or stop the two benchmark databases with identical resource limits.

Run: python -m scripts.bench.infra up | down | status | destroy
Both containers get the same CPU and memory limit and the same engine cache size,
so neither database wins because it was given more memory. They use their own
volumes and ports and never touch the application's databases.
"""
import argparse
import subprocess
import sys
import time

from . import config as c

PG = ["docker", "run", "-d", "--name", c.PG_CONTAINER, "--cpus", c.CPUS, "--memory", c.MEMORY, "--shm-size", "1g",
      "-p", f"127.0.0.1:{c.PG_PORT}:5432", "-v", "pb-pg-data:/var/lib/postgresql/data",
      "-e", "POSTGRES_USER=bench", "-e", "POSTGRES_PASSWORD=bench-only", "-e", "POSTGRES_DB=parksmart_bench",
      "postgres:16-alpine", "postgres",
      "-c", f"shared_buffers={c.ENGINE_CACHE_GB}GB", "-c", "effective_cache_size=2GB", "-c", "work_mem=64MB",
      "-c", "maintenance_work_mem=512MB", "-c", "max_wal_size=4GB", "-c", "max_parallel_workers_per_gather=2"]
MONGO = ["docker", "run", "-d", "--name", c.MONGO_CONTAINER, "--cpus", c.CPUS, "--memory", c.MEMORY,
         "-p", f"127.0.0.1:{c.MONGO_PORT}:27017", "-v", "pb-mongo-data:/data/db",
         "mongo:7", "--wiredTigerCacheSizeGB", c.ENGINE_CACHE_GB, "--setParameter", "ttlMonitorEnabled=false"]


def run(cmd, check=True):
    """Run a command and capture its output."""
    return subprocess.run(cmd, check=check, capture_output=True, text=True)


def exists(name):
    """Whether a container with exactly this name exists."""
    return bool(run(["docker", "ps", "-aq", "-f", f"name=^{name}$"]).stdout.strip())


def ready():
    """Whether both benchmark databases accept connections."""
    pg = run(["docker", "exec", c.PG_CONTAINER, "pg_isready", "-U", "bench", "-d", "parksmart_bench"], check=False)
    mongo = run(["docker", "exec", c.MONGO_CONTAINER, "mongosh", "--quiet", "--eval", "db.adminCommand('ping').ok"], check=False)
    return pg.returncode == 0 and mongo.stdout.strip() == "1"


def up():
    """Start (or create) both benchmark containers and wait until they are ready."""
    for name, cmd in ((c.PG_CONTAINER, PG), (c.MONGO_CONTAINER, MONGO)):
        if exists(name):
            run(["docker", "start", name])
        else:
            run(cmd)
    for _ in range(60):
        if ready():
            # The login and the benchmark schema are both called "bench". Pin the search path so
            # unqualified application DDL can never create tables in the benchmark schema.
            run(["docker", "exec", c.PG_CONTAINER, "psql", "-U", "bench", "-d", "parksmart_bench", "-c",
                 "ALTER ROLE bench SET search_path = public"])
            print("benchmark databases ready")
            return
        time.sleep(2)
    sys.exit("benchmark databases did not become ready")


def down():
    """Stop both benchmark containers, keeping their data."""
    for name in (c.PG_CONTAINER, c.MONGO_CONTAINER):
        if exists(name):
            run(["docker", "stop", name])
    print("benchmark databases stopped (data kept)")


def destroy():
    """Remove both benchmark containers and their volumes."""
    for name in (c.PG_CONTAINER, c.MONGO_CONTAINER):
        if exists(name):
            run(["docker", "rm", "-f", name])
    run(["docker", "volume", "rm", "-f", "pb-pg-data", "pb-mongo-data"], check=False)
    print("benchmark containers and their volumes removed")


def status():
    """Print the state of the benchmark containers."""
    out = run(["docker", "ps", "-a", "--filter", "name=pb-", "--format", "{{.Names}}\t{{.Status}}"]).stdout
    print(out.strip() or "no benchmark containers")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("up", "down", "status", "destroy"))
    {"up": up, "down": down, "status": status, "destroy": destroy}[parser.parse_args().command]()
