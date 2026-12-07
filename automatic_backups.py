"""Periodic online backups while the ELARIS application is running."""
from pathlib import Path
from threading import Event, Thread
import logging
import os
import sqlite3

from backup_db import create_backup

logger = logging.getLogger("elaris")
DEFAULT_INTERVAL_SECONDS = 24 * 60 * 60
MIN_INTERVAL_SECONDS = 60 * 60


def start_backup_worker(data_dir: Path):
    """Run an initial backup and then daily until the returned event is set."""
    try:
        interval = int(os.environ.get("ELARIS_BACKUP_INTERVAL_SECONDS", DEFAULT_INTERVAL_SECONDS))
        if interval < MIN_INTERVAL_SECONDS:
            raise ValueError("interval too short")
    except ValueError:
        logger.warning("Invalid backup interval; using the 24-hour default.")
        interval = DEFAULT_INTERVAL_SECONDS
    configured_dir = os.environ.get("ELARIS_BACKUP_DIR", "").strip()
    backup_dir = Path(configured_dir).expanduser() if configured_dir else None
    stop = Event()

    def run():
        while not stop.is_set():
            delay = interval
            try:
                create_backup(data_dir, backup_dir)
                logger.info("Scheduled database backup completed.")
            except (OSError, sqlite3.Error, RuntimeError):
                logger.exception("Scheduled database backup failed; check storage and permissions.")
                delay = min(interval, 60 * 60)
            stop.wait(delay)

    thread = Thread(target=run, name="elaris-database-backup", daemon=True)
    thread.start()
    return stop, thread
