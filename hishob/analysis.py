"""Turn classified transactions into the numbers the report shows."""
from __future__ import annotations

import calendar
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from . import integrity as _integrity
from .models import CARD_PAYMENT, INCOME, INVESTMENT, SPENDING, TRANSFER, Transaction

ZERO = Decimal(0)
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


@dataclass
class MonthRow:
    month: str
    income: Decimal
    spending: Decimal
    invested: Decimal
    partial: bool

    @property
    def net(self) -> Decimal:
        return self.income - self.spending

    @property
    def short(self) -> str:
        """Two-line label for chart axes, so a full year does not collide."""
        y, m = self.month.split("-")
        return f"{calendar.month_abbr[int(m)]}\n{y[2:]}" + ("*" if self.partial else "")

    @property
    def label(self) -> str:
        y, m = self.month.split("-")
        return f"{calendar.month_abbr[int(m)]} {y[2:]}" + ("*" if self.partial else "")


@dataclass
class MerchantRow:
    merchant: str
    category: str
    total: Decimal
    count: int
    months: int


@dataclass
class RecurringRow:
    merchant: str
    category: str
    monthly: Decimal
    months: int


@dataclass
class Analysis:
    start: date
    end: date
    generated: date
    n_transactions: int
    files: list = field(default_factory=list)
    unrecognised: list = field(default_factory=list)
    unmapped_accounts: list = field(default_factory=list)
    integrity: _integrity.Integrity = field(default_factory=_integrity.Integrity)
    view: str = "everything"                    # or "habits": one-offs left out of every number below
    one_offs: list[Transaction] = field(default_factory=list)   # always listed, in both views
    one_off_spending: Decimal = ZERO            # spending - the same view without one-offs (positive = money out)
    one_off_income: Decimal = ZERO
    one_off_invested: Decimal = ZERO            # transfers have no total to differ, so a flagged one changes nothing

    income: Decimal = ZERO
    spending: Decimal = ZERO
    invested: Decimal = ZERO
    months: list[MonthRow] = field(default_factory=list)
    n_full_months: int = 0
    avg_monthly_spending: Decimal = ZERO
    avg_monthly_income: Decimal = ZERO
    savings_rate: float | None = None
    savings_rate_ex_gifts: float | None = None

    income_by_category: list[tuple[str, Decimal]] = field(default_factory=list)
    spend_by_category: list[tuple[str, Decimal]] = field(default_factory=list)
    credits_net: Decimal = ZERO                 # categories whose refunds/reimbursements exceed spending (<= 0)
    credit_categories: list[str] = field(default_factory=list)
    category_by_month: dict[str, dict[str, Decimal]] = field(default_factory=dict)
    spend_by_account: list[tuple[str, Decimal, int]] = field(default_factory=list)
    top_merchants: list[MerchantRow] = field(default_factory=list)
    recurring: list[RecurringRow] = field(default_factory=list)
    weekday: list[tuple[str, Decimal, int]] = field(default_factory=list)
    largest: list[Transaction] = field(default_factory=list)
    uncategorised: list[MerchantRow] = field(default_factory=list)
    uncategorised_total: Decimal = ZERO
    observations: list[str] = field(default_factory=list)

    transfer_count: int = 0
    transfer_volume: Decimal = ZERO
    card_payment_count: int = 0
    card_payment_volume: Decimal = ZERO


def _eur(x: Decimal) -> str:
    return f"€{x:,.0f}"


def _month_span(start: date, end: date) -> list[str]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


HABITS, EVERYTHING = "habits", "everything"


