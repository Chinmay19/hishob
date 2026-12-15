"""Review #1 (a lost .secret must not double every row) and #2 (the counterparty is part of the dedup fingerprint).
Synthetic data only: fake NL00 IBANs and made-up names."""
import hashlib
import hmac
import shutil
import sqlite3
from datetime import date
from decimal import Decimal as D

import pytest

from hishob.accounts import AccountRegistry, account_key
from hishob.cli import main
from hishob.migrate import MIGRATIONS_DIR, migrate
from hishob.models import Transaction
from hishob.store import Store, WrongKeyError, _norm_desc

MAIN = "NL00BUNQ0000000001"
REG = AccountRegistry({"MAIN": [MAIN]})
KEY = b"k" * 32


def tx(day, amount, name, desc="", cp=""):
    return Transaction(date=date(2026, 1, day), amount=D(amount), account="MAIN", source="bunq", counterparty_name=name,
                       counterparty_account=cp, description=desc, source_file="a.csv", account_number=MAIN)


def names(store: Store) -> list[str]:
    return sorted(r[0] for r in store.conn.execute("SELECT counterparty_name FROM transactions"))


# ------------------------------------------------------------------ #1 key check
def test_a_lost_secret_is_refused_instead_of_duplicating_every_row(tmp_path):
    db = tmp_path / "data" / "h.db"
    with Store(db) as s:
        s.import_file("a.csv", "a", "bunq", [tx(6, "-3.50", "Cafe", "coffee")], REG)
    (db.parent / ".secret").unlink()
    with pytest.raises(WrongKeyError, match="Restore the original .secret"):
        Store(db)
    assert not (db.parent / ".secret").exists()             # the wrong new key is not left behind
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1


def test_a_replaced_secret_is_refused_even_on_an_empty_database(tmp_path):
    with Store(tmp_path / "h.db", secret=KEY):
        pass
    with pytest.raises(WrongKeyError):
        Store(tmp_path / "h.db", secret=b"x" * 32)
    with Store(tmp_path / "h.db", secret=KEY) as s:          # the right key still opens it
        assert s.summary()[0] == 0


def test_a_new_secret_is_fine_for_a_new_database_and_reopens(tmp_path):
    db = tmp_path / "h.db"
    with Store(db) as s:
        assert s.conn.execute("SELECT value FROM meta WHERE key = 'key_check'").fetchone()
    with Store(db) as s:
        assert s.summary()[0] == 0


def test_cli_explains_a_wrong_key_without_a_traceback(demo, tmp_path, capsys):
    db = tmp_path / "h.db"
    assert main(["import", "--input", str(demo.dir), "--env", str(demo.dir / "demo.env"), "--db", str(db)]) == 0
    (tmp_path / ".secret").write_text((b"x" * 32).hex())
    capsys.readouterr()
    assert main(["report", "--env", str(demo.dir / "demo.env"), "--db", str(db)]) == 2
    assert "different secret key" in capsys.readouterr().err


def test_web_app_explains_a_wrong_key(demo, tmp_path):
    from fastapi.testclient import TestClient

    from hishob.web.app import create_app
    db = tmp_path / "w.db"
    with Store(db):
        pass
    (tmp_path / ".secret").write_text((b"x" * 32).hex())
    r = TestClient(create_app(db, demo.dir / "demo.env", rules=lambda: demo.rules), base_url="http://127.0.0.1:8000").get("/")
    assert r.status_code == 500 and "different secret key" in r.text and str(tmp_path) not in r.text


# ------------------------------------------------------------------ #2 counterparty in the fingerprint
@pytest.mark.parametrize("cp", ["", "NL00BUNQ0000000007"], ids=["name-only", "with-account"])
def test_same_day_amount_and_description_with_different_counterparties_are_both_kept(tmp_path, cp):
    a = [tx(5, "-10.00", "Alice", cp=cp)]
    b = [tx(5, "-10.00", "Bob", cp=cp.replace("7", "8")), tx(5, "-10.00", "Alice", cp=cp)]
    for order in ([a, b], [b, a]):
        with Store(tmp_path / f"{len(order[0])}.db", secret=KEY) as s:
            for i, rows in enumerate(order):
                s.import_file(f"{i}.csv", str(i), "bunq", rows, REG)
            assert names(s) == ["Alice", "Bob"]


