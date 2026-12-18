"""B1.2: fix a category once. Scopes, preview, apply, undo; rules made in the app; locked labels are never touched."""
import pytest

from hishob.classify import Classifier
from hishob.corrections import (
    Correction,
    CorrectionError,
    apply,
    category_kinds,
    classifier_for,
    delete_rule,
    preview,
    undo,
)
from hishob.parsers import load_directory
from hishob.reclassify import reclassify
from hishob.store import Store


@pytest.fixture
def s(demo, tmp_path):
    with Store(tmp_path / "c.db") as store:
        store.import_loaded(load_directory(demo.dir, demo.settings.registry), demo.settings.registry)
        reclassify(store, Classifier(demo.rules, demo.settings.registry, demo.settings.owner_names))
        yield store


@pytest.fixture
def make(demo, s):
    return lambda extra: classifier_for(s, demo.rules, demo.settings.registry, demo.settings.owner_names, extra)


def cat_of(s, i):
    return s.labels()[i].label.category


def pick(s, category):
    """A transaction in `category` whose counterparty has several other transactions."""
    by_name = {}
    for i, tx in s.load_with_ids():
        if cat_of(s, i) == category and tx.counterparty_name.strip():
            by_name.setdefault(tx.counterparty_name, []).append(i)
    return max(by_name.values(), key=len)


def test_only_this_locks_a_manual_label_and_nothing_else_moves(s, make):
    ids = pick(s, "Groceries")
    before = {i: sl.label.category for i, sl in s.labels().items()}
    a = apply(s, make, Correction("this", "Hobby", [ids[0]], new_kind="spending"))
    assert "1 transaction moved from Groceries to Hobby" in a.lines[0]
    sl = s.labels()[ids[0]]
    assert sl.locked and sl.label.category == "Hobby" and sl.label.reason == "manual"
    assert {i: x.label.category for i, x in s.labels().items() if i != ids[0]} == {i: c for i, c in before.items() if i != ids[0]}
    reclassify(s, make([]))                                              # a later reclassify keeps it
    assert s.labels()[ids[0]].label.category == "Hobby"


def test_merchant_scope_adds_a_rule_and_moves_every_transaction_of_that_counterparty(s, make):
    ids = pick(s, "Groceries")
    assert len(ids) > 2
    p = preview(s, make, Correction("merchant", "Weekly shop", [ids[0]]))
    assert p.count == len(ids) and p.rows and p.rows[0]["to"] == "Weekly shop"
    amounts = {i: tx.amount for i, tx in s.load_with_ids()}
    assert p.total == sum(amounts[i] for i in ids)                       # the total covers every row, not only those shown
    assert all("amount" in r for r in p.rows)
    assert all(cat_of(s, i) == "Groceries" for i in ids)                 # a preview saves nothing
    assert s.user_rules() == []

    a = apply(s, make, Correction("merchant", "Weekly shop", [ids[0]]))
    assert a.rule_id and any(f"{len(ids)} transactions moved from Groceries to Weekly shop" in ln for ln in a.lines)
    assert {cat_of(s, i) for i in ids} == {"Weekly shop"}
    assert all(s.labels()[i].label.reason == f"rule:user:{a.rule_id}" for i in ids)
    assert category_kinds(s)["Weekly shop"] == "spending"


def test_new_rules_survive_a_cli_style_reclassify_and_apply_to_future_imports(s, make, demo):
    ids = pick(s, "Groceries")
    apply(s, make, Correction("merchant", "Weekly shop", [ids[0]]))
    reclassify(s, classifier_for(s, demo.rules, demo.settings.registry, demo.settings.owner_names))
    assert {cat_of(s, i) for i in ids} == {"Weekly shop"}                 # user rules are part of every classifier


