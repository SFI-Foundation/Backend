# Existing database path compatibility

New SQLite databases default to `instance/sfi/databases/`. Existing explicit
SQLite URIs such as `sqlite:///volumes/user_management.db` still resolve relative
to Flask's instance directory. Preserve those databases when upgrading; do not
initialize an empty replacement over existing records.

Only this documentation is tracked here. Databases and other runtime files are
private and ignored. Container deployments persist the complete instance
directory on a durable volume. See `docs/sfi-instance-storage.md` for migration,
backup, provisioning and rollback instructions.
