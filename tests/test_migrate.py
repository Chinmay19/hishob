"""The migration runner and the schema it produces. The golden snapshot makes every schema change a deliberate, reviewed edit."""
import sqlite3
from pathlib import Path

import pytest

from hishob.migrate import MIGRATIONS_DIR, available, current_version, latest_version, migrate
from hishob.store import Store

GOLDEN = Path(__file__).parent / "golden" / "schema_latest.sql"


def schema_of(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name").fetchall()
    return "\n".join(r[0].strip() + ";" for r in rows) + "\n"


def write(directory: Path, name: str, sql: str) -> None:
    directory.mkdir(exist_ok=True)
    (directory / name).write_text(sql)


def test_a_fresh_database_matches_the_golden_schema(tmp_path):
    conn = sqlite3.connect(tmp_path / "x.db")
    assert migrate(conn) == latest_version()
    assert current_version(conn) == latest_version()
    assert schema_of(conn) == GOLDEN.read_text(), "schema changed: add a numbered migration and update tests/golden/schema_latest.sql"


def test_the_store_uses_the_migrations(tmp_path):
    with Store(tmp_path / "a.db") as s:
        assert current_version(s.conn) == latest_version()
        assert schema_of(s.conn) == GOLDEN.read_text()


def test_released_migrations_are_numbered_without_gaps():
    files = available()
    assert [v for v, _ in files] == list(range(1, len(files) + 1))
    assert files[0][1] == MIGRATIONS_DIR / "0001_init.sql"


def test_upgrade_from_the_previous_version_keeps_the_data(tmp_path):
    migs = tmp_path / "migs"
    write(migs, "0001_a.sql", "CREATE TABLE t(id INTEGER PRIMARY KEY, name TEXT NOT NULL);")
    conn = sqlite3.connect(tmp_path / "x.db")
    assert migrate(conn, migs) == 1
    conn.execute("INSERT INTO t(name) VALUES ('keep me'), ('and me')")
    conn.commit()

    write(migs, "0002_b.sql", "ALTER TABLE t ADD COLUMN note TEXT DEFAULT ''; CREATE INDEX idx_t_name ON t(name);")
    assert migrate(conn, migs) == 2
    assert [r[0] for r in conn.execute("SELECT name FROM t ORDER BY id")] == ["keep me", "and me"]
    assert [r[1] for r in conn.execute("PRAGMA table_info(t)")] == ["id", "name", "note"]
    assert current_version(conn) == 2


def test_migrating_twice_changes_nothing(tmp_path):
    conn = sqlite3.connect(tmp_path / "x.db")
    migrate(conn)
    before = schema_of(conn)
    assert migrate(conn) == latest_version()
    assert schema_of(conn) == before


def test_a_failing_migration_rolls_back_completely_and_keeps_the_old_version(tmp_path):
    migs = tmp_path / "migs"
    write(migs, "0001_a.sql", "CREATE TABLE t(id INTEGER PRIMARY KEY);")
    write(migs, "0002_bad.sql", "CREATE TABLE half_done(id INTEGER); INSERT INTO nope VALUES (1);")
    conn = sqlite3.connect(tmp_path / "x.db")
    with pytest.raises(sqlite3.Error):
        migrate(conn, migs)
    assert current_version(conn) == 1
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"t"}                               # half_done was rolled back
    assert not conn.in_transaction


def test_a_newer_database_is_refused_not_downgraded(tmp_path):
    conn = sqlite3.connect(tmp_path / "x.db")
    migrate(conn)
    conn.execute(f"PRAGMA user_version = {latest_version() + 1}")
    with pytest.raises(RuntimeError, match="newer"):
        migrate(conn)


@pytest.mark.parametrize("names", [
    ["0001_a.sql", "0003_c.sql"],            # gap
    ["0001_a.sql", "0001_b.sql"],            # duplicate
    ["001_a.sql"],                           # wrong width
    ["0001_A.sql"],                          # upper case
])
def test_bad_migration_numbering_is_rejected(tmp_path, names):
    for n in names:
        write(tmp_path / "m", n, "SELECT 1;")
    with pytest.raises(ValueError):
        available(tmp_path / "m")
