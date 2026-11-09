# Schema integration hand-off

This release delivers database structures, storage helpers, import integration
and SQL pricing. Live cost/search routes now use the managed SQL adapter through
`LiveStore.costs`; favourites routes/UI remain unfinished. The tariff JSON remains
authoritative during the bridge.

## Favourites: API and frontend owner

Use `app.favourites` with the authenticated session's user ID:

| Helper | Result and behaviour |
|---|---|
| `list_favourites(connect, user_id)` | Membership records containing `carpark_id` and `created_at`, newest first with a car-park ID tie-break. |
| `add_favourite(connect, user_id, carpark_id)` | Existing or newly created membership. Repeated additions do not create duplicates or reset creation time. |
| `remove_favourite(connect, user_id, carpark_id)` | Boolean indicating whether a membership was removed. Repeated removal is harmless. |
| `is_favourite(connect, user_id, carpark_id)` | Boolean membership check scoped to the supplied owner. |

The storage layer raises `FavouriteError` when the account/car park no longer
exists or a concurrent removal prevents returning the added membership. The API
owner must map errors consistently, derive ownership from the session rather
than request JSON, and apply the existing CSRF/origin protections to writes.
Private responses should use the existing no-store policy. No endpoint names or
HTTP payloads are introduced by this release.

Deactivation retains membership; actual car-park/user deletion cascades. The UI
must label unavailable/deactivated saved car parks rather than promising they are
searchable. Saved locations and saved plans remain independent of favourites.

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
no cost. A broken projection raises an error; it is not interpreted as a free or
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
browser verification is pending.

## Later tariff storage migration

Do not independently edit `tariff_pricing`, `tariff_band` or
`tariff_band_price`. Write `rate_schedule.rules` through the existing protected
admin/import paths; the database trigger synchronises the projection in the same
transaction. This release keeps car assignments in `carpark.rate_id` and
motorcycle assignments in `carpark_tariff`.

A later coordinated migration must make relational pricing authoritative, update
every reader/writer, retire the JSON-to-relational synchronisation path and unify
vehicle assignment storage. Until then, describe the database as a relational
pricing bridge rather than completed normalisation.

## Capacity and setup

Current SQL capacity is populated by ingestion/reference imports. Forecasts still
use historical observation totals; the capacity table does not change forecast
semantics. If older data needs reconciliation, preview
`python -m app.capacities reconcile` and then explicitly add `--apply`. Unknown
source codes remain null until a verified official reference import supplies
them.

Each group member must run the [local migration procedure](SCHEMA.md#existing-database-rollout)
on their own database after pulling and rebuilding both images. Schema readiness
does not establish data coverage or completed API/UI integration. Use the
[verification record](SCHEMA_VERIFICATION.md) for actual test evidence.
