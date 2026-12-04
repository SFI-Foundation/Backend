# Phase 2D local verification — 2026-12-04

Phase 2D is implemented on `phase2/administrative-record-management` in both
isolated worktrees. Backend base is merged Phase 2C main `72eda13`; frontend base
is merged Phase 2C main `7a13b9a47`. Phase 2A records, Phase 2B imports and Phase 2C
account/access mechanisms were verified present and reused. Unrelated primary
checkout changes and older worktrees remain untouched. No push, PR, merge,
deployment, invitation, email or notification was performed.

See [implementation, schema, API and operating guide](sfi-phase2d-record-management.md).
Exact final local commit hashes are returned in the handoff and private verification
receipt; this report is included in those commits.

## Resulting behavior

The existing compact Manufacturer Dashboard now supports company/contact editing,
program enrollment management, product/model/material/variation/classification
editing, report/laboratory/test/date/outcome management, shared report associations,
explicit superseding references, archive/restore and record-specific change history.
The staff Audit History panel provides manufacturer/type/action/staff/UTC-date
filters, private-body search, pagination and expandable before/after comparisons.

All changes require allowlisted administrator authentication and a reason. Both
record revision and related graph state are checked in the write transaction.
Shared reports display affected models and require explicit review. Data, metadata
and append-only audit rows commit atomically. Ordinary APIs cannot edit/delete
history. Incorrect associations are archived, not deleted; malformed legacy
cross-manufacturer mappings may be removed but cannot be restored into coverage.

Source documents, original extraction/cells/flags, previous reviewed values and
source-row associations remain available. Manual corrections are recorded
separately. Later imports recognize former values, invalidate stale comparisons,
require renewed association confirmation and preserve explicit correction reasons.
An import audit failure rolls back the whole confirmation. Repeated confirmation
is idempotent. Multiple changes to a record within one import are represented by
its first before-image and final committed after-image.

No certification, passed result, required coverage, laboratory or renewal rule is
inferred. Unknown dates/types remain unconfirmed. Confirmed outcomes need a basis.
Archive is distinct from expiration; approved manufacturer users remain read-only
and cannot see internal history or use any staff management operation.

## Regression and browser results

| Check | Result |
| --- | --- |
| Full backend discovery | 153 passed; no failures or skips |
| Final focused management/import discovery | 19 passed; includes two additional lifecycle/legacy-CLI cases |
| Included MySQL 8.4 checks | 5 passed: existing catalog/access checks plus new administrative migration/Unicode/FK/audit rollback |
| Backend configuration/PDF ingestion | 17 passed; discovery intentionally skips the separate profile runner |
| Direct isolated profile/preferences/auth runner | 22 passed |
| Frontend Node discovery against fresh production output | 190 passed; no failures/skips |
| Frontend Python conversion/notebook tests | 6 passed |
| Rendered frontend → real Flask bridges | 7 + 1 passed, live HTTP over Unix sockets |
| Fresh production build and publication gates | Passed; default-off and forced production opt-in rejection |
| Scoped Sass/styles/redesign and public paths | Passed; production 15 pages / 583 navigation and asset targets |
| Development paths | Passed; 15 public pages / 766 navigation and asset targets |
| Linux administrative workflow, isolated API | Passed; create/edit, programs, materials/classes, explicit outcomes, shared impact, superseding reports, stale reload, archive/restore, association removal/restore and audit comparisons |
| Read-only manufacturer reviewed data | Passed; corrected dates and explicit outcomes in English/Spanish without source notes or staff audit access |
| Existing Phase 2C browser workflow | Passed with management enabled; registration, self-reported-role denial, staff decisions, multi-user organizations, scoped IDs, read-only enforcement and active revocation |
| Existing importer browser workflow | Passed; actual read-only staff review/original bytes and isolated Word extraction/edit/link/atomic confirmation/idempotency/history |
| Actual 4500/8605 Linux Chromium and Windows Edge | Passed; existing five products, editing/source UI, empty audit, bilingual labels, dark theme, mobile keyboard dialogs and pending import; zero record mutations |
| Public search and official PDF viewer | Passed; actual PDF bytes, canvas rendering, zoom and close |
| Actual isolated API restart | Passed; corrected records, archive/restore history, audit rows and approved/revoked/pending grants persist |
| Source watching and reload | Passed using reversible source edits; original bytes restored |

Synthetic mutation accounts/documents/databases are confined to explicit private
fixtures. The browser mutation harness requires an isolated configuration and
redirects only its browser context to port 8615. The live review pair is never
used for mutation verification. Private screenshots/traces were not captured;
a synthetic-only cropped dialog image was inspected outside Git.

