"""Migration 0002: labels, rules and annotations. Constraints are part of the contract (A2.4-A2.6 rely on them)."""
import sqlite3
from pathlib import Path

import pytest

from hishob.migrate import MIGRATIONS_DIR, current_version, migrate


def conn_at_latest(tmp_path) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn


def add_txn(conn, n=1) -> int:
    conn.execute("INSERT OR IGNORE INTO imports(id, filename, sha256, source, rows, new_rows, imported_at) "
                 "VALUES (1, 'f', 'abc', 'bunq', 1, 1, 't')")
    return conn.execute(
        "INSERT INTO transactions(import_id, account, source, date, amount_cents, counterparty_name, counterparty_hash, "
        "counterparty_own, description, txn_type, ref, fingerprint, seq) VALUES (1,'A','bunq','2026-01-01',-100,'x','','','d','t','',?,0)",
        (f"fp{n}",)).lastrowid


def label(conn, txn_id, **over):
    row = dict(kind="spending", category="Groceries", merchant="", reason="rule:1", confidence=0.9, locked=0, updated_at="t")
    row.update(over)
    conn.execute("INSERT INTO labels(txn_id, kind, category, merchant, reason, confidence, locked, updated_at) "
                 "VALUES (:txn_id, :kind, :category, :merchant, :reason, :confidence, :locked, :updated_at)", {"txn_id": txn_id, **row})


def test_latest_schema_has_the_new_tables(tmp_path):
    conn = conn_at_latest(tmp_path)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"imports", "transactions", "accounts", "labels", "rules", "annotations"} <= tables
    assert current_version(conn) >= 2


def test_upgrading_a_version_1_database_keeps_every_transaction(tmp_path):
    only_v1 = tmp_path / "v1"
    only_v1.mkdir()
    (only_v1 / "0001_init.sql").write_text((MIGRATIONS_DIR / "0001_init.sql").read_text())
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.execute("PRAGMA foreign_keys = ON")
    assert migrate(conn, only_v1) == 1
    ids = [add_txn(conn, n) for n in range(3)]
    conn.commit()

    assert migrate(conn) >= 2
    assert [r[0] for r in conn.execute("SELECT id FROM transactions ORDER BY id")] == ids
    assert conn.execute("SELECT COUNT(*) FROM labels").fetchone()[0] == 0


def test_a_label_needs_a_real_transaction_and_follows_its_deletion(tmp_path):
    conn = conn_at_latest(tmp_path)
    with pytest.raises(sqlite3.IntegrityError):
        label(conn, 999)                                  # no such transaction
    t = add_txn(conn)
    label(conn, t)
    conn.execute("INSERT INTO annotations(txn_id, one_off) VALUES (?, 1)", (t,))
    conn.execute("DELETE FROM transactions WHERE id = ?", (t,))
    assert conn.execute("SELECT COUNT(*) FROM labels").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM annotations").fetchone()[0] == 0


@pytest.mark.parametrize("bad", [
    {"kind": "nonsense"}, {"confidence": 1.5}, {"confidence": -0.1}, {"locked": 2}, {"reason": None},
])
def test_labels_reject_invalid_values(tmp_path, bad):
    conn = conn_at_latest(tmp_path)
    t = add_txn(conn)
    with pytest.raises(sqlite3.IntegrityError):
        label(conn, t, **bad)


def test_a_transaction_has_at_most_one_label(tmp_path):
    conn = conn_at_latest(tmp_path)
    t = add_txn(conn)
    label(conn, t)
    with pytest.raises(sqlite3.IntegrityError):
        label(conn, t, category="Dining out")


@pytest.mark.parametrize("bad", [{"origin": "robot"}, {"kind": "nonsense"}, {"direction": "sideways"}])
def test_rules_reject_invalid_values(tmp_path, bad):
    conn = conn_at_latest(tmp_path)
    row = dict(priority=10, match_json='{"match": ["x"]}', category="Groceries", kind="spending", direction="", created_at="t", origin="user")
    row.update(bad)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO rules(priority, match_json, category, kind, direction, created_at, origin) "
                     "VALUES (:priority, :match_json, :category, :kind, :direction, :created_at, :origin)", row)


def test_rule_defaults_and_ordering(tmp_path):
    conn = conn_at_latest(tmp_path)
    for prio, origin in [(20, "default"), (5, "user")]:
        conn.execute("INSERT INTO rules(priority, match_json, category, created_at, origin) VALUES (?, '{}', 'X', 't', ?)", (prio, origin))
    rows = conn.execute("SELECT origin, kind, direction, sources, merchant FROM rules ORDER BY priority").fetchall()
    assert rows[0] == ("user", "spending", "", "[]", "")
    assert [r[0] for r in rows] == ["user", "default"]


def test_kinds_in_the_schema_match_the_app(tmp_path):
    from hishob.classify import VALID_KINDS
    sql = (Path(MIGRATIONS_DIR) / "0002_labels.sql").read_text()
    for kind in VALID_KINDS:
        assert f"'{kind}'" in sql
