# Manufacturer directory â€” Backend #66 / Frontend #73

Backend #66 delivers the reusable engineering implementation and can be reviewed
and merged independently of the official manufacturer dataset. Backend #69 owns
authoritative data acquisition, customer-database migration authorization, source
validation, publication-policy approval and customer acceptance. Those onboarding
steps remain pending; production publication requires separate approval.
Frontend #73 consumes the contract below; frontend source and styling are outside
this change.

## Architecture and migration

Reuses `Manufacturer`, `Enrollment` (existing many-to-many manufacturer/specification
graph), `SfiSpec` / canonical catalog, protected instance storage, staff JWT/session
authentication, `RecordState` / `RecordAudit`, and `ImportStage` /
`ImportReviewEvent`. No additional tables, Word parser, product certification model
or frontend interface is introduced. Directory status is independent of private
enrollment/test status. A public relationship never certifies individual products.

Additive SQLAlchemy migration: `scripts/migrate_manufacturer_directory.py` adds
five columns to manufacturers (`directory_id`, `directory_status`,
`directory_visible`, `directory_profile`, `directory_provenance`) and two to enrollments
(`directory_status`, `directory_visible`). Stable directory IDs are nullable for
legacy records and uniquely indexed. Existing manufacturer IDs, private names,
identity hashes, enrollments, products, reports, accounts and files are preserved.
Existing enrollment uniqueness remains enforced. A reviewed public profile is
separate from private administrative contacts. Legacy records default to unknown,
invisible, without public profiles. Existing administrative state/audit tables are
created if not already present. Prerequisites: existing users, import-stage,
manufacturer, enrollment and catalog migrations. There is no startup migration.

Stop writers and back up the selected database before schema migration. The SQLite
CLI creates an online protected backup automatically. Use an explicit URI; shell
examples below are for WSL from the backend root:

```bash
export PYTHON_DOTENV_DISABLED=1 SFI_DATABASE_URI=sqlite://
PY=venv/bin/python # use the application virtual environment
DB="$PWD/instance/sfi/databases/directory-preview.db"
CFG="$PWD/instance/sfi/config/directory-preview.json"
"$PY" scripts/migrate_manufacturer_directory.py --database "sqlite:///$DB"
```

MySQL uses dialect-compiled additive DDL and an explicit
`--mysql-backup-confirmed` flag. Supply the URI through existing protected operator
configuration; never paste credentials into documentation, issues or logs. MySQL
DDL auto-commits: stop writers, take an external backup, then run the idempotent
migration. A partially completed migration can be rerun. No destructive downgrade
is provided. To revert code, first disable the public directory; retain additive
columns/tables. To reverse data, restore a verified pre-import database backup with
writers stopped and all later writes accounted for. Never restore an old snapshot
over an active database. Failed imports roll back graph/audit/confirmation changes
together; the durable review remains available for retry. Successful imports retain
before-images and per-record audit history for reviewed corrective updates.

## Provisional status and publication policy

Default internal states: `approved`, `pending`, `on-hold`, `removed`, `unknown`,
`suspended`. `SFI_DIRECTORY_STATUSES` can extend the accepted internal vocabulary;
only literal `approved` is publishable. Status terminology requires SFI approval.
Importing an approved status **does not** publish it. Staff must separately approve
the manufacturer profile and each relationship through `/publication`.

Public reads require manufacturer approved + explicitly visible + not archived,
plus eligible stored provenance. Production accepts only `customer` provenance.
Synthetic rows require an explicitly enabled development preview or TESTING, and
production always overrides those flags. Unclassified records are withheld.
Specification lookup additionally requires relationship approved + explicitly
visible + not archived, and a current non-archived catalog specification with the
correct canonical catalog ID. Private archive controls take precedence. Unknown
states fail closed. An approved manufacturer can appear with no associations;
the frontend must not infer approval for any unspecified product/specification.

Changed imported profile/status/identity binding withdraws the manufacturer's
publication; changed relationship status/catalog binding withdraws that link.
Unchanged repeated imports retain visibility. Missing input records/links are left
alone. Importing a file never implies roster replacement. Private name/contact
edits never silently replace the reviewed public profile. Withdrawal and all public
responses use `Cache-Control: no-store`; clients must refetch rather than retain
stale approval state.

## Canonical import schema and adapters

JSON and CSV templates are in `tests/fixtures/manufacturer-directory.{json,csv}`.
They are explicitly fictional and must only be used in isolated test/demo databases.

