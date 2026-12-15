"""B3: one-offs. Flag transactions, attach them to a core event (through the core service API only), and suggest
candidates. Suggestions are never applied automatically."""
from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from .core.life import EVENT, Life
from .models import INCOME, SPENDING
from .reclassify import LabelledRow
from .store import Store

TXN = "finance.txn"
PART_OF = "part-of"
MIN_AMOUNT = Decimal(500)
FACTOR = Decimal(3)
MAX_NOTE = 200


class OneOffError(ValueError):
    """The request cannot be applied; the message is safe to show."""


def mark(store: Store, life: Life, txn_ids: list[int], one_off: bool, note: str = "", event: str = "") -> int | None:
    """Flag (or unflag) transactions. `event` names a core event (created when new); empty removes the link.
    Returns the event id, if any."""
    note = " ".join((note or "").split())
    if len(note) > MAX_NOTE:
        raise OneOffError(f"Keep the note under {MAX_NOTE} characters.")
    known = {i for i, _ in store.load_with_ids()}
    if not txn_ids or any(i not in known for i in txn_ids):
        raise OneOffError("Unknown transaction.")
    before = events_by_txn(life)
    ev = life.create_event(event) if (one_off and event.strip()) else None
    try:                                               # life.db first: if anything after fails, restore the links
        for i in txn_ids:
            life.unlink(TXN, i, EVENT, PART_OF)
            if ev:
                life.link(TXN, i, EVENT, ev.id, PART_OF)
        store.set_one_off(txn_ids, one_off, note if one_off else "")
    except Exception:
        for i in txn_ids:
            life.unlink(TXN, i, EVENT, PART_OF)
            if i in before:
                life.link(TXN, i, EVENT, before[i], PART_OF)
        raise
    return ev.id if ev else None


def events_by_txn(life: Life) -> dict[int, int]:
    return life.links_from_type(TXN, EVENT, PART_OF)


def event_txn_ids(life: Life, event_id: int) -> list[int]:
    return sorted(link.from_id for link in life.links_for(EVENT, event_id) if link.from_type == TXN and link.kind == PART_OF)


@dataclass(frozen=True)
class Suggestion:
    txn_id: int
    reason: str


def suggest(rows: list[LabelledRow], recurring_merchants: set[str], min_amount: Decimal = MIN_AMOUNT,
            factor: Decimal = FACTOR) -> list[Suggestion]:
    """Spending or income of at least max(min_amount, factor x the median of the *other* transactions in its category),
    from a merchant that is not recurring, and not already flagged. Largest first. A category with nothing else in it
    only needs min_amount (a single large gift is the classic one-off)."""
    def usual(r: LabelledRow) -> bool:                # what "normal" is made of: unflagged, money in the expected direction
        return r.label.kind in (SPENDING, INCOME) and not r.tx.one_off and (r.label.kind == SPENDING) == (r.tx.amount < 0)

    by_cat: dict[tuple[str, str], list[Decimal]] = defaultdict(list)
    for r in rows:
        if usual(r):
            by_cat[(r.label.kind, r.label.category)].append(abs(r.tx.amount))
    out = []
    for r in rows:
        if not usual(r) or r.label.merchant in recurring_merchants:
            continue                                    # flagged rows, refunds and stray debits are not candidates
        amount = abs(r.tx.amount)
        if amount < min_amount:
            continue
        others = list(by_cat[(r.label.kind, r.label.category)])
        others.remove(amount)
        threshold = max(min_amount, factor * Decimal(str(statistics.median(others)))) if others else min_amount
        if amount >= threshold:
            out.append(Suggestion(r.txn_id, f"€{amount:,.0f} is at least {factor:g}× the usual {r.label.category} amount "
                                            f"and not a recurring payment"))
    by_amount = {r.txn_id: abs(r.tx.amount) for r in rows}
    return sorted(out, key=lambda s: -by_amount[s.txn_id])
