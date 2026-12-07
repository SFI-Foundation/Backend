> Storage paths below were migrated into the backend instance directory. See
> [current storage and deployment instructions](sfi-instance-storage.md).

# Phase 2D current PDF reconciliation — 2026-12-04

## Additional recovery and header handoff — December 4, 2026

This refinement starts from frontend `cc37a5165774a1f79b69d9f75c849cc5f4e72195`
and backend `639815b474865bcdd4cc80c3486277849538f6b4` on the existing
`phase2/administrative-record-management` branches. It supersedes the older
63-action availability counts below. All work remains local.

| Catalog measure | Before | After |
| --- | ---: | ---: |
| Canonical specifications | 111 | 111 |
| Approved PDF actions | 63 | 70 |
| Unavailable specifications | 48 | 41 |
| Rejected document states | 16 | 18 |
| Unchecked document states | 3 | 0 |
| Manual-review document states | 29 | 23 |
| Original archive PDFs | 80 | 80 |
| Canonical identities covered by the archive | 82 | 83 |

The additional archive identity is the reviewed 6.1W → 6.1 shared-document
relationship, not an additional archive file. None of the private archive
PDFs were published or used as a download fallback. The seven additional
actions use six additional public PDFs plus the already-approved 6.1 PDF.

### Recovered actions and evidence

