"""Dashboard widgets: the geometry and numbers behind the charts. Synthetic data only."""
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace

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


def _spend(month, amount, category, day=10):
    return Transaction(date=date(2025, month, day), amount=D(-amount), account="MAIN", source="bunq", counterparty_name=category,
                       description="", category=category, kind="spending")


def test_category_trends_fit_full_months_and_name_the_direction():
    txs = [_spend(1, 1, "Start", day=1)]                                          # the data starts on the 1st: January is full
    txs += [_spend(m, 100 + 20 * m, "Groceries") for m in range(1, 7)]           # +€20 a month
    txs += [_spend(m, 300, "Housing") for m in range(1, 7)]                      # flat
    txs += [_spend(m, 200 - 15 * m, "Shopping") for m in range(1, 7)]            # falling
    txs += [_spend(7, 5000, "Groceries", day=2)]                                 # July is partial: drawn, not fitted
    t = {x.category: x for x in w.trends(analyse(txs), eur).tiles}
    assert t["Groceries"].direction == "up" and t["Groceries"].change == f"↑ {eur(D(20))} a month"
    assert t["Housing"].direction == "flat" and t["Housing"].change == "steady"
    assert t["Shopping"].direction == "down" and t["Shopping"].last == D(110)
    g = t["Groceries"]
    assert g.points[-1].partial and not g.points[-2].partial and g.last == D(220)
    assert g.fit.split()[1].split(",")[0] == f"{g.points[-2].x:.1f}"              # the trend line stops at the last full month
    assert list(t)[0] == "Groceries"                                               # biggest first (the partial month counts)
    assert w.trends(analyse(txs[:3]), eur) is None                                 # under three full months: no widget


def test_category_trends_on_the_dashboard(demo):
    tr = w.trends(demo.analysis, eur)
    assert len(tr.tiles) == 8 and len(tr.months) == 12 and len(tr.table) == 8
    assert all(len(x.points) == 12 for x in tr.tiles)


def test_a_month_of_net_refunds_stays_on_the_chart():
    txs = [_spend(1, 1, "Start", day=1)] + [_spend(m, 100, "Shopping") for m in range(1, 6)] + [_spend(3, -400, "Shopping", day=20)]
    tile = w.trends(analyse(txs), eur).tiles[0]
    assert all(p.y <= 88 for p in tile.points)


def test_month_widgets_pick_a_month_and_compare_it_with_the_one_before_and_the_usual(demo):
    a = demo.analysis
    nav = w.month_nav(a, "")
    assert nav.month == a.months[-1].month and nav.next is None and nav.prev == a.months[-2].month
    assert w.month_nav(a, "1999-01").month == nav.month                                       # unknown: the latest
    mid = w.month_nav(a, a.months[3].month)
    assert (mid.prev, mid.next) == (a.months[2].month, a.months[4].month) and not mid.partial

    k = {x.key: x for x in w.month_kpis(a, a.months[5].month, eur)}
    cur, prev = a.months[5], a.months[4]
    assert k["spending"].value == eur(cur.spending)
    assert k["spending"].vs_prev.endswith(f"vs {w._month_label(prev.month)}") and k["spending"].usual.startswith("usual ")
    if abs(cur.spending - prev.spending) >= 1:
        assert (k["spending"].trend == "up") == (cur.spending > prev.spending) and k["spending"].good is (cur.spending < prev.spending)
    second = {x.key: x for x in w.month_kpis(a, a.months[1].month, eur)}             # the first month is only partly covered
    assert a.months[0].partial and all(x.good is None for x in second.values())

    cats = w.month_categories(a, a.months[5].month, eur)
    assert cats and max([c.width for c in cats] + [c.usual_x or 0 for c in cats]) == 100       # the biggest bar or usual mark fills the scale
    assert [c.value for c in cats] == sorted((c.value for c in cats), reverse=True)
    assert all(c.value == a.category_by_month[c.category][a.months[5].month] for c in cats)


