"""classify() decides a Label (kind, category, merchant, reason, confidence) without touching the transaction."""
import copy
from datetime import date
from decimal import Decimal

import pytest

from hishob.accounts import AccountRegistry
from hishob.classify import (
    CONF_DEFAULT,
    CONF_OWN_ACCOUNT,
    CONF_OWNER_NAME,
    CONF_RULE,
    REVIEW_BELOW,
    Classifier,
    Label,
    load_rules,
)
from hishob.models import CARD_PAYMENT, INCOME, SPENDING, TRANSFER, Transaction


@pytest.fixture
def clf(tmp_path):
    rules_file = tmp_path / "my_rules.toml"
    rules_file.write_text('[[rule]]\nmatch = ["GROCERY MART"]\ncategory = "Groceries"\nmerchant = "Grocery Mart"\n\n'
                          '[[rule]]\nmatch = ["EXAMPLE CARD SERVICES"]\ncategory = "Card payment"\nkind = "card_payment"\n')
    reg = AccountRegistry({"CURRENT": ["NL00EXMP0000000001"], "SAVINGS": ["NL00EXMP0000000002"]})
    return Classifier(load_rules([rules_file]), reg, owner_names=["Sam Example"])


def tx(**kw):
    base = dict(date=date(2026, 1, 5), amount=Decimal("-10.00"), account="CURRENT", source="bunq",
                counterparty_name="Someone", description="payment")
    base.update(kw)
    return Transaction(**base)


def test_own_account_transfer_is_certain(clf):
    lab = clf.label(tx(counterparty_account="NL00EXMP0000000002"))
    assert (lab.kind, lab.category, lab.reason, lab.confidence) == (TRANSFER, "Internal transfer", "own-account", CONF_OWN_ACCOUNT)
    assert lab.merchant == "CURRENT ⇄ SAVINGS"


def test_a_rule_names_itself_in_the_reason(clf):
    lab = clf.label(tx(counterparty_name="Grocery Mart Utrecht"))
    assert (lab.kind, lab.category, lab.merchant) == (SPENDING, "Groceries", "Grocery Mart")
    assert lab.reason == "rule:my_rules.toml:1" and lab.confidence == CONF_RULE
    assert clf.label(tx(counterparty_name="Example Card Services B.V.")).reason == "rule:my_rules.toml:2"
    assert clf.label(tx(counterparty_name="Example Card Services B.V.")).kind == CARD_PAYMENT


def test_transfer_to_your_own_name_is_a_context_match(clf):
    lab = clf.label(tx(counterparty_name="SAM EXAMPLE"))
    assert (lab.kind, lab.reason, lab.confidence) == (TRANSFER, "owner-name", CONF_OWNER_NAME)


def test_nothing_matching_falls_back_to_default_with_zero_confidence(clf):
    out = clf.label(tx(counterparty_name="Mystery Shop"))
    assert (out.kind, out.category, out.reason, out.confidence) == (SPENDING, "Uncategorised", "default", CONF_DEFAULT)
    inc = clf.label(tx(amount=Decimal("5.00"), counterparty_name="Mystery Payer"))
    assert (inc.kind, inc.category) == (INCOME, "Other income")


def test_only_uncertain_labels_need_review(clf):
    assert clf.label(tx(counterparty_name="Mystery Shop")).needs_review
    assert not clf.label(tx(counterparty_name="Grocery Mart")).needs_review
    assert not clf.label(tx(counterparty_name="SAM EXAMPLE")).needs_review
    assert CONF_OWNER_NAME >= REVIEW_BELOW > CONF_DEFAULT


def test_label_is_pure_the_transaction_is_not_modified(clf):
    t = tx(counterparty_account="NL00EXMP0000000002", counterparty_name="Grocery Mart")
    before = copy.deepcopy(t)
    first = clf.label(t)
    assert t == before and (t.kind, t.category, t.counterparty_own) == ("", "", "")
    assert clf.label(t) == first                      # same input, same label


def test_classify_copies_the_label_onto_the_transaction_and_returns_it(clf):
    t = tx(counterparty_name="Grocery Mart")
    lab = clf.classify(t)
    assert isinstance(lab, Label) and lab == clf.label(t)
    assert (t.kind, t.category, t.merchant) == (lab.kind, lab.category, lab.merchant)


def test_the_demo_pipeline_labels_every_transaction_with_a_reason(demo):
    clf = Classifier(demo.rules, demo.settings.registry, demo.settings.owner_names)
    labels = [clf.label(t) for t in demo.loaded.transactions]
    assert labels and all(0.0 <= lab.confidence <= 1.0 and lab.reason for lab in labels)
    assert {lab.reason.split(":")[0] for lab in labels} <= {"own-account", "rule", "owner-name", "default"}
    for lab, t in zip(labels, demo.loaded.transactions):                  # same decisions as the report pipeline made
        assert (lab.kind, lab.category) == (t.kind, t.category)
