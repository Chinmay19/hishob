"""G3 (minimal): events that are not one-offs, shared payments (your share) and repayments. Synthetic data only."""
import re
from datetime import date
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from hishob import events, inbox
from hishob.accounts import AccountRegistry
from hishob.analysis import HABITS, analyse
from hishob.core.life import Life
from hishob.corrections import classifier_for
from hishob.models import Transaction
from hishob.reclassify import labelled_rows, reclassify
from hishob.store import Annotation, Store
from hishob.web.app import create_app

REG = AccountRegistry({})


def tx(day, amount, name, desc=""):
    return Transaction(date=date(2026, 5, day), amount=D(amount), account="MAIN", source="bunq", counterparty_name=name,
                       description=desc)


ROWS = [tx(1, "3000", "Northwind BV", "salary"), tx(3, "-100", "Grocer"), tx(10, "-800", "Hotel Lisboa", "4 nights"),
        tx(20, "200", "S. Friend", "tikkie hotel"), tx(21, "200", "K. Friend", "tikkie hotel"), tx(22, "200", "L. Friend", "hotel")]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "finance.db"
    with Store(path) as s:
        s.import_file("a.csv", "a", "bunq", list(ROWS), REG)
        reclassify(s, classifier_for(s, [], REG, []))
    return path


def ids_by_name(s):
    return {tx.counterparty_name: i for i, tx in s.load_with_ids()}


def rows(s):
    return labelled_rows(s, classifier_for(s, [], REG, []))


def test_done_when_a_hotel_for_four_counts_your_share_and_clears_as_friends_pay(db, tmp_path):
    with Store(db) as s, Life(tmp_path / "life.db") as life:
        n = ids_by_name(s)
        before = analyse([r.tx for r in rows(s)])
        assert before.spending == D(900)

        ev = events.track(s, life, [n["Hotel Lisboa"]], event="Lisbon trip", share=events.Share("split", 4))
        a = analyse([r.tx for r in rows(s)])
        assert a.spending == D(300)                                     # €200 hotel share + €100 groceries
        m = events.money([r for r in rows(s) if r.txn_id == n["Hotel Lisboa"]])
        assert (m.paid, m.yours, m.owed, m.still_owed) == (D(800), D(200), D(600), D(600))

        friends = ["S. Friend", "K. Friend", "L. Friend"]
        for k, name in enumerate(friends, 1):
            events.track(s, life, [n[name]], event="Lisbon trip", repayment=True)
            a = analyse([r.tx for r in rows(s)])
            (_, m, count), = [x for x in events.summaries(life, rows(s)) if x[0].id == ev]
            assert m.still_owed == D(600 - 200 * k) and count == 1 + k
            assert a.income == D(3600 - 200 * k) and a.spending == D(300)  # a repayment is never income; the share stays
        assert events.owed_overall(rows(s)).still_owed == 0


def test_an_event_is_not_a_one_off_unless_you_say_so(db, tmp_path):
    with Store(db) as s, Life(tmp_path / "life.db") as life:
        n = ids_by_name(s)
        events.track(s, life, [n["Hotel Lisboa"]], event="Lisbon trip")
        habits = analyse([r.tx for r in rows(s)], view=HABITS)
        assert habits.spending == D(900) and habits.one_offs == []       # a trip is part of your lifestyle
        events.track(s, life, [n["Hotel Lisboa"]], event="Lisbon trip", one_off=True, share=events.Share("amount", amount=D("250.00")))
        every, habits = analyse([r.tx for r in rows(s)]), analyse([r.tx for r in rows(s)], view=HABITS)
        assert every.one_off_spending == D(250) == every.spending - habits.spending   # the one-off counts your share too


def test_bad_requests_are_refused_and_nothing_is_written(db, tmp_path):
    with Store(db) as s, Life(tmp_path / "life.db") as life:
        n = ids_by_name(s)
        bad = [
            dict(txn_ids=[n["Hotel Lisboa"]], share=events.Share("amount", amount=D("900"))),            # more than paid
            dict(txn_ids=[n["Hotel Lisboa"], n["Grocer"]], share=events.Share("amount", amount=D("10"))),  # fixed share, two rows
            dict(txn_ids=[n["Hotel Lisboa"]], share=events.Share("amount", amount=D("1.234"))),           # not cents
            dict(txn_ids=[n["Hotel Lisboa"]], share=events.Share("split", 1)),
            dict(txn_ids=[n["S. Friend"]], share=events.Share("split", 2)),                                # money in
            dict(txn_ids=[n["Grocer"]], repayment=True),                                                   # money out
            dict(txn_ids=[n["Grocer"]], share=events.Share("halves")),
        ]
        for kw in bad:
            ids = kw.pop("txn_ids")
            with pytest.raises(events.TrackError):
                events.track(s, life, ids, event="X", **kw)
        assert s.annotations() == {} and life.events() == []


