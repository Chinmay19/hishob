"""Tiny SQL migration runner: numbered files in `hishob/migrations/`, applied in order, version kept in `PRAGMA user_version`.

  * Files are named `NNNN_description.sql` (0001, 0002, ...) and must be contiguous from 0001.
  * Each file runs in one transaction together with the version bump: it either applies completely or not at all.
  * Released migrations are never edited. A schema change is a new file.
  * A database written by a newer hishob (higher version than any file here) is refused, never downgraded.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def available(directory: Path | None = None) -> list[tuple[int, Path]]:
    """All migrations as (version, path), sorted. Raises if the numbering has gaps or duplicates."""
    found = []
    for path in sorted((directory or MIGRATIONS_DIR).glob("*.sql")):
        m = _NAME.match(path.name)
        if not m:
            raise ValueError(f"migration file name must look like 0001_description.sql: {path.name}")
        found.append((int(m.group(1)), path))
    if [v for v, _ in found] != list(range(1, len(found) + 1)):
        raise ValueError(f"migrations must be numbered 0001..{len(found):04d} without gaps: {[p.name for _, p in found]}")
    return found


def latest_version(directory: Path | None = None) -> int:
    return len(available(directory))


def current_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection, directory: Path | None = None) -> int:
    """Bring the database to the latest schema and return the version it is now at."""
    files = available(directory)
    version = current_version(conn)
    if version > len(files):
        raise RuntimeError(f"database was written by a newer hishob (schema {version}, this one knows up to {len(files)}); update the app.")
    for number, path in files[version:]:
        try:
            conn.executescript(f"BEGIN;\n{path.read_text()}\nPRAGMA user_version = {number};\nCOMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
    return len(files)
