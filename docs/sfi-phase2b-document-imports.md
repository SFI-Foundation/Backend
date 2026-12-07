> Storage paths below were migrated into the backend instance directory. See
> [current storage and deployment instructions](sfi-instance-storage.md).

# Phase 2B: private administrative document imports

This local branch `phase2/document-import-review` starts at main `ee9db26`, which
contains merged board review and Phase 2A #54. Its frontend counterpart starts at
`2602b9952` (merged #52). Use the paired frontend guide for localhost navigation.
No push, PR creation, merge or deployment is part of this implementation.

Interactive demonstrations and sample downloads are removed. Synthetic Word
generation lives only in tests/fixtures/documents.py and is never imported by an
application module. Existing private records and real pending reviews remain.

## Database and storage

Three additive tables are created explicitly by `model.sfi_import.upgrade(engine)`:

- `sfi_import_stages`: owner UUID, SHA-256, private storage name, processing lease,
  state/revision, immutable extraction/original proposal, edited proposal, original
  source rows, comparison fingerprint and snapshot, confirmation actor/time/result.
- `sfi_import_review_events`: actor/time/revision and correction deltas, retained
  separately from original values. Discard redacts uncommitted content/events.
- `sfi_import_test_sources`: canonical test to original source table/row references,
  including tests added or linked by staff. Phase 2A source rows remain unchanged.

Existing manufacturer/enrollment/product/material/classification/report/test/
coverage/source tables are reused. No automatic certification, outcome, formal
identifier, requirements or shared coverage is inferred. Before-images and reviewed
plans preserve correction provenance. Result counts cover core entity/coverage
operations; material/classification lines are included in product corrections.

`python scripts/prepare_document_review.py --source PRIVATE_PHASE2_DIRECTORY
--directory NEW_PRIVATE_PHASE2B_DIRECTORY` uses SQLite backup from a read-only
source, refuses an existing destination, creates the three tables on the copy and
copies private local config/credentials. Optional converter arguments are
`--converter`, `--converter-config`, and `--converter-library-path`. It never
reseeds or mutates the original database. The current preview uses the prepared
copy in `instance/sfi/archives/phase2b/`; actual records stay in `phase2/`.

Set `imports_enabled: true` and `import_directory` beside the private SQLite DB in
its restricted local JSON configuration. The existing `enabled: true`, long secret,
UID staff allowlist and password-authenticated Admin role are still required.
Storage rejects Git worktrees and uses directory 0700/file 0600. Upload spools,
worker JSON and temporary conversions use this directory, not public build paths.
Public `main.py` and default/production configuration register no import routes.
This phase deliberately supports only the explicitly enabled local SQLite service.

## Local parsing and limits

`manufacturer_documents.py` decodes into the existing Phase 2A `{paragraphs,tables}`
shape. `manufacturer_review.project()` uses `manufacturer_import.import_document()`
on a disposable in-memory scratch database, producing a proposed graph without
writing canonical records. The CLI also reuses the same Word decoder.

Validate actual OOXML ZIP and legacy OLE/WordDocument FIB signatures, rather than
trusting extension or MIME type. Reject encrypted, disguised/corrupted input,
unsafe ZIP paths/symlinks/macros/embeddings/external relationships, XML entities,
unsupported nesting and oversized spans. Limits: 8 MB/file, 10 active documents per
staff queue, 256 ZIP members, 32 MB expanded/8 MB per entry, compression ratio 200,
1,000 table rows/32 columns, 1 MB review JSON. Modern XML uses defusedxml.

Extraction runs locally in two bounded worker slots, 35-second wall timeout,
CPU 25 seconds, memory 768 MB. Legacy Word uses the configured local wvWare with
no graphics, no shell, no converter stdout/stderr in logs, 25-second wall timeout,
CPU 20 seconds/memory 512 MB/output 4 MB. Install `wv` or configure its explicit
binary/XML filter/library paths. Worker conversion receives a minimal environment,
never application secrets. Failed/expired processing leases can be retried after
45 seconds; tokens fence cancelled or superseded workers.

## API

All paths below are under `/api/sfi/private/imports`. Every route checks local
private configuration, authenticated allowlisted Admin and per-import ownership.
All responses are private/no-store, nosniff and no-referrer. Write requests require
`X-Requested-With: XMLHttpRequest`; private history search stays in POST bodies.

| Method/path | Behavior |
| --- | --- |
| GET `/capabilities` | Staff capability and queue/size limits |
| GET empty path | Current owner's recoverable queue |
| POST empty path | Validate/store one multipart `file`; identical uploads return the saved review |
| POST `/{id}/process` | Bounded local extraction into durable staging |
| GET `/{id}` | Original proposal, edited plan, validation, saved comparisons and provenance |
| PATCH `/{id}` | `{revision,plan}` optimistic save; never writes manufacturer records |
| POST `/{id}/compare` | `{revision}` refresh; changed canonical records invalidate prior link/correct authorizations |
| POST `/{id}/confirm` | `{revision}` validate all decisions and commit the entire reviewed graph atomically |
| POST `/{id}/cancel` | `{revision}` cancel/fence processing; retain review in history |
| DELETE `/{id}` | `{revision}` redact/remove uncommitted review and original file |
| GET `/{id}/original` | Authorized original download |
| POST `/history` | `{query,status,offset}` owner-scoped search, 50 results/page |

An import's original extracted plan never changes. Staff edits/correction reasons
are saved in a separate plan and delta history. Linking keeps existing values only
when explicitly acknowledged; correction requires a reason; canonical duplicates
cannot be recreated. Candidate reports never imply additional product coverage.
Unknown source/date interpretations can be explicitly retained as flagged.

Confirmation takes a SQLite write lock (`BEGIN IMMEDIATE`), checks revision and the
saved canonical catalog fingerprint, validates references/parent ownership/date/
coverage/duplicate decisions again, and writes all rows plus provenance/result in
one transaction. An exception rolls everything back. Fingerprinting conservatively
invalidates comparisons after any canonical change; refreshed link/correction
choices must be reviewed again. Source SHA and existing uniqueness constraints
plus serialization prevent racing duplicate imports. Repeated confirmations return
the stored result. No partial canonical writes happen during upload, processing,
save, compare, cancellation or history.

## Verification

```sh
PYTHON_DOTENV_DISABLED=1 SFI_DATABASE_URI=sqlite:// python -m unittest discover -s tests -v
python testing/test_sfi_settings_config.py
python testing/test_sfi_profile.py
```

`tests/test_document_review.py` uses only fictional Word documents and fresh private
SQLite fixtures. It covers single/multiple products, multiple/shared tests, merged
cells, multiline fields, unknown dates, malformed packages, real legacy OLE and
encryption flags, durable edits/history, explicit correction, stale snapshots,
concurrent/idempotent confirmation, cancellation fencing, rollback/recovery, and
unauthorized/foreign-owner access. The committed binary fixture has a documented
fictional origin/hash and fictional author metadata. No real source is used in tests.

Actual localhost Chromium/Windows verification runs against the disposable copy;
private real-record DOM is never captured in screenshots/traces. Fictional-only
mocked UI captures are kept outside Git. Final counts and the confidential-data
scan are recorded in the local verification report.

## Converter compatibility

wvWare 1.2.9 successfully processes the committed genuine Word 97 fixture through
the actual upload, review and confirmation workflow. A LibreOffice 24.2-generated
table was also tried: wvWare loops in `wvApplySprmFromBucket` while constructing
its paragraph/table properties. The bounded converter stops it and no canonical
records change. This is an upstream legacy-format compatibility limit; save those
documents as DOCX for review. No alternate canonical parser or cloud converter
was introduced. The Aspose evaluation tool used once to create the fictional
fixture is not a runtime dependency and is never called by uploads.


## Data cleanup and current operation

Verification records were removed only after a restricted SQLite backup and a
provenance manifest. Source hashes, immutable original proposals and committed
import results identified the complete fictional subgraph. The removal transaction
checked for mixed real/fixture associations, verified every other table unchanged,
and compared the surviving manufacturer graph with the independent Phase 2A DB.

The existing real pending review was retained byte-for-byte in its original/source/
reviewed fields; comparison metadata was refreshed through its authorized staff
API. Only proven fixture stages, events, source links and canonical records were
removed. Removed originals are quarantined beside the private backup, outside
active storage. Real import history/provenance remains persistent. No source row,
association or actual source document was inferred to be fictional from its name.

The running service uses actual current dates and exposes reminder previews only;
there is no delivery or scheduling route. Public/main configurations register no
private import routes. The existing /local-demo/ account selector, --demo-accounts
seeding and the interactive synthetic-data test server are retired. Fixtures and
synthetic accounts remain confined to isolated automated tests. See the paired
frontend guide for current 4500/8605 operation and the local verification report for
final results. No demonstration database is selected by the managed launcher.

Final removal, preservation and regression results: [administrative verification](sfi-phase2b-administration-verification.md).
