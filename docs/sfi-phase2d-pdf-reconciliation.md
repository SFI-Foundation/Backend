# Phase 2D current PDF reconciliation — 2026-12-04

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
