# Database query evidence — 9 November 2026

This is an inventory of implemented workloads, not an assessment-rubric sign-off.
The authoritative rubric and its four required query categories were not found in
the repository. Obtain their exact wording before deciding whether these
workloads satisfy it. Benchmark A/B identifiers are not application FR identifiers.

## Existing coverage

| Workload (provisional category) | PostgreSQL implementation | MongoDB implementation | Recorded evidence | Remaining gap |
| --- | --- | --- | --- | --- |
| Filtered history retrieval | Parameterised `SELECT` by car-park IDs, lot type and half-open time window in [B-06](../scripts/bench/b06_history.py) | Projected `find` with matching filters in the same script | [B-06 results](benchmarks/results/B-06-history.csv), [full-size query plans](benchmarks/results/plans/B-06-full.json) | Confirm the rubric accepts retrieval as a category. B-06 compares counts and sums of available lots, rather than full row equality. |
| Weekday/hour aggregation | Two-level `GROUP BY` in [A-03](../scripts/bench/a03_occupancy.py); materialized-view comparison in [B-07](../scripts/bench/b07_aggregation.py) | Raw-reading and stored-summary aggregation pipelines in the same scripts | [A-03 parity](benchmarks/results/A-03-occupancy-parity.json), [B-07 results](benchmarks/results/B-07-aggregation.csv), [full-size plans](benchmarks/results/plans/B-07-full.json) | Confirm the required aggregation operators. Dates receive equal weight; groups/sample counts and numerical tolerance are checked. |
| Latest reading per car park | `DISTINCT ON`, `ROW_NUMBER()` and `LATERAL` alternatives in [A-04](../scripts/bench/a04_latest.py) | `$match`, `$sort`, `$group` and `$first` pipeline in A-04; current `LiveStore.latest` also exercised by [B-08](../scripts/bench/b08_latest.py) | [A-04 parity](benchmarks/results/A-04-latest-parity.json), [B-08 results](benchmarks/results/B-08-latest.csv), [full-size plans](benchmarks/results/plans/B-08-full.json) | This is a distinct workload, but the rubric may classify it with retrieval or aggregation rather than as a fourth query type. |
| Inserts and upserts | `INSERT`, `COPY`, `INSERT ... ON CONFLICT DO UPDATE` in [B-10](../scripts/bench/b10_writes.py) | `insert_many` and bulk `UpdateOne` with `upsert=True` in B-10 | [B-10 results](benchmarks/results/B-10-writes.csv), [recorded run log](benchmarks/results/B-16-run-log.json) | Write timings do not independently prove an existing record was updated correctly. These cases are not a complete CRUD demonstration; they do not demonstrate scoped business-record deletion. |

Additional SQL evidence includes the multi-table search view (A-01),
`GROUP BY`/`HAVING`/`ROLLUP` (A-02), nearby search (A-05), SQL pricing (A-06) and a
materialized view (A-07). See the [benchmark evidence index](benchmarks/README.md).
These SQL examples do not establish equivalent MongoDB rubric coverage.

## Evidence boundaries

- The recorded benchmark run uses synthetic readings at approximately 1M, 5M,
  20M and 66.9M records with real HDB car-park references/capacities. Its
  [manifest](benchmarks/results/manifest.json), [datasets](benchmarks/results/datasets.jsonl),
  [raw timings](benchmarks/results/timings/) and [environment](benchmarks/ENVIRONMENT.md)
  describe that run. Reviewing these files is not a fresh database execution.
- PostgreSQL's mirrored readings and materialized occupancy view belong to the
  benchmark schema. The live application stores availability/history in MongoDB
  and reference/account data in PostgreSQL. Benchmark parity does not mean every
  workload is exposed through both databases in the live UI.
- [Schema verification](SCHEMA_VERIFICATION.md) records separate disposable
  database checks. It does not verify migration of every teammate's database.
- Full-year real-archive loading remains blocked (B-02). Synthetic timing and
  parity evidence do not establish real-world forecast accuracy.
- Live search/cost routes use managed relational SQL pricing through one batch per
  search. Its live-data parity and latency were checked on 9 and 19 November
  (B-13, B-14, A-06), and on 26 November the real-session browser suite confirmed
  every search price equals the cost route's quote. Favourites, saved locations and
  saved plans were confirmed to persist across sessions and stay private to their
  owner in the same suite. The typed tariff tables became the only price store on
  16 November (pull request 9).
- `GET /api/admin/insights` (26 November) brings `GROUP BY ROLLUP`, `FILTER`,
  `HAVING` and a `rank()` window into the live application, over MongoDB's
  per-car-park weekday-and-hour averages.

## Next increment

Obtain the authoritative query-category and demonstration requirements, then map
each category verbatim to code, representative output and recorded checks in
both databases. Select one actual uncovered category for implementation and
focused tests. If all categories are covered, complete the required demonstration
or verification instead of adding another feature. Do not delete raw history to
manufacture a delete-query example.
