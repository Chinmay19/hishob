"""B4: the context profile, ambiguous transfers and transfer pairs. Synthetic data only."""
from datetime import date
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from hishob import inbox
from hishob import profile as prof
from hishob.accounts import AccountRegistry
from hishob.classify import Classifier, Label, Rule
from hishob.core.life import Life
from hishob.models import Transaction
from hishob.reclassify import LabelledRow
from hishob.store import Store
from hishob.web.app import create_app


def tx(amount, name="ACME", day=25, account="M", desc="", txn_type="", source="bunq"):
    return Transaction(date=date(2026, 3, day), amount=D(amount), account=account, source=source, counterparty_name=name,
                       description=desc, txn_type=txn_type)


def item(**kw):
    base = dict(id=1, type="income", name="Salary", pattern="acme", category="Salary", kind="income")
    return prof.ProfileItem(**{**base, **kw})


# ------------------------------------------------------------------ matching
def test_an_item_matches_direction_text_amount_and_day():
    it = item(amount=D("1000"), tolerance_pct=5, day_from=23, day_to=27)
    assert it.matches(tx("1020"))
    assert not it.matches(tx("-1000"))                   # income item, money going out
    assert not it.matches(tx("1100"))                    # outside 5%
    assert not it.matches(tx("1000", day=10))            # outside the day window
    assert not it.matches(tx("1000", name="OTHER"))
    assert it.matches(tx("1000", name="", desc="salary from Acme bv"))


def test_a_day_window_can_wrap_over_the_month_end_and_an_account_narrows_it():
    it = item(type="transfer", kind="transfer", category="Rent split", day_from=28, day_to=3, account="M")
    assert it.matches(tx("-50", day=1)) and it.matches(tx("-50", day=29))
    assert not it.matches(tx("-50", day=15))
    assert not it.matches(tx("-50", day=1, account="OTHER"))


@pytest.mark.parametrize("args, msg", [
    (("bogus", "n", "abc", "c", "income", None, 10, None, None), "type"),
    (("income", "n", "ab", "c", "income", None, 10, None, None), "3 characters"),
    (("income", "n", "abc", "c", "spending", None, 10, None, None), "income"),
    (("transfer", "n", "abc", "c", "transfer", D("-5"), 10, None, None), "positive"),
    (("transfer", "n", "abc", "c", "transfer", D("5.001"), 10, None, None), "cents"),
    (("transfer", "n", "abc", "c", "transfer", None, 10, 5, None), "both days"),
    (("transfer", "n", "abc", "c", "transfer", None, 10, 0, 3), "both days"),
    (("transfer", "", "abc", "c", "transfer", None, 10, None, None), "1 to"),
])
def test_validation(args, msg):
    with pytest.raises(prof.ProfileError, match=msg):
        prof.validate(*args)


def test_the_classifier_uses_the_profile_after_rules_with_a_context_reason():
    it = item(id=7)
    c = Classifier([], AccountRegistry({}), profile=[it])
    lab = c.label(tx("3000"))
    assert (lab.category, lab.reason, lab.confidence) == ("Salary", "context:7", prof.CONF_CONTEXT)
    rule = Rule(patterns=[], category="Bonus", kind="income", counterparty="ACME", ref="t")
    assert Classifier([rule], AccountRegistry({}), profile=[it]).label(tx("3000")).category == "Bonus"


