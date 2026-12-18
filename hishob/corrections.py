"""Fix a category once and have everything follow (B1): scopes, preview, apply and undo.

Scopes: `this` locks a manual label on the chosen transactions; `merchant` adds a rule for that exact counterparty name;
`contains` adds a rule for a piece of text. Rules made here live in the database and are checked before rules.toml.
Raw transactions are never modified.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from .accounts import AccountRegistry
from .classify import VALID_KINDS, Classifier, Rule, _compile
from .models import SPENDING
from .reclassify import reclassify
from .store import Store, StoredLabel

SCOPES = ("this", "merchant", "contains")
MIN_TEXT = 3                  # shorter text would match half of the database
MAX_CATEGORY = 60
PREVIEW_ROWS = 10
NEW_REF = "user:new"


class CorrectionError(ValueError):
    """The request cannot be applied; the message is safe to show to the user."""


def classifier_for(store: Store, file_rules: list[Rule], registry: AccountRegistry, owner_names: list[str],
                   extra: list[Rule] | None = None) -> Classifier:
    """Rules made in the app first, then the rule files. Every place that classifies must build its classifier this way,
    or a reclassify would undo the user's rules."""
    return Classifier([*(extra or []), *store.user_rules(), *file_rules], registry, owner_names, store.profile_items())


def category_kinds(store: Store) -> dict[str, str]:
    """Every category in use and its usual kind (a category is normally all one kind)."""
    counts: dict[str, Counter] = {}
    for sl in store.labels().values():
        counts.setdefault(sl.label.category, Counter())[sl.label.kind] += 1
    return {cat: c.most_common(1)[0][0] for cat, c in sorted(counts.items())}


def clean_category(name: str) -> str:
    name = " ".join((name or "").split())
    if not name or len(name) > MAX_CATEGORY or any(ord(c) < 32 for c in name):
        raise CorrectionError(f"Give the category a name of 1 to {MAX_CATEGORY} characters.")
    return name


@dataclass
class Correction:
    scope: str
    category: str
    txn_ids: list[int]
    text: str = ""
    new_kind: str = SPENDING          # only used when the category does not exist yet


@dataclass
class Preview:
    count: int
    rows: list[dict] = field(default_factory=list)
    total: Decimal = Decimal(0)        # signed sum over every transaction that would change, not just the rows shown


@dataclass
class Applied:
    lines: list[str]
    restores: list[tuple[int, StoredLabel | None]]
    rule_id: int | None = None


def _resolve(store: Store, c: Correction):
    """Validate the request; return (kind, [(id, tx)], rule match dict or None)."""
    if c.scope not in SCOPES:
        raise CorrectionError("Unknown scope.")
    category = clean_category(c.category)
    kinds = category_kinds(store)
    category = next((k for k in kinds if k.casefold() == category.casefold()), category)      # "groceries" means "Groceries"
    kind = kinds.get(category) or c.new_kind
    if kind not in VALID_KINDS:
        raise CorrectionError("Unknown kind.")
    if not c.txn_ids:
        raise CorrectionError("Nothing selected.")
    by_id = dict(store.load_with_ids())
    missing = [i for i in c.txn_ids if i not in by_id]
    if missing:
        raise CorrectionError("Unknown transaction.")
    chosen = [(i, by_id[i]) for i in c.txn_ids]
    match = None
    if c.scope in ("merchant", "contains") and len(chosen) != 1:
        raise CorrectionError("A rule starts from exactly one transaction.")
    if c.scope == "merchant":
        name = chosen[0][1].counterparty_name.strip()
        if not name:
            raise CorrectionError("This transaction has no counterparty name to match; use 'only this' or 'contains'.")
        match = {"counterparty": name}
        _validate(match, category, kind)
    elif c.scope == "contains":
        text = " ".join((c.text or "").split())
        if len(text) < MIN_TEXT:
            raise CorrectionError(f"Type at least {MIN_TEXT} characters to match.")
        match = {"match": [text]}
        _validate(match, category, kind)
    return category, kind, chosen, match


def _validate(match: dict, category: str, kind: str) -> None:
    """A rule that cannot be compiled must never reach the database: it would break every later classification."""
    try:
        _compile({**match, "category": category, "kind": kind}, "your rules", NEW_REF)
    except ValueError:
        raise CorrectionError("That text or name cannot be used as a rule (it needs letters or digits).") from None


def _direction(kind: str) -> str:
    return "in" if kind == "income" else ""      # income rules only take money in; spending rules also net off refunds


def _candidate(match: dict, category: str, kind: str, merchant: str) -> Rule:
    return _compile({**match, "category": category, "kind": kind, "merchant": merchant, "direction": _direction(kind)}, "your rules", NEW_REF)


