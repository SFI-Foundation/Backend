# SFI catalog and revised PDF process

The current website uses normal authenticated administration. Former meeting-only
fixtures and launch instructions are retired. See [manufacturer administration](sfi-phase2b-document-imports.md) for the private local service.

## Current implemented process for a revised specification PDF

This is the repository's existing technical publication gate. Jennifer's approval
of SFI's operational ownership and business policy is still needed; this document
does not claim that approval has already occurred.

1. Obtain the authoritative revised PDF and updated specification lists from the
   responsible SFI owner. Preserve originals privately, with revision provenance.
   **Jennifer:** confirm the owner, approval authority and authoritative dates.
2. Update the private source set (`SpecList.docx`, `SpecList3.pdf`, `Specs.zip`)
   consistently. Run `scripts/import_sfi_catalog.py --dry-run` with an explicit
   source directory and private report path. Review conflicts, unmatched identities,
   hashes and effective/edited/revised dates. Strict mode is a review gate, not
   permission to infer missing information. **Jennifer:** resolve conflicting
   revisions, rating details or recertification values before accepting them.
3. Publish through the existing official SFI publication channel, using an
   authorized document owner. A local private PDF alone does not authorize a link.
   **Jennifer:** confirm replacement/publication and historical-retention policy.
   Hosting copies in this application remains unimplemented pending permission and
   access decisions. Do not place private PDFs in Jekyll assets or a public repo.
4. Apply reviewed metadata through the existing importer to an explicitly selected,
   prepared/migrated database. Alternatively an authorized admin can edit the
   existing canonical record's revision/effective/PDF fields. There is no new
   upload screen. Actual number/revision/effective-date/PDF-path changes revoke
   document approval (`needs_review`); normalized no-op saves and product-only
   edits preserve it. Canonical edits cover the related legacy rows.
5. Revalidate official links against the updated reviewed metadata using the
   existing standalone validator. It discovers official pages, restricts HTTPS
   redirects/hosts and response size, checks PDF bytes, identity, filename and
   revision dates, then persists the result only if the database snapshot still
   matches. Example, using the freshly generated importer report:

   ```bash
   python scripts/validate_sfi_links.py \
     --import-report /tmp/revised-spec-import.json \
     --report /tmp/revised-spec-public-validation.json \
     --database sqlite:////tmp/revised-spec-review.db
   ```

   Only `verified_current` plus a validated official `view_spec_url` produces the
   public PDF action. A newer public PDF that disagrees with the list needs review;
   matching a date string alone cannot restore historical approval. Failed checks,
   definitive missing files and mismatches revoke the action. A nonzero validator
   exit can mean the revocation was successfully saved, not rolled back.
6. Verify through public `/sfi-specs/`: correct metadata, one canonical result,
   approved PDF opening or visible unavailability, and optional category filters.
   Archive/restore retains history; restore requires fresh approval. Catalog
   responses use `Cache-Control: no-store`. Revalidate near any eventual release
   because approval evidence is point-in-time. This task makes no production changes.

Original detailed references: [catalog implementation](sfi-phase1.md) and
[repair/approval regression behavior](sfi-phase1-repairs.md).
