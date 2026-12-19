"""A1: the SQLite store. Idempotent import, overlap de-duplication, integer cents, no raw account numbers on disk."""
import hashlib
import random
import re
import shutil
import sqlite3
from collections import Counter
from decimal import Decimal as D

import pytest

from hishob.accounts import AccountRegistry
from hishob.analysis import analyse
from hishob.classify import Classifier
from hishob.cli import main
from hishob.parsers import load_directory
from hishob.store import SCHEMA_VERSION, Store, from_cents, to_cents


def fresh(demo):
    return load_directory(demo.dir, demo.settings.registry)


def classified(demo, txs):
    Classifier(demo.rules, demo.settings.registry, demo.settings.owner_names).classify_all(txs)
    return txs


def sha(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()


def count(store: Store) -> int:
    return store.summary()[0]


# ------------------------------------------------------------ idempotent import
def test_importing_twice_adds_nothing(demo, tmp_path):
    reg = demo.settings.registry
    with Store(tmp_path / "a.db") as s:
        first = s.import_loaded(fresh(demo), reg)
        assert sum(r.new for r in first) == demo.truth["n_transactions"] == count(s)
        second = s.import_loaded(fresh(demo), reg)
        assert sum(r.new for r in second) == 0 and all(r.seen_before for r in second)
        assert count(s) == demo.truth["n_transactions"]


def test_header_only_file_is_recorded_with_zero_rows(demo, tmp_path):
    with Store(tmp_path / "a.db") as s:
        s.import_loaded(fresh(demo), demo.settings.registry)
        assert any(f.rows == 0 for f in s.files())


def test_database_round_trip_gives_the_same_analysis_as_reading_the_csvs(demo, tmp_path):
    with Store(tmp_path / "a.db") as s:
        s.import_loaded(fresh(demo), demo.settings.registry)
        txs = classified(demo, s.load_transactions())
        files, unmapped = s.files(), s.unmapped_accounts()
    key = lambda t: (t.date, t.account, t.amount, t.kind, t.category, t.merchant)   # noqa: E731
    assert Counter(map(key, txs)) == Counter(map(key, demo.loaded.transactions))
    a = analyse(txs, files, [], unmapped)
    assert (a.income, a.spending, a.invested) == (demo.analysis.income, demo.analysis.spending, demo.analysis.invested)
    assert (a.transfer_count, a.card_payment_count) == (demo.analysis.transfer_count, demo.analysis.card_payment_count)
    assert {f.name for f in files} == {f.name for f in demo.loaded.files}


def test_overlapping_export_adds_nothing_in_either_order(demo, tmp_path):
    reg = demo.settings.registry
    overlap_dir = tmp_path / "ov"
    overlap_dir.mkdir()
    shutil.copy(demo.dir / "overlap" / "salary_and_current_accounts_late.csv", overlap_dir)
    n = demo.truth["n_transactions"]

    with Store(tmp_path / "a.db") as s:                       # main files first, then the overlap
        s.import_loaded(fresh(demo), reg)
        late = s.import_loaded(load_directory(overlap_dir, reg), reg)
        assert late[0].rows > 0 and late[0].new == 0 and late[0].duplicates == late[0].rows
        assert count(s) == n

    with Store(tmp_path / "b.db") as s:                       # overlap first, then the main files
        s.import_loaded(load_directory(overlap_dir, reg), reg)
        s.import_loaded(fresh(demo), reg)
        assert count(s) == n


@pytest.mark.parametrize("seed", range(25))
def test_any_two_overlapping_windows_equal_the_union(demo, tmp_path, seed):
    """Property: importing two overlapping date windows, in any order, gives the same rows as importing everything."""
    reg = demo.settings.registry
    txs = fresh(demo).transactions
    days = sorted({t.date for t in txs})
    rnd = random.Random(seed)
    i, j = sorted(rnd.sample(range(len(days)), 2))
    d1, d2 = days[i], days[j]                                 # d1 < d2: the windows share [d1, d2]
    a = [t for t in txs if t.date <= d2]
    b = [t for t in txs if t.date >= d1]
    for order, files in (("ab", [("a", a), ("b", b)]), ("ba", [("b", b), ("a", a)])):
        with Store(tmp_path / f"{order}.db") as s:
            for name, rows in files:
                s.import_file(name, sha(name + order), "mixed", rows, reg)
            assert count(s) == len(txs), (seed, order, d1, d2)


def test_identical_rows_on_one_day_are_all_kept_and_a_truncated_export_is_completed(demo, tmp_path):
    reg = demo.settings.registry
    txs = fresh(demo).transactions
    key = lambda t: (t.account, t.date, t.amount, t.description)       # noqa: E731
    dup_key, n_dup = next((k, c) for k, c in Counter(map(key, txs)).items() if c >= 2)
    assert n_dup == 2                                                   # the two identical -7.00 rows on 15 March
    with Store(tmp_path / "a.db") as s:
        s.import_file("full", sha("full"), "mixed", txs, reg)
        assert count(s) == len(txs)                                     # both identical rows kept

    one_missing = list(txs)
    one_missing.remove(next(t for t in txs if key(t) == dup_key))      # an export cut off mid-day: one of the pair
    for order in ("short_first", "full_first"):
        with Store(tmp_path / f"{order}.db") as s:
            seq = [("short", one_missing), ("full", txs)] if order == "short_first" else [("full", txs), ("short", one_missing)]
            for name, rows in seq:
                s.import_file(name, sha(name), "mixed", rows, reg)
            assert count(s) == len(txs)
    with Store(tmp_path / "only_short.db") as s:
        s.import_file("short", sha("short"), "mixed", one_missing, reg)
        assert count(s) == len(txs) - 1


def test_a_failing_import_leaves_nothing_behind(demo, tmp_path):
    reg = demo.settings.registry
    txs = fresh(demo).transactions[:20]
    txs[-1].amount = D("1.005")                                         # sub-cent: refused
    with Store(tmp_path / "a.db") as s:
        with pytest.raises(ValueError):
            s.import_file("bad", sha("bad"), "mixed", txs, reg)
        assert count(s) == 0 and s.files() == []


# ------------------------------------------------------------------ env fixes
def test_fixing_the_env_file_relinks_instead_of_duplicating(demo, tmp_path):
    empty = AccountRegistry({})
    with Store(tmp_path / "a.db") as s:
        s.import_loaded(load_directory(demo.dir, empty), empty)         # first run with an incomplete .env
        n = count(s)
        assert s.unmapped_accounts()
        results = s.import_loaded(fresh(demo), demo.settings.registry)  # fixed .env, same files
        assert count(s) == n == demo.truth["n_transactions"]
        assert sum(r.new for r in results) == 0 and sum(r.relinked for r in results) > 0
        assert not s.unmapped_accounts()
        aliases = {r[0] for r in s.conn.execute("SELECT DISTINCT account FROM transactions")}
        assert aliases == {t.account for t in demo.loaded.transactions}
        assert {r[0] for r in s.conn.execute("SELECT alias FROM accounts")} == aliases
        own = [t for t in s.load_transactions() if t.counterparty_own]
        assert len(own) == sum(1 for t in demo.loaded.transactions if t.counterparty_own)


# ---------------------------------------------------------------------- money
def test_money_is_integer_cents():
    assert to_cents(D("1349.00")) == 134900 and to_cents(D("-0.01")) == -1 and to_cents(D("-7")) == -700
    assert from_cents(-1) == D("-0.01") and str(from_cents(100000)) == "1000.00"
    with pytest.raises(ValueError):
        to_cents(D("0.001"))


def test_amounts_survive_the_round_trip_exactly(demo, tmp_path):
    with Store(tmp_path / "a.db") as s:
        s.import_loaded(fresh(demo), demo.settings.registry)
        got = Counter(t.amount for t in s.load_transactions())
        typ = s.conn.execute("SELECT typeof(amount_cents), COUNT(*) FROM transactions GROUP BY 1").fetchall()
    assert got == Counter(t.amount for t in demo.loaded.transactions)
    assert [tuple(r) for r in typ] == [("integer", demo.truth["n_transactions"])]


# -------------------------------------------------------------------- privacy
def test_no_account_number_is_written_to_the_database(demo, tmp_path):
    db = tmp_path / "a.db"
    with Store(db) as s:
        s.import_loaded(fresh(demo), demo.settings.registry)
    blob = db.read_bytes()
    numbers = set(re.findall(r"NL\d\d[A-Z]{4}\d{10}|\b\d{9}\b", (demo.dir / "demo.env").read_text()))
    numbers |= {t.counterparty_account for t in fresh(demo).transactions if t.counterparty_account}
    numbers |= {t.account_number for t in fresh(demo).transactions if t.account_number}
    assert len(numbers) > 5
    for number in numbers:
        assert number.encode() not in blob, "raw account number found in the database file"


def test_counterparty_hash_is_keyed_and_the_secret_is_private(demo, tmp_path):
    reg = demo.settings.registry
    with Store(tmp_path / "x" / "a.db") as s1:
        s1.import_loaded(fresh(demo), reg)
        hashes1 = {r[0] for r in s1.conn.execute("SELECT counterparty_hash FROM transactions WHERE counterparty_hash <> ''")}
    secret = tmp_path / "x" / ".secret"
    assert secret.is_file() and (secret.stat().st_mode & 0o077) == 0       # owner-only permissions
    with Store(tmp_path / "x" / "a.db") as again:                          # same secret is reused
        assert {r[0] for r in again.conn.execute("SELECT counterparty_hash FROM transactions WHERE counterparty_hash <> ''")} == hashes1
        assert again._hmac("probe") == Store(tmp_path / "x" / "b.db")._hmac("probe")
    with Store(tmp_path / "y" / "a.db") as other:                          # a different install cannot correlate hashes
        assert other._hmac("probe") != again._hmac("probe")
    assert hashes1 and all(re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes1)


def test_database_from_a_newer_version_is_refused(tmp_path):
    db = tmp_path / "a.db"
    Store(db).close()
    con = sqlite3.connect(db)
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    con.commit()
    con.close()
    with pytest.raises(RuntimeError, match="newer"):
        Store(db)


# ------------------------------------------------------------------------ CLI
def test_cli_import_is_repeatable_and_report_reads_the_database(demo, tmp_path, capsys):
    db, pdf = tmp_path / "cli.db", tmp_path / "r.pdf"
    base = ["--env", str(demo.dir / "demo.env")]
    assert main(["import", "--input", str(demo.dir), "--db", str(db)] + base) == 0
    first = capsys.readouterr().out
    assert f"Database now holds {demo.truth['n_transactions']} transactions" in first and "0 already stored" in first
    assert main(["import", "--input", str(demo.dir), "--db", str(db)] + base) == 0
    second = capsys.readouterr().out
    assert "already imported, nothing new" in second and f"holds {demo.truth['n_transactions']} transactions" in second

    assert main(["report", "--db", str(db), "--out", str(pdf)] + base) == 0
    out = capsys.readouterr()
    assert pdf.read_bytes()[:5] == b"%PDF-" and f"{demo.truth['n_transactions']} transactions" in out.out
    text = (first + second + out.out + out.err).lower()
    for secret in ("albert heijn", "alex example", "northwind", "jamie", "harbor", "nl00"):
        assert secret not in text


def test_cli_report_without_a_database_explains_what_to_do(demo, tmp_path, capsys):
    assert main(["report", "--db", str(tmp_path / "missing.db"), "--env", str(demo.dir / "demo.env")]) == 2
    assert "import" in capsys.readouterr().err


def test_a_loaded_row_says_whether_its_bank_line_had_a_counterparty_number_but_never_the_number(demo, tmp_path):
    txs = fresh(demo).transactions
    with Store(tmp_path / "a.db") as s:
        s.import_file("full", sha("full"), "mixed", txs, demo.settings.registry)
        loaded = s.load_transactions()
    assert all(t.counterparty_account == "" for t in loaded)
    assert sum(t.counterparty_numbered for t in loaded) == sum(bool(t.counterparty_account) for t in txs) > 0
