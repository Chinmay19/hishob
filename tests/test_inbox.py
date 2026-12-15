"""B2: the inbox queue and its page. Synthetic data only."""
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hishob import inbox
from hishob.classify import Label, load_rules
from hishob.models import Transaction
from hishob.reclassify import LabelledRow
from hishob.web.app import create_app

ROOT = Path(__file__).resolve().parent.parent


def row(i, name, amount, category, kind="spending", conf=0.9, locked=False, desc=""):
    tx = Transaction(date=date(2026, 1, 1 + i % 27), amount=D(amount), account="M", source="bunq", counterparty_name=name, description=desc)
    return LabelledRow(i, tx, Label(kind, category, name.title(), "test", 0.0 if category in ("Uncategorised", "Other income") else conf),
                       locked, True)


def test_groups_per_merchant_largest_first_and_skips_locked_rows():
    rows = [row(1, "SMALL SHOP", "-5", "Uncategorised"), row(2, "BIG SHOP", "-40", "Uncategorised"),
            row(3, "BIG SHOP", "-60", "Uncategorised"), row(4, "MINE", "-500", "Uncategorised", locked=True),
            row(5, "GROCER", "-30", "Groceries")]
    ib = inbox.build(rows)
    assert [(i.merchant, i.count, i.total) for i in ib.items] == [("Big Shop", 2, D("-100")), ("Small Shop", 1, D("-5"))]
    assert ib.uncategorised_total == D("105") and ib.spending_total == D("635")
    assert ib.items[0].txn_ids == [2, 3] and ib.items[0].has_name


def test_rows_are_grouped_by_counterparty_name_so_one_merchant_rule_clears_the_group():
    rows = [row(1, "SHOP ONE", "-5", "Uncategorised"), row(2, "SHOP ONE", "-6", "Uncategorised")]
    other = row(3, "SHOP 1", "-7", "Uncategorised")
    other = LabelledRow(3, other.tx, Label("spending", "Uncategorised", "Shop One", "test", 0.0), False, True)
    items = inbox.build(rows + [other]).items
    assert sorted(i.count for i in items) == [1, 2] and {i.merchant for i in items} == {"Shop One"}


def test_unclear_income_is_queued_after_spending_and_confident_income_is_not():
    rows = [row(1, "SOMEONE", "150", "Other income", kind="income"), row(2, "EMPLOYER", "3000", "Salary", kind="income"),
            row(3, "SHOP", "-5", "Uncategorised")]
    assert [(i.kind, i.merchant) for i in inbox.build(rows).items] == [("uncategorised", "Shop"), ("unclear-income", "Someone")]


def test_suggestions_come_from_shared_words_then_popular_categories():
    rows = [row(1, "GREEN GROCER AMSTERDAM", "-20", "Groceries"), row(2, "CITY CAFE", "-4", "Dining out"),
            row(3, "CITY CAFE", "-4", "Dining out"), row(4, "GREEN GROCER UTRECHT", "-9", "Uncategorised")]
    (item,) = inbox.build(rows).items
    assert item.suggestions[:2] == ["Groceries", "Dining out"] and "Uncategorised" not in item.suggestions


def test_suggestions_are_capped_at_nine():
    rows = [row(i, f"SHOP{i}", "-1", f"Category {i}") for i in range(12)] + [row(99, "NEW", "-1", "Uncategorised")]
    assert len(inbox.build(rows).items[0].suggestions) == inbox.MAX_SUGGESTIONS


def test_an_empty_queue():
    ib = inbox.build([row(1, "GROCER", "-30", "Groceries")])
    assert ib.items == [] and ib.share == 0


@pytest.fixture
def web(demo, tmp_path):
    defaults = load_rules([ROOT / "rules.toml"])          # without the demo's own rules, so some rows stay uncategorised
    client = TestClient(create_app(tmp_path / "w.db", demo.dir / "demo.env", rules=lambda: defaults), base_url="http://127.0.0.1:8000")
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    for p in sorted(demo.dir.glob("*.csv")):
        client.post("/imports/upload", content=p.read_bytes(), headers={"X-CSRF-Token": token, "X-Filename": p.name})
    return client, token


def test_inbox_page_and_items_and_accepting_a_suggestion_clears_the_merchant(web):
    client, token = web
    page = client.get("/inbox")
    assert page.status_code == 200 and "/static/inbox.js" in page.text and 'href="/inbox"' in page.text
    data = client.get("/inbox/items").json()
    assert data["items"] and data["share"] > 0 and data["categories"]
    item = next(i for i in data["items"] if i["kind"] == "uncategorised" and i["has_name"])
    r = client.post("/corrections/apply", json={"scope": "merchant", "category": item["suggestions"][0], "txn_ids": [item["example_id"]],
                                                "text": "", "new_kind": "spending"}, headers={"X-CSRF-Token": token})
    assert r.status_code == 200
    after = client.get("/inbox/items").json()
    assert item["key"] not in {i["key"] for i in after["items"]}
    assert after["uncategorised_total"] != data["uncategorised_total"]


def _apply(client, token, body):
    return client.post("/corrections/apply", json={"text": "", "new_kind": "spending", **body}, headers={"X-CSRF-Token": token})


def test_accepting_a_nameless_group_labels_exactly_those_rows(demo, tmp_path):
    from hishob.accounts import AccountRegistry
    from hishob.store import Store
    db = tmp_path / "w.db"
    nameless = [Transaction(date=date(2026, 1, d), amount=D("-3.00"), account="M", source="bunq", description="MYSTERY KIOSK",
                            source_file="a.csv", account_number="NL00BUNQ0000000001") for d in (3, 4)]
    with Store(db) as s:
        s.import_file("a.csv", "a", "bunq", nameless, AccountRegistry({}))
    client = TestClient(create_app(db, demo.dir / "demo.env", rules=lambda: []), base_url="http://127.0.0.1:8000")
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    (item,) = client.get("/inbox/items").json()["items"]
    assert not item["has_name"] and item["count"] == 2
    assert _apply(client, token, {"scope": "this", "category": "Dining out", "txn_ids": item["txn_ids"]}).status_code == 200
    assert client.get("/inbox/items").json()["items"] == []
    with Store(db) as s:
        assert {sl.label.category for sl in s.labels().values()} == {"Dining out"}


def test_accepting_unclear_income_moves_it_out_of_the_queue(demo, tmp_path):
    from hishob.store import Store
    db = tmp_path / "w.db"
    client = TestClient(create_app(db, demo.dir / "demo.env", rules=lambda: []), base_url="http://127.0.0.1:8000")   # no rules: income is unclear
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    for p in sorted(demo.dir.glob("*.csv")):
        client.post("/imports/upload", content=p.read_bytes(), headers={"X-CSRF-Token": token, "X-Filename": p.name})
    with Store(db) as s:
        s.set_manual_label(next(iter(s.labels())), "income", "Salary")          # so "Salary" exists as an income category
    items = client.get("/inbox/items").json()["items"]
    inc = next(i for i in items if i["kind"] == "unclear-income" and i["has_name"])
    assert _apply(client, token, {"scope": "merchant", "category": "Salary", "txn_ids": [inc["example_id"]]}).status_code == 200
    assert inc["key"] not in {i["key"] for i in client.get("/inbox/items").json()["items"]}
