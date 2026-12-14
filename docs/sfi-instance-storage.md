# Private SFI storage and deployment

SFI runtime data defaults to `Backend/instance/sfi/`. It is private, ignored by
Git, excluded from Docker build contexts, and never an input to frontend builds.
The backend resolves paths from its own location or Flask's `instance_path`,
including when scripts start from a different working directory.

```
instance/
  sfi/
    sources/       original customer Word, PDF and archive inputs
    imports/       bounded uploaded documents and import review artifacts
    reports/       private import, verification and migration reports
    pdf_cache/     downloaded PDF extraction cache
    databases/     default SQLite database and preserved local preview database
    config/        private local-preview configuration and migration receipt
    backups/       verified rollback copies and explicit database/file snapshots
    archives/      prior phase databases, findings and historical verification
    tools/         optional locally provisioned Word converter and libraries
    run/           local preview locks, process state and private server logs
    qa/            disposable test databases and evidence
  uploads/         existing account profile pictures, also ignored
  data/            existing application runtime files, also ignored
  volumes/        legacy explicit database paths remain supported
```

The generic default avatar is packaged in `assets/default-profile.png` and copied
into the runtime uploads directory only when missing. Existing uploads are never
overwritten. `instance/volumes/README.md` remains tracked documentation. Legacy
runtime JSON exports, user-specific images, platform metadata and server logs
are removed from the current Git index but preserved locally and in private
backups. Their historical Git objects are not rewritten. If an old export
contained real credentials, authorized owners must review and rotate them;
storage relocation cannot retract previously published Git history.

## Configuration

`SFI_PRIVATE_DATA_DIR` overrides the complete private storage root. Blank uses
`instance/sfi`; a relative value is anchored to Backend. A production override
must point to a durable, private mounted disk. Never point it at frontend,
static, template, or source directories. Inside a Git worktree, private SFI files
are accepted only in the ignored, untracked `instance/sfi/` subtree. Symlinks
that escape that boundary are rejected.

`SFI_ENV_FILE` optionally selects a private dotenv file, also relative to Backend
when not absolute. Existing `Backend/.env` remains compatible. Provision these
files separately from Git and images. Production still requires a stable strong
`SECRET_KEY`, administrator credentials, and the existing authenticated MySQL
settings. No account or customer data is seeded by the storage migration.

Existing `SFI_DATABASE_URI` and `DB_ENDPOINT`, `DB_PORT`, `DB_NAME`, `DB_USERNAME`,
`DB_PASSWORD` configuration is preserved. Explicit SQLite paths retain Flask's
instance-relative semantics. The default SQLite file is now
`instance/sfi/databases/user_management.db`; existing explicitly configured
`instance/volumes/` databases are not silently relocated or overwritten.
Production MySQL validation and the development-only manufacturer feature gates
remain unchanged. A storage override does not grant manufacturer permissions.

## Copying existing storage

Stop writers for the final copy. Take an independent verified backup first.
The command defaults to dry-run and never opens a database for writing:

```
python scripts/migrate_sfi_storage.py --source /secure/legacy-storage
python scripts/migrate_sfi_storage.py --source /secure/legacy-storage --apply
```

An explicit `--destination` selects an alternative durable root, and `--active`
selects the existing phase to activate. The tool first completes a checksum-
verified rollback copy, then copies sources, imports, archives and tools. It
preserves database bytes, table fingerprints, schemas and provenance. Only
private configuration path values change. Contained converter file links are
materialized as verified bytes; directory links are remapped within the new
root. Escaping links and conflicting destination files stop the migration.

The receipt is `config/storage-migration.json`; it contains confidential paths
and belongs outside Git. A second successful invocation is a no-op, including
when newer live records have subsequently been written. No old source files are
deleted. Do not reimport source documents to perform this move.

Copy any existing `instance/sfi_pdf_cache/` into `sfi/pdf_cache/`, and preserve
existing instance uploads/data. For every extra database, compare all table and
schema fingerprints in addition to copying the file. Do not rename historical
provenance values inside database records merely because storage moved.

## Local preview

Use the paired Frontend/Backend checkouts and the existing prepared database:

```
python Frontend/scripts/sfi-phase2-preview.py --workspace "$PWD" \
  --frontend "$PWD/Frontend" --backend "$PWD/Backend" --phase phase2f status
```