```json
{
  "schema_version": 1,
  "manufacturers": [{
    "manufacturer_id": "fictional-directory-alpha",
    "name": "FICTIONAL TEST ONLY Alpha Workshop",
    "status": "approved",
    "provenance": "synthetic",
    "profile": {
      "display_name": "FICTIONAL TEST ONLY Alpha Workshop",
      "website": "https://alpha.example.invalid"
    },
    "specifications": [{"specification": "SFI Spec 1.1", "status": "approved"}]
  }]
}
```

Required: stable `manufacturer_id`, private matching `name`, and explicit
`provenance` (`customer` or `synthetic`) for a new/unclassified record. Omitting
provenance retains an already-classified existing record; it never implicitly
classifies unknown data as customer data. CSV templates include provenance on
every row. Optional `status`
defaults unknown; `specifications` defaults empty; `profile` defaults to a proposed
display name. Only staff publication makes proposed fields public. Profile fields:
`display_name`, `website`, `contact_name`, `email`, `phone`, `address`. Contacts must
be specifically authorized for publication; never copy private contact fields.
Optional integer `existing_manufacturer_id` explicitly binds an existing private
record after staff review; no name-based automatic merge is allowed.

Identifiers normalize Unicode NFKC, case and surrounding whitespace, then require
3..64 ASCII letters/digits/hyphens/underscores. Catalog normalization reuses
`catalog.normalize_number`, retaining suffixes/ratings. Unknown/archived specs,
invalid statuses, unknown fields, duplicate manufacturer IDs/names, duplicate
normalized links, conflicting CSV values, ambiguous legacy relationships, archived
records, and conflicting explicit matches are rejected. Existing stable IDs match
exactly; an unbound name match requires explicit review and existing ID. Binding
does not replace the private identity hash or private name. Stable IDs cannot be
renamed through the update endpoint.

CSV uses one row per relationship and repeats identical manufacturer fields.
Repeated manufacturer IDs group only when all manufacturer fields agree. Empty
specification represents a manufacturer without a relationship; a relationship
status without a specification is rejected. Duplicate links remain errors.
JSON uses one manufacturer object with a relationship array. Validation returns
canonical row numbers and fixed messages/codes, without echoing source values.
CSV shape errors additionally identify the source line. A future source adapter
only needs to produce this canonical JSON schema; it must not interpret certification
rules or publication consent. Limits: 1 MB HTTP requests, 2,000 source rows, 500
relationships per manufacturer, 900 KB CLI sources. CLI and HTTP use the same
validation, staging, confirmation and staff authorization.

## Private staff API

Available only in the existing explicitly enabled localhost manufacturer service:
`enabled: true`, `directory_enabled: true`, existing long signing secret and
`staff_uids` in the private config. Staff must have both an Admin role and an
allowlisted UID. Manufacturer accounts, ordinary users and unlisted admins receive
403; unauthenticated requests receive 401. Existing loopback/Host/Origin checks
and production denial apply. Public `main.py` never registers these staff routes.
Public directory registration is independent and requires
`SFI_MANUFACTURER_DIRECTORY=true` after migration/policy approval.

All staff mutations require authenticated JWT/session, plus headers
`Origin: http://localhost:4500` and `X-Requested-With: XMLHttpRequest`.
Prefix below: `/api/sfi/private/directory`.

| Method/path | Request / result |
| --- | --- |
| POST `/validate` | `{format:"json" or "csv", data:object or text}`; no durable writes; counts and row errors; 200 valid / 422 invalid |
| POST `/imports` | Same body; 201 with import `id`, `revision`, `status`, `report`, reviewed `data`; invalid canonical rows retained for inspection |
| GET `/imports?page=1&limit=50` | Staff import history, newest first, bounded page envelope |
| GET `/imports/<uuid>` | Review, validation report, revision, confirmation actor/time and ordered events |
| POST `/imports/<uuid>/refresh` | `{revision:N}`; revalidate unchanged source against current catalog/records; increments review revision |
| POST `/imports/<uuid>/confirm` | `{revision:N,reason:"review explanation"}`; atomic upsert, remains unpublished; repeat committed confirmation is idempotent |
| PUT `/manufacturers/<stable-id>` | `{manufacturer:canonical-row,revision:N,reason:"..."}`; create at revision 0, update at current manufacturer revision; omitted links preserved |
| GET `/manufacturers/<stable-id>` | Current internal directory fields, revision, and relationship revisions |
| POST `/manufacturers/<stable-id>/publication` | `{visible:true or false,revision:N,reason:"...",specification?:"1.1"}`; use manufacturer revision, or the chosen relationship revision |
| GET `/manufacturers/<stable-id>/history?page=1&limit=50` | Before/after modification and publication audit, actors, reasons and import IDs |

