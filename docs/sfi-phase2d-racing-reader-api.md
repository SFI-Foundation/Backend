# Phase 2D racing preferences and reader publication checks

## Final twelve-theme compatibility refinement

Supersedes the earlier 41-team contract below. Canonical IDs are
`sfi-classic`, `nascar`, `indycar`, `imsa`, `nhra`, `ihra`, `arca`,
`rally-racing`, `dirt-track-racing`, `kart-racing`, `powerboat-racing`,
`tractor-pulling`. All 40 non-default team IDs, eight noncanonical old-series
IDs and seven generic values remain accepted and normalize to these themes.
The other four old series IDs and SFI Classic are already canonical.
The exact 41-team, 13-series and generic/OCS mapping tables are in frontend
`docs/sfi-phase2d-racing-themes-reader.md` under “Exact migration mapping”.

Old generic `accent` and `theme` preferences supply canonical identity and
appearance only when their explicit replacements are absent. GET returns
normalized values without updating saved data/revisions. PATCH validates old
and new schemas, preserves unrelated fields, writes normalized supplied values,
and retains revision-conflict protection. No schema migration, live bulk write,
manufacturer mutation or approval change is included. Reminder delivery stays
disabled, production flags remain default-off, and mutations use disposable DBs.

Final verification: 25 isolated profile/settings tests passed, including all
36 canonical appearance saves and every alias/generic migration, no-write reads,
strict validation, account isolation, restart persistence and revision conflicts.
Backend discovery passed 165 checks with five MySQL opt-in skips; all five MySQL
checks passed separately on fresh disposable schemas. Configuration discovery
passed 17 with the intentional separate-profile skip. Frontend regression passed
216 checks. Actual Chromium/Windows Edge passed all 24 light/dark theme states,
account synchronization/conflicts, the reader and public/staff layouts. All 63
approved PDF actions passed; 111/63/48 availability remains unchanged. Production
exclusion and confidentiality audits passed. All 31 live preview tables, including
account settings, compare equal to the pre-change copy. Source documents, audit
history, empty imports and disabled reminder delivery are preserved.

Changed backend files: `api/sfi_settings.py`, `testing/test_sfi_profile.py`,
`docs/sfi-phase2d-racing-reader-api.md`.


## Earlier team-theme preference refinement (historical)

The earlier selector supported SFI Classic plus the 40 requested team palettes,
using 41 namespaced IDs defined by `ENUMS['racingTheme']`. The version-1 account
settings API, strict value validation and optimistic concurrency remain intact.
All 12 obsolete series identifiers remain accepted as aliases; generic
`theme`/`accent` compatibility is retained. Responses normalize obsolete team
IDs on read without updating the stored row or its revision. New saves persist
canonical requested choices. No schema migration or bulk preference rewrite is
performed. No manufacturer, source, permission or audit data is changed.

The isolated profile/settings suite passed 24 tests, including 123 canonical
team/appearance save combinations, every legacy-series alias, invalid types,
revision conflicts, persistence and a direct no-write-on-read check. The full
backend discovery passed 165 non-MySQL cases; all five MySQL cases passed on
new disposable schemas. Configuration discovery passed 17 cases and delegates
the profile runner to its separate invocation.

The 111 / 63 / 48 specification/PDF baseline and every approved byte/approval
action were reverified. Reader actions, printing, revocation and publication
policy are unchanged. All 30 business tables and source files remain preserved;
valid presentation preference saves are retained. Live Import History remains
empty and reminder delivery remains disabled.

Files changed for this refinement:

- `api/sfi_settings.py`
- `testing/test_sfi_profile.py`
- `docs/sfi-phase2d-racing-reader-api.md`

The frontend's existing racing-reader report now begins with the current 41
team palettes, compact selector/profile, disclosure replacements, original
transparent-logo reuse, browser/regression evidence and complete frontend file
list. Earlier reader-approval investigation details below remain historical.
No push, PR, merge or deployment is included.

## Earlier reader extension (historical)


This local extension keeps `phase2/administrative-record-management` and the
existing private-development gates, authorization and database. It adds no
schema migration, approval, import, account or manufacturer fixture to the live
database. No push, PR, merge, deployment or reminder delivery is included.

## API changes