Replace `status` with `start` or `restart` after securely provisioning
`Backend/instance/sfi/databases/manufacturer-preview.db` and
`Backend/instance/sfi/config/local-preview.json`. The root workspace launcher
and local GNUmakefile adapter select the reviewed worktrees explicitly. Both
services use ports 4500/8605, development mode and the existing isolated database.
Startup never creates/reseeds a manufacturer database. It creates only private
runtime directories. No separate external private-data directory is required.

From the sibling Frontend checkout, `make manufacturer-preview` starts this
same pair; `make manufacturer-preview-status` inspects it and
`make manufacturer-preview-restart` restarts it. Use the frontend branch that
provides these targets. With a differently named backend checkout, pass
`MANUFACTURER_PREVIEW_BACKEND=/absolute/path/to/Backend`. Export
`SFI_PRIVATE_DATA_DIR=/absolute/private/storage` first when the prepared database
and configuration live outside the backend's default instance directory. Use
the same storage root for status, start and restart.

The backend entrypoint for this preview is `scripts/manufacturer_local.py`,
which loads the existing `manufacturer-preview.db` and `local-preview.json`.
`python main.py` serves the public application and does not register these
private routes. Starting it against `user_management.db` cannot supply
manufacturer records. The paired launcher selects the private entrypoint;
changing only the frontend flags is insufficient.

After startup, open
<http://localhost:4500/sfi-manufacturer-management/> for the five workspace
cards. `/sfi-manufacturer-records/` is the dashboard opened by the first card.
If either page returns 404, confirm the frontend command includes
`_config.yml,_config.phase2f-local.yml` and `JEKYLL_ENV=development`.
If the page loads but the menu stays hidden, sign in again and confirm the
profile response reports `manufacturer_access.staff: true`. An Admin label
alone does not establish the configured staff allowlist. Inspect the selected
backend entrypoint, private database and configuration before changing access.
Keep feature flags, staff allowlists and secrets in the existing private local
configuration; leave production defaults disabled.

## Containers and production provisioning

Compose mounts the named volume `sfi_backend_instance` at `/app/instance`.
`SFI_INSTANCE_VOLUME` may select a different pre-provisioned persistent volume.
The volume survives application/container recreation and new images. Normal
`docker compose down` retains it; **do not use `down -v` on a data-bearing stack**.
Keep the same volume name across deployments. The image runs as UID 1000, and
its instance directory is owned by that service user with mode 0700. Private
files are 0600; executable converter files retain owner execute permission.

Existing deployments that bind-mount `./instance` must securely copy and verify
that data onto the named volume before switching mounts, or explicitly retain
their durable bind mount. An empty named volume does not migrate existing data.

For a host disk bind mount, provision the directory for UID/GID 1000, mode 0700,
and mount it at `/app/instance`. An override outside `/app/instance` needs its
own durable mount; the operator must validate that mapping before production.
Keep SQLite on the persistent volume. MySQL continues to use its existing
external database and credentials; the instance volume also persists uploads,
sources, configuration, import artifacts and reports.

Build context excludes all of `instance/`, `.env*` except `.env.example`, private
data, databases, documents, keys, backups, logs and test evidence. The default
Python image is `python:3.12-slim`. `PYTHON_IMAGE` can select the corresponding
trusted official mirror when the local Docker registry route is unavailable;
TLS verification must remain enabled.

Authorized staff provision real data by copying a verified private backup onto
the mounted volume using a secure administrative channel, or into a stopped
container's mounted instance directory. Do not use `COPY`, Git, CI artifacts,
public URLs, or the frontend to distribute private records. Set ownership and
permissions, validate hashes/database integrity, and configure secrets before
starting the service. Back up the volume and MySQL separately. Do not enable
local manufacturer demo/preview flags in production.

## Backups and rollback

```
python scripts/backup_sfi_storage.py --database 'sqlite:////absolute/private/database.db'
python scripts/backup_sfi_storage.py --database-env SFI_DATABASE_URI --include-files
```

Use a secure environment source for MySQL credentials. The MySQL backup helper
uses a temporary 0600 client option file, never a password on its command line.
The image includes the client. Quiesce upload writers for a coordinated file/DB
snapshot. Existing backup scripts now use centralized paths and SQLite's online
backup API, which includes committed WAL data.

For rollback, stop the new preview, preserve its newer data separately, restore
the saved launcher/adapter selection and original private configuration, then
start the original worktrees against the retained original database. If any
real writes occurred after cutover, reconcile those writes first; do not replace
a newer database with an older rollback copy. Restore only verified snapshots,
and recheck all table fingerprints and document hashes before serving traffic.
