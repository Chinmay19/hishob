"""Split transfers: one payment that is really several things.

Example: a monthly transfer to India of EUR 1,000 that pays an EMI of INR 20,000, a fee of 0.6%, and invests the rest.
A *rule* says how to split every payment that matches it; a *manual split* fixes one payment by hand and wins.

Each part has a unit:
  eur   a fixed euro amount
  fx    a fixed amount in the rule's foreign currency, converted at the rate valid on the payment's date
  pct   a percentage of what was paid
  rest  whatever is left (exactly one part)
Parts carry their own kind and category, so one transfer can count as spending *and* investment. Only money going out
is split. A payment that cannot be split (the fixed parts are more than was paid) keeps its normal label."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .models import INVESTMENT, SPENDING, TRANSFER, Transaction

CENT = Decimal("0.01")
UNITS = ("eur", "fx", "pct", "rest")
KINDS = (SPENDING, INVESTMENT, TRANSFER)
MAX_PARTS = 5
MAX_TEXT = 80
MAX_AMOUNT = Decimal(10_000_000)                 # euros, or units of the foreign currency
MIN_RATE, MAX_RATE = Decimal("0.0001"), Decimal(1_000_000)


class SplitError(ValueError):
    """The request cannot be applied; the message is safe to show."""


@dataclass(frozen=True)
class Part:
    name: str
    kind: str
    category: str
    unit: str = "rest"
    value: Decimal = Decimal(0)

    def to_json(self) -> dict:
        return {"name": self.name, "kind": self.kind, "category": self.category, "unit": self.unit, "value": str(self.value)}


@dataclass(frozen=True)
class Piece:
    """One part of one payment, in euros (positive: money out)."""
    name: str
    kind: str
    category: str
    amount: Decimal


@dataclass(frozen=True)
class SplitRule:
    id: int
    name: str
    pattern: str
    parts: tuple[Part, ...]
    account: str = ""
    currency: str = ""
    rates: tuple[tuple[date, Decimal], ...] = field(default_factory=tuple)   # sorted by date

    def matches(self, tx: Transaction) -> bool:
        if tx.amount >= 0 or (self.account and tx.account != self.account):
            return False
        return self.pattern.upper() in f"{tx.counterparty_name} {tx.description}".upper()

    def rate_on(self, day: date) -> Decimal | None:
        """Units of the foreign currency per euro valid on `day`: the latest rate from on or before it, else the first."""
        if not self.rates:
            return None
        valid = [r for d, r in self.rates if d <= day]
        return valid[-1] if valid else self.rates[0][1]

    def split(self, tx: Transaction) -> list[Piece]:
        """The pieces of `tx`, adding up exactly to what was paid. Raises SplitError if the fixed parts do not fit."""
        try:
            return self._split(tx)
        except ArithmeticError:                         # never let one odd value break every page
            raise SplitError("These parts cannot be worked out for this payment.") from None

    def _split(self, tx: Transaction) -> list[Piece]:
        paid = -tx.amount
        pieces, rest = [], None
        for p in self.parts:
            if p.unit == "rest":
                rest = p
                continue
            if p.unit == "eur":
                amount = p.value
            elif p.unit == "pct":
                amount = (paid * p.value / 100).quantize(CENT, ROUND_HALF_UP)
            else:
                rate = self.rate_on(tx.date)
                if not rate:
                    raise SplitError(f"No {self.currency} rate for {tx.date}.")
                amount = (p.value / rate).quantize(CENT, ROUND_HALF_UP)
            pieces.append(Piece(p.name, p.kind, p.category, amount))
        left = paid - sum((x.amount for x in pieces), Decimal(0))
        if left < 0:
            raise SplitError(f"The fixed parts ({paid - left:,.2f}) are more than the payment ({paid:,.2f}).")
        pieces.append(Piece(rest.name, rest.kind, rest.category, left))
        return pieces


# ------------------------------------------------------------------ validation and storage
def _text(v, what: str, minimum: int = 1) -> str:
    if v is not None and not isinstance(v, str):
        raise SplitError(f"{what} must be text.")
    v = " ".join((v or "").split())
    if not minimum <= len(v) <= MAX_TEXT:
        raise SplitError(f"{what} needs {minimum} to {MAX_TEXT} characters.")
    return v


def _dec(v, what: str) -> Decimal:
    try:
        d = Decimal(str(v).replace(",", ".").strip())
    except (InvalidOperation, ValueError):
        raise SplitError(f"{what} must be a number.") from None
    if not d.is_finite() or abs(d) > MAX_AMOUNT:
        raise SplitError(f"{what} must be a number up to {MAX_AMOUNT:,}.")
    return d


def validate_parts(raw: list[dict], currency: str) -> tuple[Part, ...]:
    if not 2 <= len(raw) <= MAX_PARTS:
        raise SplitError(f"A split needs 2 to {MAX_PARTS} parts.")
    parts = []
    for i, p in enumerate(raw, 1):
        unit = p.get("unit", "")
        if unit not in UNITS:
            raise SplitError(f"Part {i}: unknown unit.")
        kind = p.get("kind", "")
        if kind not in KINDS:
            raise SplitError(f"Part {i}: counts as spending, investment or transfer.")
        name, category = _text(p.get("name", ""), f"Part {i} name"), _text(p.get("category", ""), f"Part {i} category")
        value = Decimal(0)
        if unit != "rest":
            value = _dec(p.get("value", ""), f"Part {i} amount")
            if unit == "pct" and not 0 < value < 100:
                raise SplitError(f"Part {i}: a percentage is between 0 and 100.")
            if unit in ("eur", "fx") and (value <= 0 or value != value.quantize(CENT)):
                raise SplitError(f"Part {i}: an amount above zero, in whole cents.")
            if unit == "fx" and not currency:
                raise SplitError(f"Part {i}: set the currency for an amount in a foreign currency.")
        parts.append(Part(name, kind, category, unit, value))
    if sum(1 for p in parts if p.unit == "rest") != 1:
        raise SplitError("Exactly one part takes the rest.")
    return tuple(parts)


def validate_rule(name: str, pattern: str, account: str, currency: str, parts: list[dict]) -> tuple[str, str, str, str, tuple[Part, ...]]:
    currency = (currency or "").strip().upper()
    if currency and not (len(currency) == 3 and currency.isalpha()):
        raise SplitError("Currency is a three-letter code, e.g. INR.")
    return (_text(name, "Name"), _text(pattern, "Matching text", 3), (account or "").strip(), currency,
            validate_parts(parts, currency))


def validate_rate(day: str, rate) -> tuple[date, Decimal]:
    try:
        d = date.fromisoformat(day)
    except (TypeError, ValueError):
        raise SplitError("The date is yyyy-mm-dd.") from None
    r = _dec(rate, "The rate")
    if not MIN_RATE <= r <= MAX_RATE:
        raise SplitError(f"The rate is between {MIN_RATE} and {MAX_RATE:,} (units of the currency per 1 euro).")
    return d, r


def parts_from_json(text: str) -> tuple[Part, ...]:
    return tuple(Part(p["name"], p["kind"], p["category"], p["unit"], Decimal(p["value"])) for p in json.loads(text))


def rates_from_json(text: str) -> tuple[tuple[date, Decimal], ...]:
    return tuple(sorted((date.fromisoformat(d), Decimal(r)) for d, r in json.loads(text)))


def rates_to_json(rates) -> str:
    return json.dumps([[d.isoformat(), str(r)] for d, r in sorted(rates)])


def validate_manual(tx: Transaction, raw: list[dict]) -> list[Piece]:
    """A split by hand: euro amounts that add up exactly to what was paid."""
    if tx.amount >= 0:
        raise SplitError("Only money going out can be split.")
    if not 2 <= len(raw) <= MAX_PARTS:
        raise SplitError(f"A split needs 2 to {MAX_PARTS} parts.")
    pieces = []
    for i, p in enumerate(raw, 1):
        if p.get("kind") not in KINDS:
            raise SplitError(f"Part {i}: counts as spending, investment or transfer.")
        amount = _dec(p.get("amount", ""), f"Part {i} amount")
        if amount < 0 or amount != amount.quantize(CENT):
            raise SplitError(f"Part {i}: zero or more, in whole cents.")
        pieces.append(Piece(_text(p.get("name", ""), f"Part {i} name"), p["kind"], _text(p.get("category", ""), f"Part {i} category"), amount))
    total = sum((x.amount for x in pieces), Decimal(0))
    if total != -tx.amount:
        raise SplitError(f"The parts add up to {total:,.2f}, not the {-tx.amount:,.2f} that was paid.")
    return pieces


def pieces_to_json(pieces: list[Piece]) -> str:
    return json.dumps([{"name": p.name, "kind": p.kind, "category": p.category, "cents": int(p.amount * 100)} for p in pieces])


def pieces_from_json(text: str) -> list[Piece]:
    return [Piece(p["name"], p["kind"], p["category"], Decimal(p["cents"]) / 100) for p in json.loads(text)]


# ------------------------------------------------------------------ applying
def pieces_for(tx: Transaction, txn_id: int, rules: list[SplitRule], manual: dict[int, list[Piece]]) -> tuple[list[Piece] | None, SplitRule | None]:
    """(pieces, rule) for one payment: a manual split first, else the first matching rule. Shared payments and
    repayments are never split (their money is already divided another way)."""
    if tx.share is not None or tx.repayment:
        return None, None
    if txn_id in manual:
        return manual[txn_id], None
    failed = None
    for rule in rules:
        if rule.matches(tx):
            try:
                return rule.split(tx), rule
            except SplitError:
                failed = failed or rule                   # try the next rule; shown on the profile page
    return None, failed                                   # nothing fits: the payment keeps its label