Validation/import reports contain `valid`, `rows`, `errors` (row/code/message),
`inserted` and `matched`; confirmation adds `updated`, `relationships_inserted`,
`relationships_updated`, `unchanged`. Import states are `directory_ready`,
`directory_invalid`, `directory_committed`; document-review routes explicitly
exclude directory stages. Correct invalid data by staging a replacement review;
original review/errors remain as provenance. Any authorized SFI staff member may
review directory stages; document-stage ownership rules remain unchanged.

Revision mismatch or changed validation snapshot returns 409. Refresh, review,
and confirm the new revision. Manufacturer locks, existing SQLite immediate
transactions and database uniqueness protect concurrent updates. Manual relationship
edits increment the parent revision. No partial writes survive failures. SQL or
unexpected errors return fixed messages without source data or storage paths.

## Import commands and review workflow

Keep the real source, configs, backups and database under the configured
`Backend/instance/sfi/` (the existing backend root; never a nested Backend folder).
Existing protected storage overrides and ignore checks remain in effect. The
trusted offline CLI reads protected operator configuration and checks the selected
active user against the existing Admin/group authorization and staff UID allowlist.
It exposes no HTTP administration service and needs no password on the command line. Never expose that config to manufacturer accounts.

```bash
SOURCE="$PWD/instance/sfi/imports/approved-directory.json"
# Default dry run: no domain records or import history written.
"$PY" scripts/import_manufacturer_directory.py --database "$DB" --configuration "$CFG" \
  --actor-uid YOUR_STAFF_UID --source "$SOURCE"
# Retain a review (use --format csv for the CSV adapter).
"$PY" scripts/import_manufacturer_directory.py --database "$DB" --configuration "$CFG" \
  --actor-uid YOUR_STAFF_UID --source "$SOURCE" --stage
# Inspect GET /imports/<returned-id>, resolve matches/errors and review changes.
"$PY" scripts/import_manufacturer_directory.py --database "$DB" --configuration "$CFG" \
  --actor-uid YOUR_STAFF_UID --confirm REVIEW_UUID --revision 1 --reason 'Reviewed canonical roster mapping'
```

Then inspect each internal manufacturer and relationship, explicitly publish
eligible approved profiles/links using their current revisions, and verify public
responses. Customer approval is required before any real public publication.
No missing records are deleted, suspended or archived. Private documents/testing
dates/expiration dates are never directory inputs or public fields.

## Public frontend integration contract

All endpoints are read-only GET, without an account or private manufacturer access.
Prefix: `/api/sfi`. Every list uses `{items:[],total:N,page:N,limit:N}`.
`page` defaults 1 (1..100000); `limit` defaults 50 (1..200). Offset beyond the last
page returns an empty list while retaining total. Manufacturer ordering is normalized
display name, then stable ID; associations order by canonical spec number then ID.
Directory size is currently small: fixed catalog/graph reads and normalized in-memory
search/order precede bounded response pagination, following existing catalog practice.

| Path | Behavior |
| --- | --- |
| `/manufacturers` | All eligible manufacturer profiles, including approved profiles with no public links |
| `/manufacturers?q=alpha&specification=SFI%20Spec%201.1` | AND filter: normalized case/Unicode/whitespace name substring and exact normalized spec; q max 200 characters |
| `/manufacturers/<stable-id>` | One eligible allowlisted profile; use `manufacturer_id` for frontend detail routing |
| `/manufacturers/<stable-id>/specifications` | Only eligible spec associations, without product/test/certification records |
| `/specs/<int:catalog-id>/manufacturers` | All eligible manufacturers for the existing search result `id`; supports canonical legacy catalog IDs |

Synthetic manufacturer response (detail or a list item):

```json
{
  "manufacturer_id": "fictional-directory-alpha",
  "display_name": "FICTIONAL TEST ONLY Alpha Workshop",
  "verification_status": "approved",
  "website": "https://alpha.example.invalid"
}
```

Explicit manufacturer response field allowlist: `manufacturer_id`, `display_name`,
`verification_status`, optional `website`, `contact_name`, `email`, `phone`,
`address`. Optional blank fields are omitted. These fields come only from the
staff-reviewed public profile. No internal name or private contact fallback exists.