def test_month_payments_list_every_spending_part_and_refunds():
    days = [(date(2026, 3, d), f"-{d}") for d in (2, 7, 7, 21)] + [(date(2026, 4, 1), "-50")]
    rows = _rows(days)
    pays = w.month_payments(rows, "2026-03", habits=False)
    assert [p.day for p in pays] == [21, 7, 7, 2] and sum(p.amount for p in pays) == D(37) and pays[0].category == "Groceries"
    refund = _rows([(date(2026, 3, 9), "5")])[0]
    assert [(p.day, p.amount) for p in w.month_payments(rows + [refund], "2026-03", habits=False) if p.day == 9] == [(9, D(-5))]


def test_the_donut_has_a_slice_per_big_category_and_one_for_the_rest(demo):
    a = demo.analysis
    month = a.months[5].month
    slices = w.donut(a, month)
    cats = {c: v[month] for c, v in a.category_by_month.items() if v.get(month, 0) > 0}
    assert sum(s.value for s in slices) == sum(cats.values()) and abs(sum(s.share for s in slices) - 1) < 1e-9
    assert [s.slot for s in slices[:6]] == w.SLOTS[:len(slices[:6])] and all(s.path.startswith("M") for s in slices)
    if len(cats) > 7:
        assert slices[-1].key == "other" and len(slices[-1].categories) == len(cats) - 6 and slices[-1].slot == "gray"
    assert [s.value for s in slices[:6]] == sorted((s.value for s in slices[:6]), reverse=True)
    one = w.donut(SimpleNamespace(category_by_month={"Rent": {"2026-01": D(900)}}), "2026-01")
    assert len(one) == 1 and one[0].path.count("M") == 2                         # a single category is a full ring


def test_trend_windows_span_three_months_either_side_and_name_the_usual(demo):
    a = demo.analysis
    i = 5
    month = a.months[i].month
    slices = w.donut(a, month)
    wins = w.windows(a, month, slices, eur)
    assert [x.key for x in wins] == ["all"] + [s.key for s in slices]
    assert [p.month for p in wins[0].points] == [m.month for m in a.months[i - 3: i + 4]]
    assert [p.current for p in wins[0].points] == [False, False, False, True, False, False, False]
    assert [p.value for p in wins[0].points] == [m.spending for m in a.months[i - 3: i + 4]]
    top = wins[1]
    cat = slices[0].categories[0]
    assert [p.value for p in top.points] == [a.category_by_month[cat].get(m.month, 0) for m in a.months[i - 3: i + 4]]
    latest = w.windows(a, a.months[-1].month, w.donut(a, a.months[-1].month), eur)[0]
    assert len(latest.points) == 4 and latest.points[-1].current                 # no months after the latest one


def test_pace_can_show_an_earlier_month():
    days = [(date(2026, m, 1), "-100") for m in (1, 2, 3, 4)] + [(date(2026, 3, 15), "-40")]
    rows = _rows(days)
    for r in rows:
        r.tx.kind = "spending"
    a = analyse([r.tx for r in rows])
    p = w.pace(rows, a, habits=False, month="2026-03")
    assert p.month == "2026-03" and p.today == 31 and p.spent == D(140) and p.typical_total == D(100)


def test_a_running_month_is_compared_with_all_of_the_month_before_and_stays_neutral(demo):
    a = demo.analysis
    assert a.months[-1].partial
    k = {x.key: x for x in w.month_kpis(a, a.months[-1].month, eur)}
    moved = [x for x in k.values() if x.trend]
    assert moved and all(x.good is None and " vs all of " in x.vs_prev for x in moved)
    full = {x.key: x for x in w.month_kpis(a, a.months[-2].month, eur)}
    assert all(" vs all of " not in x.vs_prev for x in full.values())
    cats = w.month_categories(a, a.months[-1].month, eur)
    assert all(c.direction == "flat" and (c.change == "" or c.change.startswith("usually ")) for c in cats)
