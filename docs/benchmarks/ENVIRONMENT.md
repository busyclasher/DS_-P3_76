# Benchmark environment (B-04)

Every benchmark result refers to this setup. Recorded on 30 October 2026.

## Machine

| Item | Value |
|---|---|
| Computer | Apple M3 Pro, 11 cores, 18 GB RAM, internal SSD |
| Operating system | macOS 26.3 |
| Docker | Docker Desktop, server 29.0.1, virtual machine with 11 CPUs and 7.65 GB |
| Benchmark client | Python 3.14.0, psycopg 3.3.6, pymongo 4.19.0, numpy 2.5.4, running on the host |

## Databases

Both run in their own containers with identical limits, so neither wins because it was given more resources. They use separate volumes and ports and never touch the application's databases.

| Setting | PostgreSQL | MongoDB |
|---|---|---|
| Image | `postgres:16-alpine` (16.15) | `mongo:7` (7.0.43) |
| CPU limit | 4 | 4 |
| Memory limit | 3 GB | 3 GB |
| Engine cache | `shared_buffers = 1GB` | `wiredTigerCacheSizeGB = 1` |
| Other memory | `work_mem = 64MB`, `maintenance_work_mem = 512MB`, `effective_cache_size = 2GB` | WiredTiger defaults |
| Parallelism | `max_parallel_workers_per_gather = 2` | Not applicable |
| Durability | `synchronous_commit = on` (default) | Journaled default write concern |
| Port on localhost | 55432 | 57017 |

The engine caches are equal at 1 GB. Each container's remaining memory is available to the operating system page cache, which both engines also rely on. The only non-memory changes from the PostgreSQL defaults are a larger `max_wal_size` for bulk loading and a 1 GB shared-memory segment so parallel queries do not fail inside Docker.

## Reproduce

```sh
pip install -r scripts/bench/requirements.txt
python -m scripts.bench.infra up       # start both databases
python -m scripts.bench.infra status
python -m scripts.bench.infra down     # stop, keep data
python -m scripts.bench.infra destroy  # remove containers and their volumes
```
