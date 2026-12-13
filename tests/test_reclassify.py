"""A2.5: reclassify() refreshes labels from the current rules, reports what moved, and never touches locked labels."""
import pytest

from hishob.classify import Classifier, Label
from hishob.parsers import load_directory
from hishob.reclassify import reclassify
from hishob.store import Store


@pytest.fixture
def populated(demo, tmp_path):
    with Store(tmp_path / "a.db") as s:
        s.import_loaded(load_directory(demo.dir, demo.settings.registry), demo.settings.registry)
        yield s


def clf(demo, rules=None):
    return Classifier(demo.rules if rules is None else rules, demo.settings.registry, demo.settings.owner_names)


def test_first_run_labels_every_transaction_and_a_second_run_changes_nothing(demo, populated):
    n = populated.summary()[0]
    first = reclassify(populated, clf(demo))
    assert first.total == n and first.added == n and len(populated.labels()) == n
    second = reclassify(populated, clf(demo))
    assert second.changes == [] and second.unchanged == n and second.describe() == ["nothing changed"]


def test_adding_rules_moves_transactions_and_says_how_many(demo, populated):
    reclassify(populated, clf(demo, rules=[]))                       # no rules: everything unmatched is Uncategorised
    before = {i: sl.label for i, sl in populated.labels().items()}
    assert any(lab.category == "Uncategorised" for lab in before.values())

    result = reclassify(populated, clf(demo))                        # full rules
    after = {i: sl.label for i, sl in populated.labels().items()}
    moved_ids = {i for i in before if before[i].category != after[i].category}
    assert moved_ids and sum(result.moved.values()) == len(moved_ids)
    assert ("Uncategorised", "Groceries") in result.moved or any(old == "Uncategorised" for old, _ in result.moved)
    assert any("moved from Uncategorised to" in line for line in result.describe())
    # the database now equals a fresh classification of every row
    for txn_id, tx in populated.load_with_ids():
        assert after[txn_id] == clf(demo).label(tx)


def test_locked_labels_are_never_touched(demo, populated):
    reclassify(populated, clf(demo, rules=[]))
    txn_id, tx = next((i, t) for i, t in populated.load_with_ids() if clf(demo).label(t).category not in ("Uncategorised", "Other income"))
    populated.set_manual_label(txn_id, "spending", "My Custom Category", "Hand picked")

    result = reclassify(populated, clf(demo))                        # rules now would change this transaction
    kept = populated.labels()[txn_id]
    assert kept.locked and kept.label == Label("spending", "My Custom Category", "Hand picked", "manual", 1.0)
    assert result.locked == 1 and txn_id not in {c.txn_id for c in result.changes}
    assert "1 locked labels left alone" in result.describe()


def test_the_database_itself_refuses_to_overwrite_a_locked_label(demo, populated):
    reclassify(populated, clf(demo))
    txn_id = next(iter(populated.labels()))
    populated.set_manual_label(txn_id, "spending", "Mine")
    populated.save_labels([(txn_id, Label("income", "Other income", "x", "default", 0.0))])     # a buggy caller
    assert populated.labels()[txn_id].label.category == "Mine"


def test_unlocking_lets_the_rules_decide_again(demo, populated):
    reclassify(populated, clf(demo))
    txn_id, tx = populated.load_with_ids()[0]
    populated.set_manual_label(txn_id, "spending", "Mine")
    populated.unlock_label(txn_id)
    reclassify(populated, clf(demo))
    assert populated.labels()[txn_id].label == clf(demo).label(tx)


def test_dry_run_reports_but_writes_nothing(demo, populated):
    result = reclassify(populated, clf(demo), dry_run=True)
    assert result.added == populated.summary()[0] and populated.labels() == {}


def test_raw_transactions_are_never_modified(demo, populated):
    before = populated.conn.execute("SELECT * FROM transactions ORDER BY id").fetchall()
    reclassify(populated, clf(demo, rules=[]))
    reclassify(populated, clf(demo))
    after = populated.conn.execute("SELECT * FROM transactions ORDER BY id").fetchall()
    assert [tuple(r) for r in before] == [tuple(r) for r in after]
