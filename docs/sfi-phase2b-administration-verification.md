> Storage paths below were migrated into the backend instance directory. See
> [current storage and deployment instructions](sfi-instance-storage.md).

# Phase 2B administrative verification — 2026-12-03

Both repositories remain on `phase2/document-import-review`. Changes are local;
no push, pull request, merge or deployment is authorized. Current operation and
direct links are in [administrative operation](sfi-phase2b-document-imports.md).

## Data preservation

The restricted pre-cleanup SQLite backup, uploaded originals and cleanup manifest
remain under `instance/sfi/backups/legacy/phase2b/backups/`, untracked by Git.
Removal was based on six known fixture hashes and immutable import confirmation
results, rather than manufacturer-name matching. The seven removed stages include
the fixture's previously discarded/cancelled reviews. Three fixture imports had
only created records; their provenance identifies the removed manufacturer graphs.

A fresh independent audit compared every row in all ten retained manufacturer
tables with the original private Phase 2 database. All rows match exactly:
3 actual manufacturers, 3 enrollments, 5 products, 11 reports, 12 tests,
8 product/test associations, 5 classifications, 8 variations, 3 source documents
and 19 source rows. The original database hash and all three supplied document
hashes are unchanged. The real pending review retains its original upload bytes,
extracted proposal, edited proposal and source rows. No real review was confirmed
or cancelled in the running database. SQLite integrity and foreign-key checks pass.
An additional verified private backup was made after the audit.

No actual record values, source filenames, credentials, screenshots or traces are
included in this report. Detailed evidence stays in restricted private storage.

## Regression results

| Suite | Result |
| --- | --- |
| Backend `tests/` discovery | 115 passed; 3 optional MySQL cases initially skipped |
| Those MySQL cases in a disposable MySQL 8.4 schema | 3 passed; no remaining untested MySQL cases |
| Backend configuration and PDF-ingestion tests | 17 passed |
| Backend isolated authentication/profile/settings tests, run directly | 22 passed |
| Complete frontend `npm test`, fresh production artifact | 170 passed, zero failures/skips |
| Frontend Python conversion/notebook tests | 6 passed |
| Rendered login/profile/gear HTTP bridges | 7 + 1 passed |
| Private-build administrative regression checks | 6 passed |
| Publication gates, actual Sass entry, scoped styles, redesign and paths | Passed |

The discovery-only profile-module skip is intentional; that module was separately
executed and all 22 cases passed. MySQL used an isolated memory-backed container;
it was stopped after verification. No application database was used by these tests.
Inherited Jekyll duplicate-post/route and Sass deprecation warnings remain.

## Browser and runtime results

Chromium used the actual frontend at localhost:4500. The live localhost:8605 API
passed guest denial, password authentication, real product selections,
manufacturer/program/search/status filters, shared-report display, real-date
reminder expansion, desktop/mobile layout, theme/accessibility settings and
sign-out clearing. The live import queue/history contains the retained real review
and no verification records. Its original download matches the supplied bytes.
All review tabs, history status filtering, empty results and private DOM clearing
passed, with no JavaScript exceptions.

Confirmation checks used the same frontend with API requests redirected to a
separate localhost:8615 service holding a disposable copy of the real database.
Real `.doc` upload/extraction, editable review, save/reload, separate original
values, duplicate links, explicit coverage decisions, unknown-date acceptance,
atomic confirmation, repeat confirmation and repeat-upload detection passed.
The manufacturer graph and shared associations remained identical after a fully
linked import. History persisted on reopening the SQLite database. A `.docx`
constructed from the real source extraction passed upload/review, cancellation
with retained history, and discard with redacted content and deleted private bytes.
These operations added no fictional manufacturer data. The temporary API was
stopped after verification.

The managed pair was restarted with `./start-sfi-board-review.sh restart` after
configuration changes. Process commands and `/proc` working directories identify
the actual Phase 2B worktrees, including uncommitted edits. Effective Jekyll
configuration is `_config.yml,_config.phase2b-local.yml`, development mode,
empty baseurl, polling, and API target `http://localhost:8605`. Backend uses the
private Phase 2B database, normal password authentication, staff allowlist and
stat reload with debugger disabled. Legacy Word conversion uses a restricted,
persistent local tool directory configured outside Git.

Reversible edits verified frontend regeneration, regeneration after restoration,
and backend stat reload. Original source bytes were restored. Both services remain
running. Windows PowerShell independently returned HTTP 200 for the dashboard
and backend health through localhost.

Fresh production and private development artifacts exclude fixture directories,
retired routes, sample downloads and confidential source values. Private views and
controllers remain absent from production. Production private opt-in is rejected.
Expiration uses the actual current date; simulation query parameters have no
effect. Reminder previews remain available and delivery remains disabled pending
SFI's notification policy.
