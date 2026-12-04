# Phase 2D: administrative records and audit history

Both isolated branches are `phase2/administrative-record-management`, based on
merged Phase 2C: backend main `72eda13`, frontend main `7a13b9a47`. Phase 2A
canonical records, Phase 2B staged imports and Phase 2C staff/manufacturer access
remain authoritative. This implementation is local only. It sends no emails,
invitations or reminders and adds no demonstrations or live synthetic records.

## Data and migration

Existing manufacturer, enrollment, product, classification, variation, report,
test, association and source tables are reused. Two additive tables contain:

- `sfi_record_states`: record type/key, manufacturer FK, positive revision,
  independent archive flag and supplemental reviewed details. Details hold contact
  fields, explicit source/outcome interpretation, superseding report references
  and server-maintained former-value aliases for import comparison.
- `sfi_record_audit`: manufacturer FK, record type/key, action, staff FK,
  server UTC time, revision, complete before/after images, required reason,
  source table/row references and optional import-stage FK.

Untouched existing records have revision zero and no overlay. Startup creates
no tables, records, users or grants. Migration is explicit and repeatable:

```sh
PYTHON_DOTENV_DISABLED=1 SFI_DATABASE_URI=sqlite:// \
  venv/bin/python scripts/prepare_record_management.py \
  --source PRIVATE_PHASE2C_DIRECTORY --directory NEW_PRIVATE_PHASE2D_DIRECTORY
```

Preparation copies the approved database through SQLite backup, copies uploads
and private configuration/credentials, backs up the copy before DDL, and checks
all original table fingerprints, integrity and foreign keys. The original DB and
documents stay untouched. Storage is outside Git (directories 0700/files 0600).
`scripts/migrate_record_management.py --database PRIVATE_DATABASE` backs up an
existing prepared SQLite database before reapplying the additive migration.
`model.sfi_record_management.upgrade(engine)` also supports MySQL migrations.
There is no destructive downgrade; MySQL DDL is not transactional.

The private runtime remains SQLite, matching the existing document-review
sandbox. MySQL schema/transaction persistence has a dedicated opt-in test using
`SFI_QA_ADMIN_MYSQL_URI` and a localhost schema prefixed `sfi_phase1_qa_admin`.

## Editing and validation

The private factory registers record management only with explicit
`record_management_enabled: true`, existing account/import enablement, local
runtime/peer/Host/origin restrictions and the existing administrator permission
plus staff UID allowlist. Every read, create, update, archive, restore,
association and history request uses that authorization. Writes and history
searches require the trusted localhost Origin and XMLHttpRequest header.
Responses are private/no-store with no-referrer. Actor IDs, timestamps, archive
state and revisions cannot be supplied as editable values.

Staff can manage company/contact details, existing specification enrollments,
products and material/variation/classification lines, report number/laboratory,
individual test types/descriptions/dates/outcomes, source interpretation and
product/test associations. Dates require explicit four-digit ISO dates or remain
unknown; invalid or reversed dates fail. Explicit outcomes require a verification
basis. No result, certification, required coverage, laboratory or renewal rule is
inferred. Enrollment must reference the existing specification catalog.

Tentative parsed dates are not prefilled as confirmed dates. Reviewed dates and
explicit outcomes appear in the read-only manufacturer portal; original date
strings remain separately preserved.

The existing product retains one primary enrollment; staff may move it between
programs within its manufacturer. It is never moved across manufacturers.
Reports can support multiple products through existing test associations.
Duplicate manufacturers/programs/models/reports/tests/associations are rejected;
archived duplicates must be restored instead of recreated. Shared-report/test
forms list affected products and require explicit acknowledgment before saving.
The API verifies that the submitted affected-ID list matches the current graph.

A report may explicitly supersede another report from the same manufacturer.
Self references and cycles fail. Previous values remain in audit history rather
than overwriting the source document or inferring which report should replace it.

Archive is an independent management state, distinct from expiration, test result
or certification. No record or source reference is deleted. Archiving a parent
makes descendants effectively archived; restore the parent before restoring or
editing a child. Removing an incorrect association archives its existing mapping;
restoration reuses it. Current manufacturer portal projections omit archived
products/programs/reports/tests/associations, and an archived manufacturer loses
portal access without changing its saved account grants.

## Transactions and concurrency

Edits run in the existing import transaction helper: SQLite `BEGIN IMMEDIATE`,
with a manufacturer row lock on engines supporting row locks. Each form receives
the current overlay revision and a server fingerprint of its related organization
graph. Updates recheck both inside the write transaction, including canonical
records changed by an import and changes to shared associations. A stale form
gets HTTP 409 and a reload action while retaining its unsaved draft.

The canonical edit, metadata revision and audit event commit together. Failed
validation, duplicate constraints, stale decisions or audit writes roll back all
changes, including material/classification replacements. Audit entries have no
update/delete API. Append-only here is an application API guarantee; database
operators still control the database itself.

## Source corrections and importer integration

