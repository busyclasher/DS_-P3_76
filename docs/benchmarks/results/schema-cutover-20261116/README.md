# Relational cutover smoke evidence — 16 November 2026

These are fresh **synthetic, small-fixture** results for the relational tariff
schema. They do not replace the archived A/B benchmark results or establish
performance on the team's real archive.

- PostgreSQL 16 and MongoDB 7 in disposable local containers.
- Ten HDB parks, ten car links and five motorcycle links.
- A-01: all 15 view/store SQL rows match the direct junction SQL query.
- A-06: all 30 cases and 63 quotes match, including overnight and Sunday cases.
- B-10: collector and backfill each produce the expected 15 capacity records.
- Dataset audit: synthetic coverage only; its report is not evidence of the
  team's real-data completeness.

The A-06 timings use three measured runs after one warmup. B-10 makes three total
calls per path/variant, reports the first separately and calculates steady-state
statistics from the remaining two. Treat these as smoke measurements, not a
full-size latency benchmark. Two-server HTTP comparison and
full-size benchmarks were not run. The separate 3,548-case pricing regression
suite is recorded in [schema verification](../../../SCHEMA_VERIFICATION.md).

Reproduce with dedicated test URLs and a new output directory:

```sh
python -m scripts.verify_schema_benchmarks --output-dir .pytest_cache/schema-benchmarks-new
```

Set `DATABASE_URL` and `MONGO_URL` to the isolated services first.
The runner creates and drops its own random namespaces. It refuses to overwrite
an existing evidence directory. `summary.json` records the schema source hash.

[Packaged rehearsal evidence](packaged-rehearsal.json) records the separate
synthetic CLI/API and backup/restore checks. Its final CLI statuses are after
migration; the ordered step exit codes also record the initial missing schema and
old-schema refusal. This is a local upgrade rehearsal, not a teammate deployment.