# ------------------------------------------------------------------ proposals
def test_a_large_unexplained_bank_transfer_is_ambiguous_and_goes_to_the_inbox():
    default = Label("spending", "Uncategorised", "Someone", "default", 0.0)
    big = tx("-400", name="SOMEONE", txn_type="SEPA Overboeking")
    assert prof.is_ambiguous_transfer(big, default)
    assert not prof.is_ambiguous_transfer(tx("-100", txn_type="SEPA Overboeking"), default)          # too small
    assert not prof.is_ambiguous_transfer(tx("-400", txn_type="BEA"), default)                         # a card payment
    assert not prof.is_ambiguous_transfer(tx("-400", txn_type="SEPA Incasso"), default)                # a direct debit
    assert not prof.is_ambiguous_transfer(tx("-400", txn_type="iDEAL", desc="iDEAL webshop"), default)  # a shop payment
    assert not prof.is_ambiguous_transfer(big, Label("spending", "Gifts", "Someone", "rule:x", 0.9))   # explained
    rows = [LabelledRow(1, big, default, False, True), LabelledRow(2, tx("-5", name="KIOSK"), default, False, True)]
    ib = inbox.build(rows)
    assert [i.kind for i in ib.items] == ["uncategorised", "ambiguous-transfer"]
    assert ib.uncategorised_total == D("405")


def test_transfer_pairs_match_the_same_amount_across_accounts_within_a_day():
    def r(i, amount, account, day, kind="spending", locked=False):
        return LabelledRow(i, tx(amount, account=account, day=day), Label(kind, "x", "x", "default", 0.0), locked, True)
    rows = [r(1, "-500", "A", 10), r(2, "500", "B", 11), r(3, "-70", "A", 12), r(4, "70", "A", 12),   # same account: no
            r(5, "-90", "A", 14), r(6, "90", "B", 17),                                              # three days apart: no
            r(7, "-30", "A", 20, locked=True), r(8, "30", "B", 20),                                   # locked: no
            r(9, "-40", "A", 21, kind="transfer"), r(10, "40", "B", 21),                              # already a transfer: no
            r(11, "-60", "A", 22, kind="card_payment"), r(12, "60", "B", 22)]                         # a card repayment: no
    assert [(p.out_id, p.in_id, p.amount) for p in prof.transfer_pairs(rows)] == [(1, 2, D("500"))]


def test_pair_details_show_masked_own_numbers_and_what_each_bank_line_says():
    reg = AccountRegistry({"A": ["NL00BANK0000001111"], "B": ["NL00BANK0000002222"]})

    def legs(out_cp="", in_numbered=False):
        o = tx("-17.99", name="ALEX EXAMPLE", account="A", day=10, desc="to savings")
        o.counterparty_account = out_cp                                     # freshly parsed: the raw number
        i = tx("17.99", name="ALEX EXAMPLE", account="B", day=11)
        i.counterparty_numbered = in_numbered                               # loaded from the database: only a flag
        lab = Label("spending", "x", "x", "default", 0.0)
        return {1: LabelledRow(1, o, lab, False, True), 2: LabelledRow(2, i, lab, False, True)}

    pair = prof.Pair(1, 2, "2026-03-10", D("17.99"), "A", "B")
    d = prof.pair_details(pair, legs(), reg)
    assert (d["out"]["own"], d["in"]["own"], d["check"]) == ("…1111", "…2222", "none")
    assert d["out"]["date"] == "2026-03-10" and d["in"]["date"] == "2026-03-11" and d["out"]["name"] == "ALEX EXAMPLE"
    assert "0000001111" not in repr(d)                                                  # never a full number
    assert prof.pair_details(pair, legs(out_cp="NL00BANK0000009999"), reg)["check"] == "differ"
    assert prof.pair_details(pair, legs(in_numbered=True), reg)["in"]["numbered"] is True
    assert prof.pair_details(pair, legs(), None)["out"]["own"] == ""                    # no .env: no own numbers


def test_toml_export_escapes_text():
    text = prof.to_toml([item(name='Pay "main"', pattern="a\\b", amount=D("10.50"), day_from=1, day_to=3)], D("300"))
    assert 'name = "Pay \\"main\\""' in text and 'pattern = "a\\\\b"' in text
    assert "investing_target = 300" in text and "days = [1, 3]" in text and "amount = 10.50" in text


