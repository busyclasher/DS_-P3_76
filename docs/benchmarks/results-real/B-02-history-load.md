# B-02: the history loaded into the local stack (26 and 27 November 2026)

The one-year archive was never handed over, so the history was rebuilt from data.gov.sg,
which serves the availability snapshot for any past time (`?date_time=`).

**Download.** `python -m scripts.fetch_history --start 2025-09-15T00:00 --end 2026-11-28T00:00 --out raw --workers 8`
on 27 November (the end is capped at the current time), one snapshot every 15 minutes: 42,110 times asked for, 41,667 snapshots saved (1.1 GB,
`raw/YYYY-MM-DD/HH/`), 443 times with no snapshot at data.gov.sg, 0 failures. The folder is
not in Git. Every saved file decompresses cleanly.

**Load.** `python -m app.ingest backfill raw` in ten rounds (the first while the download was
still running, then a day at a time), so every reading went through the same validation as
live polling:

| Inserted | Already stored | Rejected rows | Files with no valid record |
|---|---|---|---|
| 87,907,669 | 1,248,715 | 2,700,655 | 6 |

The six files are the snapshots of 20 September 2025 from 22:15 to 23:30, in which every
record failed validation; the backfill skips them as designed. Rejected rows are readings the
validation refuses (stale sensors, impossible counts).

**Result, 28 November 09:50 (the collector keeps adding readings every five minutes).**

| Measure | Value |
|---|---|
| Readings in `availability_readings` | 91,758,370 (car lots 83,226,555, the rest motorcycle lots) |
| First reading | 15 September 2025, 00:04 Singapore time |
| Car parks with car-lot readings | 2,098 |
| Hourly summaries, cars / motorcycles | 20,485,319 / 2,116,324 |

The summaries were rebuilt with `python -m app.ingest summaries` after the load.

**Benchmark copy.** The readings were copied from the local stack into the benchmark archive
(`parksmart_archive`, 91,642,516 readings, identical to the local stack at the time of the
copy) with `mongodump` and `mongorestore`, because loading the snapshots a second time
through the capped benchmark database ran at about 3,000 readings a second. The benchmark's
full size takes the car-lot readings of the 1,909 car parks it uses with positive capacity:
79,309,386 readings (see `datasets.jsonl`).
