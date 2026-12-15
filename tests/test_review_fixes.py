"""Regressions from the 2026-12 code review (two-way fixes). Synthetic data only: fake NL00 IBANs and the demo generator."""
import shutil
from datetime import date
from decimal import Decimal as D

import pytest

from hishob import charts
from hishob.accounts import AccountRegistry
from hishob.analysis import analyse
from hishob.classify import Classifier
from hishob.cli import main
from hishob.models import Transaction
from hishob.reclassify import reclassify
from hishob.store import Store, to_cents

MAIN = "NL00BUNQ0000000001"
POT = "NL00BUNQ0123456789"
REG = AccountRegistry({"MAIN": [MAIN]})
REG_FIXED = AccountRegistry({"MAIN": [MAIN], "POT": [POT]})


def tx(day, amount, name, cp="", desc=""):
    return Transaction(date=date(2026, 1, day), amount=D(amount), account="MAIN", source="bunq", counterparty_name=name,
                       counterparty_account=cp, description=desc, source_file="a.csv", account_number=MAIN)


def own_links(store: Store) -> list[str]:
    return [r[0] for r in store.conn.execute("SELECT counterparty_own FROM transactions ORDER BY id")]


# ------------------------------------------------- #3: an .env fix re-links stored rows without the CSV
def test_an_account_added_to_env_later_is_recognised_without_the_csv(tmp_path):
    with Store(tmp_path / "h.db", secret=b"k" * 32) as s:
        s.import_file("a.csv", "a", "bunq", [tx(7, "-100.00", "Me", cp=POT), tx(8, "-5.00", "Shop")], REG)
        assert reclassify(s, Classifier([], REG)).changes[0].new.kind != "transfer"
        assert own_links(s) == ["", ""]

        result = reclassify(s, Classifier([], REG_FIXED), relink=True)
        assert result.relinked == 1 and own_links(s) == ["POT", ""]
        assert s.labels()[1].label.kind == "transfer" and any("re-linked" in line for line in result.describe())

        assert reclassify(s, Classifier([], REG_FIXED), relink=True).relinked == 0          # idempotent


def test_dry_run_shows_the_relink_but_saves_nothing(tmp_path):
    with Store(tmp_path / "h.db", secret=b"k" * 32) as s:
        s.import_file("a.csv", "a", "bunq", [tx(7, "-100.00", "Me", cp=POT)], REG)
        reclassify(s, Classifier([], REG))
        result = reclassify(s, Classifier([], REG_FIXED), dry_run=True, relink=True)
        assert result.relinked == 1 and result.changes[0].new.kind == "transfer"
    with Store(tmp_path / "h.db", secret=b"k" * 32) as s:
        assert own_links(s) == [""] and s.labels()[1].label.kind != "transfer"


def test_a_plain_account_number_matches_an_iban_registered_later(tmp_path):
    with Store(tmp_path / "h.db", secret=b"k" * 32) as s:
        s.import_file("a.csv", "a", "abn", [tx(7, "-100.00", "Me", cp="123456789")], REG)
        assert len(s.relink(REG_FIXED)) == 1 and own_links(s) == ["POT"]


def test_removing_an_account_from_env_unlinks_it_but_a_missing_env_changes_nothing(tmp_path):
    with Store(tmp_path / "h.db", secret=b"k" * 32) as s:
        s.import_file("a.csv", "a", "bunq", [tx(7, "-100.00", "Me", cp=POT)], REG_FIXED)
        assert own_links(s) == ["POT"]
        assert s.relink(AccountRegistry({})) == [] and own_links(s) == ["POT"]
        assert len(s.relink(REG)) == 1 and own_links(s) == [""]


def test_a_stale_link_is_kept_only_when_a_plain_number_alias_cannot_be_proven(tmp_path):
    digits = AccountRegistry({"MAIN": [MAIN], "POT": ["123456789"]})          # POT registered as plain digits
    moved = AccountRegistry({"MAIN": [MAIN], "POT": ["NL00BUNQ0999999999"]})   # POT now names another account
    with Store(tmp_path / "h.db", secret=b"k" * 32) as s:
        s.import_file("a.csv", "a", "bunq", [tx(7, "-100.00", "Me", cp=POT)], digits)
        assert own_links(s) == ["POT"]
        assert s.relink(digits) == [] and own_links(s) == ["POT"]             # IBAN form of a plain number: kept
        assert len(s.relink(moved)) == 1 and own_links(s) == [""]                  # provably not POT any more: unlinked


def _own_account_labels(db) -> int:
    with Store(db) as s:
        return sum(1 for sl in s.labels().values() if sl.label.reason == "own-account")


@pytest.mark.parametrize("second_step", ["import", "reclassify"])
def test_an_env_fix_relabels_stored_rows_on_the_next_import_or_reclassify(demo, tmp_path, second_step):
    db, src = tmp_path / "h.db", ["--input", str(demo.dir)]
    partial = tmp_path / "partial.env"                  # the same synthetic env with one account forgotten
    partial.write_text("".join(line for line in (demo.dir / "demo.env").read_text().splitlines(keepends=True)
                               if not line.startswith("ACCOUNT_SAVINGS_POT=")))
    assert main(["import", *src, "--env", str(partial), "--db", str(db)]) == 0
    before = _own_account_labels(db)
    args = src if second_step == "import" else []
    assert main([second_step, *args, "--env", str(demo.dir / "demo.env"), "--db", str(db)]) == 0
    assert _own_account_labels(db) > before


