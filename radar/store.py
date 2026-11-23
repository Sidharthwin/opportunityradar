import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .engine import iso


TABLES = ("profiles", "opportunities", "evaluations", "applications", "approvals", "reminders", "notifications", "activity", "runs", "source_cache", "settings", "documents", "source_health")


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA journal_mode=WAL")
        with self.connection() as db:
            for table in TABLES:
                db.execute(f"CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY, data TEXT NOT NULL, updated_at TEXT NOT NULL)")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            # Serialize mutations. Multiple n8n executions must not race on approval/reminder claims.
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def get(self, db, table, key):
        self._check(table)
        row = db.execute(f"SELECT data FROM {table} WHERE id=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, db, table, key, data):
        self._check(table)
        data = {**data, "id": key}
        db.execute(f"INSERT INTO {table} VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
                   (key, json.dumps(data), iso()))
        return data

    def all(self, db, table):
        self._check(table)
        return [json.loads(row[0]) for row in db.execute(f"SELECT data FROM {table} ORDER BY updated_at DESC, id")]

    @staticmethod
    def _check(table):
        if table not in TABLES:
            raise ValueError("Unknown table")