# ------------------------------------------------------------------ web
@pytest.fixture
def web(demo, tmp_path):
    db = tmp_path / "w.db"
    client = TestClient(create_app(db, demo.dir / "demo.env", rules=lambda: []), base_url="http://127.0.0.1:8000")   # no rules at all
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    for p in sorted(demo.dir.glob("*.csv")):
        client.post("/imports/upload", content=p.read_bytes(), headers={"X-CSRF-Token": token, "X-Filename": p.name})
    return client, token, db


def _post(client, token, url, body):
    return client.post(url, json=body, headers={"X-CSRF-Token": token})


def _by_merchant(db, text):
    with Store(db) as s:
        labels = s.labels()
        return [labels[i].label for i, t in s.load_with_ids() if text in t.counterparty_name]


def test_done_when_profile_items_alone_label_the_salary_and_the_investing(web):
    client, token, db = web
    assert {lab.reason for lab in _by_merchant(db, "Northwind")} == {"default"}
    r = _post(client, token, "/profile/items", {"type": "income", "name": "Salary", "pattern": "Northwind", "category": "Salary",
                                                 "kind": "income", "amount": "4215.60", "tolerance_pct": 2, "day_from": 22, "day_to": 28})
    assert r.status_code == 200 and any("moved" in line or "relabelled" in line for line in r.json()["lines"])
    r = _post(client, token, "/profile/items", {"type": "transfer", "name": "Investing", "pattern": "Trading 212", "category": "Investments",
                                                 "kind": "investment", "amount": "300", "tolerance_pct": 20})
    assert r.status_code == 200
    salary, invest = _by_merchant(db, "Northwind"), _by_merchant(db, "Trading 212")
    assert len(salary) == 12 and {(lab.category, lab.kind) for lab in salary} == {("Salary", "income")}
    assert len(invest) == 12 and {(lab.category, lab.kind) for lab in invest} == {("Investments", "investment")}
    assert all(lab.reason.startswith("context:") for lab in salary + invest)

    page = client.get("/profile")
    assert page.status_code == 200 and "Northwind" in page.text and "/static/profile.js" in page.text and 'href="/profile"' in page.text
    assert _post(client, token, "/profile/target", {"amount": "300"}).status_code == 200
    page = client.get("/profile").text
    assert "on target" in page and " short</span>" not in page                # the last six months each invested 300
    assert _post(client, token, "/profile/target", {"amount": "350"}).status_code == 200
    assert "€50 short" in client.get("/profile").text
    export = client.get("/profile.toml")
    assert export.status_code == 200 and "attachment" in export.headers["content-disposition"] and 'pattern = "Northwind"' in export.text

    sal_id = next(it.id for it in Store(db).profile_items() if it.name == "Salary")
    assert _post(client, token, f"/profile/items/{sal_id}/delete", {}).status_code == 200
    assert {lab.reason for lab in _by_merchant(db, "Northwind")} == {"default"}
    assert {lab.category for lab in _by_merchant(db, "Trading 212")} == {"Investments"}
    assert _post(client, token, f"/profile/items/{sal_id}/delete", {}).status_code == 404


def test_profile_changes_leave_manual_labels_alone(web):
    client, token, db = web
    with Store(db) as s:
        first = next(i for i, t in s.load_with_ids() if "Northwind" in t.counterparty_name)
        s.set_manual_label(first, "income", "Bonus")
    _post(client, token, "/profile/items", {"type": "income", "name": "Salary", "pattern": "Northwind", "category": "Salary", "kind": "income"})
    with Store(db) as s:
        assert s.labels()[first].label.category == "Bonus"


def test_a_person_item_creates_a_person_in_the_shared_core(web):
    client, token, db = web
    r = _post(client, token, "/profile/items", {"type": "person", "name": "Jamie Example", "pattern": "Jamie", "category": "Family transfers",
                                                 "kind": "transfer"})
    assert r.status_code == 200
    with Life(db.with_name("life.db")) as life:
        people = life.people()
    (pid,) = [i for i, n in people.items() if n == "Jamie Example"]
    with Store(db) as s:
        assert [it.person_id for it in s.profile_items()] == [pid]