| Specification | Verified official source | Canonical revision requirement |
| --- | --- | --- |
| 3.2 | [Technical bulletin](https://www.sfifoundation.com/wp-content/pdfs/specs/TechBulletin_3.2_022614.pdf), linked from [Guidelines/Bulletins](https://sfifoundation.com/guidelinesbulletins/) | February 26, 2014 |
| 6.1W | [Specification 6.1](https://www.sfifoundation.com/wp-content/pdfs/specs/Spec_6.1.pdf), explicitly shared by SFI's [auto-racing](https://sfifoundation.com/autoracing/), [drag-racing](https://sfifoundation.com/drag-racing/), [tractor](https://sfifoundation.com/tractor-pulling/) pages and current specification list | April 9, 2026; document contains the 6.1W adjustable-window section |
| 8.1 | [Official PDF](https://www.sfifoundation.com/wp-content/pdfs/specs/Spec_8.1_111202.pdf) | November 12, 2002 |
| 9.1 | [Official PDF](https://www.sfifoundation.com/wp-content/pdfs/specs/Spec_9.1_120602.pdf) | December 6, 2002 |
| 11.1 | [Official PDF](https://www.sfifoundation.com/wp-content/pdfs/specs/Spec_11.1_070901.pdf) | July 9, 2001 |
| 21.1 | [Official PDF](https://www.sfifoundation.com/wp-content/pdfs/specs/Spec_21.1_052300.pdf) | May 23, 2000 |
| 22.1 | [Official PDF](https://www.sfifoundation.com/wp-content/pdfs/specs/Spec_22.1_102504.pdf) | October 25, 2004 |

The five older full PDFs were missed by category-only discovery and malformed
relative links in the official [HTML list](https://sfifoundation.com/specifications-list/).
Their filenames were resolved into SFI's established PDF directory, then the
actual official bytes, specification headers, effective dates, final edits and
SHA-256 hashes passed the existing validator. The bulletin page was previously
excluded from discovery. 6.1W needed a narrowly reviewed alias; no general
suffix stripping or approximate identity matching was introduced.

### Remaining unavailable documents

The private reports contain one row for **every one of the original 48** and
one for each of the **remaining 41**, including archive match, official URL and
availability, expected/actual revision, original reason, action, publication
status and Jennifer input. Files are outside Git in
`instance/sfi/archives/phase2d/header-pdf-review/`:

- `all-48-reconciliation.html` / `.csv`
- `remaining-41-unavailable.html` / `.csv`
- `reconciliation.json` / `reconciliation-summary.json`
- `baseline.json`, `apply-baseline.json`, private database backups, original
  archive/source reconciliation, request evidence and cache, applied result,
  API verification and preservation audits.

Remaining categories are 16 genuine identity/effective/edit-date mismatches,
22 order-only chassis/tractor specifications, one unresolved legacy 20.1 base
identity, and two discontinued boat specifications. Jennifer/SFI input is
needed for 39 cases: reconcile the 16 revisions, establish an authorized current
public version of the 22 order-only documents, and resolve the legacy base
identity. The two boat entries (36.1 and 36.2) are explicitly discontinued on
[SFI's boat page](https://sfifoundation.com/boat-racing/) and inside their PDFs;
they remain rejected without requiring Jennifer to rediscover that fact.
The official [chassis page](https://sfifoundation.com/drag-racing-chassis/) and
[tractor page](https://sfifoundation.com/tractor-pulling/) describe purchase/order
resources; order forms, manufacturer lists and minor-update sheets are not
substituted for full current specifications. No purchase was made.

The supplied DOCX/PDF lists were freshly parsed, the 80 archive PDFs inspected,
and earlier reconciliation/validation results reviewed. The freshly downloaded
current official SpecList3.pdf matches the supplied source exactly. Its revision
conflicts therefore remain explicit; dates were not silently rewritten to make
additional files pass. No previous transport failure was falsely counted as a
revision fix.

### Maintenance safeguards

The existing explicit revalidation tool now supports:

```
python scripts/revalidate_catalog_documents.py \
  --database /absolute/private/prepared.db \
  --previous-validation /absolute/private/previous-validation.json \
  --report /absolute/private/recovery-result.json \
  --only-unavailable --include-legacy \
  --cache-directory /absolute/private/http-evidence
```

Dry-run is the default; `--apply` is explicit. Private HTTP caching lasts at most
one hour, verifies cached SHA-256, paces starts by 300ms, retries transient failures
once and does not retry definitive 404/410 responses. Existing host/redirect,
5s-connect/20s-read, 16MiB and 100-page bounds remain. Cache data never enters the
live PDF endpoint: it still fetches official bytes, rechecks current approval
and verifies the approved hash for every request.

The repair was first applied to a disposable copy. Immediately before the real
repair, a private full-database backup was taken; the tool also made its own
verified backup under a catalog write lock. Snapshot checks reject concurrent
catalog/mapping changes. All 63 original approved payloads are byte-identical.
Only `document`/`document_history` fields in the catalog overlay changed; the
three legacy-only identities received document-only overlays. Canonical rows,
counts and all other catalog fields are unchanged. Initial-review comparison
noticed independent account presentation-theme/appearance saves; those were
retained. All 30 non-catalog tables match the fresh pre-apply backup. Original
source files, manufacturer records, permissions, associations and audit history
are preserved; Import History/staging are empty and reminder delivery stays off.

### Verification

Final regressions passed: **216 frontend Node tests**, **172 backend tests**
(five opt-in MySQL cases skipped there and **all five passed separately**),
**25 isolated profile/settings tests**, and **17 configuration/PDF-ingest checks**
plus its intentional separately covered profile skip. The backend total is
177 discovered cases, including the seven new recovery/cache/alias/discontinuation
safeguard tests. Production build, default-off/exclusion gates, 36-partial Sass
scope and confidentiality scans passed. Navigation cleanup passed with zero
mutations and zero initial import-detail fetches. All 30 non-catalog tables
match the immediate pre-apply private backup; original independent presentation
saves made during review were retained. Original documents and all non-document
catalog values remain unchanged; all 63 original approval payloads are identical.

Exact changed files in this refinement:

Frontend:

- `_sass/sfi/components/_navigation.scss`
- `_sass/sfi/pages/_settings.scss`
- `assets/js/sfi/localization.js`
- `assets/js/sfi/navigation.js`
- `docs/sfi-phase2d-racing-themes-reader.md`
- `scripts/test-sfi-header-browser.cjs`
- `scripts/test-sfi-pdf-reader-browser.cjs`

Backend:

- `catalog.py`
- `catalog_import.py`
- `catalog_links.py`
- `catalog_review.py`
- `docs/sfi-phase2d-pdf-reconciliation.md`
- `scripts/revalidate_catalog_documents.py`
- `tests/test_pdf_recovery.py`

Both actual browsers
already passed all 3,456 header states and every recovered PDF's first/last-page
rendering and search. Full reader workflows passed for recovered 6.1W (13 pages)
and 8.1 (6 pages), including navigation, zoom/fit, thumbnails, rotation, fullscreen,
search/highlights, permitted download/print initiation, cancellation, Spanish,
mobile layout and all 24 theme/mode combinations. All 111 API checks passed:
70 approved approval/PDF endpoints with matching approved bytes, and 41 denied
approval/PDF endpoints. No physical print jobs or private-archive exports occurred.

Current review services remain `http://localhost:4500/sfi-specs/` and
`http://localhost:8605/api/sfi/health`. No push, PR, merge, deployment or Phase 2E.

## Earlier 63-action reconciliation (historical)

The private Phase 2D catalog inherited the Phase 2A smoke-prepared document states:
1.1 and 3.3 verified, 16 needing review, 90 metadata entries not checked. The public
canonical list adds three legacy identities without metadata: 111 total, 93 not
checked before repair. Earlier Phase 1 review had verified 63 current official PDFs.
The original archive and both source lists remain present and unchanged.

A fresh private source reconciliation confirms 220 observations, 108 full list
identities, 112 repeated/variant observations, 80 archive PDFs, 79 list matches using 78 distinct archive PDFs,
29 list identities without archive matches and two archive documents absent from
the lists. Against all 111 canonical identities, 82 have archive matches (shared
20.1 age/rating mappings count separately), 29 do not, and no archive identity is
unmatched. The two absent from the lists exist as legacy canonical identities;
this supplies no missing revision/publication approval. Prior 106/77 figures were
already superseded by the corrected identity handling described in Phase 1 docs.

The explicit private-database maintenance tool is:

```
python scripts/revalidate_catalog_documents.py \
  --database /absolute/private/prepared.db \
  --previous-validation docs/sfi-phase1-link-validation.json \
  --report /absolute/private/current-validation.json
```

Without `--apply`, it only validates/reports. Applying requires the explicit private
SQLite path, captures a raw metadata snapshot before network work, creates a private
backup, and rechecks that snapshot under `BEGIN IMMEDIATE`. Concurrent edits or
revocations abort the repair. Only `document` and `document_history` are updated;
no catalog reimport, schema migration, manufacturer write or archive publication
occurs. Historical URLs seed discovery but their prior approval status cannot
approve current content. Every positive result requires fresh official-host,
content identity, revision/effective-date and SHA-256 evidence from the existing
validator. Negative current evidence remains unavailable, and prior evidence stays
in append-only document history.

The actual repair evaluated 80 official candidate URLs: 63 identities freshly
verified, 16 rejected, 29 needing review, plus the three legacy-only unchecked
identities. Current approved actions increased from two to 63: 61 restored. All
63 actual `/api/sfi/specs/{id}/pdf` responses returned PDF bytes matching the newly
approved SHA-256. Unavailable identities still have no action. Private archive
files are never used as a public download fallback.

The PDF endpoint now refreshes canonical approval after fetching an official PDF
and rejects changed/revoked URL approval. When the saved validator supplies a
SHA-256, changed bytes return 502 and require review. This does not automatically
approve or revoke anything. The frontend viewer's visual interface is retained;
its render lifecycle now settles cancelled tasks before reusing the canvas.

Tests cover fresh evidence only, dry-run/network failure, snapshot conflicts,
wrong/incomplete revisions, preservation/backup permissions, changed PDF bytes,
and revocation during a fetch. Full backend regression includes isolated SQLite
and disposable MySQL migration/restart/transaction/authorization suites. Exact
final regression and browser results are recorded in the paired frontend final
review and the local handoff.

Before/after private fingerprints prove all 30 other tables unchanged and every
non-document value in 108 catalog payloads unchanged. Sources, manufacturer data,
associations, permissions and audit history are intact. Import History and staging
remain empty. Backups, detailed reports, documents and databases stay outside Git.
No push, PR, merge, deployment, Phase 2E work or notifications occurred.
