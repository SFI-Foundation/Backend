# Phase 2C: manufacturer accounts and access permissions

This local feature starts from merged Phase 2B on backend main `36089f4` and
frontend main `97a6713b9`. Both isolated worktrees use
`phase2/manufacturer-account-access`. No push, PR, merge or deployment is part of
this phase. Phase 2A canonical identities, Phase 2B staging/history, existing
password authentication, profiles, preferences and staff authorization are reused.

## Access model and migration

`model/sfi_manufacturer_access.py` adds two tables without changing existing ones:

- `sfi_manufacturer_access`: one current request/association per registered user,
  existing manufacturer foreign key, pending/approved/rejected/revoked status,
  company claim, business email, position, additional verification, revision,
  request/update dates, approval date/actor and most recent review date/actor.
- `sfi_manufacturer_access_events`: append-only application audit history with
  account/actor references, timestamp, revision, action, before/after values and
  staff-only reason. There are no event editing or deletion endpoints.

The user uniqueness constraint allows many users per manufacturer while limiting
each account to one current organization. Database checks require a real
organization, approving account and approval timestamp for approved/revoked rows;
all decisions require review accountability. Pending/rejected rows are unassigned.
Foreign keys prevent dangling users, organizations or audit actors. Resubmission
resets the current grant to pending while retaining prior decisions in the ledger.

The migration is additive and repeatable. Run explicitly against an existing
private SQLite path, outside every Git worktree:

```sh
PYTHON_DOTENV_DISABLED=1 SFI_DATABASE_URI=sqlite:// \
  venv/bin/python scripts/migrate_manufacturer_access.py --database PRIVATE_DATABASE_PATH
```

It uses SQLite backup before any DDL, restricts backup permissions, and never
creates accounts, organizations or approvals. `upgrade(engine)` also supports
existing MySQL schemas; its repeatability, Unicode, approval checks, unique user
constraint, foreign keys, audit persistence and revocation are tested in a
dedicated disposable MySQL 8.4 schema. MySQL DDL is not transactional. No destructive
downgrade is offered; older code can ignore the additive tables without deleting
access history. The currently enabled private application remains SQLite-only,
matching the existing Phase 2B importer and production exclusion policy.

## Permission matrix

| Account | Own request/status | Organization portal | Directory and access management | Staff importer/dashboard |
| --- | --- | --- | --- | --- |
| Guest | Sign-in required | Denied | Denied | Denied |
| Registered, no request | Submit own claim | Denied | Denied | Denied |
| Pending/rejected/revoked | Own claim/history; update/resubmit | Denied | Denied | Denied |
| Approved manufacturer | Own approved status | Read-only, approved organization only | Denied | Denied |
| Admin outside staff UID allowlist | Own request/status | Requires separate approval | Denied | Denied |
| Allowlisted SFI Admin or administrators-group member | Own request/status | Uses staff dashboard | Staff access | Staff access |

The existing general administration/group/gear permissions remain unchanged.
Manufacturer grants never add a user role/group or administrative permission.
Onboarding manufacturer/staff selections, company names, email domains and job
titles are unverified claims. No automatic directory match or organization creation
occurs. Staff must explicitly select an existing canonical manufacturer and record
a reason. A staff account cannot approve/reject/revoke its own request.

## API

All feature routes are below `/api/sfi/private`, registered only by the explicitly
enabled private local factory with `accounts_enabled: true`. Public/default/
production startup registers none. Local Host/peer/origin restrictions, existing
session/JWT authentication and private/no-store responses apply. Mutating requests
and POST searches require the trusted localhost Origin plus
`X-Requested-With: XMLHttpRequest`. SQL failures return fixed messages without
parameters or document content.

| Method and suffix | Authorization / behavior |
| --- | --- |
| GET `/manufacturer-access` | Current user's claim/status and verified permission summary; never directory entries, internal notes or another account |
| POST `/manufacturer-access` | Current user only; company_name, business_email, position, verification, revision; pending update or resubmission; unknown identity/role/status fields rejected |
| POST `/manufacturer-accounts/search` | Staff only; query/status/offset search, 25 rows/page; filtered `total` and `unfiltered_total` request counts |
| GET `/manufacturer-accounts/organizations` | Staff only; existing organization IDs/names for explicit association |
| GET `/manufacturer-accounts/{id}` | Staff only; account claim, status, assignment and complete decision history |
| POST `/manufacturer-accounts/{id}/decision` | Staff only; revision, action, manufacturer_id, reason; approve/reject pending or revoke approved; stale revisions fail |
| GET `/manufacturer-portal` | Current approved organization projection and scoped counts |
| POST `/manufacturer-portal/search` | Same approval check; query only; scoped product search |
| GET `/manufacturer-portal/manufacturers/{id}` | Current approved organization only; others 404 |
| GET `/manufacturer-portal/products/{id}` | Product must join an enrollment in the approved organization; others 404 |
| GET `/manufacturer-portal/reports/{id}` | Report must belong to the approved organization; others 404 |
| GET `/manufacturer-portal/expirations` | Approved organization's current-date expiration summaries only |

