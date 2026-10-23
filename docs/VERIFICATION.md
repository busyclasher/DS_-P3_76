# Baseline verification — 20 September 2026

## Completed

- 18 unit/API tests passed on Python 3.14.4. Two dependency deprecation warnings are emitted by Starlette's test client; no test failures.
- JavaScript syntax check passed.
- Docker application image built successfully on Python 3.12.
- PostgreSQL 16 and MongoDB 7 running with healthy service checks.
- Real database integration check passed: reference upserts, duplicate-snapshot idempotency, latest reading, hourly history and health.
- Official automatic reference import completed: 2,272 carparks with coordinate conversion and validated Singapore bounds.
- Live feed normalization returned 2,001 valid car-lot records in the tested snapshot; two invalid records were skipped.
- Imported four historical snapshots: 6 and 13 September 2026, at 18:00 and 18:30 Singapore time. These are sparse demonstration samples, not a complete historical dataset.
- Live search around Tiong Bahru Market returned 70 eligible results in approximately 0.078 seconds in a single local check. This is a smoke measurement, not a benchmark.
- Real forecast displayed matching weekday/hour averages with two sample dates. Missing history remained explicitly unknown.
- Browser checks: initial search, preference changes, empty results, history dialog, and live-data rendering succeeded.
- Responsive check at 390 px: document width equalled viewport width, with no horizontal overflow.

## Running state at the time of this 20 September check

Live app at the time: http://localhost:8765

Compose project: `parksmart-baseline`. At the time, API, ingestor, PostgreSQL and MongoDB were running. This does not verify their current state. Databases persist in named Docker volumes.

All code is saved in `/Users/tanyilin/Downloads/DS_-P3_76`. Changes are uncommitted and have not been pushed or published.

## Historical-window implementation — 21 October 2026

The 7/30/90/365-day API and demo UI changes pass the local unit/API suite. JavaScript syntax, Python compilation and Compose configuration checks pass. These checks do not verify live MongoDB execution or the one-second p95 target. The Docker daemon was unavailable during implementation, so actual document counts, `executionStats`, backup restoration, index removal and live integration remain pending. The earlier 0.078-second smoke result does not apply to the new history queries.

## Account requirement PG-01 — 21 October 2026

The local suite now passes 31 tests, including password verification, account lockout and mocked API cookie/CSRF flow. JavaScript syntax and `git diff --check` pass. The account schema is not installed automatically. Docker access is unavailable, so PostgreSQL migration, actual registration persistence, browser interaction and backup restoration are **not yet verified**. The account UI appears only when live health reports account tables ready.

## Dataset sufficiency audit NFR-04 — 22 October 2026

A read-only audit script now reports PostgreSQL row/join counts, MongoDB document sizes and date coverage for all four history windows, ID overlap, five destination samples, per-car-park day coverage and actual read-query result counts. Synthetic tests exercise empty windows and Singapore date boundaries. The local suite passes 33 tests. No live dataset report has been produced, so present-day cardinality and coverage remain **UNKNOWN**. The audit does not install indexes or change stored data.

## Six core functions — 22 October 2026

`scripts/verify_core_live.py` is a read-only API evidence check for nearby search, current availability, cost, historical analysis, arrival forecast and ranking. It rejects demo mode and reports gaps separately from successful observations. No live run has been completed because the Docker daemon is unavailable. The script does not establish prediction accuracy, complete history or latency performance.

## Deliberate limitations

Unverified default tariffs until per-carpark rules are configured; no public-holiday or special-tariff handling; limited destination lookup; straight-line distances; sparse initial live history; no prediction accuracy claim. No TinyTimeMixer integration, live-verified accounts, production deployment or load testing in this baseline.