def test_contains_scope_matches_text_in_the_name_or_description(s, make):
    ids = pick(s, "Groceries")
    name = dict(s.load_with_ids())[ids[0]].counterparty_name
    word = name.split()[0]
    p = preview(s, make, Correction("contains", "Weekly shop", [ids[0]], text=word))
    assert p.count >= len(ids)
    with pytest.raises(CorrectionError, match="at least 3"):
        preview(s, make, Correction("contains", "X", [ids[0]], text="ab"))


def test_undo_restores_labels_and_removes_the_rule_exactly(s, make):
    ids = pick(s, "Groceries")
    snapshot = {i: sl for i, sl in s.labels().items()}
    a = apply(s, make, Correction("merchant", "Weekly shop", [ids[0]]))
    undo(s, make, a)
    assert s.user_rules() == [] and s.labels() == snapshot
    b = apply(s, make, Correction("this", "Hobby", ids[:2]))
    undo(s, make, b)
    assert s.labels() == snapshot


def test_a_manual_label_is_not_overridden_by_a_merchant_rule_unless_it_is_the_clicked_one(s, make):
    ids = pick(s, "Groceries")
    apply(s, make, Correction("this", "Hobby", [ids[1]]))               # you decided this one by hand
    apply(s, make, Correction("merchant", "Weekly shop", [ids[0]]))
    assert cat_of(s, ids[1]) == "Hobby"                                  # still yours
    assert all(cat_of(s, i) == "Weekly shop" for i in ids if i != ids[1])
    a = apply(s, make, Correction("merchant", "Weekly shop", [ids[1]]))  # clicking the manual one means: override me
    assert cat_of(s, ids[1]) == "Weekly shop"
    undo(s, make, a)
    assert cat_of(s, ids[1]) == "Hobby" and s.labels()[ids[1]].locked


def test_deleting_a_rule_recomputes_only_the_labels_it_created(s, make):
    ids = pick(s, "Groceries")
    other = pick(s, "Dining out")
    apply(s, make, Correction("this", "Hobby", [other[0]]))              # an unrelated manual label
    a = apply(s, make, Correction("merchant", "Weekly shop", [ids[0]]))
    stale = pick(s, "Subscriptions")[0]                                  # an unlocked label that is out of date on purpose
    s.save_labels([(stale, type(s.labels()[stale].label)("spending", "Stale", "x", "rule:rules.toml:1", 0.9))])
    touched = []
    real = s.save_labels
    s.save_labels = lambda items: (touched.extend(i for i, _ in items), real(items))[1]
    lines = delete_rule(s, make, a.rule_id)
    assert set(touched) == set(ids) and any("moved from Weekly shop to Groceries" in ln for ln in lines)
    assert {cat_of(s, i) for i in ids} == {"Groceries"} and cat_of(s, other[0]) == "Hobby"
    assert cat_of(s, stale) == "Stale"                                   # only labels created by the deleted rule were recomputed


@pytest.mark.parametrize("c, msg", [
    (Correction("nonsense", "X", [1]), "scope"),
    (Correction("this", "", [1]), "name"),
    (Correction("this", "x" * 61, [1]), "name"),
    (Correction("this", "X", []), "Nothing selected"),
    (Correction("this", "X", [10**9]), "Unknown transaction"),
    (Correction("merchant", "X", [1, 2]), "one transaction"),
])
def test_bad_requests_are_refused_with_a_plain_message(s, make, c, msg):
    with pytest.raises(CorrectionError, match=msg):
        preview(s, make, c)


def test_counterparty_rules_match_exactly_not_by_prefix(s, make):
    ids = pick(s, "Groceries")
    tx = dict(s.load_with_ids())[ids[0]]
    from hishob.classify import _compile
    r = _compile({"counterparty": tx.counterparty_name, "category": "X"}, "t", "t")
    longer = type(tx)(**{**tx.__dict__, "counterparty_name": tx.counterparty_name + " Online"})
    assert r.applies(tx, "") and not r.applies(longer, "")


