"""B3: one-offs. Suggest candidates (never applied automatically) and read the event links. Setting how a transaction
counts (one-off, event, shared) lives in events.py."""
from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from .core.life import EVENT, Life
from .models import INCOME, SPENDING
from .reclassify import LabelledRow

TXN = "finance.txn"
PART_OF = "part-of"
MIN_AMOUNT = Decimal(500)
FACTOR = Decimal(3)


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
        return (r.label.kind in (SPENDING, INCOME) and not r.tx.one_off and not r.tx.repayment and not r.tx.parts
                and (r.label.kind == SPENDING) == (r.tx.amount < 0))

    by_cat: dict[tuple[str, str], list[Decimal]] = defaultdict(list)
    for r in rows:
        if usual(r):
            by_cat[(r.label.kind, r.label.category)].append(abs(r.tx.counted))
    out = []
    for r in rows:
        if not usual(r) or r.label.merchant in recurring_merchants:
            continue                                    # flagged rows, refunds and stray debits are not candidates
        amount = abs(r.tx.counted)                     # a shared hotel is judged by your share
        if amount < min_amount:
            continue
        others = list(by_cat[(r.label.kind, r.label.category)])
        others.remove(amount)
        threshold = max(min_amount, factor * Decimal(str(statistics.median(others)))) if others else min_amount
        if amount >= threshold:
            out.append(Suggestion(r.txn_id, f"€{amount:,.0f} is at least {factor:g}× the usual {r.label.category} amount "
                                            f"and not a recurring payment"))
    by_amount = {r.txn_id: abs(r.tx.counted) for r in rows}
    return sorted(out, key=lambda s: -by_amount[s.txn_id])
