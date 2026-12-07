> Storage paths below were migrated into the backend instance directory. See
> [current storage and deployment instructions](sfi-instance-storage.md).

# Phase 2C local verification — 2026-12-03

The isolated backend/frontend branches are both `phase2/manufacturer-account-access`,
based on latest origin/main at preparation time: backend `36089f4ac7f9c1b6da8336949dede0395bac0410`
and frontend `97a6713b954a5b3a57142969f1ce4da0f964bd02`. No push, PR, merge,
production deployment, live external association or notification was performed.
See [implementation and permission matrix](sfi-phase2c-manufacturer-access.md).

## Manufacturer Accounts correction — 2026-12-03

The real authenticated staff session returned successful access, organization and
account-search responses with no JavaScript exceptions. The completed status text
was being restored to “Checking access…” by localization because its translation
attribute still held the initial loading key. Status updates now keep that key and
text synchronized. Explicit loading, authorized, unauthorized and connection-error
states include bounded requests, retry recovery and stale-search protection.

Staff search additionally returns `unfiltered_total`, behind the existing staff
authorization. This distinguishes an empty database (“No manufacturer access
requests yet”) from empty filtered results (“No accounts match your filters”).
Empty views hide the review panel and disable unavailable pagination. English and
Spanish labels and existing theme variables are retained. No migration is needed.

Verification for this correction:

- Complete frontend Node suite: 184 passed; production exclusion checks passed
  against a fresh production build.
- Backend access suite: 17 SQLite cases passed; the optional MySQL migration case
  was skipped because no disposable MySQL URI was configured for this rerun.
  Database migrations and authorization rules are unchanged by this correction.
- Isolated browser workflow: approval, rejection, revocation, search/status filters,
  multiple users per manufacturer, organization isolation, localization, dark theme,
  keyboard/mobile behavior and logout clearing passed with no page exceptions.
- Actual Windows Edge on 4500/8605: normal staff sign-in, successful private API
  responses, stable empty state after session refresh/translation, English/Spanish,
  responsive layout, disabled pagination and hidden review panel passed. Separate
  browser-only simulated delays, 401/403 and connection failures verified state
  transitions and retry recovery without live account mutations.
- All 27 existing table fingerprints, original source database/documents and pending
  upload hashes match the preservation baseline. SQLite integrity and foreign keys
  pass. The running database still has zero access requests and access events.
- Changed source and build artifacts passed the private-data/credential audit.
  No screenshots, credentials, databases or real record values were committed.

The actual Phase 2C worktrees remain served on 4500/8605. Review at
<http://localhost:4500/sfi-manufacturer-accounts/>. This correction is committed
locally only; no publication or live approval was performed.

## Results

| Verification | Final result |
| --- | --- |
| Complete backend regression discovery | 136 passed, no failures or skips |
| Included access authorization/migration cases | 18 passed, including a new MySQL case |
| Included existing MySQL catalog migration/concurrency cases | 3 passed |
| Backend configuration/PDF ingestion | 17 passed |
| Direct isolated authentication/profile/settings suite | 22 passed |
| Complete frontend Node discovery | 179 passed, no failures or skips |
| Frontend Python conversion/notebook tests | 6 passed |
| Rendered authentication/profile and gear bridges | 7 + 1 passed |
| Production build, publication gates, real/scoped Sass, redesign and paths | Passed; 15 pages / 583 navigation and asset targets |
| Real Linux Chromium account workflow on disposable database | Passed |
| Actual Windows Edge on required localhost pair | Passed, no record or grant mutations |
| Staff Word importer with Phase 2C enabled | Passed on isolated copy |
| Public specification search and approved PDF viewer | Passed with actual PDF bytes, canvas rendering, zoom and close |
| Source regeneration, restoration and backend stat reload | Passed with reversible edits; original bytes restored |

The configuration discovery intentionally skips the profile runner module; its
22 cases were executed directly. The initial MySQL check correctly rejected an
invalid grant with the driver's OperationalError class; the assertion was corrected
for that native driver classification, then the entire 136-case suite passed.
Browser harness checks were corrected to follow existing registration onboarding
and open the collapsed mobile navigation before keyboard interaction.

## Security and isolation

Tests cover anonymous denial, unverified/pending/rejected/revoked claims, a
manufacturer self-reported role and staff onboarding selections, unlisted Admins,
strict request fields, origin/write guards, stale revisions, self-review rejection,
explicit organization selection, multiple approved users per organization,
independent organizations, modified IDs, queries and filters, safe projections,
aggregate counts, shared-report ownership at both ends, read-only methods, and
staff importer rejection of manufacturer accounts. Failed audit writes roll back
access changes; concurrent staff decisions have one audited winner.

Revocation was checked against existing JWT and Flask sessions. The browser clears
previously delivered company records on revocation, logout and page hiding, fences
late responses, reauthorizes history restores and restarts periodic checks.
Approved, revoked and pending states persisted across an actual API process restart.
Manufacturer responses exclude internal notes, source documents/metadata and staff
reasons. No private browser screenshots or traces were recorded.

