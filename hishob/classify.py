"""Decide, for every transaction, whether it is spending / income / an internal move, and which category."""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .accounts import AccountRegistry
from .models import CARD_PAYMENT, INCOME, INVESTMENT, SPENDING, TRANSFER, Transaction

VALID_KINDS = {SPENDING, INCOME, INVESTMENT, CARD_PAYMENT, TRANSFER}


@dataclass
class Rule:
    patterns: list[re.Pattern]
    category: str
    merchant: str = ""
    kind: str = SPENDING
    direction: str = ""          # "in" | "out" | ""
    sources: tuple[str, ...] = ()
    origin: str = ""

    def applies(self, tx: Transaction, full_text: str) -> bool:
        if self.direction == "in" and tx.amount <= 0:
            return False
        if self.direction == "out" and tx.amount >= 0:
            return False
        if self.sources and tx.source not in self.sources:
            return False
        return any(p.search(full_text) for p in self.patterns)


def _compile(entry: dict, origin: str) -> Rule:
    pats: list[re.Pattern] = []
    for s in entry.get("match", []):
        pats.append(re.compile(re.escape(s), re.I))
    for s in entry.get("words", []):
        pats.append(re.compile(rf"(?<![\w]){re.escape(s)}(?![\w])", re.I))
    for s in entry.get("regex", []):
        pats.append(re.compile(s, re.I))
    if not pats or "category" not in entry:
        raise ValueError(f"{origin}: every rule needs match/words/regex and a category: {entry}")
    kind = entry.get("kind", SPENDING)
    if kind not in VALID_KINDS:
        raise ValueError(f"{origin}: unknown kind {kind!r}")
    return Rule(pats, entry["category"], entry.get("merchant", ""), kind,
                entry.get("direction", ""), tuple(entry.get("sources", ())), origin)


def load_rules(paths: list[Path]) -> list[Rule]:
    rules: list[Rule] = []
    for p in paths:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
        rules.extend(_compile(e, p.name) for e in data.get("rule", []))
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

    def __post_init__(self):
        self._owners = {_norm_name(n) for n in self.owner_names if _norm_name(n)}

    def classify(self, tx: Transaction) -> None:
        tx.counterparty_own = self.registry.resolve(tx.counterparty_account) or tx.counterparty_own
        full_text = f"{tx.counterparty_name} {tx.description}".upper()

        # 1. counterparty is one of your own accounts -> internal move
        if tx.counterparty_own and tx.counterparty_own != tx.account:
            return self._set(tx, TRANSFER, "Internal transfer", f"{tx.account} ⇄ {tx.counterparty_own}")

        # 2. explicit rules (local rules first, then defaults)
        for rule in self.rules:
            if rule.applies(tx, full_text):
                merchant = rule.merchant or _fallback_merchant(tx)
                return self._set(tx, rule.kind, rule.category, merchant)

        # 3. transfer to someone with your own name (account not listed in .env)
        if tx.source != "amex" and _norm_name(tx.counterparty_name) in self._owners:
            return self._set(tx, TRANSFER, "Internal transfer", tx.counterparty_name)

        # 4. defaults
        merchant = _fallback_merchant(tx)
        if tx.amount < 0 or tx.source == "amex":
            return self._set(tx, SPENDING, "Uncategorised", merchant)
        return self._set(tx, INCOME, "Other income", merchant)

    @staticmethod
    def _set(tx: Transaction, kind: str, category: str, merchant: str) -> None:
        tx.kind, tx.category, tx.merchant = kind, category, merchant

    def classify_all(self, txs: list[Transaction]) -> None:
        for tx in txs:
            self.classify(tx)