def test_genuine_identical_rows_are_still_all_kept(tmp_path):
    with Store(tmp_path / "h.db", secret=KEY) as s:
        rows = [tx(5, "-0.01", "Round-up")] * 2
        s.import_file("a.csv", "a", "bunq", rows, REG)
        s.import_file("b.csv", "b", "bunq", rows, REG)
        assert names(s) == ["Round-up", "Round-up"]


# ------------------------------------------------------------------ the 0003 upgrade
def _old_fingerprint(t: Transaction) -> str:
    """The pre-0003 formula, so a version-2 database can be built the way the old store wrote it."""
    acct = hmac.new(KEY, account_key(t.account_number).encode(), hashlib.sha256).hexdigest()
    return hashlib.sha256(f"{acct}|{t.date.isoformat()}|{int(t.amount * 100)}|{_norm_desc(t.description)}".encode()).hexdigest()


def _version_2_db(path, rows: list[tuple[Transaction, str, int]]) -> None:
    """rows: (transaction, counterparty hash or '', old seq)."""
    migs = path.parent / "migs"
    migs.mkdir()
    for f in sorted(MIGRATIONS_DIR.glob("000[12]_*.sql")):
        shutil.copy(f, migs)
    conn = sqlite3.connect(path)
    assert migrate(conn, migs) == 2
    conn.execute("INSERT INTO imports(id, filename, sha256, source, rows, new_rows, imported_at) VALUES (1,'old.csv','old','bunq',0,0,'x')")
    for t, cp_hash, seq in rows:
        conn.execute("INSERT INTO transactions(import_id, account, source, date, amount_cents, counterparty_name, counterparty_hash, "
                     "counterparty_own, description, txn_type, ref, fingerprint, seq) VALUES (1,'MAIN','bunq',?,?,?,?,'',?,'','',?,?)",
                     (t.date.isoformat(), int(t.amount * 100), t.counterparty_name, cp_hash, t.description, _old_fingerprint(t), seq))
    conn.execute("INSERT INTO labels(txn_id, kind, category, reason, confidence, locked, updated_at) VALUES (1,'spending','Kept','manual',1,1,'x')")
    conn.commit()
    conn.close()


def test_upgrading_keeps_rows_and_labels_and_re_imports_add_nothing(tmp_path):
    db = tmp_path / "h.db"
    cafe, alice, bob = tx(6, "-3.50", "Cafe", "coffee"), tx(5, "-10.00", "Alice"), tx(5, "-10.00", "Bob")
    # the old store saw [Bob, Alice] first: same old fingerprint, seq 0 and 1
    _version_2_db(db, [(cafe, "", 0), (bob, "", 0), (alice, "", 1)])
    with Store(db, secret=KEY) as s:
        assert s.summary()[0] == 3 and s.labels()[1].label.category == "Kept"
        assert {r[0] for r in s.conn.execute("SELECT seq FROM transactions")} == {0}       # renumbered per counterparty
        s.import_file("a.csv", "a", "bunq", [alice, cafe], REG)
        s.import_file("b.csv", "b", "bunq", [bob, alice], REG)
        assert names(s) == ["Alice", "Bob", "Cafe"]
        assert s.conn.execute("SELECT value FROM meta WHERE key = 'key_check'").fetchone()


def test_upgrading_a_database_with_rows_but_a_lost_secret_is_refused(tmp_path):
    db = tmp_path / "h.db"
    _version_2_db(db, [(tx(6, "-3.50", "Cafe", "coffee"), "", 0)])          # no .secret next to it
    with pytest.raises(WrongKeyError):
        Store(db)
    assert not (tmp_path / ".secret").exists()


def test_upgrading_keeps_genuine_duplicates_numbered_so_re_imports_match(tmp_path):
    db = tmp_path / "h.db"
    r = tx(5, "-0.01", "Round-up")
    _version_2_db(db, [(r, "", 0), (r, "", 1)])
    with Store(db, secret=KEY) as s:
        assert sorted(x[0] for x in s.conn.execute("SELECT seq FROM transactions")) == [0, 1]
        s.import_file("a.csv", "a", "bunq", [r, r], REG)
        assert s.summary()[0] == 2
