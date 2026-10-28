# Baseline implementation plan — completed

1. [x] Define the carpark, operator, vehicle category and rate schedule relational model, plus timestamped MongoDB readings keyed by carpark number and lot type.
2. [x] Implement destination lookup, radius filtering, latest availability, configurable cost estimation, historical weekday/hour averages and weighted ranking.
3. [x] Build a responsive browser interface with meaningful empty/error states, data freshness and estimate provenance.
4. [x] Provide official HDB reference import, coordinate conversion and idempotent availability polling, with backoff on upstream errors.
5. [x] Package a zero-configuration synthetic demo and a PostgreSQL/MongoDB Docker deployment.
6. [x] Validate calculations, ingestion, API responses and browser interactions; document setup and boundaries.

## Baseline scope
Car lots only. Search known destination presets, imported addresses/carpark IDs or explicit Singapore coordinates. Distances are straight-line, not walking routes. Forecasts use observed weekday/hour availability fractions, with fresh latest-reading fallback. Configured tariff schedules support central peak windows, overnight caps and Sunday daytime exemptions. Public-holiday calendars and carpark-specific verified tariffs must be configured before relying on live cost estimates.

## Later work
FR-14 tariff draft protection is implemented with dirty-state feedback, explicit
discard, confirmation before replacement, archive/assignment guards and late
detail-response invalidation. Failed saves retain drafts. No API or schema change
is needed; visual browser and native leave-warning verification remain pending.

FR-15 administrative job history is implemented for CLI backfills, local or
downloaded reference imports, and standalone summary rebuilds. Separate MongoDB
metadata and a latest-25 monitoring table show stages, recorded counts and
success/failure/skipped-file outcomes without replacing live collector state.
Real database and visual browser verification remain pending. Job controls remain
deferred; metadata is best effort and starts at rollout.

FR-15 recent live-attempt history is implemented with best-effort running/terminal
MongoDB metadata and a read-only latest-25 table in monitoring. It includes known
row counts, duration and sanitized failure stages, with independent failure
reporting and existing administrator access controls. No SQL migration or extra
indexes are required. Real MongoDB and visual browser verification remain pending;
history starts at rollout and may have gaps after metadata-write failures.

Destination search now distinguishes shared-address car parks using ID-valued,
address-plus-ID suggestions. Exact IDs take precedence over address matches;
ambiguous typed addresses require a specific ID. Partial-ID lookup, deterministic
suggestion ordering, stale-response protection and actionable lookup states are
implemented. Saved-coordinate reuse remains intact. External geocoding remains
deferred, and real database/visual browser checks remain pending.

Forecast backtesting has a read-only rolling-origin evaluator for preserved
MongoDB history and bounded JSONL exports. It clips raw training before issue
time, reports coverage and grouped errors, and compares fresh-reading persistence
on paired cases. Real-dataset execution remains pending; sensor timestamps cannot
reconstruct historical ingestion arrival times. See `BACKTESTING.md` for usage.

Ranking explanations are implemented with per-factor weights/contributions,
relative cost/distance scales, missing-availability context and deterministic
tie-breaks. Existing scores and ordering are preserved. This increment needs no
schema setup; visual browser and real database verification remain pending.

Arrival-forecast explanations are implemented: historical, recent-reading fallback
and unavailable states show sample support, Singapore arrival/hour context,
history boundaries, capacity freshness and synthetic-data warnings. The context
reuses existing batched reads and introduces no migration. Accuracy backtesting,
real database execution and visual browser verification remain separate work.

FR-14 tariff management is implemented for existing live-mode administrator
accounts: create/view/edit, archive/restore, verification details and car-park
assignment. Real PostgreSQL and browser verification remain pending in this
environment. FR-10 saved-location CRUD and parking-search reuse are implemented
for signed-in live users, including known-destination coordinate lookup, saved-name
filtering, sorting and ten-record pagination. Additive table setup and live
verification remain pending.
FR-12 has a central administrator workspace with direct sign-in/out, setup-aware
module links, periodic/return-time access validation and private admin API cache
controls. No role-grant or setup automation is introduced; live database/browser
verification remains pending.
FR-13 car-park CRUD is integrated with the administrator UI, including protected
reference edits, active tariff selection, deactivation/reactivation and public
search filtering. Import protection can be explicitly enabled/released with
version checks and transactional audit events; protection filters and unsaved-edit
guards support the workflow. Additive metadata setup and live database/browser verification
remain pending. FR-11 saved-plan CRUD and review/re-run integration are implemented,
including name/destination and arrival-status filters, name/arrival sorting,
pagination and explicit duplicate-as-new drafts,
pending additive plan-table setup and live verification. FR-15's read-only ingestion
monitoring dashboard is implemented, with database checks, estimated history
counts and durable live-collector checkpoints. Live database/browser verification
remains pending. FR-16 administrator event history is implemented with transactional
car-park/tariff snapshots, admin-only filters/pagination and append-only database
guards; additive audit-table setup and live verification remain pending.
Start/cancel/restart job controls remain proposed scope.

Authenticated OneMap geocoding; pedestrian route distances; curated official carpark-specific rates and public-holiday calendars; real-dataset forecast backtesting and optional TinyTimeMixer. FR-09 account CRUD includes registration, sign-in, profile viewing/editing, sign-out and password-confirmed self-service deletion, with session revocation and cascading saved-data removal. Database rollout and live verification remain pending. No neural model dependency in this baseline.