def analyse(txs: list[Transaction], files=(), unrecognised=(), unmapped=(), view: str = EVERYTHING) -> Analysis:
    """With view="habits" every number leaves out the transactions flagged one-off; they are still listed in `one_offs`,
    and `one_off_spending` / `one_off_income` are exactly the difference between the two views."""
    if not txs:
        raise ValueError("No transactions to analyse.")
    if view not in (HABITS, EVERYTHING):
        raise ValueError("view must be 'habits' or 'everything'")
    all_txs = txs
    start, end = min(t.date for t in all_txs), max(t.date for t in all_txs)
    first_seen: dict[str, date] = {}
    for t in all_txs:
        first_seen[t.source_file] = min(t.date, first_seen.get(t.source_file, t.date))
    # chronological (statement files read Jan, Feb, ... not alphabetically); files without rows last
    ordered = sorted(files, key=lambda f: (f.name not in first_seen, first_seen.get(f.name, date.max), f.name))
    if view == HABITS:
        txs = [t for t in all_txs if not t.one_off]
    n_bank = len(txs)                                    # bank transactions in this view (a split one counts once)
    txs = [x for t in txs if not t.repayment for x in pieces(t)]   # your share only; repayments settle what you are owed;
                                                                  # a split transfer counts as its parts
    a = Analysis(start=start, end=end, generated=date.today(), n_transactions=n_bank,
                 files=ordered, unrecognised=list(unrecognised), unmapped_accounts=sorted(unmapped), view=view)
    a.integrity = _integrity.check(all_txs)             # balances need every row; unmapped accounts are listed separately
    a.one_offs = sorted((t for t in all_txs if t.one_off), key=lambda t: t.date)
    counted = [x for t in a.one_offs if not t.repayment for x in pieces(t)]
    a.one_off_spending = -sum((t.amount for t in counted if t.kind == SPENDING), ZERO)
    a.one_off_income = sum((t.amount for t in counted if t.kind == INCOME), ZERO)
    a.one_off_invested = -sum((t.amount for t in counted if t.kind == INVESTMENT), ZERO)

    spend = [t for t in txs if t.kind == SPENDING]
    income = [t for t in txs if t.kind == INCOME]
    invest = [t for t in txs if t.kind == INVESTMENT]

    a.spending = -sum((t.amount for t in spend), ZERO)
    a.income = sum((t.amount for t in income), ZERO)
    a.invested = -sum((t.amount for t in invest), ZERO)

    for t in txs:
        if t.kind == TRANSFER and t.amount < 0:      # one leg of each move is enough
            a.transfer_count += 1
            a.transfer_volume += -t.amount
    card = [t for t in txs if t.kind == CARD_PAYMENT]
    card = [t for t in card if t.source == "amex"] or card   # count each repayment once: card side, else bank side
    a.card_payment_count = len(card)
    a.card_payment_volume = sum((abs(t.amount) for t in card), ZERO)

    # ---- months (first / last are "partial" unless the data reaches the month boundary)
    keys = _month_span(start, end)
    partial = set()
    if start.day > 1:
        partial.add(keys[0])
    if end.day < calendar.monthrange(end.year, end.month)[1]:
        partial.add(keys[-1])
    by_m = {k: [ZERO, ZERO, ZERO] for k in keys}
    for t in spend:
        by_m[t.month][1] += -t.amount
    for t in income:
        by_m[t.month][0] += t.amount
    for t in invest:
        by_m[t.month][2] += -t.amount
    a.months = [MonthRow(k, *by_m[k], k in partial) for k in keys]
    full = [m for m in a.months if not m.partial] or a.months
    a.n_full_months = len(full)
    a.avg_monthly_spending = sum((m.spending for m in full), ZERO) / len(full)
    a.avg_monthly_income = sum((m.income for m in full), ZERO) / len(full)

    if a.income > 0:
        a.savings_rate = float((a.income - a.spending) / a.income)
    gifts = sum((t.amount for t in income if t.category == "Gifts received"), ZERO)
    if gifts > 0 and a.income - gifts > 0:
        a.savings_rate_ex_gifts = float((a.income - gifts - a.spending) / (a.income - gifts))

    # ---- categories
    cat = defaultdict(lambda: ZERO)
    cat_month: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for t in spend:
        cat[t.category] += -t.amount
        cat_month[t.category][t.month] += -t.amount
    a.spend_by_category = sorted(((c, v) for c, v in cat.items() if v > 0), key=lambda x: -x[1])
    a.category_by_month = {c: dict(m) for c, m in cat_month.items()}
    a.credit_categories = [c for c, v in cat.items() if v < 0]
    a.credits_net = sum((cat[c] for c in a.credit_categories), ZERO)   # keeps the table adding up to total spending
    inc = defaultdict(lambda: ZERO)
    for t in income:
        inc[t.category] += t.amount
    a.income_by_category = sorted(inc.items(), key=lambda x: -x[1])

    acc = defaultdict(lambda: [ZERO, 0])
    for t in spend:
        acc[t.account][0] += -t.amount
        acc[t.account][1] += 1
    a.spend_by_account = sorted(((k, v[0], v[1]) for k, v in acc.items()), key=lambda x: -x[1])

    # ---- merchants
    mer = defaultdict(lambda: {"total": ZERO, "n": 0, "months": set(), "cats": Counter(), "by_month": defaultdict(lambda: ZERO)})
    for t in spend:
        m = mer[t.merchant]
        m["total"] += -t.amount
        m["cats"][t.category] += 1
        if t.amount < 0:
            m["n"] += 1
            m["months"].add(t.month)
            m["by_month"][t.month] += -t.amount
    rows = [MerchantRow(k, v["cats"].most_common(1)[0][0], v["total"], v["n"], len(v["months"]))
            for k, v in mer.items() if v["total"] > 0]
    a.top_merchants = sorted(rows, key=lambda r: -r.total)[:15]
    a.uncategorised = sorted((r for r in rows if r.category == "Uncategorised"), key=lambda r: -r.total)[:15]
    a.uncategorised_total = cat.get("Uncategorised", ZERO)

    # ---- recurring: seen in >=3 months AND at least half the months, with a stable monthly total
    for k, v in mer.items():
        sums = [s for s in v["by_month"].values() if s > 0]
        if len(sums) >= 3 and len(sums) / len(keys) >= 0.5:
            mean = statistics.fmean(float(s) for s in sums)
            if mean > 0 and statistics.pstdev(float(s) for s in sums) / mean <= 0.10:
                a.recurring.append(RecurringRow(k, v["cats"].most_common(1)[0][0], Decimal(str(round(mean, 2))), len(sums)))
    a.recurring.sort(key=lambda r: -r.monthly)

    # ---- habits
    wd = [[ZERO, 0] for _ in range(7)]
    for t in spend:
        if t.amount < 0:
            wd[t.date.weekday()][0] += -t.amount
            wd[t.date.weekday()][1] += 1
    a.weekday = [(WEEKDAYS[i], wd[i][0], wd[i][1]) for i in range(7)]
    steady = {r.merchant for r in a.recurring}          # rent etc. would otherwise fill the whole list
    a.largest = sorted((t for t in spend if t.amount < 0 and t.merchant not in steady), key=lambda t: t.amount)[:10]

    a.observations = _observations(a, spend, mer)
    return a


