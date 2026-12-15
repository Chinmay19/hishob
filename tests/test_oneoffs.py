"""B3 one-offs and G1 shared core (life.db). Synthetic data only."""
import re
import sqlite3
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hishob import oneoffs
from hishob.analysis import HABITS, analyse
from hishob.cli import main
from hishob.config import load_settings
from hishob.core.life import EVENT, MIGRATIONS, Life, LifeError
from hishob.corrections import classifier_for
from hishob.migrate import migrate
from hishob.reclassify import labelled_rows, reclassify
from hishob.store import Store
from hishob.web.app import create_app

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "tests" / "golden" / "life_schema_latest.sql"


# ------------------------------------------------------------------ G1: the core service
def test_life_db_matches_its_golden_schema(tmp_path):
    conn = sqlite3.connect(tmp_path / "life.db")
    migrate(conn, MIGRATIONS)
    schema = "\n".join(r[0].strip() + ";" for r in conn.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name")) + "\n"
    assert schema == GOLDEN.read_text(), "life.db schema changed: add a numbered core migration and update the golden file"


def test_events_are_unique_by_name_and_links_go_both_ways(tmp_path):
    with Life(tmp_path / "life.db") as life:
        a = life.create_event("Lisbon trip")
        assert life.create_event("  lisbon   TRIP ").id == a.id and len(life.events()) == 1
        life.link("finance.txn", 7, EVENT, a.id, "part-of")
        life.link("finance.txn", 7, EVENT, a.id, "part-of")                 # idempotent
        assert [(x.from_id, x.to_id) for x in life.links_for(EVENT, a.id)] == [(7, a.id)]
        assert life.links_for("finance.txn", 7) == life.links_for(EVENT, a.id)
        life.unlink("finance.txn", 7, EVENT)
        assert life.links_for(EVENT, a.id) == []
        with pytest.raises(LifeError):
            life.create_event("   ")


def test_no_module_outside_core_queries_the_core_tables():
    pattern = re.compile(r"\b(FROM|INTO|UPDATE|JOIN)\s+(people|events|links)\b", re.I)
    offenders = [str(p.relative_to(ROOT)) for p in (ROOT / "hishob").rglob("*.py")
                 if "core" not in p.relative_to(ROOT / "hishob").parts and pattern.search(p.read_text())]
    assert offenders == []


# ------------------------------------------------------------------ B3: marking and the two views
@pytest.fixture
def db(demo, tmp_path):
    path = tmp_path / "h.db"
    with Store(path) as s:
        s.import_loaded(demo.loaded, demo.settings.registry)
        reclassify(s, classifier_for(s, demo.rules, demo.settings.registry, demo.settings.owner_names))
    return path


def rows_of(db, demo):
    with Store(db) as s:
        return labelled_rows(s, classifier_for(s, demo.rules, demo.settings.registry, demo.settings.owner_names))


def biggest_spending(rows, n=2):
    return [r.txn_id for r in sorted((r for r in rows if r.label.kind == "spending"), key=lambda r: r.tx.amount)[:n]]


def test_marking_flags_links_and_unmarking_undoes_both(db, demo, tmp_path):
    ids = biggest_spending(rows_of(db, demo))
    with Store(db) as s, Life(tmp_path / "life.db") as life:
        ev = oneoffs.mark(s, life, ids, True, "new laptop", "Big purchases")
        assert {i: s.annotations()[i] for i in ids} == {i: (True, "new laptop") for i in ids}
        assert oneoffs.event_txn_ids(life, ev) == sorted(ids)
        oneoffs.mark(s, life, ids, False)
        assert s.annotations() == {} and oneoffs.event_txn_ids(life, ev) == []
        with pytest.raises(oneoffs.OneOffError):
            oneoffs.mark(s, life, [10**9], True)
        with pytest.raises(oneoffs.OneOffError):
            oneoffs.mark(s, life, ids, True, "x" * 300)


def test_habits_leaves_one_offs_out_and_the_difference_reconciles(db, demo, tmp_path):
    ids = biggest_spending(rows_of(db, demo))
    with Store(db) as s, Life(tmp_path / "life.db") as life:
        oneoffs.mark(s, life, ids, True)
    txs = [r.tx for r in rows_of(db, demo)]
    every, habits = analyse(txs), analyse(txs, view=HABITS)
    assert every.one_off_spending > 0 and len(every.one_offs) == len(habits.one_offs) == 2
    assert every.spending - habits.spending == every.one_off_spending
    assert every.income - habits.income == every.one_off_income
    assert habits.n_transactions == every.n_transactions - 2 and habits.avg_monthly_spending < every.avg_monthly_spending
    assert habits.integrity.coverage == every.integrity.coverage                  # integrity always sees every row


def test_habits_with_nothing_flagged_equals_everything(demo):
    txs = [replace(t) for t in demo.loaded.transactions]
    assert analyse(txs, view=HABITS).spending == analyse(txs).spending


def test_suggestions_find_big_rare_items_but_not_recurring_or_flagged(db, demo):
    rows = rows_of(db, demo)
    recurring = {r.merchant for r in analyse([r.tx for r in rows]).recurring}
    found = {next(r for r in rows if r.txn_id == x.txn_id).label.merchant for x in oneoffs.suggest(rows, recurring)}
    assert any("Coolblue" in m for m in found)                                    # the synthetic laptop
    assert any(next(r for r in rows if r.txn_id == x.txn_id).label.kind == "income" for x in oneoffs.suggest(rows, recurring))   # the gift
    assert not found & recurring
    assert oneoffs.suggest(rows, recurring, min_amount=D(10**6)) == []           # the threshold is a setting


def test_one_off_thresholds_come_from_the_env_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("ACCOUNT_MAIN=NL00BUNQ0000000001\nONE_OFF_MIN=250\nONE_OFF_FACTOR=2.5\n")
    s = load_settings(env)
    assert (s.one_off_min, s.one_off_factor) == (D("250"), D("2.5"))
    env.write_text("ONE_OFF_MIN=lots\n")
    with pytest.raises(ValueError, match="ONE_OFF_MIN"):
        load_settings(env)


# ------------------------------------------------------------------ web + PDF
@pytest.fixture
def web(demo, db):
    client = TestClient(create_app(db, demo.dir / "demo.env", rules=lambda: demo.rules), base_url="http://127.0.0.1:8000")
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    return client, token


def test_web_marking_changes_the_habits_view_and_the_event_page_lists_the_rows(web, db, demo):
    client, token = web
    ids = biggest_spending(rows_of(db, demo))
    r = client.post("/oneoffs", json={"txn_ids": ids, "one_off": True, "note": "", "event": "Big purchases"}, headers={"X-CSRF-Token": token})
    assert r.status_code == 200 and "marked one-off" in r.json()["lines"][0]
    every, habits = client.get("/").text, client.get("/?view=habits").text
    assert "One-offs" in every and "left out of the numbers above" in habits and "included above" in every
    events = client.get("/events").text
    assert "Big purchases" in events
    ev_id = re.search(r'href="/events/(\d+)"', events).group(1)
    page = client.get(f"/events/{ev_id}").text
    assert page.count('class="nowrap"') == 2
    assert client.get("/events/999").status_code == 404


def test_web_refuses_bad_one_off_requests(web):
    client, token = web
    assert client.post("/oneoffs", json={"txn_ids": [10**9], "one_off": True}, headers={"X-CSRF-Token": token}).status_code == 422
    assert client.post("/oneoffs", json={"txn_ids": [1], "one_off": True}).status_code == 403                    # CSRF


def test_pdf_report_honours_the_view(db, demo, tmp_path, capsys):
    with Store(db) as s, Life(db.with_name("life.db")) as life:
        oneoffs.mark(s, life, biggest_spending(rows_of(db, demo)), True)
    for view in ("everything", "habits"):
        out = tmp_path / f"{view}.pdf"
        assert main(["report", "--env", str(demo.dir / "demo.env"), "--db", str(db), "--out", str(out), "--view", view]) == 0
        assert out.stat().st_size > 10_000