Manual corrections never edit `SourceDocument.extraction`, source-row cells,
original flags, staged original proposals or source files. Original extracted
values/coordinates are visible in the editor's Source references disclosure.
Current interpretation resolution lives separately in metadata; before/after
values, staff, reason and time remain in history. Confirming a product identifier
does not confirm enrollment or test coverage.

The import comparison fingerprint includes management revisions. Manual changes
invalidate pending comparisons. Refreshing an import resets link/correction
authorizations and product-coverage confirmations. Former names/descriptions and
report numbers remain discoverable through server-owned aliases, so importing an
older source cannot silently recreate a manually renamed record. Differences
require an explicit link-and-keep or authorized correction with a reason. Archived
records/associations must be restored before imports may use them.

Successful import confirmation adds record-level history inside the same
transaction as the existing import ledger and source links. Repeated confirmation
is idempotent. An audit failure rolls back the canonical import and leaves its
saved review recoverable. An imported correction does not carry a previous
explicit outcome onto changed test evidence; it returns to unconfirmed review.
The legacy direct batch CLI refuses managed databases: ongoing imports must use
the audited staff review workflow.

## API

All endpoints are below `/api/sfi/private/records` and restricted to staff.

| Method/path | Behavior |
| --- | --- |
| GET empty path | Existing graph, management state, specification/staff choices |
| GET `/{type}/{key}` | Current values, revision, graph fingerprint, affected products and original references |
| POST `/{type}` | Create supported entity using `{values,reason}` |
| PATCH `/{type}/{key}` | Edit with `{values,reason,revision,impact,affected_products}` |
| POST `/{type}/{key}/archive` or `/restore` | Same guarded envelope with empty `values`; preserves history |
| POST `/history` | Staff-only filters, search and pagination; no history mutation |

Types are `manufacturers`, `enrollments`, `products`, `reports`, `tests` and
`associations`. Association keys are the existing `product_id:test_id` pair.
Editable fields are explicitly enumerated in `record_management.FIELDS`.
History filters are manufacturer ID, record type/key, action, staff ID, UTC start
and end date (inclusive), search query and offset. Results are 25/page, ordered
by server event ID. Search values stay in POST bodies, outside URLs.

## Local interface and verification

Open <http://localhost:4500/sfi-manufacturer-records/> and sign in with the existing
private staff credentials. The compact product/detail layout is retained. Use
Add Manufacturer or Manage Manufacturer for company/program/product/report work;
product details provide Edit Product, association management and change history.
Report details provide test editing, superseding references and shared-impact
confirmation. Audit History stays on this page, with filters and expandable
before/after comparisons. No additional standalone administration page is needed.

The interface uses local English/Spanish labels and existing theme/accent tokens,
native modal keyboard behavior, visible focus, responsive layouts and explicit
loading, validation, success, stale, empty, denied and unavailable states. Drafts,
searches and confidential responses stay in memory and clear on sign-out/account
changes and page hiding. No private screenshot/trace is captured by the tests.

The managed root launcher and primary GNUmakefile adapter explicitly select the
Phase 2D worktrees/private copy, development mode, polling frontend rebuilds and
backend stat reload on ports 4500/8605. Restart with
`./start-sfi-board-review.sh restart`. Unrelated previews and worktrees remain
intact. Default/production config has `sfi_record_management: false`; all editing
assets, private pages and test tools remain excluded from public builds.

Run full backend discovery, the separate configuration/profile runners, frontend
Node/Python suites, rendered Flask bridges, publication gates and public build
checks. `tests/test_record_management.py` and `tests/test_record_import_history.py`
exercise synthetic records/files in disposable databases only. The existing
`testing/manufacturer_access_browser.py` helper prepares a separate private copy
on 8615. Pass its `browser-config.json` through `SFI_ACCESS_TEST_CONFIGURATION` to
the frontend's `scripts/test-sfi-record-management-browser.cjs`; it refuses other
API targets. Never run mutation verification against the review database.

Final results and changed-file inventory: [Phase 2D verification](sfi-phase2d-verification.md). No push, PR, merge or deployment is authorized before localhost review.


## Exact uncommitted-import maintenance

The ordinary discard API keeps its redacted history entry. A separately authorized
accidental-upload cleanup can use `scripts/remove_uncommitted_import.py` offline;
there is no HTTP maintenance endpoint. It defaults to verification only and needs
`--apply` to remove a stage. Required arguments are `--database`, `--imports`,
`--stage-id`, `--filename`, `--created-at`, `--sha256`, `--revision` and `--reason`.
All private paths must be outside Git.

The command takes a SQLite write lock and requires an exact metadata/revision and
original-file fingerprint match. It rejects committed/partially confirmed records,
confirmation events, unexpected provenance, unsafe/shared storage, source links or
any audit/other foreign-key reference. Before removal it creates a restricted DB
backup, preserves the original Word bytes and writes a private receipt. Only the
selected stage and its own review events are deleted in one transaction; every
other table and every other stage/event must remain unchanged. The staging spool
is removed only after commit. Canonical sources, associations and append-only
record audit history are never reversed by this utility. Seven disposable tests
cover matching, refusal paths, preservation and rollback after a forced failure.
