# Schema integration hand-off

This release delivers database structures, storage helpers, import integration
and SQL pricing. Live cost/search routes now use the managed SQL adapter through
`LiveStore.costs`; favourites routes/UI are implemented. Typed SQL now owns tariff
prices, and `carpark_tariff` holds both car and motorcycle assignments. API JSON
and endpoint paths are unchanged. An existing database must be upgraded with the
[migration procedure](SCHEMA.md#existing-database-rollout).

## Favourites: implemented API and frontend integration

Use `app.favourites` with the authenticated session's user ID:

| Helper | Result and behaviour |
|---|---|
| `list_favourites(connect, user_id)` | Membership records containing `carpark_id` and `created_at`, newest first with a car-park ID tie-break. |
| `favourite_details(connect, user_id)` | Owner-scoped membership list joined to current address, coordinates and active status, including inactive car parks. |
| `add_favourite(connect, user_id, carpark_id)` | Existing or newly created membership. Repeated additions do not create duplicates or reset creation time. |
| `remove_favourite(connect, user_id, carpark_id)` | Boolean indicating whether a membership was removed. Repeated removal is harmless. |
| `is_favourite(connect, user_id, carpark_id)` | Boolean membership check scoped to the supplied owner. |

`GET /api/favourites` uses `favourite_details`; `POST /api/favourites` accepts only
`carpark_id` and returns the idempotently created membership; and
`DELETE /api/favourites/{id}` idempotently removes it. Routes derive ownership
from the session, apply the existing CSRF/origin protections to writes and return
private/no-store responses for success and failure. `FavouriteError` maps missing
accounts/car parks to 404 and an addition lost to concurrent removal to 409.

Result cards provide save/remove buttons and the header opens a filterable,
paginated list. Deactivation retains membership and is labelled unavailable with
search reuse disabled; actual car-park/user deletion cascades. Reuse passes the
selected ID and current coordinates into a fresh nearby search. Saved locations
and saved plans remain independent of favourites. Automated API/UI and isolated
database checks cover the integration; see [current verification](SCHEMA_VERIFICATION.md)
for the exercised browser and database workflows and their limits.

## SQL pricing: API owner

The managed SQL entry point is
`tariff_quote(target_id TEXT, arrival TIMESTAMPTZ, minutes INTEGER) RETURNS JSONB`.
It reads checked relational pricing and existing tariff metadata. The Python
adapter in `app.sql_pricing` only decodes timestamps; prices and counts come from
SQL:

```python
from app.sql_pricing import quote_carparks, quote_tariff

with store.connect() as conn:
    cost = quote_tariff(conn, "standard", arrival, duration_minutes)
    results = quote_carparks(conn, carpark_ids, "C", arrival, duration_minutes)
```

`quote_tariffs(conn, rate_ids, arrival, minutes)` prices a tariff batch in one SQL
statement. It preserves input order and duplicate IDs; an empty batch returns
`[]`. An unknown tariff or invalid duration fails rather than substituting a
default tariff.

`quote_carparks` accepts vehicle category `C` or `M` and returns one record per
input ID, including duplicates, in input order:

```text
{carpark_id, vehicle_category, rate_id, status, cost}
```

Status is `ok`, `missing_carpark` or `missing_assignment`. Missing records have
no cost. Incomplete relational pricing raises an error; it is not interpreted as a free or
unassigned car park. An existing tariff with uncovered minutes has an unknown
amount within its cost response. Keep those cases distinct.

The implemented integration preserves existing duration/arrival validation, eligibility,
vehicle selection, inactive-car-park filtering, unknown-price handling, cost
breakdowns, cap fields, verification metadata and public response shapes.
`/api/carparks/{id}/cost` and `/api/search` use `LiveStore.costs`, with one SQL
pricing statement per nonempty search. Demo mode keeps synthetic Python pricing.
Unavailable or incomplete pricing fails the request without fallback. Automated
route/store tests cover dispatch, batching and failure handling; opt-in PostgreSQL
route tests are included. Live-data parity and latency were checked on 9 November;
current isolated tariff and browser results are recorded separately.

## Tariff writer and serializer

Use `app.tariff_pricing.write_tariff(conn, id, category, rules)` inside the caller's
transaction. It locks the parent, validates the unchanged API object and writes
metadata and pricing together. `insert_only=True` preserves customised existing
tariffs during seeds/imports. `load_tariff(conn, id, lock=True)` takes the parent
lock, then reads the assembled object in a fresh statement. Revision comparison
and audit insertion remain in that same transaction.

SQL readers use `tariff_rules(id)` to reconstruct API JSON. Do not query the removed
`rate_schedule.rules` or `carpark.rate_id` columns. For assignments, join
`carpark_tariff` on both park ID and vehicle category. The composite foreign key
blocks category mismatches. Missing assignments remain absent; migration does not
substitute `standard` for null car links.

`rate_schedule.metadata` stores annotations and internal formatting/presence hints,
not prices. Do not use `_wire_format` as an application metadata key. New pricing
schemes require a separate explicit schema change; silently extending API JSON
cannot create a second source of pricing truth.

## Local upgrade smoke checks

Follow [the rollout procedure](SCHEMA.md#existing-database-rollout) with API and
ingestion stopped and a verified restored backup. Inspect and preview first;
`apply` does not convert previous storage. Startup only checks readiness.

After `migrate` and a ready `check`, run a temporary API with the rebuilt image
while scheduled ingestion remains stopped. Verify:

1. Existing account sign-in, saved locations/plans and favourites still work.
2. Car and motorcycle searches and detail quotes agree with saved pre-upgrade
   examples, including one imported tariff and one custom tariff.
3. A car-park metadata edit preserves its imported or absent car assignment.
4. An administrator tariff edit increments revision and records its audit event;
   a stale revision is rejected. Existing audit snapshots remain unchanged.
5. The inspection remains ready and preserved table/observation counts agree.

Then restart the regular API and ingestor. If PostgreSQL committed but MongoDB
setup failed, fix that reported failure and rerun; the migration ledger is retained.
Rollback requires the verified backup plus its matching old application version.
There is no reverse migration, archive rebuild or retention change in this release.

## Capacity and setup

Current SQL capacity is populated by ingestion/reference imports. Forecasts still
use historical observation totals; the capacity table does not change forecast
semantics. If older data needs reconciliation, preview
`python -m app.capacities reconcile` and then explicitly add `--apply`. Unknown
source codes remain null until a verified official reference import supplies
them.

Run the [migration procedure](SCHEMA.md#existing-database-rollout) on an existing database
after pulling and rebuilding both images. Schema readiness
does not establish data coverage or completed API/UI integration. Use the
[verification record](SCHEMA_VERIFICATION.md) for actual test evidence.