Synthetic manufacturer-specification response:

```json
{
  "items": [{"id": 1, "spec_number": "1.1", "product_name": "FICTIONAL TEST catalog 1.1", "verification_status": "approved"}],
  "total": 1, "page": 1, "limit": 50
}
```

Association field allowlist: `id`, `spec_number`, `product_name`,
`verification_status`. Responses never serialize internal objects wholesale.
No testing/expiration dates, private notes/contacts, source files, storage paths,
uploaded reports, account information, credentials, audit logs or certification
records are public.

Empty known-spec lookup or no name match returns 200 with `items:[]`. A valid
unknown specification-number filter also returns an empty list. Malformed filters
or invalid pagination return 400 `{error:"...",code:"identifier" or "pagination"}`.
Unknown/unpublished/withdrawn/held manufacturer detail returns identical 404
`{error:"Manufacturer not found.",code:"not_found"}`; no internal status is revealed.
Unavailable/archived catalog ID returns 404. Directory routes are absent (404)
unless explicitly enabled; an enabled but unavailable/unmigrated directory returns
503 `{error:"Directory unavailable",code:"directory_unavailable"}`.
Wrong HTTP methods return the framework's 405 response. Handled directory
responses use no-store; framework method errors may retain default headers.

Frontend #73 should fetch `/specs/<result.id>/manufacturers` when opening the
manufacturer list, follow pagination to show all entries, and link each stable
manufacturer ID to its detail page. A detail 404 should display an unavailable
state and refresh previous search/list data. Empty results indicate no published
association, never proof that a manufacturer/product is uncertified. Show loading
and retriable 503/error states. Do not infer unpublished counts, download private
records or reuse private dashboard payloads. Styling belongs to Vayun.
Render returned names/contacts as text, and treat website links as data rather than
HTML markup.

## Tests and local checks

```bash
PYTHON_DOTENV_DISABLED=1 SFI_DATABASE_URI=sqlite:// "$PY" -m unittest discover -s tests -v
# Focused directory checks (includes synthetic data and isolated migrations):
PYTHON_DOTENV_DISABLED=1 SFI_DATABASE_URI=sqlite:// "$PY" -m unittest discover -s tests -p test_manufacturer_directory.py -v
```

The full 271-test discovery run has 12 opt-in MySQL tests (the original nine plus
three acceptance-repair tests). To run without skips, set all six URI variables to
fresh, disposable localhost MySQL schemas, never to application databases:

| Environment variable | Required disposable schema prefix |
| --- | --- |
| `SFI_QA_MYSQL_URI` | `sfi_phase1_qa` |
| `SFI_QA_REMINDER_MYSQL_URI` | `sfi_phase1_qa_reminder` |
| `SFI_QA_ACCESS_MYSQL_URI` | `sfi_phase1_qa_access` |
| `SFI_QA_ADMIN_MYSQL_URI` | `sfi_phase1_qa_admin` |
| `SFI_DIRECTORY_QA_MYSQL_URI` | `sfi_directory_qa` |
| `SFI_DIRECTORY_REPAIR_MYSQL_URI` | `sfi_directory_repair_qa` |

Create distinct empty schemas before discovery, including repair schemas whose
names append `_one`, `_two`, `_fresh`, `_values` and `_operator` to the repair URI's
database name. Use a dedicated disposable MySQL server: the production-operator
QA case needs permission to create a temporary QA user and grant access to its
QA schema. Tests create/drop tables, indexes, triggers and that temporary user.
Keep URI credentials out of command history and logs. Run all tests in one process
with the discovery command above; no service or customer migration is required.

Optional live MySQL migration tests use `SFI_DIRECTORY_QA_MYSQL_URI` and refuse
anything except a disposable localhost schema beginning `sfi_directory_qa`.
Those migration/workflow tests rebuild their named QA tables. Do not point them at application
data. SQLite/MySQL dialect compilation and default-deny legacy-row preservation
are also checked. Existing catalog, dashboard, imports, record administration,
account/security, storage and expiration tests remain in the regression suite.

