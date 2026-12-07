import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import app as site
from automatic_backups import start_backup_worker
from backup_db import create_backup


class AutomaticBackupTests(unittest.TestCase):
    def test_initial_backup_contains_restorable_database(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with closing(sqlite3.connect(root / "elaris.sqlite3")) as db:
                db.execute("CREATE TABLE example (message TEXT)")
                db.execute("INSERT INTO example VALUES (?)", ("restored",))
                db.commit()
            with patch.dict("os.environ", {"ELARIS_BACKUP_DIR": str(root / "copies")}, clear=True):
                stop, worker = start_backup_worker(root)
                deadline = time.monotonic() + 10
                while not list((root / "copies").glob("*.sqlite3")) and time.monotonic() < deadline:
                    time.sleep(.02)
                stop.set()
                worker.join(10)
            self.assertFalse(worker.is_alive())
            backups = list((root / "copies").glob("*.sqlite3"))
            self.assertEqual(len(backups), 1)
            with closing(sqlite3.connect(backups[0])) as restored:
                self.assertEqual(restored.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(restored.execute("SELECT message FROM example").fetchone()[0], "restored")

    def test_missing_database_is_not_created_or_reported_as_a_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(RuntimeError):
                create_backup(Path(folder))
            self.assertFalse((Path(folder) / "elaris.sqlite3").exists())

    def test_application_lifespan_starts_and_stops_backup_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(site, "DATA_DIR", root), patch.object(site, "DB_PATH", root / "elaris.sqlite3"), \
                 patch.dict("os.environ", {"ELARIS_AUTO_BACKUP": "1", "ELARIS_BACKUP_DIR": str(root / "copies")}):
                with TestClient(site.app, base_url="http://localhost") as client:
                    self.assertEqual(client.get("/").status_code, 200)
                    deadline = time.monotonic() + 10
                    while not list((root / "copies").glob("*.sqlite3")) and time.monotonic() < deadline:
                        time.sleep(.02)
                backups = list((root / "copies").glob("*.sqlite3"))
                self.assertEqual(len(backups), 1)
                with closing(sqlite3.connect(backups[0])) as restored:
                    self.assertEqual(restored.execute("PRAGMA quick_check").fetchone()[0], "ok")
                    self.assertIsNotNone(restored.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name='users'").fetchone())