def test_cli_import_labels_rows_and_keeps_labels_from_extra_rules(demo, tmp_path, capsys):
    db = tmp_path / "h.db"
    assert main(["import", "--input", str(demo.dir), "--env", str(demo.dir / "demo.env"), "--db", str(db)]) == 0
    assert "new labels" in capsys.readouterr().out
    with Store(db) as s:
        assert len(s.labels()) == s.summary()[0]
    extra = tmp_path / "extra.toml"
    extra.write_text('[[rule]]\nmatch = ["a"]\ncategory = "Synthetic test category"\n')
    assert main(["import", "--input", str(demo.dir), "--env", str(demo.dir / "demo.env"), "--db", str(db), "--rules", str(extra)]) == 0
    with Store(db) as s:
        assert any(sl.label.category == "Synthetic test category" for sl in s.labels().values())
    assert main(["import", "--input", str(demo.dir), "--env", str(demo.dir / "demo.env"), "--db", str(db)]) == 0
    with Store(db) as s:                                 # no --rules: an import never undoes an earlier --rules run
        assert any(sl.label.category == "Synthetic test category" for sl in s.labels().values())


# ------------------------------------------------- #5: one-shot mode skips rows that overlapping exports repeat
def test_one_shot_report_counts_overlapping_exports_once(demo, tmp_path, capsys):
    src = tmp_path / "in"
    shutil.copytree(demo.dir, src, ignore=shutil.ignore_patterns("overlap"))
    shutil.copy(demo.dir / "overlap" / "salary_and_current_accounts_late.csv", src)
    assert main(["--input", str(src), "--env", str(demo.dir / "demo.env"), "--out", str(tmp_path / "r.pdf")]) == 0
    out = capsys.readouterr().out
    assert "overlapping exports list twice" in out
    assert f"{demo.truth['n_transactions']} transactions" in out


def test_one_shot_report_with_a_sub_cent_amount_fails_cleanly(demo, tmp_path, monkeypatch, capsys):
    import hishob.cli as cli
    real = cli.load_directory

    def with_sub_cent(*a, **k):
        loaded = real(*a, **k)
        loaded.transactions[0].amount = D("12.345")
        return loaded
    monkeypatch.setattr(cli, "load_directory", with_sub_cent)
    assert main(["--input", str(demo.dir), "--env", str(demo.dir / "demo.env"), "--out", str(tmp_path / "r.pdf")]) == 2
    assert "12.345" not in capsys.readouterr().err


def test_a_long_zero_padded_plain_number_keeps_its_link(tmp_path):
    with Store(tmp_path / "h.db", secret=b"k" * 32) as s:
        s.import_file("a.csv", "a", "abn", [tx(7, "-100.00", "Me", cp="000000000123456789")], REG_FIXED)
        assert own_links(s) == ["POT"] and s.relink(REG_FIXED) == []


# ------------------------------------------------- #6: edge cases that crashed the report and the dashboard
def _t(day, amount, kind, category):
    return Transaction(date=date(2026, 1, day), amount=D(amount), account="M", source="bunq", kind=kind,
                       category=category, merchant="X")


@pytest.mark.parametrize("rows", [
    [_t(25, "3000", "income", "Salary")],                                                     # no spending at all
    [_t(3, "-50", "spending", "Shopping"), _t(4, "50", "spending", "Travel")],               # refunds cancel spending
], ids=["only-income", "refunds-cancel-spending"])
def test_reports_without_net_spending_do_not_crash(rows):
    a = analyse(rows)                                  # builds the observations too
    assert a.observations and not any("Biggest category" in o for o in a.observations)
    charts.category_bars(a)


def test_dashboard_renders_with_only_income(demo, tmp_path):
    from fastapi.testclient import TestClient

    from hishob.web.app import create_app
    db = tmp_path / "w.db"
    with Store(db) as s:
        s.import_file("a.csv", "a", "bunq", [tx(25, "3000.00", "Employer")], REG)
    client = TestClient(create_app(db, demo.dir / "demo.env", rules=lambda: demo.rules), base_url="http://127.0.0.1:8000")
    assert client.get("/").status_code == 200


# ------------------------------------------------- #7: a sub-cent amount never reaches an error message
def test_sub_cent_error_does_not_contain_the_amount():
    with pytest.raises(ValueError) as e:
        to_cents(D("12.345"))
    assert "12.345" not in str(e.value)


def test_upload_with_a_sub_cent_amount_is_a_clean_422(demo, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import hishob.web.app as m
    client = TestClient(m.create_app(tmp_path / "w.db", demo.dir / "demo.env", rules=lambda: demo.rules), base_url="http://127.0.0.1:8000")
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    real = m.load_directory

    def with_sub_cent(*a, **k):
        loaded = real(*a, **k)
        loaded.transactions[0].amount = D("12.345")
        return loaded
    monkeypatch.setattr(m, "load_directory", with_sub_cent)
    csv = sorted(demo.dir.glob("*.csv"))[0]
    r = client.post("/imports/upload", content=csv.read_bytes(),
                    headers={"X-CSRF-Token": token, "X-Filename": csv.name, "Content-Type": "text/csv"})
    assert r.status_code == 422 and "12.345" not in r.text
    with Store(tmp_path / "w.db") as s:
        assert s.summary()[0] == 0