MySQL 8.4 verification exercises the complete manufacturer graph, including
classification and variation tables, not a reduced table subset. The pre-existing
error 1170 was reproduced on base `3380835` and repaired narrowly: SQLite retains
its full-TEXT unique constraints; MySQL uses named functional unique indexes over
SHA-256 of the complete binary value (with existing product/kind keys). No value
is shortened or rewritten, and matching compares full bytes, including case and
trailing spaces. As with existing SHA-256 identities in this repository, a
cryptographic hash collision would reject a distinct insert; it never silently
merges records. MySQL 8.0.16+ is required (functional indexes and enforced CHECKs);
the tested server is 8.4. MariaDB and older MySQL are not certified. Existing extra
prefix indexes/custom workarounds require
operator review; this repair does not silently remove them.

The separate `scripts/migrate_manufacturer_value_indexes.py` provides `upgrade`
for existing MySQL ancillary tables. With writers stopped and a verified external
backup, invoke it through the directory migration's `--repair-value-indexes` flag.
The operation preserves existing data/constraints and fails on conflicting rows
instead of deleting/merging them. SQLite requires no ancillary value-index migration.

The normal website reserves backend **8605** and frontend **4500** for the original
configured customer database and protected storage. Never replace that runtime
with a synthetic directory preview, or leave fixture configuration on its port.
Keep its existing accounts, secret key and private feature flags intact. Running
this branch against an unmigrated customer database requires explicit approval
after validating a protected copy; do not migrate the active database implicitly.

Run synthetic API demonstrations separately on **8607**, with a new isolated
database and `directory_enabled:true`. Use `127.0.0.1` for demo requests and a
separate browser profile for any fixture authentication: cookies are not isolated
by port. The normal website must work without synthetic configuration enabled.

```bash
DEMO_DIR="$PWD/instance/sfi/qa/directory-demo-new"
"$PY" scripts/prepare_directory_preview.py --directory "$DEMO_DIR" --synthetic
"$PY" scripts/manufacturer_local.py --database "$DEMO_DIR/directory-preview.db" \
  --configuration "$DEMO_DIR/directory-preview.json" --port 8607
# From another shell; the normal 4500/8605 services stay running.
curl -i http://127.0.0.1:8607/api/sfi/health
curl -i 'http://127.0.0.1:8607/api/sfi/manufacturers?limit=50'
curl -i http://127.0.0.1:8607/api/sfi/manufacturers/fictional-directory-alpha
curl -i 'http://127.0.0.1:8607/api/sfi/manufacturers?specification=1.1'
curl -i http://127.0.0.1:8607/api/sfi/manufacturers/fictional-directory-alpha/specifications
curl -i http://127.0.0.1:8607/api/sfi/private/directory/imports # expected 401
```

## Customer data onboarding checklist — Backend #69

1. Obtain Jennifer/Chris's authoritative roster, stable identifiers, approved
   specification mappings and hold/removal cases. Confirm identifier ownership,
   aliases/renames, duplicates and the meaning of each relationship.
2. Obtain written rules for public manufacturer eligibility, per-specification
   eligibility, contact-field consent, suspended/removed/unknown handling,
   withdrawals and review cadence. Confirm terminology; current states are provisional.
3. Save original files only under protected `instance/sfi/sources` or `imports`.
   Confirm ignored/untracked status and backup/recovery access. Never attach real
   data to GitHub or send it to external AI services.
4. Implement a local source adapter if required; produce canonical schema v1.
   Do not derive approval from private testing dates, expiration or document presence.
5. Take a protected consistent database backup. Migrate a disposable copy first,
   reconcile legacy records, explicitly resolve ambiguous matches, run dry-run,
   and review row-level validation/counts and source provenance.
6. Stage the canonical dataset, inspect reviewed records/mappings and confirm the
   current revision. Import is transactional and remains unpublished. Reconcile
   approved counts and retain the source and import ID privately.
7. Have authorized staff verify every proposed public profile and relationship.
   Publish each eligible record explicitly; leave all others withheld. For excluded
   or withdrawn records use explicit staff actions, never absence from a file.
8. Test privacy, detail links, empty/held/removed states, search and pagination;
   coordinate the documented API contract with Frontend #73 and Vayun.
9. Complete the customer-data and publication acceptance review under Backend #69
   and obtain separate authorization before activating schema changes on the
   original customer database or deploying production publication. Engineering
   review/merge of #66 does not complete #69 or authorize production rollout.

## Acceptance repairs and protected MySQL operations

The migration now renders its stable-ID unique index with migration-local
SQLAlchemy metadata. It never registers transient indexes on shared ORM tables;
sequential independent databases and fresh provisioning are supported in one process.
The standalone CLI explicitly registers `User` before creating audit foreign keys,
following the existing record-management migration convention. Audit-table creation
therefore does not depend on a prior Flask/main.py startup.
For a database that already has the application's user/catalog tables, the explicit
`--provision-manufacturer-tables` flag creates missing existing manufacturer/import
tables before the directory migration. It does not create accounts or seed data.
Use it only after the same backup/writer-stop checks as an existing installation.

