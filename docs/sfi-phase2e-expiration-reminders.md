# Phase 2E: expiration tracking and reminder planning

This branch starts from merged Phase 2D (`18657eb`, Backend PR #57). Phases 2A–2D remain intact. This is an explicitly enabled local-development workspace, not a production rollout. **Live email delivery is unconditionally disabled.** There is no SMTP/HTTP mail provider, delivery endpoint, daemon, cron installation, invitation, or manufacturer contact operation.

## Date interpretation

`expiration_tracking.py` projects the existing manufacturer report/test/product graph. Reports appear once, with all associated products and separate test expiration dates. Separate dates on one report remain separate schedule anchors; equal dates and shared products do not duplicate plans. Source-stated associations remain source-stated and do not establish certification or complete testing.

Date states distinguish upcoming (within two calendar months), today, elapsed, missing, and requiring confirmation. Lifecycle separately distinguishes archived and superseded reports. Eligibility requires a confirmed test date, active report/manufacturer, and a verified, opted-in approved account. Parsed source dates alone are not confirmation. Missing dates have no invented schedule. Explicit supersession persists when the replacement is archived; correcting that relationship requires a deliberate staff record edit. Archiving a replacement never silently resurrects an older report's reminders.

The singleton policy uses an IANA timezone, defaulting to the existing `America/Los_Angeles`. All current-date calculations use the actual instant in that timezone, including legacy manufacturer projections. No API accepts a simulated `as_of` date. Manufacturer report dates remain separate from racer recertification, certification validity, test results, program participation, required coverage and renewal requirements.

Existing product-context reminder previews use the same calendar helper and configured policy, including disabled intervals; they do not retain an independent fixed schedule.

## Additive persistence

Five additive tables reuse the existing SQLAlchemy metadata and account/manufacturer/report foreign keys:

- `sfi_reminder_policy`: one versioned configuration, timezone, provisional intervals, English/Spanish templates and staff-confirmed next-step wording.
- `sfi_notification_preferences`: opt-in and revision for an account within its approved manufacturer.
- `sfi_notification_recipients`: staff verification of the exact approved business email and access revision; never an imported address.
- `sfi_notifications`: unique identity, report/date/recipient/interval, local scheduled date, immutable planning snapshot, state, cancellation reason and optional delivery receipt/time.
- `sfi_notification_events`: append-only application events for plans, cancellation, policy/recipient/preference changes and explicit scheduler reviews. No update/delete API is exposed.

The initial intervals are **provisional**: two calendar months before, fourteen days before, and the expiration day. Month arithmetic clamps to month end, including leap years. Staff can configure one to eight intervals (0–24 months or 0–730 days), disable individual intervals and edit bilingual templates. Exact duplicate intervals are rejected; different intervals that land on the same date are coalesced for each report expiration and recipient. Template fields are allowlisted; subject headers cannot contain injected newlines. No contact address or mandatory renewal instruction is invented.

Unique plan identities include the source/date/associated-product revisions, verified recipient/access/preference state, interval and policy revision. Repeated runs preserve existing identities. Changed inputs cancel obsolete pending plans and retain their history; manual cancellations remain tombstones. Returning eligibility can reactivate an automatically cancelled plan, retaining its cancellation and restoration events. Delivered history is never overwritten. Template wording and intended recipients are retained in each planning snapshot.

The existing transaction helper acquires the policy row lock before business locks, then reconciles plans before committing. SQLite uses `BEGIN IMMEDIATE`; MySQL uses the singleton `FOR UPDATE` lock and database uniqueness constraints. Existing administrative, importer and access mutations share this boundary. A notification/audit error rolls back the business edit/import too. Consent changes reread current approval and archive status inside the write transaction.

## Preparation and repeatable scheduling

Use the existing Python environment with the declared dependencies. Paths below are private placeholders, not repository paths:

```sh
PYTHON_DOTENV_DISABLED=1 SFI_DATABASE_URI=sqlite:// python scripts/prepare_expiration_reminders.py \
  --source PRIVATE_PHASE2D_DIRECTORY --directory NEW_PRIVATE_PHASE2E_DIRECTORY

python scripts/migrate_expiration_reminders.py --database PRIVATE_PREPARED_DATABASE

python scripts/schedule_expiration_reminders.py \
  --database PRIVATE_PREPARED_DATABASE --configuration PRIVATE_CONFIGURATION
```

Preparation copies the approved SQLite database through the backup API and preserves original uploads and identity configuration privately. Legacy plaintext staff credential sidecars are not propagated. A verified private backup precedes additive DDL. All original table fingerprints and source bytes are compared, with integrity/FK checks. Migration is repeatable; only new policy defaults are initialized. Existing business records/accounts are never seeded or rewritten. MySQL upgrade is explicit and tested in a disposable local QA schema; its DDL is not transactional. There is no destructive downgrade.

Startup checks explicit `expiration_reminders_enabled: true`, existing record-management/account/import enablement, local runtime and schema availability. Startup performs no DDL or scheduling. Scheduling is an explicit repeatable command and also reconciles inside existing writes. It has no delivery option and installs no background service. The operational cadence and any catch-up/retry policy require SFI confirmation.

## API

All routes below are under `/api/sfi/private/expirations`, inherit localhost/production gates, authenticate every request, and return private/no-store responses. Searches use POST bodies, not confidential query strings. Writes require the existing trusted Origin and XMLHttpRequest header.

| Route | Authorization / purpose |
| --- | --- |
| GET root; POST `/search` | Allowlisted SFI administrator: deduplicated reports, summary and manufacturer/program/query/status/date-range filters; 50-report pages |
| GET/PUT `/policy` | Staff: optimistic policy revision, validated intervals/templates/timezone and required reason |
| POST `/schedule` | Staff: explicit planning review; never sends |
| GET `/recipients`; PUT `/recipients/<user>` | Staff: approved account roster and exact business-email/access-revision verification |
| POST `/notifications/search` | Staff: state/manufacturer/query filters, 50-plan pages |
| POST `/notifications/<id>/cancel` | Staff: reasoned cancellation of eligible pending/failed plans |
| GET `/notifications/<id>/history`; POST `/notifications/<id>/preview` | Staff: preserved events and escaped plain-text EN/ES message preview |
| POST `/history` | Staff: paged global planning/policy/recipient/preference history |
| GET `/portal` | Currently approved manufacturer: only its own organization's reports and its own intended notifications; no other recipients, internal source evidence or global history |
| PATCH `/portal/preferences` | Currently approved account: only `{enabled, revision}` for its own association; no editable organization or recipient identifier |

States are pending review, scheduled, delivery disabled, cancelled, delivered and failed. Phase 2E generates pending-review or delivery-disabled plans; it does not claim messages were sent. The database requires both a receipt and delivery time for `delivered`.

`notification_delivery.py` defines a provider-neutral plain-text message/receipt protocol. Runtime `DeliveryDisabled` always refuses sending. The only dispatcher accepts the exact in-memory test transport, explicit isolated-test session flags, the scheduler lock and a disposable database. It cannot be selected through runtime configuration or HTTP. Its receipts explicitly say `isolated-test`; no network calls or physical email deliveries occur.

## Verification and confidentiality

Synthetic fixtures/disposable databases exclusively cover calendar ends/leap years, IANA timezone boundaries, current dates, missing/unconfirmed dates, shared reports, date changes, archive/supersession, persistent scheduling, duplicates, concurrent locks, optimistic conflicts, recipient verification, opt-in, revocation, rollback, template safety and isolated transport success/failure. SQLite and opt-in MySQL migration/persistence/constraints are tested. A legacy revocation test pins only its session-signing clock to prevent host clock synchronization from masquerading as an authorization failure.

The final handoff provides exact complete regression counts, current commit hashes and private preservation/audit receipts. Existing 111 canonical specifications, 70 approved PDF actions and 41 unavailable documents are preserved and rechecked through the real API. No confidential database, document, credential, backup, screenshot or real record is committed. Private original sources and all pre-existing table fingerprints remain unchanged. Live Import History stays empty; actual notification delivery stays off.

## Jennifer / SFI confirmation needed before any later delivery phase

1. Confirm the SFI timezone and whether expiration day remains current through its local end.
2. Confirm the two-month, fourteen-day and expiration-day intervals; delivery time, weekends/holidays and schedule cadence.
3. Confirm whether any report categories require different handling; no renewal requirement is inferred.
4. Verify recipients and whether every opted-in approved account or one organizational contact should receive notices; define address re-verification and consent policy.
5. Approve both templates and exact next-step/contact information, including applicable program wording.
6. Decide late imports/corrected dates, overdue catch-up, failed delivery retries, manual cancellation reopening, retention, and policy-change behavior.
7. Approve the external provider, credentials, sender identity and production rollout separately. Phase 2E cannot enable them.