def pieces(t: Transaction) -> list[Transaction]:
    """What a transaction counts as in the numbers: its parts if it is a split transfer (each with its own kind,
    category and amount; the part's name becomes the merchant), else itself with your share as the amount."""
    if t.parts:
        return [replace(t, amount=-p.amount, kind=p.kind, category=p.category, merchant=p.name, parts=None) for p in t.parts]
    return [_counted(t)]


def row_amounts(tx: Transaction, kind: str) -> list[tuple[str, Decimal]]:
    """(kind, money out as a positive amount) for each part a labelled row counts as: its split parts, else its label's
    kind with your share. For code that reads labelled rows, where the label (not tx.kind) holds the kind."""
    if tx.parts:
        return [(p.kind, p.amount) for p in tx.parts]
    return [(kind, -tx.counted)]


def _counted(t: Transaction) -> Transaction:
    """A copy carrying the amount your numbers use (your share of a shared payment); the original keeps what the bank shows."""
    return replace(t, amount=t.counted) if t.counted != t.amount else t


def _observations(a: Analysis, spend: list[Transaction], mer: dict) -> list[str]:
    obs: list[str] = []
    n_months = len(a.months)
    obs.append(
        f"You spent {_eur(a.spending)} across {a.start:%d %b %Y} – {a.end:%d %b %Y}; "
        f"about {_eur(a.avg_monthly_spending)} per month over the {a.n_full_months} complete month(s)."
    )
    if a.spend_by_category and a.spending > 0:          # refunds can cancel spending out exactly
        c, v = a.spend_by_category[0]
        obs.append(f"Biggest category: {c} at {_eur(v)} ({v / a.spending:.0%} of spending).")
    fixed = sum((r.monthly for r in a.recurring), ZERO)
    if a.recurring and a.avg_monthly_spending > 0:
        obs.append(
            f"{len(a.recurring)} recurring payments add up to about {_eur(fixed)} a month "
            f"({fixed / a.avg_monthly_spending:.0%} of average monthly spending, ~{_eur(fixed * 12)} a year)."
        )
    fd = [t for t in spend if t.category == "Food delivery" and t.amount < 0]
    if len(fd) >= 3:
        total = -sum((t.amount for t in fd), ZERO)
        obs.append(f"Food delivery: {len(fd)} orders totalling {_eur(total)} (about {_eur(total / len(fd))} each, "
                   f"~{len(fd) / max(n_months, 1):.1f} orders a month).")
    wd_total = sum((v for _, v, _ in a.weekday), ZERO)
    if wd_total > 0:
        busiest = max(a.weekday, key=lambda x: x[1])
        weekend = (a.weekday[5][1] + a.weekday[6][1]) / wd_total
        obs.append(f"{busiest[0]} is your biggest spending day ({_eur(busiest[1])}); weekends account for {weekend:.0%} of card/bank outflow.")
    if a.largest:
        t = a.largest[0]
        obs.append(f"Largest single expense: {_eur(-t.amount)} to {t.merchant} on {t.date:%d %b %Y} ({t.category}).")
    if a.savings_rate is not None:
        s = f"Income {_eur(a.income)} vs spending {_eur(a.spending)}: net {_eur(a.income - a.spending)} ({a.savings_rate:.0%} of income)."
        if a.savings_rate_ex_gifts is not None:
            s += f" Excluding gifts received, the rate is {a.savings_rate_ex_gifts:.0%}."
        obs.append(s)
    if a.invested > 0:
        obs.append(f"You moved {_eur(a.invested)} into investments over the period.")
    if a.uncategorised_total > 0 and a.spending > 0 and a.uncategorised_total / a.spending > 0.10:
        obs.append(f"{a.uncategorised_total / a.spending:.0%} of spending is still 'Uncategorised' – add rules (see the last page) to sharpen this report.")
    return obs
