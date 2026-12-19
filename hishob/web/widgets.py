"""Dashboard widgets: pure functions that turn an analysis and labelled rows into what the templates draw.

Everything is server-rendered SVG (the CSP allows no inline script or style), so this module computes geometry:
bar rectangles, polyline points, heatmap cells. Colours are roles, not hex: templates map `g-<group>` classes and
`--series-*` tokens in app.css. Palette: six category groups on the validated dark categorical slots (blue, orange,
aqua, yellow, magenta, violet; adjacent CVD dE >= 10.7 on the card surface), gray for uncategorised.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from ..analysis import row_amounts
from ..models import SPENDING

ZERO = Decimal(0)

# ------------------------------------------------------------------ category groups and icons
GROUPS = [  # fixed order = fixed colour slot; never cycled
    ("home", "Home"), ("food", "Food"), ("moving", "Getting around"),
    ("life", "Lifestyle"), ("people", "People"), ("admin", "Admin & other"),
]
GROUP_NAMES = dict(GROUPS)
_CATEGORY_GROUP = {
    "Housing": "home", "Utilities": "home", "Insurance": "home",
    "Groceries": "food", "Dining out": "food", "Food delivery": "food",
    "Transport": "moving", "Travel": "moving",
    "Shopping": "life", "Entertainment": "life", "Subscriptions": "life", "Health & personal care": "life",
    "Education": "life", "Cash": "life",
    "Family transfers": "people", "Gifts": "people", "Shared costs (Tikkie)": "people",
    "Bank & card fees": "admin", "Government & taxes": "admin",
}
UNCATEGORISED = "Uncategorised"

ICONS = {  # 24x24 stroke paths
    "home": "M4 11l8-6 8 6v9H4zM10 20v-5h4v5",
    "cart": "M3 4h2.5l2 11h10.5l2-7.5H6.4M9 19.5h.01M17 19.5h.01",
    "dining": "M7 3v8M4.5 3v4.5a2.5 2.5 0 0 0 5 0V3M7 11v10M17 21V3c-2.2 1.2-3.5 4-3.5 7.5H17",
    "bag": "M5 8h14l-1.2 12H6.2zM9 8V6.5a3 3 0 0 1 6 0V8",
    "bolt": "M13 3L5 14h6l-1 7 8-11h-6z",
    "shield": "M12 3l7 3v5c0 4.8-3 8-7 10-4-2-7-5.2-7-10V6z",
    "car": "M4.5 16.5h15V12l-2.2-5H6.7L4.5 12zM4.5 12h15M7.5 19.5v-3M16.5 19.5v-3",
    "plane": "M2.5 13.5l19-7.5-5.5 15-3.5-6.5zM12.5 14.5l4-4",
    "tag": "M3 12V3.5h8.5L21 13l-8 8zM7.5 8h.01",
    "film": "M4 5h16v14H4zM8 5v14M16 5v14M4 12h16",
    "repeat": "M17 3l3 3-3 3M4 12v-1.5A4.5 4.5 0 0 1 8.5 6H20M7 21l-3-3 3-3M20 12v1.5a4.5 4.5 0 0 1-4.5 4.5H4",
    "heart": "M12 20s-7.5-4.6-7.5-10.2A4.2 4.2 0 0 1 12 7.3a4.2 4.2 0 0 1 7.5 2.5C19.5 15.4 12 20 12 20z",
    "book": "M4 19.5V5a2 2 0 0 1 2-2h14v15H6a2 2 0 0 0-2 2 1.5 1.5 0 0 0 1.5 1.5H20",
    "cash": "M3 7h18v10H3zM12 14.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM6.5 12h.01M17.5 12h.01",
    "users": "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20c.8-3.5 3.3-5.5 6.5-5.5s5.7 2 6.5 5.5M16 4.5a3.5 3.5 0 0 1 0 6.5M18.5 14.8c1.7.8 2.8 2.4 3.2 5.2",
    "gift": "M4 11h16v9H4zM3 7.5h18V11H3zM12 7.5V20M12 7.5C10.5 4 7 3.8 7 5.8c0 1.2 1.6 1.7 5 1.7M12 7.5c1.5-3.5 5-3.7 5-1.7 0 1.2-1.6 1.7-5 1.7",
    "card": "M3 6h18v12H3zM3 10h18M7 15h3",
    "bank": "M3 20.5h18M5 17.5v-6M9.7 17.5v-6M14.3 17.5v-6M19 17.5v-6M3 9.5L12 4l9 5.5z",
    "help": "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM9.6 9.3a2.5 2.5 0 1 1 3.4 2.6c-.6.3-1 .8-1 1.5v.5M12 16.8h.01",
    "dot": "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
    # KPI and section icons
    "in": "M12 3.5v11M7.5 10l4.5 4.5 4.5-4.5M4.5 20h15",
    "out": "M12 14.5v-11M7.5 8L12 3.5 16.5 8M4.5 20h15",
    "invest": "M3 17l6-6 4 4 8-8M15 7h6v6",
    "pie": "M12 3v9l7.5 4.5M12 21a9 9 0 1 1 0-18 9 9 0 0 1 0 18z",
    "store": "M4 9.5V20h16V9.5M3 4h18l-1 5.5H4zM9.5 20v-5h5v5",
    "calendar": "M5 6h14v14H5zM5 10h14M9 3.5v4M15 3.5v4",
    "pulse": "M3 12h4l2.5-6 4.5 12 2.5-6H21",
    "flag": "M5 21V4M5 4h11l-2 4 2 4H5",
}
_CATEGORY_ICON = {
    "Housing": "home", "Utilities": "bolt", "Insurance": "shield", "Groceries": "cart", "Dining out": "dining",
    "Food delivery": "bag", "Transport": "car", "Travel": "plane", "Shopping": "tag", "Entertainment": "film",
    "Subscriptions": "repeat", "Health & personal care": "heart", "Education": "book", "Cash": "cash",
    "Family transfers": "users", "Gifts": "gift", "Shared costs (Tikkie)": "users", "Bank & card fees": "card",
    "Government & taxes": "bank", UNCATEGORISED: "help",
}
_GROUP_ICON = {"home": "home", "food": "dining", "moving": "car", "life": "tag", "people": "users", "admin": "dot"}


def group_of(category: str) -> str:
    """The colour group of a spending category; anything unknown is 'admin & other', Uncategorised is 'none'."""
    if category == UNCATEGORISED:
        return "none"
    return _CATEGORY_GROUP.get(category, "admin")


def icon_of(category: str) -> str:
    return ICONS[_CATEGORY_ICON.get(category) or _GROUP_ICON.get(group_of(category), "dot")]


# ------------------------------------------------------------------ helpers
def _nice_max(v: Decimal) -> int:
    """A round axis maximum just above v: 1, 2, 2.5 or 5 times a power of ten."""
    v = float(v)
    if v <= 0:
        return 1
    mag = 10 ** (len(str(int(v))) - 1)
    for step in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if step * mag >= v:
            return int(step * mag)
    return int(10 * mag)


def compact(v: int | float | Decimal) -> str:
    v = float(v)
    if abs(v) >= 1000:
        k = v / 1000
        return f"€{k:.0f}K" if k == int(k) or abs(k) >= 10 else f"€{k:.1f}K"
    return f"€{v:.0f}"


def _full_months(a) -> list:
    return [m for m in a.months if not m.partial]


# ------------------------------------------------------------------ KPI tiles
@dataclass
class Kpi:
    key: str            # income | spending | invested | savings
    label: str
    value: str
    icon: str
    delta: str = ""     # "Nov +12% vs Oct": last full month against the one before (the value is the whole period)
    trend: str = ""     # "up" | "down" | ""
    good: bool | None = None
    spark: str = ""     # polyline points in a 100x28 box


def _spark(values: list[float]) -> str:
    if len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1
    n = len(values) - 1
    return " ".join(f"{i * 100 / n:.1f},{26 - (v - lo) / span * 24:.1f}" for i, v in enumerate(values))


def kpis(a, eur) -> list[Kpi]:
    full = _full_months(a)[-12:]
    last, prev = (full[-1], full[-2]) if len(full) >= 2 else (None, None)

    def rate(m):
        return float((m.income - m.spending) / m.income) if m.income > 0 else None

    def tile(key, label, value, icon, series, cur, before, up_is_good):
        k = Kpi(key, label, value, ICONS[icon], spark=_spark([float(x) for x in series]))
        if last is not None and cur is not None and before not in (None, 0):
            ch = (float(cur) - float(before)) / abs(float(before))
            if abs(ch) >= 0.005:
                k.trend = "up" if ch > 0 else "down"
                k.good = (ch > 0) == up_is_good
                k.delta = f"{_month_label(last.month)} {ch:+.0%} vs {_month_label(prev.month)}"
            else:
                k.delta = f"{_month_label(last.month)} flat vs {_month_label(prev.month)}"
        return k

    rates = [rate(m) for m in full]
    out = [
        tile("income", "Income", eur(a.income), "in", [m.income for m in full], last and last.income, prev and prev.income, True),
        tile("spending", "Spending", eur(a.spending), "out", [m.spending for m in full], last and last.spending, prev and prev.spending, False),
        tile("invested", "Invested", eur(a.invested), "invest", [m.invested for m in full], last and last.invested, prev and prev.invested, True),
    ]
    sr = f"{a.savings_rate * 100:.0f}%" if a.savings_rate is not None else "n/a"
    k = Kpi("savings", "Savings rate", sr, ICONS["pie"], spark=_spark([r for r in rates if r is not None]))
    if last is not None and rate(last) is not None and rate(prev) is not None:
        d = (rate(last) - rate(prev)) * 100
        if abs(d) >= 0.5:
            k.trend, k.good, k.delta = ("up" if d > 0 else "down"), d > 0, f"{_month_label(last.month)} {d:+.0f} pts vs {_month_label(prev.month)}"
        else:
            k.delta = f"{_month_label(last.month)} flat vs {_month_label(prev.month)}"
    out.append(k)
    return out


_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _month_label(ym: str) -> str:
    return _MON[int(ym[5:7]) - 1]


# ------------------------------------------------------------------ cash flow (grouped columns, one axis)
def column(x: float, y: float, w: float, h: float, r: float = 3) -> str:
    """A column path: rounded data-end on top, square at the baseline."""
    if h <= 0:
        return ""
    r = min(r, w / 2, h)
    return (f"M{x:.1f},{y + h:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}H{x + w - r:.1f}"
            f"Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f}V{y + h:.1f}Z")


@dataclass
class CashBar:
    month: str
    label: str
    cx: float
    income_d: str
    spend_d: str
    tip: str
    partial: bool


@dataclass
class CashFlow:
    bars: list[CashBar]
    ticks: list[tuple[float, str]]    # (y, label)
    width: int
    height: int
    plot_top: int
    plot_bottom: int
    band: float
    left: int
    avg_income: str
    avg_spending: str


def cashflow(a, eur, months: int = 12) -> CashFlow | None:
    rows = a.months[-months:]
    if not rows:
        return None
    width, height, top, bottom, left = 720, 220, 12, 188, 44
    top_v = _nice_max(max(max(m.income, m.spending) for m in rows))
    band = (width - left) / len(rows)
    bw = min(14.0, band / 3.2)

    def y(v):
        return bottom - float(v) / top_v * (bottom - top)

    bars = []
    for i, m in enumerate(rows):
        cx = left + band * i + band / 2
        iy, sy = y(m.income), y(m.spending)
        net = m.income - m.spending
        tip = f"{m.month}{' (partial)' if m.partial else ''}: income {eur(m.income)}, spending {eur(m.spending)}, net {eur(net)}"
        bars.append(CashBar(m.month, _month_label(m.month), cx, column(cx - bw - 1, iy, bw, bottom - iy),
                            column(cx + 1, sy, bw, bottom - sy), tip, m.partial))
    ticks = [(y(top_v * f), compact(top_v * f)) for f in (0, 0.25, 0.5, 0.75, 1)]
    full = _full_months(a)
    return CashFlow(bars, ticks, width, height, top, bottom, band, left, eur(a.avg_monthly_income) if full else "n/a",
                    eur(a.avg_monthly_spending) if full else "n/a")


# ------------------------------------------------------------------ where the money went (segmented bar)
@dataclass
class Segment:
    group: str
    name: str
    amount: Decimal
    share: float
    x: float
    w: float
    categories: list[str]


def where(a) -> list[Segment]:
    by: dict[str, Decimal] = defaultdict(lambda: ZERO)
    cats: dict[str, list[str]] = defaultdict(list)
    for name, v in a.spend_by_category:
        if v <= 0:
            continue
        g = group_of(name)
        by[g] += v
        cats[g].append(name)
    total = sum(by.values(), ZERO)
    if total <= 0:
        return []
    order = [g for g, _ in GROUPS if g in by] + (["none"] if "none" in by else [])
    order.sort(key=lambda g: (g == "none", -by[g]))
    segs, x, gap = [], 0.0, 0.4                      # widths in percent of the bar; a small surface gap between fills
    room = 100 - gap * (len(order) - 1)
    raw = {g: max(float(by[g] / total) * room, 0.6) for g in order}   # a tiny group stays visible...
    scale = room / sum(raw.values())                                   # ...and the whole still fits the bar
    for g in order:
        w = raw[g] * scale
        segs.append(Segment(g, GROUP_NAMES.get(g, UNCATEGORISED), by[g], float(by[g] / total), x, w, cats[g]))
        x += w + gap
    return segs


# ------------------------------------------------------------------ spending pace this month vs a typical month
@dataclass
class Pace:
    month: str
    label: str
    days: int
    today: int
    current: str          # polyline points
    typical: str          # polyline points (median cumulative of the previous full months)
    end_x: float
    end_y: float
    spent: Decimal
    typical_to_date: Decimal
    typical_total: Decimal
    ticks: list[tuple[float, str]]
    width: int
    height: int
    bottom: int


def _daily_spend(rows, habits: bool) -> dict[date, Decimal]:
    out: dict[date, Decimal] = defaultdict(lambda: ZERO)
    for r in rows:
        if r.tx.repayment or (habits and r.tx.one_off):
            continue
        for kind, amount in row_amounts(r.tx, r.label.kind):      # a split transfer: only its spending parts
            if kind == SPENDING:
                out[r.tx.date] += amount
    return out


def _days_in(ym: str) -> int:
    y, m = int(ym[:4]), int(ym[5:7])
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return (nxt - timedelta(days=1)).day


def pace(rows, a, habits: bool, month: str | None = None) -> Pace | None:
    """Cumulative spending in `month` (default: the latest) against the median of the six full months before it."""
    if not a.months:
        return None
    keys = [m.month for m in a.months]
    i = keys.index(month) if month in keys else len(keys) - 1
    daily = _daily_spend(rows, habits)
    cur = a.months[i]
    prev = [m.month for m in a.months[:i] if not m.partial][-6:]
    if not prev:
        return None
    days = _days_in(cur.month)
    today = a.end.day if a.end.strftime("%Y-%m") == cur.month else days

    def cumulative(ym: str, upto: int) -> list[Decimal]:
        y, m = int(ym[:4]), int(ym[5:7])
        total, out = ZERO, []
        for d in range(1, upto + 1):
            if d <= _days_in(ym):
                total += daily.get(date(y, m, d), ZERO)
            out.append(total)
        return out

    curves = [cumulative(ym, days) for ym in prev]
    typical = [Decimal(median(c[d] for c in curves)) for d in range(days)]
    mine = cumulative(cur.month, today)
    width, height, top, bottom, left = 360, 180, 10, 150, 40
    top_v = _nice_max(max(max(typical), max(mine, default=ZERO)))

    def pt(d, v):
        return left + (d - 1) / max(days - 1, 1) * (width - left - 8), bottom - float(v) / top_v * (bottom - top)

    def line(vals):
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt(i + 1, v) for i, v in enumerate(vals)))

    ex, ey = pt(today, mine[-1] if mine else 0)
    return Pace(cur.month, f"{_MON[int(cur.month[5:7]) - 1]} {cur.month[:4]}", days, today, line(mine), line(typical), ex, ey,
                mine[-1] if mine else ZERO, typical[today - 1], typical[-1],
                [(bottom - f * (bottom - top), compact(top_v * f)) for f in (0, 0.5, 1)], width, height, bottom)


# ------------------------------------------------------------------ daily spending calendar (sequential, one hue)
@dataclass
class Cell:
    x: int
    y: int
    level: int            # 0 = nothing spent, 1..5 = quantile steps
    tip: str
    month: str = ""       # yyyy-mm: a click opens that month


@dataclass
class Calendar:
    cells: list[Cell]
    months: list[tuple[int, str]]   # (x, label) at each month start
    width: int
    height: int
    busiest: str


def calendar(rows, a, eur, habits: bool, weeks: int = 26) -> Calendar | None:
    daily = _daily_spend(rows, habits)
    if not daily:
        return None
    end = a.end
    start = end - timedelta(days=end.weekday()) - timedelta(weeks=weeks - 1)       # a Monday
    vals = sorted(v for d, v in daily.items() if d >= start and v > 0)
    if not vals:
        return None
    cuts = [vals[min(len(vals) - 1, int(len(vals) * q))] for q in (0.2, 0.4, 0.6, 0.8)]
    size, gap, left, top = 12, 3, 28, 18
    cells, months, seen = [], [], set()
    d = start
    while d <= end:
        w, wd = (d - start).days // 7, d.weekday()
        v = daily.get(d, ZERO)
        level = 0 if v <= 0 else 1 + sum(v > c for c in cuts)
        x, y = left + w * (size + gap), top + wd * (size + gap)
        cells.append(Cell(x, y, level, f"{d:%a %d %b}: {eur(v) if v > 0 else 'nothing spent'}", d.strftime("%Y-%m")))
        if d.day <= 7 and d.strftime("%Y-%m") not in seen and wd == 0:
            seen.add(d.strftime("%Y-%m"))
            months.append((x, _MON[d.month - 1]))
        d += timedelta(days=1)
    big = max(((dd, v) for dd, v in daily.items() if dd >= start), key=lambda t: t[1])
    return Calendar(cells, months, left + weeks * (size + gap), top + 7 * (size + gap), f"{big[0]:%d %b} ({eur(big[1])})")


# ------------------------------------------------------------------ category trends (small multiples, one line each)
@dataclass
class TrendPoint:
    x: float
    y: float
    tip: str
    partial: bool


@dataclass
class Trend:
    category: str
    group: str
    icon: str
    line: str                 # polyline points, every month in the window
    fit: str                  # the least-squares trend over the full months, as a 2-point polyline ("" if too few)
    points: list[TrendPoint]
    last: Decimal             # the latest full month
    average: Decimal          # per full month
    change: str               # "↑ €12 a month" / "↓ €8 a month" / "steady"
    direction: str            # up | down | flat  (up = spending more)
    top_label: str            # this tile's own axis maximum


@dataclass
class Trends:
    tiles: list[Trend]
    months: list[str]         # yyyy-mm, oldest first
    labels: list[str]         # Jan, Feb, ...
    table: list[tuple[str, list[Decimal]]]
    width: int = 240
    height: int = 100
    bottom: int = 88


def _slope(ys: list[float]) -> float:
    n = len(ys)
    mx, my = (n - 1) / 2, sum(ys) / n
    den = sum((i - mx) ** 2 for i in range(n))
    return sum((i - mx) * (y - my) for i, y in enumerate(ys)) / den if den else 0.0


def trends(a, eur, months: int = 12, n: int = 8) -> Trends | None:
    """Monthly spending of the biggest categories over the last `months` months, each with its trend line.
    The trend is fitted to full months only; a partial month is drawn but faded. Each tile has its own scale."""
    window = a.months[-months:]
    full = [i for i, m in enumerate(window) if not m.partial]
    if len(full) < 3:
        return None
    keys = [m.month for m in window]
    by_cat = getattr(a, "category_by_month", {}) or {}
    total = {c: sum((v.get(k, ZERO) for k in keys), ZERO) for c, v in by_cat.items()}
    top = [c for c, v in sorted(total.items(), key=lambda x: -x[1]) if v > 0][:n]
    if not top:
        return None
    width, height, top_y, bottom, left, right = 240, 100, 22, 88, 4, 4
    step = (width - left - right) / max(len(keys) - 1, 1)
    tiles, table = [], []
    for c in top:
        vals = [by_cat[c].get(k, ZERO) for k in keys]
        table.append((c, vals))
        top_v = _nice_max(max(vals))

        def y(v, top_v=top_v):
            return bottom - max(float(v), 0.0) / top_v * (bottom - top_y)        # a month of net refunds sits on the baseline

        pts = [TrendPoint(left + i * step, y(v), f"{c}, {window[i].month}{' (so far)' if window[i].partial else ''}: {eur(v)}",
                          window[i].partial) for i, v in enumerate(vals)]
        fy = [float(vals[i]) for i in full]
        slope = _slope(fy)
        mean = sum(fy) / len(fy)
        i0, i1 = full[0], full[-1]
        b0 = mean - slope * (len(fy) - 1) / 2                     # the fitted value at the first full month
        f0, f1 = max(b0, 0.0), max(b0 + slope * (len(fy) - 1), 0.0)
        fit = f"{left + i0 * step:.1f},{y(f0):.1f} {left + i1 * step:.1f},{y(f1):.1f}"
        steady = abs(slope) * len(fy) < 0.1 * mean or abs(slope) < 1          # under a tenth of a month over the window
        direction = "flat" if steady else ("up" if slope > 0 else "down")
        change = "steady" if steady else f"{'↑' if slope > 0 else '↓'} {eur(Decimal(abs(slope)).quantize(Decimal(1)))} a month"
        tiles.append(Trend(c, group_of(c), icon_of(c), " ".join(f"{p.x:.1f},{p.y:.1f}" for p in pts), fit, pts,
                           vals[full[-1]], Decimal(mean).quantize(Decimal("0.01")), change, direction, compact(top_v)))
    return Trends(tiles, keys, [_month_label(k) for k in keys], table, width, height, bottom)


# ------------------------------------------------------------------ one month at a time
@dataclass
class MonthNav:
    month: str                # yyyy-mm
    label: str                # "November 2026"
    prev: str | None
    next: str | None
    options: list[tuple[str, str]]      # (yyyy-mm, "Nov 2026"), newest first
    partial: bool
    day: int                  # the last day with data when the month is still running
    days: int


_MONTH_FULL = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def month_label(ym: str, full: bool = False) -> str:
    return f"{(_MONTH_FULL if full else _MON)[int(ym[5:7]) - 1]} {ym[:4]}"


def month_nav(a, month: str | None) -> MonthNav | None:
    """The month to show (the requested one if there is data for it, else the latest) and its neighbours."""
    keys = [m.month for m in a.months]
    if not keys:
        return None
    i = keys.index(month) if month in keys else len(keys) - 1
    m = a.months[i]
    running = i == len(keys) - 1 and m.partial
    return MonthNav(m.month, month_label(m.month, full=True), keys[i - 1] if i > 0 else None, keys[i + 1] if i + 1 < len(keys) else None,
                    [(k, month_label(k)) for k in reversed(keys)], m.partial, a.end.day if running else _days_in(m.month), _days_in(m.month))


@dataclass
class MonthKpi:
    key: str
    label: str
    value: str
    icon: str
    vs_prev: str = ""         # "+€120 vs Oct"
    trend: str = ""           # up | down | ""
    good: bool | None = None
    usual: str = ""           # "usual €1,800" (median of up to six full months before)


def month_kpis(a, month: str, eur) -> list[MonthKpi]:
    """A running month (the latest, partial) is compared with the whole month before: the text says "vs all of Oct" and
    the delta stays neutral, because a month that is not over yet would always look better (the pace card compares by day)."""
    keys = [m.month for m in a.months]
    i = keys.index(month)
    cur, prev = a.months[i], (a.months[i - 1] if i > 0 else None)
    running = i == len(keys) - 1 and cur.partial
    neutral = running or (prev is not None and prev.partial)      # a part-month on either side: compare, but do not judge
    vs = "vs all of" if running else ("vs part of" if prev is not None and prev.partial else "vs")
    before = [m for m in a.months[:i] if not m.partial][-6:]

    def rate(m):
        return (m.income - m.spending) / m.income if m and m.income > 0 else None

    def tile(key, label, icon, get, up_is_good):
        k = MonthKpi(key, label, eur(get(cur)), ICONS[icon])
        if prev is not None:
            d = get(cur) - get(prev)
            if abs(d) >= 1:
                k.trend, k.good = ("up" if d > 0 else "down"), None if neutral else (d > 0) == up_is_good
                k.vs_prev = f"{'+' if d > 0 else '−'}{eur(abs(d))} {vs} {_month_label(prev.month)}"
            else:
                k.vs_prev = f"same as {_month_label(prev.month)}"
        if before:
            k.usual = f"usual {eur(Decimal(median(get(m) for m in before)))}"
        return k

    out = [tile("income", "Income", "in", lambda m: m.income, True),
           tile("spending", "Spending", "out", lambda m: m.spending, False),
           tile("invested", "Invested", "invest", lambda m: m.invested, True)]
    r = rate(cur)
    k = MonthKpi("savings", "Savings rate", f"{r * 100:.0f}%" if r is not None else "n/a", ICONS["pie"])
    if r is not None and rate(prev) is not None:
        d = (r - rate(prev)) * 100
        k.trend, k.good = ("up" if d > 0 else "down") if abs(d) >= 0.5 else "", d > 0 if abs(d) >= 0.5 and not neutral else None
        k.vs_prev = f"{d:+.0f} pts {vs} {_month_label(prev.month)}" if abs(d) >= 0.5 else f"same as {_month_label(prev.month)}"
    rates = [x for x in (rate(m) for m in before) if x is not None]
    if rates:
        k.usual = f"usual {median(rates) * 100:.0f}%"
    out.append(k)
    return out


@dataclass
class DayBar:
    day: int
    x: float
    y: float
    w: float
    h: float
    value: Decimal
    tip: str
    weekend: bool


@dataclass
class Daily:
    bars: list[DayBar]
    ticks: list[tuple[float, str]]
    labels: list[tuple[float, str]]     # (x, day number) under some bars
    width: int
    height: int
    bottom: int
    left: int
    busiest: str


def daily(rows, month: str, eur, habits: bool) -> Daily | None:
    """Spending per day of one month: a column per day, weekends marked, each one hoverable and clickable."""
    spend = _daily_spend(rows, habits)
    days = _days_in(month)
    y0, m0 = int(month[:4]), int(month[5:7])
    vals = [spend.get(date(y0, m0, d), ZERO) for d in range(1, days + 1)]
    if not any(v > 0 for v in vals):
        return None
    width, height, top, bottom, left = 720, 190, 10, 160, 44
    top_v = _nice_max(max(vals))
    band = (width - left) / days
    w = max(band - 3, 2)
    bars, labels = [], []
    for i, v in enumerate(vals):
        d = date(y0, m0, i + 1)
        h = max(float(max(v, ZERO)) / top_v * (bottom - top), 0)
        x = left + band * i + (band - w) / 2
        bars.append(DayBar(i + 1, x, bottom - h, w, h, v, f"{d:%a %d %b}: {eur(v) if v > 0 else (f'net refund {eur(-v)}' if v < 0 else 'nothing spent')}", d.weekday() >= 5))
        if i == 0 or (i + 1) % 5 == 0:
            labels.append((x + w / 2, str(i + 1)))
    big = max(range(days), key=lambda i: vals[i])
    return Daily(bars, [(bottom - f * (bottom - top), compact(top_v * f)) for f in (0, 0.5, 1)], labels, width, height, bottom, left,
                 f"{date(y0, m0, big + 1):%a %d %b} ({eur(vals[big])})")


@dataclass
class CatRow:
    category: str
    group: str
    icon: str
    value: Decimal
    usual: Decimal | None     # median of up to six full months before (None: no history)
    width: float              # % of the biggest bar
    usual_x: float | None     # % position of the usual-marker
    change: str               # "+€40 vs usual" / "new" / "as usual"
    direction: str            # up | down | flat


def month_categories(a, month: str, eur) -> list[CatRow]:
    """This month's spending per category, each against its usual month (a marker on the bar)."""
    keys = [m.month for m in a.months]
    i = keys.index(month)
    running = i == len(keys) - 1 and a.months[i].partial        # not over yet: say what is usual, judge nothing
    before = [m.month for m in a.months[:i] if not m.partial][-6:]
    by_cat = getattr(a, "category_by_month", {}) or {}
    rows = []
    for c, per in by_cat.items():
        v = per.get(month, ZERO)
        if v <= 0:
            continue
        usual = Decimal(median(per.get(k, ZERO) for k in before)) if before else None
        rows.append((c, v, usual))
    if not rows:
        return []
    rows.sort(key=lambda r: -r[1])
    biggest = max(max(v, u or ZERO) for _, v, u in rows) or Decimal(1)
    out = []
    for c, v, u in rows:
        if u is None:
            change, direction = "", "flat"
        elif running:
            change, direction = (f"usually {eur(u)}" if u > 0 else ""), "flat"
        elif u <= 0:
            change, direction = "new this month", "up"
        else:
            d = v - u
            if abs(d) < max(Decimal(5), u / 10):
                change, direction = "as usual", "flat"
            else:
                change, direction = f"{'+' if d > 0 else '−'}{eur(abs(d))} vs usual", "up" if d > 0 else "down"
        out.append(CatRow(c, group_of(c), icon_of(c), v, u, max(float(v / biggest * 100), 0.5),
                          float(u / biggest * 100) if u and u > 0 else None, change, direction))
    return out


@dataclass
class DayItem:
    day: int
    txn_id: int
    merchant: str
    category: str
    amount: Decimal


def month_payments(rows, month: str, habits: bool) -> list[DayItem]:
    """Every spending payment of the month (your counted part, a refund as a negative amount), newest first: the list a
    click on a day filters. It adds up to the month's spending."""
    out = []
    for r in rows:
        if r.tx.month != month or r.tx.repayment or (habits and r.tx.one_off):
            continue
        amount = sum((x for kind, x in row_amounts(r.tx, r.label.kind) if kind == SPENDING), ZERO)
        if amount != 0:
            out.append(DayItem(r.tx.date.day, r.txn_id, r.tx.merchant, r.tx.category, amount))
    out.sort(key=lambda x: (-x.day, -x.amount))
    return out
