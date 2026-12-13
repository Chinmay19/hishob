"""A2.6: the `reclassify` command, the report reading stored labels, and the golden classification of the synthetic data."""
import json
import os
from collections import Counter
from pathlib import Path

import pytest

from hishob import cli
from hishob.classify import Classifier
from hishob.parsers import load_directory
from hishob.reclassify import labelled_transactions, reclassify
from hishob.store import Store

GOLDEN = Path(__file__).parent / "golden" / "demo_classification.json"


@pytest.fixture
def db(demo, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_rules", lambda extra: demo.rules)         # never the developer's personal rules.local.toml
    path = tmp_path / "h.db"
    with Store(path) as s:
        s.import_loaded(load_directory(demo.dir, demo.settings.registry), demo.settings.registry)
    return path


def run(demo, *args):
    return cli.main([*args, "--env", str(demo.dir / "demo.env")])


def test_cli_dry_run_saves_nothing_then_reclassify_labels_everything_then_is_idempotent(demo, db, capsys):
    assert run(demo, "reclassify", "--db", str(db), "--dry-run") == 0
    out = capsys.readouterr().out
    assert "dry run" in out and "new labels" in out
    with Store(db) as s:
        assert s.labels() == {}
        n = s.summary()[0]

    assert run(demo, "reclassify", "--db", str(db)) == 0
    assert f"{n} new labels" in capsys.readouterr().out
    with Store(db) as s:
        assert len(s.labels()) == n

    assert run(demo, "reclassify", "--db", str(db)) == 0
    assert "nothing changed" in capsys.readouterr().out


def test_cli_output_is_aggregate_only(demo, db, capsys):
    run(demo, "reclassify", "--db", str(db))
    out = capsys.readouterr().out
    with Store(db) as s:
        names = {tx.counterparty_name for tx in s.load_transactions() if len(tx.counterparty_name) > 4}
    assert names and not any(n in out for n in names)


def test_cli_reclassify_without_a_database_fails_clearly(demo, tmp_path, capsys):
    assert run(demo, "reclassify", "--db", str(tmp_path / "missing.db")) == 2
    assert "No database" in capsys.readouterr().err


def test_report_uses_stored_labels_including_manual_ones(demo, db):
    clf = Classifier(demo.rules, demo.settings.registry, demo.settings.owner_names)
    with Store(db) as s:
        reclassify(s, clf)
        txn_id = s.load_with_ids()[0][0]
        s.set_manual_label(txn_id, "spending", "Hobby", "Manual shop")
        txs, unlabelled = labelled_transactions(s, clf)
    assert unlabelled == 0
    first = txs[0]
    assert (first.kind, first.category, first.merchant) == ("spending", "Hobby", "Manual shop")


def test_report_classifies_unlabelled_rows_on_the_fly_without_saving(demo, db):
    clf = Classifier(demo.rules, demo.settings.registry, demo.settings.owner_names)
    with Store(db) as s:
        n = s.summary()[0]
        txs, unlabelled = labelled_transactions(s, clf)
        assert unlabelled == n and all(t.kind and t.category for t in txs)
        assert s.labels() == {}                                          # reading never writes


def test_cli_report_builds_a_pdf_from_labels(demo, db, tmp_path, capsys):
    run(demo, "reclassify", "--db", str(db))
    capsys.readouterr()
    out = tmp_path / "r.pdf"
    assert run(demo, "report", "--db", str(db), "--out", str(out)) == 0
    assert out.read_bytes().startswith(b"%PDF")
    assert "no stored label" not in capsys.readouterr().out


def test_golden_classification_of_the_synthetic_data(demo, db):
    """Any change to rules or classifier that moves a transaction shows up here as a diff. Update on purpose with UPDATE_GOLDEN=1."""
    clf = Classifier(demo.rules, demo.settings.registry, demo.settings.owner_names)
    with Store(db) as s:
        reclassify(s, clf)
        labels = s.labels()
    got = {
        "transactions": len(labels),
        "by_kind_category": dict(sorted(Counter(f"{sl.label.kind} | {sl.label.category}" for sl in labels.values()).items())),
        "by_reason": dict(sorted(Counter(sl.label.reason.split(":")[0] for sl in labels.values()).items())),
        "needs_review": sum(1 for sl in labels.values() if sl.label.needs_review),
    }
    if os.environ.get("UPDATE_GOLDEN") == "1":
        GOLDEN.write_text(json.dumps(got, indent=2) + "\n")
    assert json.loads(GOLDEN.read_text()) == got
