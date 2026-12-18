"""Decide, for every transaction, whether it is spending / income / an internal move, and which category."""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .accounts import AccountRegistry
from .models import CARD_PAYMENT, INCOME, INVESTMENT, SPENDING, TRANSFER, Transaction

VALID_KINDS = {SPENDING, INCOME, INVESTMENT, CARD_PAYMENT, TRANSFER}

# How sure the classifier is. Below REVIEW_BELOW a transaction belongs in the review queue.
CONF_OWN_ACCOUNT = 1.0      # counterparty is one of your own configured accounts
CONF_RULE = 0.9             # a named rule matched
CONF_OWNER_NAME = 0.7       # transfer to someone with your own name (account not configured)
CONF_DEFAULT = 0.0          # nothing matched: Uncategorised / Other income
REVIEW_BELOW = 0.6


@dataclass(frozen=True)
class Label:
    """The classifier's decision for one transaction, and why."""
    kind: str
    category: str
    merchant: str
    reason: str            # 'own-account', 'rule:<ref>', 'owner-name' or 'default'
    confidence: float

    @property
    def needs_review(self) -> bool:
        return self.confidence < REVIEW_BELOW


@dataclass
class Rule:
    patterns: list[re.Pattern]
    category: str
    merchant: str = ""
    kind: str = SPENDING
    direction: str = ""          # "in" | "out" | ""
    sources: tuple[str, ...] = ()
    origin: str = ""
    ref: str = ""                # stable name used in a label's reason: "rules.toml:12" or "user:7" (a rule made in the app)
    counterparty: str = ""       # exact counterparty name (case and punctuation ignored); used instead of `patterns` when set

    def applies(self, tx: Transaction, full_text: str) -> bool:
        if self.direction == "in" and tx.amount <= 0:
            return False
        if self.direction == "out" and tx.amount >= 0:
            return False
        if self.sources and tx.source not in self.sources:
            return False
        if self.counterparty:
            return _norm_name(tx.counterparty_name) == _norm_name(self.counterparty)
        return any(p.search(full_text) for p in self.patterns)


def _compile(entry: dict, origin: str, ref: str = "") -> Rule:
    pats: list[re.Pattern] = []
    for s in entry.get("match", []):
        pats.append(re.compile(re.escape(s), re.I))
    for s in entry.get("words", []):
        pats.append(re.compile(rf"(?<![\w]){re.escape(s)}(?![\w])", re.I))
    for s in entry.get("regex", []):
        pats.append(re.compile(s, re.I))
    counterparty = str(entry.get("counterparty", "")).strip()
    if not (pats or _norm_name(counterparty)) or "category" not in entry:
        raise ValueError(f"{origin}: every rule needs match/words/regex and a category: {entry}")
    kind = entry.get("kind", SPENDING)
    if kind not in VALID_KINDS:
        raise ValueError(f"{origin}: unknown kind {kind!r}")
    return Rule(pats, entry["category"], entry.get("merchant", ""), kind,
                entry.get("direction", ""), tuple(entry.get("sources", ())), origin, ref or origin,
                counterparty if _norm_name(counterparty) else "")


def load_rules(paths: list[Path]) -> list[Rule]:
    rules: list[Rule] = []
    for p in paths:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
        rules.extend(_compile(e, p.name, f"{p.name}:{i}") for i, e in enumerate(data.get("rule", []), start=1))
    return rules


# ---------------------------------------------------------------- merchants
_REF_SUFFIX = re.compile(r"\*\S*\d\S*$")


def tidy_name(name: str) -> str:
    n = re.sub(r"\s+", " ", name or "").strip()
    n = re.sub(r"^MOLLIE=", "", n, flags=re.I)
    n = _REF_SUFFIX.sub("", n).strip(" *-")
    if n and n.upper() == n:
        n = n.title()
    return n[:40]


def _fallback_merchant(tx: Transaction) -> str:
    if tx.counterparty_name:
        return tidy_name(tx.counterparty_name)
    words = [w for w in tx.description.split() if not any(c.isdigit() for c in w)]
    return tidy_name(" ".join(words)[:40]) or "Unknown"


def _norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


@dataclass
class Classifier:
    rules: list[Rule]
    registry: AccountRegistry
    owner_names: list[str] = field(default_factory=list)
    profile: list = field(default_factory=list)      # B4 context items (duck-typed: .matches(tx), .label())

    def __post_init__(self):
        self._owners = {_norm_name(n) for n in self.owner_names if _norm_name(n)}

    def label(self, tx: Transaction) -> Label:
        """Pure decision: the same transaction always gets the same label, and `tx` is not modified."""
        own = self.registry.resolve(tx.counterparty_account) or tx.counterparty_own
        full_text = f"{tx.counterparty_name} {tx.description}".upper()

        # 1. counterparty is one of your own accounts -> internal move
        if own and own != tx.account:
            return Label(TRANSFER, "Internal transfer", f"{tx.account} ⇄ {own}", "own-account", CONF_OWN_ACCOUNT)

        # 2. explicit rules (local rules first, then defaults)
        for rule in self.rules:
            if rule.applies(tx, full_text):
                merchant = rule.merchant or _fallback_merchant(tx)
                return Label(rule.kind, rule.category, merchant, f"rule:{rule.ref or rule.origin}", CONF_RULE)

        # 3. your context profile: income sources, recurring transfers, people you pay
        for item in self.profile:
            if item.matches(tx):
                return item.label()

        # 4. transfer to someone with your own name (account not listed in .env)
        if tx.source != "amex" and _norm_name(tx.counterparty_name) in self._owners:
            return Label(TRANSFER, "Internal transfer", tx.counterparty_name, "owner-name", CONF_OWNER_NAME)

        # 5. defaults
        merchant = _fallback_merchant(tx)
        if tx.amount < 0 or tx.source == "amex":
            return Label(SPENDING, "Uncategorised", merchant, "default", CONF_DEFAULT)
        return Label(INCOME, "Other income", merchant, "default", CONF_DEFAULT)

    def classify(self, tx: Transaction) -> Label:
        """Label the transaction and copy the result onto it (the report pipeline reads tx.kind / category / merchant)."""
        tx.counterparty_own = self.registry.resolve(tx.counterparty_account) or tx.counterparty_own
        lab = self.label(tx)
        tx.kind, tx.category, tx.merchant = lab.kind, lab.category, lab.merchant
        return lab

    def classify_all(self, txs: list[Transaction]) -> None:
        for tx in txs:
            self.classify(tx)
