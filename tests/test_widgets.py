"""Dashboard widgets: the geometry and numbers behind the charts. Synthetic data only."""
from datetime import date
from decimal import Decimal as D

from hishob.analysis import HABITS, analyse
from hishob.classify import Label
from hishob.models import Transaction
from hishob.reclassify import LabelledRow
from hishob.web import widgets as w
from hishob.web.app import eur


def test_category_groups_and_icons():
    assert w.group_of("Groceries") == "food" and w.group_of("Housing") == "home"
    assert w.group_of("Uncategorised") == "none" and w.group_of("Something new") == "admin"
    assert w.icon_of("Groceries") == w.ICONS["cart"] and w.icon_of("Something new") == w.ICONS["dot"]


def test_nice_axis_maximum_and_compact_ticks():
    assert [w._nice_max(D(v)) for v in (0, 7, 4300, 5216, 9100)] == [1, 8, 5000, 6000, 10000]
    assert [w.compact(v) for v in (0, 950, 1500, 6000, 12500)] == ["€0", "€950", "€1.5K", "€6K", "€12K"]


def test_a_column_is_rounded_on_top_and_square_at_the_baseline():
    d = w.column(10, 20, 8, 50)
    assert d.startswith("M10.0,70.0V") and d.endswith("V70.0Z") and "Q" in d
    assert w.column(0, 0, 8, 0) == ""


def test_widgets_on_the_demo(demo):
    a = demo.analysis
    k = {x.key: x for x in w.kpis(a, eur)}
    assert k["spending"].value == eur(a.spending) and k["spending"].spark
    assert k["spending"].trend == "up" and k["spending"].good is False          # more spending is not good
    assert k["savings"].delta.startswith("Nov ") and k["savings"].delta.endswith("vs Oct")   # names both months

    cf = w.cashflow(a, eur)
    assert len(cf.bars) == 12 and all(b.income_d for b in cf.bars) and cf.bars[-1].partial
    assert cf.ticks[0][1] == "€0" and cf.ticks[-1][0] == cf.plot_top

    segs = w.where(a)
    assert abs(sum(s.share for s in segs) - 1) < 1e-9
    assert segs[0].group == "home" and segs[-1].group == "none"            # largest first, uncategorised last
    assert segs[-1].x + segs[-1].w <= 100.01


def _rows(spend_by_day):
    out = []
    for i, (d, amount) in enumerate(spend_by_day):
        tx = Transaction(date=d, amount=D(amount), account="M", source="bunq", counterparty_name="SHOP")
        out.append(LabelledRow(i, tx, Label("spending", "Groceries", "Shop", "t", 0.9), False, True))
    return out


def test_pace_compares_this_month_with_the_median_month_and_one_offs_drop_out_in_habits():
    days = [(date(2026, m, 1), "-100") for m in (1, 2, 3)] + [(date(2026, m, 20), "-50") for m in (1, 2, 3)]
    days += [(date(2026, 4, 1), "-100"), (date(2026, 4, 10), "-500")]
    rows = _rows(days)
    for r in rows:
        r.tx.kind, r.tx.category = "spending", "Groceries"
    rows[-1].tx.one_off = True
    a = analyse([r.tx for r in rows])
    p = w.pace(rows, a, habits=False)
    assert p.month == "2026-04" and p.today == 10 and p.spent == D(600) and p.typical_to_date == D(100) and p.typical_total == D(150)
    assert w.pace(rows, analyse([r.tx for r in rows], view=HABITS), habits=True).spent == D(100)


def test_calendar_cells_cover_whole_weeks_and_levels_follow_quantiles():
    days = [(date(2026, 3, d), f"-{d * 10}") for d in range(1, 29)]
    rows = _rows(days)
    for r in rows:
        r.tx.kind, r.tx.category = "spending", "Groceries"
    cal = w.calendar(rows, analyse([r.tx for r in rows]), eur, habits=False, weeks=6)
    levels = {c.level for c in cal.cells}
    assert levels == {0, 1, 2, 3, 4, 5}
    assert cal.busiest.startswith("28 Mar")
    assert len(cal.cells) == 7 * 5 + date(2026, 3, 28).weekday() + 1          # 5 whole weeks, then Monday to the last day
    assert cal.cells[0].tip.startswith("Mon") and cal.cells[-1].tip.startswith("Sat 28 Mar")
