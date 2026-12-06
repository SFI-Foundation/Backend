# Confidential manufacturer records: local Phase 2

For current administration and test-isolation policy, use [Phase 2B operation](sfi-phase2b-document-imports.md). Historical board-only launchers are retired.

This implementation is separate from racer item recertification. It reuses the
application SQLAlchemy/Flask-Migrate metadata, additive migration convention,
public specification catalog, password/JWT authentication, profile/settings
routes, and administrator checks. The production app never imports or registers
the confidential blueprint. It has no upload endpoint or notification jobs.

## Schema

- `sfi_manufacturers` owns enrollments and canonical laboratory reports.
- `sfi_manufacturer_enrollments` links a manufacturer to the source specification
  and optionally to the existing `sfi_specs` catalog row. Enrollment is unconfirmed.
- `sfi_manufacturer_products` retains product descriptions as stated. A product
  description is a provisional identity until SFI confirms a formal model ID.
- Product classifications and material/variation lines are separate associated
  rows, retained verbatim without inventing normalized attributes.
- `sfi_manufacturer_reports` deduplicates report references within a manufacturer.
  Laboratory identity is nullable and is not inferred from a report prefix.
- `sfi_manufacturer_tests` stores each test type/description, original date
  strings, parsed dates, interpretation state, and an unconfirmed result.
- `sfi_manufacturer_product_tests` is a many-to-many association with source-stated
  or needs-review coverage, its source basis, and unconfirmed required-test status.
  One report can support many models and tests without copying the report row.
- Source documents retain the SHA-256, private filename reference, extracted
  paragraphs and physical table cells. Source rows retain row coordinates,
  spans, any explicitly inherited merge cells, test references, and review flags.
- Every entity/association includes import and modification timestamps. The source
  snapshot retains earlier evidence; changed source versions are additive and
  require review rather than silently replacing historical claims.

The private local SQLite connections enforce foreign keys. Migration is explicit:
`scripts/migrate_manufacturer_records.py --database PRIVATE_SQLITE_PATH`.
It backs up an existing database privately before adding tables; existing account,
catalog, and gear tables are preserved. No destructive downgrade is provided.

## Local setup and import