def test_a_rule_that_cannot_compile_is_refused_before_it_is_saved(s, make):
    i = next(i for i, tx in s.load_with_ids() if tx.counterparty_name.strip())
    s.conn.execute("UPDATE transactions SET counterparty_name = '---' WHERE id = ?", (i,))
    with pytest.raises(CorrectionError, match="letters or digits"):
        apply(s, make, Correction("merchant", "X", [i]))
    assert s.user_rules() == [] and len(s.labels()) == s.summary()[0]


def test_a_failure_midway_leaves_nothing_behind(s, make, monkeypatch):
    ids = pick(s, "Groceries")
    snapshot = s.labels()
    import hishob.corrections as m
    monkeypatch.setattr(m, "reclassify", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        apply(s, make, Correction("merchant", "Weekly shop", [ids[0]]))
    assert s.user_rules() == [] and s.labels() == snapshot


def test_income_rules_only_take_money_in_but_spending_rules_also_net_off_refunds(s, make):
    sp = pick(s, "Groceries")[0]
    a = apply(s, make, Correction("merchant", "Weekly shop", [sp]))
    assert s.conn.execute("SELECT direction FROM rules WHERE id=?", (a.rule_id,)).fetchone()[0] == ""
    inc = next(i for i, sl in s.labels().items() if sl.label.kind == "income" and dict(s.load_with_ids())[i].counterparty_name.strip())
    b = apply(s, make, Correction("merchant", "Side income", [inc], new_kind="income"))
    assert s.conn.execute("SELECT direction FROM rules WHERE id=?", (b.rule_id,)).fetchone()[0] == "in"


def test_a_rule_that_cannot_relabel_the_clicked_transaction_is_refused_and_rolled_back(s, make):
    own = next(i for i, sl in s.labels().items() if sl.label.reason == "own-account" and dict(s.load_with_ids())[i].counterparty_name.strip())
    snapshot = s.labels()
    with pytest.raises(CorrectionError, match="not change anything"):
        apply(s, make, Correction("merchant", "Weekly shop", [own]))
    assert s.user_rules() == [] and s.labels() == snapshot


def test_rules_need_exactly_one_starting_transaction_and_this_scope_is_all_or_nothing(s, make, monkeypatch):
    ids = pick(s, "Groceries")
    with pytest.raises(CorrectionError, match="exactly one"):
        preview(s, make, Correction("contains", "X", ids[:2], text="abc"))
    snapshot = s.labels()
    real, calls = s.set_manual_label, []
    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("boom")
        return real(*a, **k)
    monkeypatch.setattr(s, "set_manual_label", flaky)
    with pytest.raises(RuntimeError):
        apply(s, make, Correction("this", "Hobby", ids[:3]))
    assert s.labels() == snapshot


def test_undo_also_fixes_labels_a_later_import_gave_to_the_rule(s, make):
    ids = pick(s, "Groceries")
    a = apply(s, make, Correction("merchant", "Weekly shop", [ids[0]]))
    late = next(i for i, sl in s.labels().items() if sl.label.category == "Dining out")        # pretend a new import matched the rule
    s.save_labels([(late, type(s.labels()[late].label)("spending", "Weekly shop", "x", f"rule:user:{a.rule_id}", 0.9))])
    undo(s, make, a)
    assert cat_of(s, late) == "Dining out"


def test_applying_the_same_rule_twice_is_refused_and_category_names_match_case_insensitively(s, make):
    ids = pick(s, "Groceries")
    apply(s, make, Correction("merchant", "Weekly shop", [ids[0]]))
    with pytest.raises(CorrectionError, match="would not change anything"):
        apply(s, make, Correction("merchant", "Weekly shop", [ids[0]]))
    assert len(s.user_rules()) == 1
    other = pick(s, "Dining out")[0]
    apply(s, make, Correction("this", "weekly SHOP", [other]))
    assert cat_of(s, other) == "Weekly shop" and "weekly SHOP" not in category_kinds(s)