Initial verification corrected two test assumptions (source-row count and a
legacy fixture field name), normalized SQLite UTC timestamps in revision images, updated the read-only portal to show reviewed dates and outcomes while retaining original source strings,
and fixed the UI catalog-refresh race after saving. Browser locators were scoped
to the edit form and waited for its API response. Successful final reruns are the
results reported above. Public single-stylesheet assertions were run against
production output; private development intentionally has additional private CSS.
Existing ORM/Sass/Jekyll warnings and unrelated duplicate permalink warnings remain.

## Preservation and confidentiality

The Phase 2C database was copied read-only into restricted Phase 2D storage and
backed up before the additive migration. All 29 pre-existing tables fingerprint
identically after migration, reloads and actual browser review. Accounts, grants,
profiles/preferences, products, reports, associations, source rows, staged original
and reviewed values, import events and the pending upload remain unchanged.
Original protected databases/documents and upload hashes match their baseline.
Integrity and foreign keys pass; backups remain restricted. Live record-state and
record-audit tables are empty because no real edits were performed for testing.
No fictional accounts, manufacturer records, sample downloads or simulated dates
were introduced into the running review application.

Changed working/staged source, every outgoing commit/blob, and fresh production
and private-development artifacts are audited for actual private values, original
source names/hashes, known local credentials, provider/private-key patterns,
databases, backups, confidential documents and screenshots. Tests and private
fixtures are excluded from builds. Detailed private baselines, logs, credentials,
backups, documents and browser evidence remain outside both Git repositories.
The final audit result and exact hashes are retained in the private handoff receipt.

## Running preview and review

The root `./start-sfi-board-review.sh restart` adapter and the primary frontend
GNUmakefile selection now explicitly use the Phase 2D worktrees and preserved
Phase 2D database. Process cwd/commands and `make preview-status` verify the actual
source, including uncommitted work before commit. Jekyll uses development mode,
empty baseurl, polling and `_config.yml,_config.phase2d-local.yml`. The API uses
backend stat reload with debugger disabled. Unrelated ports/databases/worktrees
are preserved.

- Dashboard/editing/Audit History: <http://localhost:4500/sfi-manufacturer-records/>
- Staff account management: <http://localhost:4500/sfi-manufacturer-accounts/>
- Manufacturer portal: <http://localhost:4500/sfi-my-manufacturer/>
- Pending imports/history: <http://localhost:4500/sfi-import-records/> / <http://localhost:4500/sfi-import-history/>
- Profiles/preferences: <http://localhost:4500/sfi-profile/> / <http://localhost:4500/settings/>
- API health: <http://localhost:8605/api/sfi/health>

Use the existing private staff credentials. Select Manage Manufacturer for company,
program and report actions, or use the product's contextual editing/history actions.
A report's form opens its test entries and shows affected models before editing.
Use Audit History on the same dashboard for filters and comparisons. Its initial
empty state is intentional; no historical staff actions were invented.

## Outstanding limits

- Explicit private development only; the live runtime remains SQLite. MySQL
  verification covers the additive schema and transactions, not a newly supported
  private web runtime.
- Existing product modeling retains one primary enrollment. Models may move between
  programs within their manufacturer; no automatic record merging is introduced.
- Audit starts with Phase 2D changes. Earlier original-source/import history remains
  in its existing ledger; no retrospective actors or correction reasons are fabricated.
- SFI staff remains responsible for affiliation, source interpretation, outcomes,
  program participation and shared coverage. Each account retains one organization.
- Notification delivery remains disabled. Legacy Word converter compatibility and
  existing catalog comparison size limits remain; DOCX is the fallback for formats
  the bounded legacy converter cannot parse.
- Human website review is pending. No Phase 2D publication or deployment is authorized.

## Changed files

### Backend

```text
README.md
api/sfi_imports.py
api/sfi_manufacturer_access.py
api/sfi_manufacturer_portal.py
api/sfi_manufacturers.py
api/sfi_record_management.py
docs/sfi-phase2d-record-management.md
docs/sfi-phase2d-verification.md
manufacturer_review.py
model/sfi_record_management.py
record_management.py
scripts/import_manufacturer_records.py
scripts/manufacturer_local.py
scripts/migrate_record_management.py
scripts/prepare_record_management.py
tests/test_record_import_history.py
tests/test_record_management.py
```

### Frontend

```text
README.md
_config.phase2d-local.yml
_config.yml
_internal/manufacturer-access-i18n.js
_internal/manufacturer-access.js
_internal/manufacturer-records.js
_internal/manufacturer-records.md
_internal/record-management-i18n.js
_internal/record-management.css
_internal/record-management.js
_plugins/private_manufacturers.rb
docs/sfi-phase2d-record-management.md
docs/sfi-phase2d-verification.md
scripts/sfi-phase2-preview.py
scripts/test-sfi-import-gates.rb
scripts/test-sfi-record-management-browser.cjs
scripts/test-sfi-record-management.mjs
```
