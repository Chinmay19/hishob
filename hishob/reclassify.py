"""Recompute labels from the current rules, show what moved, and never touch a label a human locked."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

from .classify import Classifier, Label
from .models import Transaction
from .store import Store


@dataclass
class Change:
    txn_id: int
    date: date
    merchant: str
    old: Label | None          # None = the transaction had no label yet
    new: Label


@dataclass
class Reclassification:
    total: int = 0
    unchanged: int = 0
    locked: int = 0                                    # skipped on purpose: a human decided these
    relinked: int = 0                                  # rows whose own-account link changed after an .env fix
    changes: list[Change] = field(default_factory=list)

    @property
    def added(self) -> int:
        return sum(1 for c in self.changes if c.old is None)

    @property
    def moved(self) -> Counter:
        """(old category, new category) -> how many transactions, for labels that already existed."""
        return Counter((c.old.category, c.new.category) for c in self.changes if c.old and c.old.category != c.new.category)

    def describe(self) -> list[str]:
        lines = []
        if self.relinked:
            lines.append(f"{self.relinked} transaction{'s' if self.relinked != 1 else ''} re-linked to your accounts after an .env change")
        if self.added:
            lines.append(f"{self.added} new labels")
        for (old, new), n in self.moved.most_common():
            lines.append(f"{n} transaction{'s' if n != 1 else ''} moved from {old} to {new}")
        other = sum(1 for c in self.changes if c.old and c.old.category == c.new.category)
        if other:
            lines.append(f"{other} relabelled within the same category (merchant, reason or confidence)")
        if self.locked:
            lines.append(f"{self.locked} locked labels left alone")
        if not lines:
            lines.append("nothing changed")
        return lines


def reclassify(store: Store, classifier: Classifier, dry_run: bool = False, only_reason: str | None = None,
               relink: bool = False, only_unlabelled: bool = False, relinked_ids: Iterable[int] = ()) -> Reclassification:
    """Label every transaction with the classifier. Existing unlocked labels are refreshed, locked ones are skipped.
    With `only_reason` (e.g. 'rule:user:7') only labels that carry that reason are recomputed: what to do after deleting that rule.
    With `relink` it first re-links stored rows to the classifier's accounts (see `Store.relink`), so an .env fix needs no
    CSV; a dry run rolls that back too. With `only_unlabelled` only rows without a label, or just re-linked, are labelled:
    what an import does, so it never undoes an earlier `reclassify --rules`. `relinked_ids` adds rows an import re-linked."""
    result = Reclassification()
    relinked = set(relinked_ids) | (set(store.relink(classifier.registry)) if relink else set())
    result.relinked = len(relinked)
    existing = store.labels()
    to_write: list[tuple[int, Label]] = []
    for txn_id, tx in store.load_with_ids():
        result.total += 1
        old = existing.get(txn_id)
        if old and old.locked:
            result.locked += 1
            continue
        if only_reason is not None and not (old and old.label.reason == only_reason):
            continue
        if only_unlabelled and old and txn_id not in relinked:
            continue
        new = classifier.label(tx)
        if old and old.label == new:
            result.unchanged += 1
            continue
        result.changes.append(Change(txn_id, tx.date, new.merchant, old.label if old else None, new))
        to_write.append((txn_id, new))
    if to_write and not dry_run:
        store.save_labels(to_write)                    # commits the re-link as well
    elif relink:
        (store.conn.rollback if dry_run else store.conn.commit)()
    return result


@dataclass(frozen=True)
class LabelledRow:
    txn_id: int
    tx: Transaction            # carries kind / category / merchant from `label`
    label: Label
    locked: bool               # set by a human
    stored: bool               # False: classified on the fly, not saved yet


def labelled_rows(store: Store, classifier: Classifier, date_from: date | None = None, date_to: date | None = None) -> list[LabelledRow]:
    """Every transaction with its label: the stored one if there is one (manual, locked decisions count), otherwise a live
    classification that is NOT saved."""
    from .splits import pieces_for
    stored = store.labels()
    notes = store.annotations()
    split_rules, manual = store.split_rules(), store.manual_splits()
    rows: list[LabelledRow] = []
    for txn_id, tx in store.load_with_ids(date_from, date_to):
        note = notes.get(txn_id)
        if note:
            tx.one_off, tx.share, tx.repayment = note.one_off, note.share, note.repayment
        tx.parts = pieces_for(tx, txn_id, split_rules, manual)[0]
        sl = stored.get(txn_id)
        if sl:
            tx.kind, tx.category, tx.merchant = sl.label.kind, sl.label.category, sl.label.merchant
            rows.append(LabelledRow(txn_id, tx, sl.label, sl.locked, True))
        else:
            rows.append(LabelledRow(txn_id, tx, classifier.classify(tx), False, False))
    return rows


def labelled_transactions(store: Store, classifier: Classifier, date_from: date | None = None,
                          date_to: date | None = None) -> tuple[list[Transaction], int]:
    """Transactions as the report should see them. Returns (transactions, how many had no stored label)."""
    rows = labelled_rows(store, classifier, date_from, date_to)
    return [r.tx for r in rows], sum(1 for r in rows if not r.stored)
