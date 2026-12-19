"""B4: the context profile. What is normal for you (income sources, recurring transfers, people you pay), used by the
classifier at CONF_CONTEXT with reason context:<id>, plus two proposals that are never applied silently:
ambiguous transfers (go to the inbox) and transfer pairs (one-click confirm as an internal move)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from .accounts import mask
from .analysis import row_amounts
from .classify import Label
from .models import CARD_PAYMENT, INCOME, INVESTMENT, SPENDING, TRANSFER, Transaction

CONF_CONTEXT = 0.7
TYPES = ("income", "transfer", "person")
AMBIGUOUS_MIN = Decimal(250)                     # an unmatched outgoing bank transfer from this size up is "ambiguous"
_BANK_TRANSFER = re.compile(r"overboeking|transfer|sepa(?!.*incasso)", re.I)          # not iDEAL: that is a shop payment
MAX_TEXT = 80
INTERNAL = "Internal transfer"                  # category and merchant of a confirmed move between your own accounts


class ProfileError(ValueError):
    """The request cannot be applied; the message is safe to show."""


@dataclass(frozen=True)
class ProfileItem:
    id: int
    type: str
    name: str
    pattern: str
    category: str
    kind: str
    amount: Decimal | None = None                 # expected size in euros (positive)
    tolerance_pct: float = 10.0
    day_from: int | None = None
    day_to: int | None = None
    account: str = ""
    person_id: int | None = None

    @property
    def direction(self) -> str:
        return "in" if self.kind == INCOME else "out"

    def _day_ok(self, day: int) -> bool:
        if self.day_from is None or self.day_to is None:
            return True
        if self.day_from <= self.day_to:
            return self.day_from <= day <= self.day_to
        return day >= self.day_from or day <= self.day_to          # 28..3 wraps over the month end

    def matches(self, tx: Transaction) -> bool:
        if (tx.amount > 0) != (self.direction == "in"):
            return False
        if self.account and tx.account != self.account:
            return False
        if self.pattern.upper() not in f"{tx.counterparty_name} {tx.description}".upper():
            return False
        if self.amount is not None:
            slack = self.amount * Decimal(str(self.tolerance_pct)) / 100
            if abs(abs(tx.amount) - self.amount) > slack:
                return False
        return self._day_ok(tx.date.day)

    def label(self) -> Label:
        return Label(self.kind, self.category, self.name, f"context:{self.id}", CONF_CONTEXT)


def validate(type_: str, name: str, pattern: str, category: str, kind: str, amount: Decimal | None, tolerance_pct: float,
             day_from: int | None, day_to: int | None) -> tuple[str, str, str]:
    from .classify import VALID_KINDS
    clean = [" ".join((x or "").split()) for x in (name, pattern, category)]
    if type_ not in TYPES:
        raise ProfileError("Unknown profile item type.")
    if not all(clean) or any(len(x) > MAX_TEXT or any(ord(c) < 32 for c in x) for x in clean):
        raise ProfileError(f"Name, text to match and category need 1 to {MAX_TEXT} characters.")
    if len(clean[1]) < 3:
        raise ProfileError("Give at least 3 characters of text to match.")
    if kind not in VALID_KINDS:
        raise ProfileError("Unknown kind.")
    if type_ == "income" and kind != INCOME:
        raise ProfileError("An income source must count as income.")
    if amount is not None and (amount <= 0 or amount != amount.quantize(Decimal("0.01"))):
        raise ProfileError("The expected amount must be a positive amount in euros and cents.")
    if not 0 <= tolerance_pct <= 100:
        raise ProfileError("Tolerance is a percentage from 0 to 100.")
    if (day_from is None) != (day_to is None) or any(d is not None and not 1 <= d <= 31 for d in (day_from, day_to)):
        raise ProfileError("Give both days of the month (1 to 31), or neither.")
    return clean[0], clean[1], clean[2]


# ------------------------------------------------------------------ proposals (never applied silently)
def is_ambiguous_transfer(tx: Transaction, label: Label) -> bool:
    """A large outgoing bank transfer that nothing explained: a person, an own account elsewhere, or a purchase?"""
    return (label.kind == SPENDING and label.reason == "default" and tx.source != "amex" and tx.amount <= -AMBIGUOUS_MIN
            and bool(_BANK_TRANSFER.search(f"{tx.txn_type} {tx.description}")))


@dataclass(frozen=True)
class Pair:
    out_id: int
    in_id: int
    date: str
    amount: Decimal
    from_account: str
    to_account: str


def transfer_pairs(rows) -> list[Pair]:
    """An outflow in one of your accounts and an inflow of the same amount (within a day) in another, neither already a
    transfer or locked: probably a move between your own accounts with one account number missing from .env."""
    free = [r for r in rows if not r.locked and r.label.kind not in (TRANSFER, INVESTMENT, CARD_PAYMENT) and r.tx.source != "amex"
            and not r.tx.repayment and r.tx.share is None and not r.tx.parts]   # shared or split: not between your accounts
    ins: dict[Decimal, list] = {}                                     # inflows by amount, so each outflow checks only its peers
    for r in sorted((r for r in free if r.tx.amount > 0), key=lambda r: r.tx.date):
        ins.setdefault(r.tx.amount, []).append(r)
    used: set[int] = set()
    out = []
    for o in sorted((r for r in free if r.tx.amount < 0), key=lambda r: r.tx.date):
        match = next((i for i in ins.get(-o.tx.amount, ()) if i.txn_id not in used and i.tx.account != o.tx.account
                      and abs(i.tx.date - o.tx.date) <= timedelta(days=1)), None)
        if match:
            used.add(match.txn_id)
            out.append(Pair(o.txn_id, match.txn_id, str(o.tx.date), match.tx.amount, o.tx.account, match.tx.account))
    return out


def pair_details(pair: Pair, by_id: dict, registry) -> dict:
    """What the page shows to make a transfer pair checkable: each leg's date, account and that account's own number from
    .env (masked to its last 4 characters, accounts.mask), and what the bank line says about the other side.

    The database never keeps a counterparty's account number (only a keyed hash), so the other side is described, not
    shown: `numbered` says the bank line had an account number. That number is never one of yours, or the pair would
    already be a transfer. `check`: "differ" if a line names some other account, else "none" (no numbers on the lines)."""
    def leg(t):
        own = registry.numbers(t.account) if registry else []
        return {"date": str(t.date), "account": t.account, "own": " / ".join(mask(n) for n in own),
                "numbered": bool(t.counterparty_account) or t.counterparty_numbered,
                "name": t.counterparty_name.strip(), "desc": t.description.strip()[:80]}

    o, i = leg(by_id[pair.out_id].tx), leg(by_id[pair.in_id].tx)
    return {"out": o, "in": i, "check": "differ" if o["numbered"] or i["numbered"] else "none"}


def investing_by_month(rows, target: Decimal | None) -> list[tuple[str, Decimal, Decimal | None]]:
    """(month, invested, target) for the last 6 months that have data. The last month may still be running: the page
    marks it with `month_is_running`."""
    by_m: dict[str, Decimal] = {}
    for r in rows:
        by_m.setdefault(r.tx.month, Decimal(0))
        if r.tx.repayment:
            continue
        for kind, amount in row_amounts(r.tx, r.label.kind):      # a split transfer counts only its investment part
            if kind == INVESTMENT:
                by_m[r.tx.month] += amount
    return [(m, by_m[m], target) for m in sorted(by_m)[-6:]]


def to_toml(items: list[ProfileItem], target: Decimal | None, splits=()) -> str:
    """A backup of the profile. Text values are escaped as TOML basic strings."""
    def s(v: str) -> str:
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    out = ["# hishob context profile (export). Contains your own labels and patterns: keep it private.", ""]
    if target is not None:
        out += [f"investing_target = {target}", ""]
    for it in items:
        out += ["[[item]]", f"type = {s(it.type)}", f"name = {s(it.name)}", f"pattern = {s(it.pattern)}",
                f"category = {s(it.category)}", f"kind = {s(it.kind)}"]
        if it.amount is not None:
            out += [f"amount = {it.amount}", f"tolerance_pct = {it.tolerance_pct:g}"]
        if it.day_from is not None:
            out += [f"days = [{it.day_from}, {it.day_to}]"]
        if it.account:
            out += [f"account = {s(it.account)}"]
        out.append("")
    for rule in splits:
        out += ["[[split]]", f"name = {s(rule.name)}", f"pattern = {s(rule.pattern)}"]
        if rule.account:
            out += [f"account = {s(rule.account)}"]
        if rule.currency:
            out += [f"currency = {s(rule.currency)}",
                    "rates = [" + ", ".join(f"[{s(d.isoformat())}, {r}]" for d, r in rule.rates) + "]"]
        for p in rule.parts:
            out += ["[[split.part]]", f"name = {s(p.name)}", f"kind = {s(p.kind)}", f"category = {s(p.category)}",
                    f"unit = {s(p.unit)}"] + ([f"value = {p.value}"] if p.unit != "rest" else [])
        out.append("")
    return "\n".join(out)