The shared profile response adds `manufacturer_access` only when this local
feature is enabled. It contains verified staff/can_view/status/revision flags,
not an organization directory. Registration reuses the existing user creation
handler through a narrow POST-only adapter; user/role listing and mutation are
not exposed by that adapter. Existing group/gear administrative blueprints are
registered locally so the current admin portal remains usable. No seed groups,
users or grants are created at startup.

## Enforcement and disclosure

The association is read from the database for every portal request. Organization
membership is never accepted from the token, query, body or frontend state.
Revocation immediately blocks subsequent API requests from already authenticated
JWT and Flask sessions. The frontend rechecks on focus and every five visible
seconds, clears private DOM on loss of access, and fences late responses after
logout/account changes. A record already delivered to an authorized browser
cannot be recalled, but no new read is authorized after revocation.

Products, programs, reports and tests are restricted by SQL predicates before
serialization. Associations validate ownership at both ends, excluding even a
malformed cross-organization legacy link. Counts, search, expiration summaries and
shared-report models use that scoped graph. DTOs explicitly omit source filenames,
hashes, source rows, raw extraction, internal review flags/basis, staff reasons,
import provenance and internal identity keys. Manufacturer records are read-only;
portal mutation methods are 405. The existing staff dashboard/import API still
requires an allowlisted administrator and rejects manufacturer users.

Decisions and their audit event share one transaction. SQLite uses BEGIN IMMEDIATE;
the shared transaction helper and SELECT FOR UPDATE serialize staff decisions.
Current revision/status are checked under that lock. Failed audit writes roll back
the grant, and racing decisions yield one winner plus a stale-decision response.

## Interface and review

- `/sfi-profile/` links to the access request/status from the existing account
  page. Saved onboarding company/title may prefill a new request as unverified text.
- `/sfi-manufacturer-access/` contains the request and owner-only status/history.
- `/sfi-manufacturer-accounts/` is the staff account queue, status/search filters,
  existing-organization selection, explicit decisions and approval history.
- `/sfi-my-manufacturer/` is a single read-only company view with product/test and
  expiration anchors. It shares the current SFI visual system and account navigation.
- The admin portal and existing staff manufacturer dashboard link to Manufacturer
  Accounts. Server-verified permissions choose the account menu/sidebar links.

Private interfaces provide local English/Spanish labels without translating or
transmitting confidential values. Source text stays unchanged. Light/dark themes,
existing accessibility preferences, responsive layouts, keyboard menus, visible
focus, loading/empty/error/denied states and session clearing remain supported.
No private records, credentials, drafts or searches are saved in browser storage.

To review staff behavior, sign in normally with the existing privately stored staff
credentials and open Manufacturer Accounts. Its initial empty state is intentional.
To review an applicant, use a real registered account and submit actual affiliation
details. Only a separately authorized staff account may select and approve an
existing organization. Approved users use My Manufacturer; rejected/revoked users
return to Request Status and may provide revised verification. No real external
accounts have been approved or associated during implementation. No invitations,
approval emails, reminders or notification scheduling are sent.

## Automated verification

Use `python -m unittest discover -s tests -v`, the existing direct isolated profile
runner/configuration tests, `npm test`, frontend Python tests, publication gates,
Sass/redesign/path checks, and both rendered Flask bridges. Set disposable
`SFI_QA_MYSQL_URI` for existing catalog cases and a separate
`SFI_QA_ACCESS_MYSQL_URI` with database prefix `sfi_phase1_qa_access` for new access
migration checks. These tests never select a customer database.

For full browser coverage, `testing/manufacturer_access_browser.py --source
PRIVATE_PHASE2C_DIRECTORY --directory NEW_PRIVATE_TEST_DIRECTORY` creates a
restricted database/upload copy and test configuration, then serves only
localhost:8615. It creates no users in the source. The paired frontend's
`scripts/test-sfi-manufacturer-access-browser.cjs` requires that explicit isolated
configuration through `SFI_ACCESS_TEST_CONFIGURATION`; it uses the actual frontend
4500 and redirects only its automated browser context to the isolated API.
It creates disposable accounts through normal registration and tests pending,
staff decisions, multiple users per manufacturer, two-organization direct/API
isolation, read-only access, bilingual labels, dark theme, keyboard/mobile,
active-session revocation, resubmission, persistence and logout clearing.
No confidential screenshots or traces are captured. Stop the isolated API afterward.

The live 4500/8605 pair is never used for authorization mutations. Its database is
a separately backed-up Phase 2C copy; every pre-existing table and pending upload
was checked against the private baseline. Actual source databases and documents
remain intact. Final results are recorded in the paired local verification report.

Final local results, preservation audit and exact changed-file list: [Phase 2C verification](sfi-phase2c-verification.md).
