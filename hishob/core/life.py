"""Service API over life.db: the only way modules touch people, events and links."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from ..migrate import migrate

MIGRATIONS = Path(__file__).parent / "migrations"
EVENT = "core.event"
MAX_NAME = 80


class LifeError(ValueError):
    """The request cannot be applied; the message is safe to show."""


@dataclass(frozen=True)
class Event:
    id: int
    name: str
    date_from: str | None = None
    date_to: str | None = None
    kind: str = ""


@dataclass(frozen=True)
class Link:
    from_type: str
    from_id: int
    to_type: str
    to_id: int
    kind: str


class Life:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        try:
            migrate(self.conn, MIGRATIONS)
        except Exception:
            self.conn.close()
            raise

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Life":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------ events
    def create_event(self, name: str, date_from: str | None = None, date_to: str | None = None, kind: str = "") -> Event:
        """Create an event, or return the existing one with the same name (case ignored)."""
        name = " ".join((name or "").split())
        if not name or len(name) > MAX_NAME or any(ord(c) < 32 for c in name):
            raise LifeError(f"Give the event a name of 1 to {MAX_NAME} characters.")
        found = self.conn.execute("SELECT * FROM events WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
        if found:
            return self._event(found)
        with self.conn:
            cur = self.conn.execute("INSERT INTO events(name, date_from, date_to, kind) VALUES (?,?,?,?)", (name, date_from, date_to, kind))
        return Event(int(cur.lastrowid), name, date_from, date_to, kind)

    def events(self) -> list[Event]:
        return [self._event(r) for r in self.conn.execute("SELECT * FROM events ORDER BY COALESCE(date_from, ''), name")]

    def event(self, event_id: int) -> Event | None:
        r = self.conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        return self._event(r) if r else None

    @staticmethod
    def _event(r: sqlite3.Row) -> Event:
        return Event(r["id"], r["name"], r["date_from"], r["date_to"], r["kind"])

    # ------------------------------------------------------------ people
    def create_person(self, display_name: str) -> int:
        """A person, found by name (case ignored) or created."""
        name = " ".join((display_name or "").split())
        if not name or len(name) > MAX_NAME or any(ord(c) < 32 for c in name):
            raise LifeError(f"Give the person a name of 1 to {MAX_NAME} characters.")
        r = self.conn.execute("SELECT id FROM people WHERE display_name = ? COLLATE NOCASE", (name,)).fetchone()
        if r:
            return int(r["id"])
        with self.conn:
            return int(self.conn.execute("INSERT INTO people(display_name) VALUES (?)", (name,)).lastrowid)

    def people(self) -> dict[int, str]:
        return {r["id"]: r["display_name"] for r in self.conn.execute("SELECT id, display_name FROM people ORDER BY display_name")}

    # ------------------------------------------------------------- links
    def link(self, from_type: str, from_id: int, to_type: str, to_id: int, kind: str) -> None:
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO links VALUES (?,?,?,?,?)", (from_type, from_id, to_type, to_id, kind))

    def unlink(self, from_type: str, from_id: int, to_type: str | None = None, kind: str | None = None) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM links WHERE from_type = ? AND from_id = ? AND (? IS NULL OR to_type = ?) AND (? IS NULL OR kind = ?)",
                              (from_type, from_id, to_type, to_type, kind, kind))

    def links_for(self, type_: str, id_: int) -> list[Link]:
        """Every link that starts or ends at this thing."""
        rows = self.conn.execute("SELECT * FROM links WHERE (from_type = ? AND from_id = ?) OR (to_type = ? AND to_id = ?)",
                                 (type_, id_, type_, id_))
        return [Link(r["from_type"], r["from_id"], r["to_type"], r["to_id"], r["kind"]) for r in rows]

    def links_from_type(self, from_type: str, to_type: str, kind: str) -> dict[int, int]:
        """from_id -> to_id for one kind of link (e.g. every finance transaction's event)."""
        return {r[0]: r[1] for r in self.conn.execute(
            "SELECT from_id, to_id FROM links WHERE from_type = ? AND to_type = ? AND kind = ?", (from_type, to_type, kind))}