`directory_provenance` is stored, defaulting `unclassified`. Approved synthetic rows
accidentally copied into production remain invisible on every public endpoint,
including direct details, associations, search and specification lookup. A copy
that omits provenance defaults unclassified and is also hidden. Names and ID
prefixes are not security signals. Production initialization/import/publication
rejects synthetic provenance; API/import updates cannot launder a synthetic row
into customer provenance. Legitimate customer data still requires separate status
and visibility approval. Staff must assert the approved source origin; provenance
alone is not a certification decision. Existing legacy profiles need explicit
review/classification and re-publication, never automatic backfill from names.

For MySQL, `--configured-database` reuses the application's existing resolved
`SQLALCHEMY_DATABASE_URI` from `SFI_DATABASE_URI`, `DB_*`, or a protected dotenv
selected by `SFI_ENV_FILE`. Do not put a credential-bearing URI on argv or in reports.
An operator JSON file under `instance/sfi/config/` contains `enabled:true`,
`staff_uids:[...]`, and `production:true` for production; omit synthetic enablement.
Production requires authenticated MySQL. Existing disabled-login configuration is
honored, and Manufacturer accounts cannot use the operator commands.

```bash
# Existing secrets live only in the protected environment file, never this command.
export SFI_ENV_FILE="$PWD/instance/sfi/config/production.env"
export PYTHON_DOTENV_DISABLED=0
OPS="$PWD/instance/sfi/config/directory-operator.json"
# Stop writers and take/verify an external MySQL backup first.
"$PY" scripts/migrate_manufacturer_directory.py --configured-database \
  --mysql-backup-confirmed --repair-value-indexes
# Add --provision-manufacturer-tables when the user/catalog database has no
# manufacturer/import graph yet; ordinary startup never performs this DDL.
"$PY" scripts/import_manufacturer_directory.py --configured-database \
  --configuration "$OPS" --actor-uid YOUR_STAFF_UID --source "$SOURCE"
# Explicit staging, followed by confirmation of the reviewed ID/revision.
"$PY" scripts/import_manufacturer_directory.py --configured-database \
  --configuration "$OPS" --actor-uid YOUR_STAFF_UID --source "$SOURCE" --stage
"$PY" scripts/import_manufacturer_directory.py --configured-database \
  --configuration "$OPS" --actor-uid YOUR_STAFF_UID --confirm REVIEW_UUID \
  --revision 1 --reason 'Reviewed source and mappings'
"$PY" scripts/import_manufacturer_directory.py --configured-database \
  --configuration "$OPS" --actor-uid YOUR_STAFF_UID --inspect STABLE_ID
"$PY" scripts/import_manufacturer_directory.py --configured-database \
  --configuration "$OPS" --actor-uid YOUR_STAFF_UID --publish STABLE_ID \
  --revision CURRENT_MANUFACTURER_REVISION --reason 'Approved public profile'
"$PY" scripts/import_manufacturer_directory.py --configured-database \
  --configuration "$OPS" --actor-uid YOUR_STAFF_UID --publish STABLE_ID \
  --specification 1.1 --revision CURRENT_LINK_REVISION --reason 'Approved mapping'
# Withdraw with --withdraw STABLE_ID, the current revision, and optional specification.
```

Dry-run remains the default and writes no domain/import history records. Output
contains counts/errors/revisions, not profiles, names, source text, credentials or
connection strings. Confirmation/publication uses the same ledger, validation and
single transaction as staff HTTP operations. Output is emitted only after commit;
failed imports roll back graph/audit changes and retain the staged review. New
repair tests exercise real CLI subprocesses on SQLite and authenticated MySQL,
including forced audit-write failures, repeat imports, publication and withdrawal.

Onboarding adds these steps before importing Jennifer/Chris's official dataset:
verify the server/prerequisites and backups; apply both applicable schema steps;
label canonical records `provenance:customer` only after source review; dry-run,
review, confirm, inspect revisions, and explicitly approve profiles and links.
Keep synthetic sources classified and confined to isolated development/test stores.
Production policy, field consent, terminology and the official dataset are still
pending under Backend #69. They do not block engineering review of #66; do not
publish customer data on the strength of these repairs.