def test_a_split_rounds_to_cents_and_an_even_split_works_for_several_payments(db, tmp_path):
    with Store(db) as s, Life(tmp_path / "life.db") as life:
        n = ids_by_name(s)
        events.track(s, life, [n["Hotel Lisboa"], n["Grocer"]], share=events.Share("split", 3))
        notes = s.annotations()
        assert notes[n["Hotel Lisboa"]].share == D("266.67") and notes[n["Grocer"]].share == D("33.33")
        events.track(s, life, [n["Hotel Lisboa"]], share=events.Share("amount", amount=D("0")))      # paid it all for others
        assert s.annotations()[n["Hotel Lisboa"]] == Annotation(share=D("0.00"))


def test_a_repayment_is_not_left_in_the_inbox_as_unclear_income(db, tmp_path):
    with Store(db) as s, Life(tmp_path / "life.db") as life:
        n = ids_by_name(s)
        def unclear():
            return {i for it in inbox.build(rows(s)).items if it.kind == "unclear-income" for i in it.txn_ids}
        assert n["S. Friend"] in unclear()
        events.track(s, life, [n["S. Friend"]], repayment=True)
        assert n["S. Friend"] not in unclear()


# ------------------------------------------------------------------ web
@pytest.fixture
def web(db, tmp_path):
    env = tmp_path / "x.env"
    env.write_text("")
    client = TestClient(create_app(db, env, rules=lambda: []), base_url="http://127.0.0.1:8000")
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    return client, token


def test_web_tracks_a_shared_payment_and_the_event_pages_show_what_is_owed(web, db):
    client, token = web
    with Store(db) as s:
        n = ids_by_name(s)
    h = {"X-CSRF-Token": token}
    r = client.post("/track", json={"txn_ids": [n["Hotel Lisboa"]], "event": "Lisbon trip", "share": "split", "people": 4}, headers=h)
    assert r.status_code == 200 and "shared in Lisbon trip" in r.json()["lines"][0]
    assert client.post("/track", json={"txn_ids": [n["S. Friend"]], "event": "Lisbon trip", "repayment": True}, headers=h).status_code == 200

    listing = client.get("/events").text
    assert "Lisbon trip" in listing and "€400.00 owed to you" in listing
    ev_id = re.search(r'href="/events/(\d+)"', listing).group(1)
    page = client.get(f"/events/{ev_id}").text
    assert "€200.00" in page and "€800.00" in page and "€400.00" in page and "your share €200.00" in page
    dash = client.get("/?tab=lifetime").text
    assert "Trips &amp; events" in dash and "€400.00 owed to you" in dash

    bad = client.post("/track", json={"txn_ids": [n["Grocer"]], "share": "amount", "share_amount": "500"}, headers=h)
    assert bad.status_code == 422 and "more than what you paid" in bad.json()["detail"]
    assert client.post("/track", json={"txn_ids": [n["Grocer"]]}).status_code == 403                    # CSRF


def test_repayments_are_never_one_off_candidates_and_the_inbox_total_uses_your_share(db, tmp_path):
    from hishob import oneoffs
    with Store(db) as s, Life(tmp_path / "life.db") as life:
        n = ids_by_name(s)
        events.track(s, life, [n["S. Friend"], n["K. Friend"], n["L. Friend"]], repayment=True)
        assert not {x.txn_id for x in oneoffs.suggest(rows(s), set(), min_amount=D(1))} & {n["S. Friend"], n["K. Friend"], n["L. Friend"]}
        events.track(s, life, [n["Hotel Lisboa"]], share=events.Share("split", 4))
        hotel = next(it for it in inbox.build(rows(s)).items if n["Hotel Lisboa"] in it.txn_ids)
        assert hotel.total == D("-200.00")


def test_a_shared_payment_is_judged_by_your_share_everywhere_else_too(db, tmp_path):
    from hishob import oneoffs
    from hishob.corrections import Correction, preview
    with Store(db) as s, Life(tmp_path / "life.db") as life:
        n = ids_by_name(s)
        assert n["Hotel Lisboa"] in {x.txn_id for x in oneoffs.suggest(rows(s), set(), min_amount=D(500))}
        events.track(s, life, [n["Hotel Lisboa"]], share=events.Share("split", 4))
        assert n["Hotel Lisboa"] not in {x.txn_id for x in oneoffs.suggest(rows(s), set(), min_amount=D(500))}
        make = lambda extra: classifier_for(s, [], REG, [], extra)       # noqa: E731
        assert preview(s, make, Correction("this", "Travel", [n["Hotel Lisboa"]])).total == D("-200.00")


def test_a_repayment_is_never_proposed_as_half_of_an_internal_transfer(tmp_path):
    from hishob import profile
    out = tx(5, "-150", "Concert tickets")
    back = Transaction(date=date(2026, 5, 5), amount=D("150"), account="SAVINGS", source="bunq", counterparty_name="S. Friend")
    path = tmp_path / "f.db"
    with Store(path) as s, Life(tmp_path / "life.db") as life:
        s.import_file("a.csv", "a", "bunq", [out, back], REG)
        reclassify(s, classifier_for(s, [], REG, []))
        assert len(profile.transfer_pairs(rows(s))) == 1                  # same amount, same day, two accounts
        events.track(s, life, [ids_by_name(s)["S. Friend"]], repayment=True)
        assert profile.transfer_pairs(rows(s)) == []
