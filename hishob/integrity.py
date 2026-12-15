"""B5: integrity checks, so you can trust the numbers. Pure functions over labelled transactions in load order.

  * ABN balance chain: per account and day, the previous day's closing balance plus the day's amounts must be one of
    the day's end balances. Checked per day, not per row, so the order of rows within a day never causes a false alarm.
  * Card reconciliation: every repayment on the card has a bank payment of the same amount within a few days, and the
    other way round. Only the window that both sides cover is checked, so a partial first or last month is not flagged.
  * Coverage: first and last date per account, and gaps without any transaction longer than `gap_days`.
  * Unmapped accounts: last 4 characters only, with a hint to add them to the env file.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from .accounts import pretty
from .models import CARD_PAYMENT, Transaction
from .parsers import parse_amount

GAP_DAYS = 45
CARD_MATCH_DAYS = 10
WARN, INFO = "warn", "info"


@dataclass(frozen=True)
class Finding:
    check: str        # balance | card | gap | unmapped
    level: str        # warn | info
    text: str


@dataclass(frozen=True)
class Coverage:
    account: str
    first: date
    last: date
    rows: int


@dataclass
class Integrity:
    findings: list[Finding] = field(default_factory=list)
    coverage: list[Coverage] = field(default_factory=list)
    ran: list[str] = field(default_factory=list)       # checks that had data to look at: balance, card

    def all_clear(self) -> str:
        """A sentence that claims only what was actually checked."""
        parts = {"balance": "balances follow on", "card": "card repayments match bank payments"}
        done = [parts[c] for c in self.ran if c in parts]
        return (", ".join(done).capitalize() + ".") if done else "No bank balances or card repayments to check."

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.level == WARN]

    @property
    def ok(self) -> bool:
        return not self.warnings


def _eur(x: Decimal) -> str:
    return f"€{x:,.2f}"


def _balance(t: Transaction) -> Decimal | None:
    try:
        return parse_amount(t.ref)
    except (InvalidOperation, ValueError):
        return None


def _day_closing(rows: list[Transaction], ends: list[Decimal]) -> Decimal | None:
    """The day's closing balance without relying on row order: the end balance that is no other row's start balance."""
    starts = Counter(e - t.amount for t, e in zip(rows, ends))
    left = Counter(ends) - starts
    return next(iter(left)) if len(left) == 1 and sum(left.values()) == 1 else None


def balance_chain(txs: list[Transaction]) -> list[Finding]:
    """Days with a row whose balance cannot be read are skipped, and the chain restarts after them."""
    days: dict[str, dict[date, list[Transaction]]] = defaultdict(lambda: defaultdict(list))
    for t in txs:
        if t.source == "abn":
            days[t.account][t.date].append(t)
    out = []
    for account, by_day in days.items():
        closing: Decimal | None = None
        prev_day: date | None = None
        for day in sorted(by_day):
            rows = by_day[day]
            ends = [_balance(t) for t in rows]
            if any(e is None for e in ends):
                closing, prev_day = None, day
                continue
            if closing is not None:
                expected = closing + sum((t.amount for t in rows), Decimal(0))
                if expected in ends:
                    closing = expected
                else:
                    out.append(Finding("balance", WARN,
                                       f"{pretty(account)}: the balance does not follow on between {prev_day} and {day}; "
                                       "rows may be missing there (import an export that covers those dates)."))
                    closing = _day_closing(rows, ends)
            else:
                closing = _day_closing(rows, ends)
            prev_day = day
    return out


def card_reconciliation(txs: list[Transaction], days: int = CARD_MATCH_DAYS) -> list[Finding]:
    card = [t for t in txs if t.kind == CARD_PAYMENT and t.source == "amex" and t.amount > 0]
    bank = [t for t in txs if t.kind == CARD_PAYMENT and t.source != "amex" and t.amount < 0]
    if not card or not bank:
        return []
    lo = max(min(t.date for t in card), min(t.date for t in bank)) - timedelta(days=days)
    hi = min(max(t.date for t in card), max(t.date for t in bank)) + timedelta(days=days)
    unmatched_bank = [t for t in bank if lo <= t.date <= hi]
    out = []
    for c in sorted(card, key=lambda t: t.date):
        if not lo <= c.date <= hi:
            continue
        match = next((b for b in unmatched_bank if -b.amount == c.amount and abs((b.date - c.date).days) <= days), None)
        if match:
            unmatched_bank.remove(match)
        else:
            out.append(Finding("card", WARN, f"Card repayment of {_eur(c.amount)} on {c.date} has no bank payment of the same "
                                             f"amount within {days} days (is that bank account imported?)."))
    for b in unmatched_bank:
        out.append(Finding("card", WARN, f"Bank payment of {_eur(-b.amount)} to the card on {b.date} does not show up on the card "
                                         f"within {days} days (is that card statement imported?)."))
    return out


def coverage(txs: list[Transaction], gap_days: int = GAP_DAYS) -> tuple[list[Coverage], list[Finding]]:
    dates: dict[str, list[date]] = defaultdict(list)
    for t in txs:
        dates[t.account].append(t.date)
    cov, out = [], []
    for account in sorted(dates):
        ds = sorted(dates[account])
        cov.append(Coverage(account, ds[0], ds[-1], len(ds)))
        for a, b in zip(ds, ds[1:]):
            if (b - a).days > gap_days:
                out.append(Finding("gap", INFO, f"{pretty(account)}: no transactions between {a} and {b} "
                                                f"({(b - a).days} days). A quiet account, or a missing export?"))
    return cov, out


def check(txs: list[Transaction], unmapped=(), gap_days: int = GAP_DAYS) -> Integrity:
    """`txs` labelled (the card check uses `kind`); within a day they keep their load order."""
    txs = sorted(txs, key=lambda t: t.date)            # stable: rows of one day keep their file order
    cov, gaps = coverage(txs, gap_days)
    findings = balance_chain(txs) + card_reconciliation(txs) + gaps
    ran = [name for name, has in [("balance", any(t.source == "abn" for t in txs)),
                                  ("card", any(t.kind == CARD_PAYMENT and t.source == "amex" for t in txs)
                                   and any(t.kind == CARD_PAYMENT and t.source != "amex" for t in txs))] if has]
    findings += [Finding("unmapped", WARN, f"Account …{u.lstrip('…')} is not in your env file: add it as ACCOUNT_<NAME>=… "
                                           "so transfers to and from it are recognised.") for u in sorted(unmapped)]
    return Integrity(findings, cov, ran)