Authenticated `/api/sfi/settings` accepts the existing version-1 envelope with
two additional strict fields:

- `racingTheme`: `sfi-classic`, `formula-1`, `nascar`, `indycar`, `wec`, `imsa`,
  `wrc`, `formula-e`, `nhra`, `gt-racing`, `formula-drift`, `motogp`,
  `off-road-baja`.
- `appearance`: `light`, `dark`, `system`.

The existing JSON column, current-user authorization and revision conflict
response are reused. Legacy `theme`/`accent` fields remain accepted for old
clients. The frontend safely migrates old guest/account/import configurations;
no bulk rewrite of saved account preferences is performed.

Public read-only `GET /api/sfi/specs/{id}/pdf/approval` returns only `id`,
opaque SHA-256 `revision`, `download_allowed`, and `print_allowed`. The revision
binds canonical identity, current revision date and approved document metadata.
The existing no-store catalog response policy applies. Unavailable, archived,
unknown and revoked specifications return 404. No private source path,
archive document or approval evidence is exposed.

The existing PDF endpoint remains the only byte-serving path. Its publication,
revision identity, approved origin, byte-hash and revocation checks are
unchanged. Reader actions check the publication fingerprint; download/print
refetch approved bytes. This endpoint does not grant publication permission.

## Verification

- Full backend suite: 170 passed, no skips, including SQLite and five MySQL
  migration/constraint/concurrency/rollback cases on three disposable schemas.
- Isolated profile suite: 23 passed, including all 13 themes × three modes,
  strict-value rejection, cross-device/restart persistence and stale revision
  protection.
- Configuration suite: 17 passed, one intentional profile-import skip;
  the actual profile suite ran separately as above.
- New catalog test verifies minimal no-store approval response, changed
  fingerprint/policy flags and revoked/unknown 404 responses.
- Actual localhost: all 63 approved document endpoints and corresponding
  publication checks passed, including approved byte fingerprints.
- Canonical baseline before/after remains 111 specifications, 63 approved PDF
  actions and 48 unavailable. All catalog rows are unchanged.
- Linux Chromium and Windows Edge exercised actual reader actions and account
  preferences through normal localhost pages. All account/manufacturer/import
  mutation tests used the disposable database, never the live records.
- Live preservation checks show all 30 business tables unchanged. The separate
  account-settings table retains one existing account's new theme/appearance
  saves; all unrelated preference values remain unchanged. Source fingerprints,
  associations, permissions and audit history are intact; Import History and
  staging artifacts remain empty.

The frontend report `docs/sfi-phase2d-racing-themes-reader.md` documents the
13 palettes, migration, actual OCS upstream/license investigation, reader
controls, browser evidence, confidentiality scan, public-only screenshots and
remaining browser/printing/CDN limits. Both localhost services remain on the
actual Phase 2D worktrees at frontend 4500 and backend 8605.

## Complete changed-file list

### Follow-up review, December 4, 2026

The racing preferences and approved-document API were reverified on the same
Phase 2D branch. All 63 byte/approval actions passed and the canonical 111/63/48
availability baseline remains unchanged. The 23 isolated profile/settings
tests passed, including all 13 themes in all three appearance modes.

The administrative state migration now explicitly imports the existing
`ImportStage` model before resolving its audit foreign key. Previously an
independent MySQL run depended on another test importing that model first.
All five MySQL migration/concurrency/rollback checks now pass independently
on fresh disposable schemas. This registers model metadata only; it performs
no startup DDL or live data changes.

The complete backend discovery passed its 165 non-MySQL checks; the five
opt-in MySQL checks passed in the separate disposable-schema run. Configuration
discovery passed 17 checks with its intentional separate-profile skip.
All 30 business tables, account permissions, source documents and audit values
remain unchanged. Live Import History and staging storage remain empty.

Additional files in this follow-up: `model/sfi_record_management.py` and this
report. The frontend report documents the corresponding mobile-reader fix and
Chromium/Windows Edge verification. All work remains local.

### Original extension files

- `api/sfi_settings.py`
- `api/sfi_spec.py`
- `docs/sfi-phase2d-racing-reader-api.md`
- `testing/test_sfi_profile.py`
- `tests/test_phase1_catalog.py`
