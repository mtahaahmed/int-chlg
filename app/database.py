import sqlite3
import os
from datetime import datetime
from contextlib import contextmanager

DB_PATH = os.getenv("DB_PATH", "data/files.db")


class Database:
    def __init__(self):
        os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
        self._init_schema()

    def _init_schema(self):
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS processed_files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filename TEXT NOT NULL,
                    s3_key TEXT NOT NULL,
                    row_count INTEGER,
                    processed_at TEXT NOT NULL
                )
            """)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def save_file(self, filename: str, s3_key: str, row_count: int):
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO processed_files (filename, s3_key, row_count, processed_at) VALUES (?, ?, ?, ?)",
                (filename, s3_key, row_count, datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")),
            )

    def get_files(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM processed_files ORDER BY processed_at DESC"
            ).fetchall()
            return [dict(row) for row in rows]
