"""Create an online SQLite backup without replacing an existing file."""
from datetime import datetime, timezone
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import sys


def create_backup(data_dir: Path, backup_dir: Path | None = None) -> Path:
    data_dir = Path(data_dir).expanduser().resolve()
    source = data_dir / 'elaris.sqlite3'
    if not source.is_file():
        raise RuntimeError('The ELARIS database does not exist yet. Start the application first.')
    backup_dir = Path(backup_dir).expanduser().resolve() if backup_dir else data_dir / 'backups'
    backup_dir.mkdir(parents=True, exist_ok=True)
    name = 'elaris-backup-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f') + '.sqlite3'
    destination = backup_dir / name
    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as original:
            with closing(sqlite3.connect(destination)) as copy:
                original.backup(copy)
                if copy.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise RuntimeError('The backup failed its integrity check.')
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination


def main():
    root = Path(__file__).resolve().parent
    data_dir = Path(os.environ.get('ELARIS_DATA_DIR', str(root / 'instance')))
    backup_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    destination = create_backup(data_dir, backup_dir)
    print('Backup created:', destination)
    print('This file contains customer information. Store it privately and test restoration.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        print('Backup failed:', exc, file=sys.stderr)
        sys.exit(1)