Use the existing backend venv and install the declared Python dependencies.
Legacy conversion requires local `wvWare` (the distribution's `wv` package).
No document-processing service or remote conversion is used. A locally unpacked
converter can be supplied with `--converter` and `--converter-config`.

Prepare a NEW private directory outside every repository using
`scripts/prepare_manufacturer_local.py --directory PRIVATE_DIRECTORY
--administrator-database EXISTING_LOCAL_SQLITE --administrator-uid VERIFIED_UID`.
It creates an isolated catalog/user/profile/settings database and copies the
existing administrator identity, password hash and group permissions. It does not
create a temporary staff account or reset credentials. All private directories are 0700;
files and databases are 0600. Existing databases are never reseeded. The staff
configuration stays outside Git. Startup never seeds accounts. For an existing
preview, back up its database before copying a missing administrator; identity
collisions and conflicting group permissions fail closed. Numeric IDs are allocated
locally so existing users and audit references remain intact.

Private configuration supports `administrator_uid`, the exact `staff_uids`
allowlist, and `disabled_login_uids`. Staff still require both administrator
permission and an allowlisted UID. Disabling a UID rejects password login and
existing cookie, bearer and Flask-Login sessions on subsequent requests, without
deleting its historical account or invalidating other users' sessions. Keep the
disabled list in the persistent private configuration and restart the managed
preview after changing it. No account credentials belong in configuration reports.

An unreferenced temporary login can be permanently removed with
`scripts/delete_local_account.py --database PRIVATE_DATABASE
--configuration PRIVATE_CONFIGURATION --backup VERIFIED_PRIVATE_DATABASE_BACKUP
--uid RETIRED_UID`. Verify the real administrator first. The account must already
be disabled and absent from staff grants; the protected administrator must remain
the sole staff UID. The private backup must exactly match the current database.
The command explicitly removes only account-owned preferences/memberships and the
login row, enables SQLite secure deletion, and removes that identity's active
plaintext credential sidecar. It checks every foreign key and compares all tables
before commit. Any historical/business dependency or unexpected trigger side
effect blocks deletion and rolls back; it never changes an actor to Admin. A
referenced account requires a separately reviewed historical-identity migration.
Numeric session IDs must remain below the protected administrator's ID, preventing
reuse through normal SQLite account allocation. Other ID layouts require migration.

Retain the deleted UID in the private disabled-login denylist to prevent public
re-registration, including case/whitespace variants. This is a reserved identity,
not an account, credential or staff grant. Missing identities cannot authenticate
with old JWT cookies, bearer tokens or numeric Flask sessions. Startup seeds no
accounts. Preparation copies preserve database identities and private configuration
but never propagate legacy plaintext staff credential sidecars. Required private
database backups remain outside Git and are not active login stores.

Run `scripts/import_manufacturer_records.py --sources PRIVATE_SOURCE_DIRECTORY
--database PRIVATE_SQLITE_PATH --report PRIVATE_RECONCILIATION_JSON`.
The tool converts all documents locally before opening its batch transaction.
Source hash uniqueness makes exact repeated imports no-ops. Manufacturer,
enrollment, product, report, test, and association keys also prevent duplicate
underlying records. A failure rolls back the whole batch. Exceptions and converter
output are suppressed on the console because they could contain private values.

The importer supports the supplied single-product, multi-product, and grouped
multi-test layouts. It retains explicit horizontal headings and vertical merge
provenance without filling ordinary blank cells. Repeated report numbers within
a manufacturer resolve to one canonical report. Exact material-text overlaps
produce review candidates, never confirmed product coverage. Unsupported rows
remain in the source/review ledger. Formal model identifiers, required tests,
laboratories, outcomes, enrollment, and ambiguous date interpretations are not
invented.

The private reconciliation JSON compares every stored test description, report
number, current date string, and expiration string with its source row. It also
lists associated products and review reasons. Do not copy it into either Git
repository or include it in a PR, report attachment, log, screenshot, or trace.

## Access and runtime

The local-only `scripts/manufacturer_local.py` requires a private database and
explicit enabled configuration. It binds 127.0.0.1 and requires local Host/peer
addresses. The read route is `GET /api/sfi/private/manufacturers`; it accepts only
local preview origins and uses existing password/JWT/session authentication.
Authorized access requires both administrator authorization and a separately
configured staff UID allowlist. Being registered, choosing a manufacturer role,
or being an unlisted administrator does not grant access. Responses use no-store.
Default/public startup has no private route; runtime/production gates fail closed.
There is no synthetic role-switch login in this app and no public registration
endpoint. Existing public profile and preference APIs remain available to the
local staff account.

The root launcher and managed GNUmakefile select the Phase 2 frontend/backend
worktrees at localhost 4500/8605. Effective configuration and source inspection are
in the frontend guide. Generated credentials are in the private preview directory;
never paste them into committed files or command arguments.

## Verification and reconciliation totals

The three actual documents produced 3 manufacturers, 3 enrollments, 5 provisional
product identities, 11 distinct reports, 12 test entries, 5 classification rows,
8 material/variation rows, 3 source snapshots, and 19 source rows. Six associations
are source-stated; two material-coverage candidates need review. Six tests have
no confirmed product coverage. Repeated report references use the same report
record. The second import skipped all three documents; totals did not change.
Every imported test row reconciled exactly to its original extracted source cells.
No confidential values are included here.

Fictional tests cover all layouts, explicit merge inheritance, transaction rollback,
idempotency, shared reports across models, independent test dates, missing and
ambiguous information, reminder calendar math, public/default/production gates,
401/403 role checks, an administrator outside the allowlist, nonlocal requests,
and no-store responses. Run `python -m unittest discover -s tests -q` with
`PYTHON_DOTENV_DISABLED=1 SFI_DATABASE_URI=sqlite://`.

Actual imported data was checked through Linux Chromium and Windows Edge using
password sign-in and normal localhost entry points. Checks include selection,
filters, test details, reminder expansion, mobile overflow, light/dark themes,
logout clearing, and zero external requests from the confidential page. No real
record screenshots were taken. Production and default-off static outputs exclude
internal dashboards/controllers; changed-file/artifact scans find no private values.

## Interpretation questions for Jennifer

1. Which source product descriptions correspond to formal model IDs, and do any
   descriptions represent multiple models or variations?
2. Which material/component tests apply to each product model? Confirm the review
   candidates and the unassociated rows before they are treated as coverage.
3. Confirm date conventions/centuries for two-digit years and the source row whose
   test and expiration dates coincide. Should date status use a specific SFI timezone?
4. Confirm laboratory identities, program enrollment status, required test sets,
   and results; these cannot be established merely by a report being on file.
5. Confirm staff authorization policy and reminder wording before any later
   production rollout or notification delivery work.

## Review branches and final integration

Both Phase 2A branches are `phase2/manufacturer-records-20261202`. The board branches are `demo/board-review-20261125`, replayed onto frontend main `f14004063` and backend main `acb4a50`. Frontend #44's homepage conflict preserves the approved merged UI; the original backend board patch is identical after replay. Unrelated primary-checkout backend edits remain untouched.

Existing board PRs [Frontend #44](https://github.com/SFI-Foundation/Frontend/pull/44) and [Backend #50](https://github.com/SFI-Foundation/Backend/pull/50) target main. Separate cross-linked Phase 2A drafts target those board branches, keeping the private relational integration and authenticated dashboard diff distinct. The user has authorized the audited draft publication, with no merge, auto-merge, deployment, or Phase 2B work.

Final backend discovery: **99 run, 96 passed, 3 optional disposable-MySQL checks skipped** because SFI_QA_MYSQL_URI is unset. The paired frontend integration report individually reviews the original 28 test failures, the additional signup alias, bridge/style repairs, and the unchanged unrelated Sass architecture blocker on main. Repaired frontend Node discovery: **162 passed, zero failed/skipped**; six frontend Python tests and both real Flask bridges also pass.

The isolated preview catalog now includes the existing source bundle's public specification metadata, with public PDFs 1.1 and 3.3 verified by the existing official-site validator. A private backup precedes that catalog import. The digest of all ten manufacturer tables is identical before/after; no imported manufacturer record is changed. Persistent records and both publication gates are checked again after the final managed restart. Raw evidence and all confidential data remain outside GitHub.

## Changed files

Local diff against current origin/main, including the replayed board-review change:

```text
api/sfi_manufacturers.py
docs/sfi-board-review.md
docs/sfi-phase2-manufacturers.md
manufacturer_import.py
model/sfi_manufacturer.py
requirements.txt
scripts/import_manufacturer_records.py
scripts/manufacturer_local.py
scripts/migrate_manufacturer_records.py
scripts/phase1_local.py
scripts/prepare_manufacturer_local.py
sfi_search_terms.json
tests/test_board_review.py
tests/test_manufacturer_records.py
tests/test_phase1_catalog.py
```
