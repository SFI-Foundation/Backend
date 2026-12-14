# Selective Flask sync — 2026-12-13

SFI base: `7c40cc259b659d146ba5a67ebc052a651de46f7a`.
Flask upstream: `Open-Coding-Society/flask`, audited through
`66156d3730db7247efe9c618aa02813d336f3d43`.
Previous audit: `e09d1e7dfc9620a8e70578fffd44ce66cdfc1f05`.

This continues the previous selective sync, not a full ancestry merge.
The [inventory](classification.tsv) records all 63 paths touched by the 66 new
upstream commits: two paths are adapted, three already match the endpoint,
16 have no net change, and 42 retain the SFI version or absence. Classroom
RBAC, events, Jarvis, generic migrations and deployment changes are not added.
SFI authorization, schemas, private instance storage and production secret
validation remain authoritative.
An absent blob in the inventory is shown as `-`.

## Changes

- Adapt `957e4ab`: public and guest signup return 409 for an existing username
  rather than returning the existing account's details. New signup retains
  its existing success response; an account's password/profile is unchanged
  by the duplicate request.
- Adapt `d6e3d13`: logout clears the HttpOnly login cookie even when it is
  missing, malformed or expired. SFI's existing Flask-Login session cleanup
  and configured production cookie domain/security flags are retained.
  The response is not cached. Clearing the browser cookie does not revoke
  independently copied Bearer tokens; server token policy is unchanged.
- Adapt `41ec7b1`: picture reads and deletes stay inside the owner's upload
  directory. SFI also validates the UID component and upload destination,
  rejects resolved symlink escapes, and reports rejected deletion as failure.
  The existing configured instance upload root remains in use. These checks
  do not introduce protection against a separate local process changing
  symlinks concurrently between validation and file access.
- Upstream `71c5edb` removes login token logging; SFI already has that fix.

## Validation

All accounts, picture bytes, secrets and databases used for testing are
synthetic and disposable. No customer data or production service is used.

- `python -m unittest discover -s tests -p test_upstream_account_fixes.py -v`:
  seven cases, six pass and one symlink case skips because this Windows host
  does not permit creating symlinks. Coverage includes duplicate/new signup,
  cookie-only and session logout, both cookie policies, path traversal,
  cross-user file access, uploads and valid picture read/delete behavior.
- `python -m unittest discover -s tests -p test_public_security.py -v`:
  all seven pass.
- Existing administrator credential suite: 16 of 18 pass. The file-DB cleanup
  and copied-backend dotenv checks fail identically on an untouched checkout
  of the pinned SFI base. They are Windows/environment limitations and are
  not hidden or changed in this PR.
- The existing broader upstream guard suite imports `main`, which depends
  on POSIX `fcntl`; it cannot be run directly on this Windows host.
- `git diff --check` passes.

The [Ubuntu check](https://github.com/SFI-Foundation/Backend/actions/runs/49181798551)
passed all 21 cases across the three suites, including the symlink case.

The read-only `.github/workflows/sfi-account-checks.yml` runs the new suite
(including the symlink case), the existing upstream guard suite and public
security suite on Ubuntu. No deployment is performed.
