"""B2: the "needs attention" queue. Pure functions over labelled rows; the web page renders the result.

Items are grouped per counterparty name (the thing a merchant rule matches), else per merchant, so one decision
clears the whole group:
  * uncategorised spending, largest total first;
  * unclear income: an income label below LOW_CONFIDENCE (nothing matched, so it fell back to "Other income").
  * ambiguous transfers (B4): a large outgoing bank transfer nothing explained; to a person, your own account, or a purchase?
Locked (manual) labels never appear. Transfer pairs (B4) are proposed next to the queue, see `profile.transfer_pairs`.

Suggestions: categories of already-labelled transactions that share words with the item (each word weighted by how
specific it is to a category), then the most used categories of the same kind.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from .analysis import row_amounts
from .models import INCOME, SPENDING
from .profile import is_ambiguous_transfer
from .reclassify import LabelledRow

LOW_CONFIDENCE = 0.6
UNCATEGORISED = "Uncategorised"
MAX_SUGGESTIONS = 9
_WORD = re.compile(r"[a-z]{3,}")
_STOP = {"the", "and", "van", "der", "het", "een", "voor", "bij", "www", "com", "http", "https", "betaling", "payment",
         "omschrijving", "kenmerk", "machtiging", "incasso", "sepa", "ideal", "naam", "iban", "bic", "via", "b.v", "inc"}


def words(*texts: str) -> set[str]:
    return {w for t in texts for w in _WORD.findall((t or "").lower()) if w not in _STOP}


@dataclass
class Item:
    key: str                       # stable id of the group on the page (kind + merchant)
    kind: str                      # "uncategorised" | "unclear-income" | "ambiguous-transfer"
    merchant: str
    count: int
    total: Decimal                 # signed sum
    txn_ids: list[int]
    example_id: int                # the transaction a rule starts from (largest, with a counterparty name if any)
    has_name: bool                 # the example has a counterparty name, so "all from this merchant" works
    first: str
    last: str
    sample: str                    # one description, for context
    suggestions: list[str] = field(default_factory=list)


@dataclass
class Inbox:
    items: list[Item]
    uncategorised_total: Decimal   # positive euros
    spending_total: Decimal        # positive euros

    @property
    def share(self) -> float:
        return float(self.uncategorised_total / self.spending_total) if self.spending_total > 0 else 0.0


def _needs_attention(r: LabelledRow) -> str | None:
    if r.locked:
        return None
    if is_ambiguous_transfer(r.tx, r.label):
        return "ambiguous-transfer"
    if r.label.kind == SPENDING and r.label.category == UNCATEGORISED:
        return "uncategorised"
    if r.label.kind == INCOME and r.label.confidence < LOW_CONFIDENCE:
        return "unclear-income"
    return None


def _suggest(group_words: set[str], kind: str, index: dict[str, Counter], popular: list[str], exclude: str) -> list[str]:
    score: Counter = Counter()
    for w in group_words:
        cats = index.get(w)
        if cats:
            n = sum(cats.values())
            for cat, c in cats.items():
                score[cat] += c / n                    # a word used by one category only counts fully
    ranked = [c for c, _ in score.most_common()]
    out = []
    for c in ranked + popular:
        if c != exclude and c not in out:
            out.append(c)
    return out[:MAX_SUGGESTIONS]


def build(rows: list[LabelledRow]) -> Inbox:
    index = {SPENDING: defaultdict(Counter), INCOME: defaultdict(Counter)}
    usage = {SPENDING: Counter(), INCOME: Counter()}
    groups: dict[str, list[LabelledRow]] = defaultdict(list)
    spending = Decimal(0)
    for r in rows:
        if not r.tx.repayment:
            spending += sum((amount for kind, amount in row_amounts(r.tx, r.label.kind) if kind == SPENDING), Decimal(0))
        what = None if (r.tx.repayment or r.tx.parts) else _needs_attention(r)   # repayments and split transfers are explained
        if what:
            name = r.tx.counterparty_name.strip()
            groups[f"{what}|cp:{name}" if name else f"{what}|m:{r.label.merchant}"].append(r)
        elif r.label.kind in index and r.label.category != UNCATEGORISED:
            for w in words(r.label.merchant, r.tx.counterparty_name, r.tx.description):
                index[r.label.kind][w][r.label.category] += 1
            usage[r.label.kind][r.label.category] += 1

    items = []
    for key, rs in groups.items():
        what = key.split("|", 1)[0]
        kind = INCOME if what == "unclear-income" else SPENDING
        example = max(rs, key=lambda r: (bool(r.tx.counterparty_name.strip()), abs(r.tx.amount), r.txn_id))
        ds = sorted(r.tx.date for r in rs)
        gw = set().union(*(words(r.label.merchant, r.tx.counterparty_name, r.tx.description) for r in rs))
        items.append(Item(
            key=key, kind=what, merchant=rs[0].label.merchant, count=len(rs), total=sum((r.tx.counted for r in rs), Decimal(0)),
            txn_ids=sorted(r.txn_id for r in rs), example_id=example.txn_id, has_name=bool(example.tx.counterparty_name.strip()),
            first=str(ds[0]), last=str(ds[-1]), sample=example.tx.description[:120],
            suggestions=_suggest(gw, kind, index[kind], [c for c, _ in usage[kind].most_common()],
                                 UNCATEGORISED if kind == SPENDING else example.label.category)))
    order = {"uncategorised": 0, "ambiguous-transfer": 1, "unclear-income": 2}
    items.sort(key=lambda i: (order[i.kind], -abs(i.total), i.merchant))
    unc = -sum((i.total for i in items if i.kind != "unclear-income"), Decimal(0))     # an ambiguous transfer is uncategorised too
    return Inbox(items, unc, spending)
