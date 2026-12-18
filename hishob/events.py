"""G3 (minimal): events, shared expenses and repayments.

How a transaction counts is three separate choices:
  * event      - a group such as "Lisbon trip" (a core event in life.db). Being in an event changes no number by itself.
  * one-off    - left out of the Habits view (B3).
  * shared     - money out: only your share counts as spending; the rest is owed to you.
                 money in:  a repayment settles what you are owed and is never income.
Events live in life.db (through the core API only); how a transaction counts lives in finance.db (annotations)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .core.life import EVENT, Life
from .oneoffs import PART_OF, TXN, event_txn_ids, events_by_txn
from .reclassify import LabelledRow
from .store import Annotation, Store

MAX_NOTE = 200
MAX_SPLIT = 50
CENT = Decimal("0.01")
ZERO = Decimal(0)


class TrackError(ValueError):
    """The request cannot be applied; the message is safe to show."""


@dataclass(frozen=True)
class Share:
    """How much of a payment is yours: all of it, an even split between `people`, or a fixed `amount`."""
    mode: str = "all"                # "all" | "split" | "amount"
    people: int = 0
    amount: Decimal | None = None

    def of(self, paid: Decimal) -> Decimal | None:
        """Your part of `paid` (a positive amount), or None when all of it is yours."""
        if self.mode == "split":
            return (paid / self.people).quantize(CENT, ROUND_HALF_UP)
        if self.mode == "amount":
            return self.amount
        return None


def _check_share(share: Share, outs: list[Decimal]) -> None:
    if share.mode not in ("all", "split", "amount"):
        raise TrackError("Unknown way to share.")
    if share.mode == "all":
        return
    if not outs:
        raise TrackError("Your share only applies to money you paid.")
    if share.mode == "split" and not 2 <= share.people <= MAX_SPLIT:
        raise TrackError(f"Split between 2 and {MAX_SPLIT} people.")
    if share.mode == "amount":
        if len(outs) != 1:
            raise TrackError("A fixed share is for one payment at a time; use an even split for several.")
        if share.amount is None or share.amount < 0 or share.amount != share.amount.quantize(CENT):
            raise TrackError("Your share must be an amount in euros and cents, zero or more.")
        if share.amount > outs[0]:
            raise TrackError("Your share cannot be more than what you paid.")


def track(store: Store, life: Life, txn_ids: list[int], *, event: str = "", one_off: bool = False, note: str = "",
          share: Share = Share(), repayment: bool = False) -> int | None:
    """Set how the chosen transactions count. Replaces what was there before. Returns the event id, if any."""
    note = " ".join((note or "").split())
    if len(note) > MAX_NOTE:
        raise TrackError(f"Keep the note under {MAX_NOTE} characters.")
    amounts = {i: tx.amount for i, tx in store.load_with_ids()}
    if not txn_ids or any(i not in amounts for i in txn_ids):
        raise TrackError("Unknown transaction.")
    outs = [-amounts[i] for i in txn_ids if amounts[i] < 0]
    _check_share(share, outs)
    if repayment and any(amounts[i] <= 0 for i in txn_ids):
        raise TrackError("Only money coming in can be a repayment.")

    items = {i: Annotation(one_off, note, share.of(-amounts[i]) if amounts[i] < 0 else None, repayment) for i in txn_ids}
    before = events_by_txn(life)
    ev = life.create_event(event) if event.strip() else None
    try:                                               # life.db first: if the finance write fails, restore the links
        for i in txn_ids:
            life.unlink(TXN, i, EVENT, PART_OF)
            if ev:
                life.link(TXN, i, EVENT, ev.id, PART_OF)
        store.set_annotations(items)
    except Exception:
        for i in txn_ids:
            life.unlink(TXN, i, EVENT, PART_OF)
            if i in before:
                life.link(TXN, i, EVENT, before[i], PART_OF)
        raise
    return ev.id if ev else None


@dataclass
class Money:
    """What a group of transactions cost you. All amounts positive."""
    paid: Decimal = ZERO             # money out, as the bank shows it
    yours: Decimal = ZERO            # what it cost you: your shares, less refunds (never repayments)
    owed: Decimal = ZERO             # the part of shared payments that others owe you
    repaid: Decimal = ZERO           # repayments received
    first: date | None = None
    last: date | None = None

    @property
    def still_owed(self) -> Decimal:
        return self.owed - self.repaid

    def add(self, r: LabelledRow) -> None:
        t = r.tx
        self.first = min(self.first or t.date, t.date)
        self.last = max(self.last or t.date, t.date)
        if t.repayment:
            self.repaid += t.amount
            return
        if t.amount < 0:
            self.paid -= t.amount
            if t.share is not None:
                self.owed += -t.amount - t.share
        self.yours -= t.counted


def money(rows: list[LabelledRow]) -> Money:
    m = Money()
    for r in rows:
        m.add(r)
    return m


def summaries(life: Life, rows: list[LabelledRow]) -> list[tuple[object, Money, int]]:
    """Every event with its money and transaction count, latest first."""
    by_id = {r.txn_id: r for r in rows}
    out = []
    for ev in life.events():
        rs = [by_id[i] for i in event_txn_ids(life, ev.id) if i in by_id]
        out.append((ev, money(rs), len(rs)))
    return sorted(out, key=lambda x: (x[1].last or date.min, x[0].id), reverse=True)


def owed_overall(rows: list[LabelledRow]) -> Money:
    """Shared payments and repayments across everything, in an event or not."""
    return money([r for r in rows if r.tx.repayment or r.tx.share is not None])
