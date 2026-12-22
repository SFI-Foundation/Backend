# Private certification deadlines and reminder review — Backend #67

Engineering contract for [Frontend #74](https://github.com/SFI-Foundation/Frontend/issues/74).
Official data, policy, wording and activation remain subject to
[Backend #71](https://github.com/SFI-Foundation/Backend/issues/71).
Directory onboarding and customer migration remain under
[Backend #69](https://github.com/SFI-Foundation/Backend/issues/69).

## Scope and existing infrastructure

This extends `expiration_tracking.py`, `api/sfi_expiration.py`, the manufacturer
portal, private record management, account approval, consent and verification,
`Notification`/`NotificationEvent`, and the existing serialized import/edit
transaction. There is one reminder planner and one audit ledger. Racer UserGear
recertification is a separate existing domain and is unaffected.

Reports continue to belong to a manufacturer; tests attach to reports and
source-stated product associations attach to products in specification
enrollments. Existing products retain their materials, variations and
classifications. Existing import adapters retain extracted strings, documents,
source-row coordinates and source hashes. Manufacturer directory publication,
uploaded documents and passed test outcomes never imply certification approval.

No new database columns or tables are required. Explicit staff-verified source
facts are stored additively in `RecordState.details.certification` on reports,
with the existing `RecordAudit` before/after images, actor, revision, reason and
source references. Ordinary edits/imports preserve this metadata. Existing
`supersedes_id` links provide same-manufacturer, cycle-checked renewal chains.
Archiving a replacement does not silently reinstate a superseded certification.

## Source deadline contract

Staff may `PATCH /api/sfi/private/records/reports/{id}/certification` using the
existing record edit envelope:

```json
{
  "revision": 0,
  "impact": "opaque impact from the current report detail",
  "affected_products": [1, 2],
  "reason": "Fictional staff verification for QA",
  "values": {
    "status": "unverified",
    "lifecycle": "active",
    "basis": "Fictional source QA-1; staff interpretation",
    "deadlines": [
      {"kind": "testing", "date": null, "verification": "missing", "source": ""},
      {"kind": "retesting", "date": "2028-08-31", "verification": "confirmed", "source": "Fictional source QA-1"},
      {"kind": "certification_expiration", "date": "2028-09-30", "verification": "unverified", "source": "Fictional source QA-2"}
    ]
  }
}
```

`status`: `unverified|pending|approved|expired|renewed`. Only staff explicitly
asserts it; no calculation updates it. `lifecycle`: `active|held|removed`.
`deadlines` permits zero to three entries, unique by kind. Dates are strict valid
ISO calendar dates or null. Null must be `missing`; confirmed dates require a
source. Invalid input returns 422 without changes. Invalid legacy source dates
remain reviewable and cannot generate an invalid calendar schedule. Neither raw
test dates nor original document extraction are replaced by this endpoint.

The response is the existing report detail shape, including `revision`, `impact`,
`affected_products`, `details`, `source_refs`, and `original_source_rows`. The
staff-only record history endpoint retains provenance and approval evidence.
These details are never included in public directory/search responses or the
manufacturer projection.

## Arithmetic and provisional policy

`six-months` = subtract **six calendar months**, clamping to the last valid day
of the destination month. `ninety-days` = subtract **90 calendar days**. For a
source deadline of 2028-08-31, the respective preview dates are 2028-02-29 and
2028-06-02. Six months is not treated as 180 days. Underflow outside Python's
calendar range produces no invented schedule.

Both proposed intervals default to `enabled:false`. Existing two-month,
two-week and expiration-day interval configuration is preserved for compatibility.
Their existing use is also private preview planning only. Existing stored
policies are not rewritten on startup or migration; staff can add the two
proposed interval definitions through the existing revision-checked policy API.
The enabled flag means **include in private previews**, never business-policy
approval, production planning or delivery activation. There is no API field to
approve policy or activate live dispatch. Unsupported activation fields fail
validation. All responses identify `policy_approved:false`,
`planning_mode:"private_preview_only"` where applicable, and `live_delivery:false`.

The complete policy `configuration` shape is:

```text
{
  timezone: IANA-name,
  intervals: [{id:string, unit:"months"|"days", amount:integer, enabled:boolean}],
  templates: {en:{subject:string,body:string}, es:{subject:string,body:string}},
  next_steps: {en:string, es:string}
}
```

For an existing policy, append these definitions with `enabled:false` before
staff explicitly selects them for private preview generation:

```json
[
  {"id":"six-months","unit":"months","amount":6,"enabled":false},
  {"id":"ninety-days","unit":"days","amount":90,"enabled":false}
]
```

Provide one to eight intervals. Identifiers match `[a-z][a-z0-9-]{0,39}` and are
unique; duplicate unit/amount meanings are rejected, including two zero offsets.
Amounts are 0–24 for months or 0–730 for days. Subjects are nonempty, at most 200
characters and cannot contain CR/LF; bodies are nonempty and at most 5000
characters. Both languages are required. Contact/next-step strings are at most
1000 characters. Supported template placeholders are `manufacturer`,
`specification`, `report`, `products`, `expiration`, `time_remaining`, and
`next_steps`; attribute access, conversions and format specifications are
rejected. Render draft text as text, not client-interpreted HTML. The unconditional
draft label and pending-contact notice cannot be removed by changing a template.

`local_today(configuration, reference)` accepts an explicit calendar date or a
timezone-aware instant. An instant is converted using the configured IANA
timezone (default `America/Los_Angeles`); naive instants are rejected. API users
cannot spoof the clock. Tests pass deterministic dates directly to the engine.
Source dates remain dates in that policy timezone; there is no assumed midnight
UTC conversion. Calculated `scheduled_date` never overwrites `expiration_date`
or a source deadline.

Source deadline states use the existing vocabulary:

| State | Meaning |
| --- | --- |
| `missing` | No source date |
| `needs_review` | Present but invalid or unverified date |
| `elapsed` | Verified date before the reference date (overdue) |
| `today` | Verified date equals the reference date |
| `upcoming` | Explicit source deadline is after the reference date |
| `future` | Legacy report expiration beyond the existing two-month dashboard horizon |

The legacy test expiration dashboard retains its existing two-month upcoming
horizon. The new explicit testing/retesting/certification dates expose all future
dates as `upcoming`; use start/end filters to select a UI horizon. This is a
presentation convention, not an SFI compliance determination.

Archived/superseded reports, renewed certification facts, manufacturer holds,
directory `on-hold`/`suspended`/`removed`, and explicit held/removed source facts
produce no eligible reminders. Archived products, inactive enrollments and
held/removed specification associations are excluded from the applicable product
projection. Missing dates do not generate notices. Unverified but valid dates
can produce blocked previews for staff review. No manufacturer, product or
certification status is changed by deadline arithmetic.

## Authorization and request conventions

All routes remain opt-in local development routes registered by
`scripts/manufacturer_local.py`, not production `main.py`. Existing account,
import and record-management prerequisites remain required. No startup migration
is added. Staff authorization requires both the existing administrator check and
the configured SFI staff allowlist. Manufacturer access is rechecked in the
database on every request and requires an approved organization association.
An onboarding answer, browser role or directory approval is insufficient.

Use the existing authenticated session/JWT contract. Mutations and private POST
searches require `Origin: http://localhost:4500` (or its allowed loopback variant)
and `X-Requested-With: XMLHttpRequest`. Private filters go in JSON bodies, never
URLs. Unexpected fields are rejected. Responses have `Cache-Control: no-store,
private`, no-cache and no-referrer headers. Clients must not persist private
responses in build artifacts, service worker caches, analytics or public files.

Errors have `message` and `code` where applicable. 401 = sign in; 403 = insufficient
staff/organization permission or invalid origin; 404 = unavailable/private feature
or unavailable record; 400 = request field/filter error; 422 = source/policy/reason
validation error; 409 = changed record/review or unmet consent/date prerequisite.
SQL failures use fixed messages and roll back without exposing SQL or parameters.
After 409, fetch fresh detail/preview and show it for review before retrying.

## Existing and extended API surface

All reminder paths below are relative to `/api/sfi/private/expirations`.

| Method/path | Permission | JSON request / result |
| --- | --- | --- |
| GET empty path | Staff | First page of records and deadline summary |
| POST `/search` | Staff | Optional `manufacturer_id,program,query,start,end,status,offset` |
| GET `/portal` | Approved manufacturer | Organization-only records, own recipient previews and own consent |
| POST `/portal/search` | Approved manufacturer | Same record filters; foreign manufacturer identifier returns 404 |
| PATCH `/portal/preferences` | Approved manufacturer | `{enabled:boolean,revision:integer}`; response `{saved,live_delivery:false}` |
| GET `/policy` | Staff | `{revision,configuration,planning_mode,policy_approved:false,policy_provisional:true,live_delivery:false}` |
| PUT `/policy` | Staff | `{revision,configuration,reason}`; revision conflict is 409 |
| POST `/schedule` | Staff | `{reason}`; reconcile private previews once, no scheduler enabled |
| GET `/recipients` | Staff | Existing approved account identities and verification/consent revisions |
| PUT `/recipients/{user_id}` | Staff | `{revision,access_revision,email,enabled,reason}`; must match current approved business identity |
| POST `/notifications/search` | Staff | Required `state,manufacturer_id,query,offset`; optional `program,start,end,review_status` |
| POST `/notifications/{id}/preview` | Staff | `{language:"en"|"es"}`; rendered draft plus current notice/review metadata |
| POST `/notifications/{id}/decision` | Staff | `{identity,review_revision,action:"approve"|"reject",reason,override:boolean}` |
| POST `/notifications/{id}/cancel` | Staff | `{reason}`; active or failed previews only |
| GET `/notifications/{id}/history` | Staff | `{items:[event]}` in ascending event order |
| POST `/history` | Staff | `{manufacturer_id:integer|null,offset:integer}`; authorized audit history, 25/page |

Search fields default to empty strings/offset zero except the four required
notification fields. `manufacturer_id:null` means all authorized manufacturers
for staff. `start/end` filter the **source deadline**, inclusive, as YYYY-MM-DD;
they do not filter the calculated notification date. `program` matches an exact
specification string. Record `status` accepts the state vocabulary above and
`archived|superseded|held|removed`. `query` is a bounded text filter. Offset is a
nonnegative integer up to 100000. Record and notification pages contain at most
50 entries. Notification `state` accepts the pre-existing storage states
`pending_review|scheduled|delivery_disabled|cancelled|delivered|failed` or empty.
Review filter accepts `unreviewed|approved|rejected|cancelled|stale` or empty.

Record-search response:

```text
{
  as_of: ISO-date, timezone: IANA-name,
  summary: {upcoming,today,elapsed,needs_review,missing}: integer counts of reports,
  total, offset, limit: 50,
  reports: [{id, manufacturer_id, manufacturer, number, lifecycle, status,
    revision, manufacturer_revision,
    products:[{id,name,specification,revision,enrollment_revision,association_revision}],
    specifications:[string],
    certification:{status,lifecycle,deadlines:[{kind,date,verification,status}]},
    dates:[{id:integer|string,description,test_type,expiration:ISO-date|null,
      confirmed:boolean,status,products:[product],revision,deadline_kind?:string}]}],
  manufacturers:[{id,name}], programs:[string],
  live_delivery:false, policy_provisional:true, policy_approved:false,
  planning_mode:"private_preview_only"
}
```

The portal adds `preference:{enabled,revision}`, `intervals:[interval]` and
`notifications:[notice]` limited to the current user's own recipient identity
(latest 100). Its manufacturer and program options are organization-scoped.
It never exposes staff source basis, other recipients, receipts or audit notes.
Existing `/api/sfi/private/manufacturer-portal` record/product/report APIs remain
the routes for the current manufacturer's original testing-record projections.

Notification search returns `{items:[notice],total,offset,live_delivery:false}`.
Notice schema:

```text
{id,identity,report_id,report,manufacturer_id,manufacturer,products:[string],
 specification:string,expiration:ISO-date,scheduled_date:ISO-date,interval:string,
 deadline_kind:"report_expiration"|"testing"|"retesting"|"certification_expiration",
 state,reason,timezone,delivered_at:ISO-datetime|null,
 stale:boolean,review_status,preview_only:true,policy_approved:false,live_delivery:false,
 recipient_id:integer|null,recipient:string|null,receipt:string|null,review_revision:integer}
```

`recipient_id/recipient/receipt/review_revision` are staff-only. Preview adds
`subject` and `body`. Audit events expose `{id,action,at,actor_id,reason,before,after}`;
global history also includes `notification_id` and `total/offset`. Times retain the
existing database audit timestamp convention. `identity` is an opaque immutable
snapshot hash, not a recipient address or a source identifier.

## Staff review and stale approval handling

Generate previews explicitly or through existing staff edits/imports, which
reconcile inside the same transaction. Resolve source and recipient verification,
then obtain explicit account opt-in. Fetch a preview; submit its `identity` and
`review_revision` to `/decision`. Approval changes the pre-existing storage state
to `scheduled` and the projected review state to `approved`; it only approves that
private draft. Rejection stores `cancelled` with `staff_rejected`. Cancellation
stores `staff_cancelled`. Manual cancellation and rejection remain tombstones and
are not recreated by repeated generation.

An explicit reason is required for every decision. An override can acknowledge
an unverified valid source date but cannot bypass missing recipient verification,
consent, absent/invalid dates, hold/removal/archive/supersession, stale source
facts or disabled intervals. The override choice and reason are retained in the
immutable notification events, without changing source facts or policy approval.

Each candidate identity includes manufacturer/report, deadline kind/value and
revision, interval definition, recipient/access/consent/verification revisions,
related product/enrollment/association revisions and policy/template revision.
Two interval definitions that happen to fall on the same day remain separate
intentional reminders. A database unique identity constraint and the existing
policy singleton lock serialize concurrent generation/review; SQLite uses
`BEGIN IMMEDIATE`, MySQL uses `SELECT ... FOR UPDATE` before business locks.
Failed history writes roll back the business change and plan together.

Normal edits cancel stale active plans atomically. Read-only preview/list/portal
responses recompute current identities without writing: a changed source written
outside the shared workflow is immediately presented as `stale`, never silently
approved. A later write reconciles its cancellation. Restored eligibility creates
or restores an **unreviewed** preview; it does not restore staff approval.
Delivered capture receipts remain immutable history. Policy revision changes
intentionally require new review, including wording/timezone changes.

Templates retain the existing validated placeholder allowlist and English/Spanish
configuration. Every rendered preview carries an unconditional UNAPPROVED DRAFT
label, proposed interval and deadline kind, plus a placeholder for SFI contact
instructions. Jennifer and Chris must approve final wording under #71. Rendering
does not send anything. No SMTP/HTTP transport, production sender, live dispatch
endpoint or automatic scheduler is added. `DeliveryDisabled` remains inert.
The isolated in-memory capture sink additionally requires explicit staff review,
due date, current eligibility/consent, the transaction lock, an explicit test-only
session flag and a disposable database. It never opens a network connection.

## Migration, backup and rollback

There is **no #67 schema migration**: new facts fit existing JSON metadata, review
decisions fit existing notification states, and audit events use existing tables.
No existing data/policy backfill runs. Fresh QA uses existing migrations. A
previously prepared database must still have the existing account/import/record/
expiration schema. Startup checks existing prerequisites; it does not alter them.

Merged #66/#70 requires five directory columns on `sfi_manufacturers`
(`directory_id`, `directory_status`, `directory_visible`, `directory_profile`,
`directory_provenance`) and two on `sfi_manufacturer_enrollments`
(`directory_status`, `directory_visible`). The original primary database lacks
these columns. Do not run this branch against it, silently apply #66, migrate on
startup, or replace it with a QA database. Keep the compatible primary runtime on
8605 until separately authorized under #69/#71.

Before any future authorized customer migration, stop writers, inventory the
schema, back up the database and protected files, and rehearse existing
`scripts/migrate_manufacturer_directory.py` (plus existing prerequisite migrations
where absent) on a protected copy. SQLite uses its online backup API with a
read-only source; verify `PRAGMA foreign_key_check`, row preservation, original
source strings and repeated migration. MySQL 8.4 uses the existing explicit
operator command with a verified backup and `--mysql-backup-confirmed`; DDL
auto-commits, so interruption recovery is forward repeat or backup restore, not
transaction rollback of DDL. Existing MySQL full-value index repair is still a
separately selected operation. Do not silently add unrelated repairs.

Rollback #67 source/config with writers stopped; retain metadata/events and
existing tables. Do not delete approval history or source facts. Before any
future legacy planner is re-enabled, review the stricter new staff approval
requirement and keep delivery disabled. For customer schema rollback, restore a
verified backup with writers stopped and the compatible source/config; do not
drop additive columns from a live database. Reconcile changes since the backup
before reopening writes. No rollback is authorized against the original here.

## Synthetic verification

Run the existing full discovery suite before and after changes, with
`PYTHON_DOTENV_DISABLED=1 SFI_DATABASE_URI=sqlite://`, from the repository root.
Do not load customer configuration or launch production `main.py` for testing.
`tests/test_certification_reminders.py` reuses isolated fictional manufacturer,
test, account and import fixtures, deterministic date arithmetic, and `/tmp`
SQLite storage. Existing migration tests use separately disposable protected QA
subdirectories; nothing is seeded into the original customer database.

For MySQL, use a dedicated loopback QA server and distinct **empty** schemas for
all six variables documented in `sfi-manufacturer-directory.md`, plus
`SFI_CERTIFICATION_QA_MYSQL_URI` with prefix `sfi_phase1_qa_certification`.
Run `python -m unittest discover -s tests -v` **once in one process with all seven
variables set**. The new MySQL case creates a full private graph, repeats existing
migrations, verifies source preservation/rollback, and exercises concurrent
planner locking and unique identities. Do not reuse populated QA schemas between
complete runs; several existing cases intentionally own their schema lifecycle.

New tests cover leap/year/month-end arithmetic, explicit timezone reference
instants, missing/invalid/unverified dates, policy default-off behavior, source
provenance, review/rejection/cancellation/override, opt-out and missing consent,
stale approvals from ordinary and external writes, holds/removal/archive/renewal,
manufacturer isolation, staff guards, private/public projection boundaries,
concurrent planning/review, capture-only delivery, and additive migration backup
preservation. The existing notification capture tests now explicitly approve
drafts before asserting delivery into the isolated sink; their original receipt,
idempotency, due-date and failure-history assertions remain.

## Frontend implementation sequence and outstanding SFI decisions

Frontend #74 should load `/portal` only after approved manufacturer access and
use staff routes only for authorized staff. Render missing/review/held/stale
states explicitly; translate `elapsed` to an overdue label without implying
noncompliance. Show source deadline separately from proposed notice date. Label
all wording and approval controls as private draft review. On source or policy
changes reload previews, and on any 409 discard the old review form. Do not add a
send button or client-side delivery activation. Upload permission decisions
remain tentative; current staff record/import workflows remain in place.

Pending #71: authoritative records and source formats; meaning of six-month and
90-day intervals; timezone and due/overdue rules; renewal/hold/removed behavior;
recipient selection, consent, repeat notices and override policy; review process;
Jennifer/Chris-approved wording and contact instructions; customer acceptance;
separately authorized customer migration, production rollout and real delivery.
Passing engineering tests does not resolve those approvals.
