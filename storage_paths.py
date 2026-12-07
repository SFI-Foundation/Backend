"""Private runtime paths. Importing this module never opens or seeds a database.

Relative overrides are anchored to the backend, never to the caller's cwd.
Flask's instance directory is the default persistence boundary; deployments may
point SFI_PRIVATE_DATA_DIR at a separately mounted, durable private disk.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess

BACKEND_ROOT = Path(__file__).resolve().parent


def backend_path(value, *, root=BACKEND_ROOT):
    path = Path(value).expanduser()
    return (path if path.is_absolute() else Path(root) / path).resolve()


def _worktree(path):
    return next((p for p in (path, *path.parents)
                 if (p / '.git').is_file() or (p / '.git/HEAD').is_file()), None)


def private_path(value, directory=False):
    """Keep explicit QA paths compatible; permit only ignored instance data in Git.

    Resolve symlinks before checking containment. An ignore pattern alone must
    never allow a private file under source, static, or frontend directories.
    """
    path = backend_path(value)
    worktree = _worktree(path)
    if worktree is not None:
        if not path.is_relative_to(worktree / 'instance/sfi'):
            raise ValueError('Private files in a worktree must be inside instance/sfi')
        ignored = subprocess.run(['git', '-C', str(worktree), 'check-ignore', '-q', '--',
                                  str(path) + ('/' if directory else '')],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        tracked = subprocess.run(['git', '-C', str(worktree), 'ls-files', '--', str(path)],
                                 capture_output=True, check=True)
        if ignored.returncode != 0 or tracked.stdout:
            raise ValueError('Private runtime storage must be ignored and untracked')
    if directory:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    else:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path if directory else path.parent, 0o700)
    if path.exists():
        os.chmod(path, 0o700 if directory else 0o600)
    return path


@dataclass(frozen=True)
class StoragePaths:
    root: Path

    @classmethod
    def resolve(cls, app=None, env=None, backend_root=BACKEND_ROOT):
        env = os.environ if env is None else env
        instance = Path(app.instance_path) if app else Path(backend_root) / 'instance'
        value = env.get('SFI_PRIVATE_DATA_DIR', '').strip()
        root = backend_path(value, root=backend_root) if value else (instance / 'sfi').resolve()
        source = Path(backend_root).resolve()
        if root.is_relative_to(source) and not root.is_relative_to(source / 'instance/sfi'):
            raise ValueError('Private storage must be inside instance/sfi or outside the application source')
        return cls(root)

    def __getattr__(self, name):
        if name in ('sources', 'imports', 'reports', 'pdf_cache', 'backups', 'config',
                    'databases', 'archives', 'tools', 'run', 'qa'):
            return self.root / name
        raise AttributeError(name)

    def ensure(self):
        private_path(self.root, directory=True)
        for name in ('sources', 'imports', 'reports', 'pdf_cache', 'backups', 'config',
                     'databases', 'archives', 'tools', 'run', 'qa'):
            private_path(getattr(self, name), directory=True)
        return self


def configure_storage(app):
    paths = StoragePaths.resolve(app).ensure()
    app.config.update(SFI_PRIVATE_DATA_DIR=str(paths.root), SFI_STORAGE_ROOT=str(paths.root),
                      SFI_SOURCE_DIRECTORY=str(paths.sources), SFI_IMPORT_DIRECTORY=str(paths.imports),
                      SFI_PDF_CACHE_DIRECTORY=str(paths.pdf_cache),
                      SFI_REPORT_DIRECTORY=str(paths.reports), SFI_BACKUP_DIRECTORY=str(paths.backups))
    return paths


def sqlite_file(uri, instance_path=None):
    from sqlalchemy.engine import make_url
    url = make_url(uri)
    if url.get_backend_name() != 'sqlite' or not url.database or url.database == ':memory:':
        return None
    path = Path(url.database).expanduser()
    return (path if path.is_absolute() else Path(instance_path or BACKEND_ROOT / 'instance') / path).resolve()


def database_uri(uri, instance_path=None):
    """Match Flask-SQLAlchemy's instance-relative SQLite behavior in offline CLIs."""
    from sqlalchemy.engine import make_url
    url = make_url(uri)
    path = sqlite_file(url, instance_path)
    return url.set(database=str(path)) if path else url


def backup_sqlite(uri, destination, instance_path=None):
    """Use SQLite's online backup API, including committed WAL data."""
    source = sqlite_file(uri, instance_path)
    if source is None or not source.is_file():
        return False
    target = private_path(destination)
    if source == target:
        raise ValueError('Backup must not overwrite its source')
    with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as original, sqlite3.connect(target) as copied:
        original.backup(copied)
        if copied.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Database backup failed integrity verification')
    target.chmod(0o600)
    return True


def provision_default_avatar(app):
    """The generic bundled avatar is application content; uploads remain runtime data."""
    source = BACKEND_ROOT / 'assets/default-profile.png'
    target = Path(app.config['UPLOAD_FOLDER']) / 'default/default.png'
    if source.is_file() and not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copyfile(source, target)
        target.chmod(0o600)