The Linux browser used the actual frontend on 4500 with its test context alone
redirecting API calls to a separate 8615 service. That service held a disposable
copy and accounts created through normal registration. It verified the full
request/approval/rejection/resubmission flow, shared organization users, direct
API isolation, read-only portal, local English/Spanish labels, dark theme,
keyboard/mobile navigation and active-session revocation. Staff importer tests used
that same isolated API and confirmed linked transactions without changing the
canonical graph. The temporary API and MySQL container were stopped afterward.

Windows Edge used the actual 4500/8605 pair without mock routes. It verified normal
staff password authentication, the real empty account-management view, staff menu,
Spanish labels, mobile layout, all five retained product models and the real
pending import. Public search/PDF rendering was additionally verified in Linux
Chromium against the actual API and public document. Existing preferences and
account authorization remain covered by isolated regression and HTTP bridge suites.

## Private preservation and artifacts

Before migration, the source private Phase 2B database was backed up and copied to
restricted Phase 2C storage. The explicit additive migration backed up that copy
again before DDL. Every pre-existing table was fingerprinted before/after, including
users, profiles/preferences, manufacturers, products, reports, associations, sources,
import history and pending staging. All match exactly. Original source database
and document hashes and pending upload bytes remain unchanged. SQLite integrity
and foreign-key checks pass. The live access and audit tables are empty: no
synthetic accounts, real external approvals or invitation records were seeded.

All changed source/staged blobs and production/private-site artifacts were checked
for actual record values, private source names/hashes, database files, known private
credentials, provider-secret patterns and confidential captures. No findings remain.
The only synthetic records/accounts used are isolated test inputs. Both builds
exclude tests and fixtures. Default/production output excludes all private account,
manufacturer and import views/controllers; production opt-in is explicitly rejected.
No sample documents, demo routes, simulated dates or delivery controls were added.
Detailed private audit/baseline data, credentials, uploads and backups stay outside Git.

## Managed preview and review

The root `./start-sfi-board-review.sh restart` adapter and primary frontend GNUmakefile
now select the actual Phase 2C worktrees and `instance/sfi/archives/phase2c/` database.
Process command/cwd inspection and `make preview-status` confirm that selection.
Jekyll uses development mode, empty baseurl, polling and
`_config.yml,_config.phase2c-local.yml`; the backend uses stat reload with debugger off.
The preview remains running at:

- Staff Manufacturer Accounts: <http://localhost:4500/sfi-manufacturer-accounts/>
- Manufacturer Access Request / status: <http://localhost:4500/sfi-manufacturer-access/>
- Approved organization portal: <http://localhost:4500/sfi-my-manufacturer/>
- Staff Manufacturer Dashboard: <http://localhost:4500/sfi-manufacturer-records/>
- Import Records: <http://localhost:4500/sfi-import-records/>
- Import History: <http://localhost:4500/sfi-import-history/>
- Profile / preferences: <http://localhost:4500/sfi-profile/> / <http://localhost:4500/settings/>
- Backend health: <http://localhost:8605/api/sfi/health>

Use the existing private staff credentials for staff review. The account queue is
intentionally empty. Real applicants register/sign in normally and submit their
actual affiliation. Staff review and select an existing company; approved users
receive their own read-only view. Pending/rejected/revoked accounts see only their
request status and cannot use staff tools or the portal. All these account types
can be replayed with the documented isolated browser helper without creating
fictional users in the live preview. No role-switch or demonstration controls exist.

## Limitations

This remains an explicitly enabled local development feature; production deployment
and broader database/runtime support are not introduced. Each user has one current
organization; an organization supports multiple users. Staff performs affiliation
verification manually; email-domain matching is not proof of identity. A staff
account cannot review its own request. Legacy Word converter compatibility and
inherited ORM/Jekyll/Sass warnings remain. Notifications and reminders remain
undelivered pending SFI policy. No real manufacturer accounts were approved for review.

## Changed files

### Backend

- `README.md`
- `api/sfi_manufacturer_access.py`
- `api/sfi_manufacturer_portal.py`
- `api/sfi_profile.py`
- `docs/sfi-phase2c-manufacturer-access.md`
- `model/sfi_manufacturer_access.py`
- `scripts/manufacturer_local.py`
- `scripts/migrate_manufacturer_access.py`
- `scripts/phase1_local.py`
- `testing/manufacturer_access_browser.py`
- `tests/test_manufacturer_access.py`
- `docs/sfi-phase2c-verification.md`

### Frontend

- `README.md`
- `_config.phase2c-local.yml`
- `_config.yml`
- `_includes/sfi/nav.html`
- `_internal/manufacturer-access-i18n.js`
- `_internal/manufacturer-access-nav.js`
- `_internal/manufacturer-access.css`
- `_internal/manufacturer-access.js`
- `_internal/manufacturer-access.md`
- `_internal/manufacturer-accounts.md`
- `_internal/manufacturer-portal.md`
- `_internal/manufacturer-records.md`
- `_layouts/sfi.html`
- `_plugins/private_manufacturers.rb`
- `docs/sfi-phase2c-manufacturer-access.md`
- `navigation/admin.md`
- `navigation/sfi-profile.html`
- `scripts/sfi-phase2-preview.py`
- `scripts/test-sfi-import-gates.rb`
- `scripts/test-sfi-manufacturer-access-browser.cjs`
- `scripts/test-sfi-manufacturer-access.mjs`
- `docs/sfi-phase2c-verification.md`