@pytest.mark.parametrize("body", [
    {"type": "income", "name": "x", "pattern": "ab", "category": "c", "kind": "income"},
    {"type": "income", "name": "x", "pattern": "abc", "category": "c", "kind": "income", "account": "NOPE"},
    {"type": "income", "name": "x", "pattern": "abc", "category": "c", "kind": "income", "amount": "-1"},
    {"type": "nope", "name": "x", "pattern": "abc", "category": "c", "kind": "income"},
])
def test_bad_profile_items_are_refused(web, body):
    client, token, db = web
    assert _post(client, token, "/profile/items", body).status_code == 422
    with Store(db) as s:
        assert s.profile_items() == []


def test_a_refused_person_item_leaves_no_person_behind(web):
    client, token, db = web
    body = {"type": "person", "name": "Nobody Here", "pattern": "Nobody", "category": "Gifts", "kind": "spending", "account": "NOPE"}
    assert _post(client, token, "/profile/items", body).status_code == 422
    with Life(db.with_name("life.db")) as life:
        assert "Nobody Here" not in life.people().values()


def test_profile_posts_need_the_csrf_token(web):
    client, _, _ = web
    assert client.post("/profile/target", json={"amount": "1"}).status_code == 403


def test_confirming_a_transfer_pair_locks_both_rows_and_undo_restores_them(demo, tmp_path):
    db = tmp_path / "w.db"
    legs = [Transaction(date=date(2026, 2, 3), amount=D("-750.00"), account="A", source="bunq", counterparty_name="SOMEONE",
                        description="move", txn_type="SEPA Overboeking", source_file="a.csv", account_number="NL00BUNQ0000000001"),
            Transaction(date=date(2026, 2, 4), amount=D("750.00"), account="B", source="bunq", counterparty_name="SOMEONE",
                        description="move", txn_type="SEPA Overboeking", source_file="b.csv", account_number="NL00BUNQ0000000002")]
    with Store(db) as s:
        s.import_file("a.csv", "a", "bunq", legs[:1], AccountRegistry({}))
        s.import_file("b.csv", "b", "bunq", legs[1:], AccountRegistry({}))
    client = TestClient(create_app(db, demo.dir / "demo.env", rules=lambda: []), base_url="http://127.0.0.1:8000")
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    data = client.get("/inbox/items").json()
    (pair,) = data["pairs"]
    assert pair["out"]["account"] == "A" and pair["in"]["account"] == "B" and pair["check"] == "none"     # no counterparty numbers on these lines
    assert "ambiguous-transfer" in {i["kind"] for i in data["items"]}
    r = _post(client, token, "/inbox/transfer", {"txn_ids": pair["txn_ids"]})
    assert r.status_code == 200
    with Store(db) as s:
        labs = s.labels()
        assert {(labs[i].label.kind, labs[i].label.category, labs[i].locked) for i in pair["txn_ids"]} == {("transfer", prof.INTERNAL, True)}
    after = client.get("/inbox/items").json()
    assert after["pairs"] == [] and after["items"] == []
    assert _post(client, token, "/corrections/undo", {"token": r.json()["undo"]}).status_code == 200
    with Store(db) as s:
        assert not any(sl.locked for sl in s.labels().values())
    assert client.get("/inbox/items").json()["pairs"]
    assert _post(client, token, "/inbox/transfer", {"txn_ids": [999999]}).status_code == 422
    with Store(db) as s:
        s.set_manual_label(pair["txn_ids"][0], "spending", "Gifts")
    assert _post(client, token, "/inbox/transfer", {"txn_ids": pair["txn_ids"]}).status_code == 409
    with Store(db) as s:
        labs = s.labels()
        assert labs[pair["txn_ids"][0]].label.category == "Gifts" and pair["txn_ids"][1] not in {i for i, sl in labs.items() if sl.locked}