def preview(store: Store, make_classifier, c: Correction) -> Preview:
    """What would change, without saving anything. `make_classifier(extra_rules)` builds the classifier (see classifier_for)."""
    category, kind, chosen, match = _resolve(store, c)
    if match is None:
        labels = store.labels()
        rows = [_row(tx, labels.get(i), category) for i, tx in chosen]
        counted = _counted(store)
        return Preview(len(rows), rows[:PREVIEW_ROWS], sum((counted[i] for i, _ in chosen), Decimal(0)))
    labels = store.labels()
    merchant = chosen[0][1].merchant or ""
    result = reclassify(_unlocked(store, [i for i, _ in chosen], labels), make_classifier([_candidate(match, category, kind, merchant)]), dry_run=True)
    hits = [ch for ch in result.changes if ch.new.reason == f"rule:{NEW_REF}"
            and (ch.old is None or (ch.old.category, ch.old.kind) != (ch.new.category, ch.new.kind))]       # only real moves
    amount = {i: tx.amount for i, tx in store.load_with_ids()}
    rows = [{"date": str(ch.date), "merchant": ch.merchant, "amount": amount[ch.txn_id],
             "from": ch.old.category if ch.old else "(no label)", "to": category} for ch in hits]
    counted = _counted(store)
    return Preview(len(hits), rows[:PREVIEW_ROWS], sum((counted[ch.txn_id] for ch in hits), Decimal(0)))


class _unlocked:
    """A read-only view of the store in which the chosen transactions are unlocked, for previews (nothing is written)."""

    def __init__(self, store: Store, ids: list[int], labels):
        self._store, self._ids, self._labels = store, set(ids), labels

    def load_with_ids(self, *a, **k):
        return self._store.load_with_ids(*a, **k)

    def labels(self):
        return {i: (StoredLabel(sl.label, False) if i in self._ids else sl) for i, sl in self._labels.items()}

    def save_labels(self, items):
        raise AssertionError("a preview never writes")


def _counted(store: Store) -> dict[int, Decimal]:
    """txn id -> the amount your numbers use (your share of a shared payment), so a preview total matches the totals."""
    notes = store.annotations()
    out = {}
    for i, tx in store.load_with_ids():
        n = notes.get(i)
        out[i] = (Decimal(0) if n and n.repayment                     # settles what you are owed; in no total
                  else -n.share if n and n.share is not None and tx.amount < 0 else tx.amount)
    return out


def _row(tx, stored: StoredLabel | None, category: str) -> dict:
    return {"date": str(tx.date), "merchant": stored.label.merchant if stored else tx.merchant, "amount": tx.amount,
            "from": stored.label.category if stored else "(no label)", "to": category}


def apply(store: Store, make_classifier, c: Correction) -> Applied:
    category, kind, chosen, match = _resolve(store, c)
    if match is not None and preview(store, make_classifier, c).count == 0:
        raise CorrectionError("That rule would not change anything, so it was not saved.")
    before = store.labels()
    if match is None:
        restores = [(i, before.get(i)) for i, _ in chosen]
        moved = Counter()
        try:
            for i, tx in chosen:
                old = before.get(i)
                merchant = old.label.merchant if old else (tx.merchant or tx.counterparty_name)
                store.set_manual_label(i, kind, category, merchant)
                moved[old.label.category if old else "(no label)"] += 1
        except Exception:
            undo(store, make_classifier, Applied([], restores))      # all or nothing
            raise
        return Applied([f"{n} transaction{'s' if n != 1 else ''} moved from {old} to {category}" for old, n in moved.most_common()], restores)

    clicked = chosen[0][0]
    restores: list[tuple[int, StoredLabel | None]] = [(clicked, before.get(clicked))]
    rule_id = None
    try:
        if before.get(clicked) and before[clicked].locked:
            store.unlock_label(clicked)                   # you are overriding your own earlier decision
        rule_id = store.add_user_rule(match, category, kind, chosen[0][1].merchant or "", _direction(kind))
        result = reclassify(store, make_classifier([]))   # the new rule is now in the database
    except Exception:
        undo(store, make_classifier, Applied([], restores, rule_id))        # leave no half-applied change behind
        raise
    now = store.labels().get(clicked)
    if not now or now.label.reason != f"rule:user:{rule_id}":
        undo(store, make_classifier, Applied([], restores, rule_id))
        raise CorrectionError("A rule cannot change this transaction (for example an internal move between your own accounts). Use 'Only this transaction'.")
    seen = {i for i, _ in restores}
    restores += [(ch.txn_id, StoredLabel(ch.old, False) if ch.old else None) for ch in result.changes if ch.txn_id not in seen]
    lines = [ln for ln in result.describe() if "locked labels" not in ln]
    return Applied(lines, restores, rule_id)


def undo(store: Store, make_classifier, applied: Applied) -> None:
    if applied.rule_id is not None:
        store.delete_rule(applied.rule_id)
    for txn_id, prev in applied.restores:
        store.restore_label(txn_id, prev)
    if applied.rule_id is not None:           # rows a later import gave to the rule must not keep pointing at it
        reclassify(store, make_classifier([]), only_reason=f"rule:user:{applied.rule_id}")


def delete_rule(store: Store, make_classifier, rule_id: int) -> list[str]:
    """Remove a rule made in the app and recompute only the labels it had created."""
    store.delete_rule(rule_id)
    result = reclassify(store, make_classifier([]), only_reason=f"rule:user:{rule_id}")
    return result.describe()
