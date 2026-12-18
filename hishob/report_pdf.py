"""Build the PDF with reportlab. Everything is generated locally; no network is involved."""
from __future__ import annotations

import io
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    Image,
    KeepTogether,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from . import charts
from .accounts import pretty
from .analysis import Analysis, pieces

INK, MUTED, RULE, TINT = colors.HexColor("#191919"), colors.HexColor("#666666"), colors.HexColor("#d9d9d9"), colors.HexColor("#f4f6f8")
BLUE, ORANGE, AQUA = colors.HexColor("#257de0"), colors.HexColor("#f47230"), colors.HexColor("#00b894")
CONTENT_W = A4[0] - 3.6 * cm

_ss = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=_ss["Title"], fontName="Helvetica-Bold", fontSize=24, leading=28, alignment=TA_LEFT, textColor=INK, spaceAfter=2)
H2 = ParagraphStyle("H2", parent=_ss["Heading2"], fontName="Helvetica-Bold", fontSize=13, leading=16, textColor=INK, spaceBefore=14, spaceAfter=4)
SUB = ParagraphStyle("SUB", parent=_ss["Normal"], fontName="Helvetica", fontSize=9, leading=12, textColor=MUTED)
BODY = ParagraphStyle("BODY", parent=_ss["Normal"], fontName="Helvetica", fontSize=9, leading=13, textColor=INK)
BUL = ParagraphStyle("BUL", parent=BODY, leftIndent=10, bulletIndent=0, spaceAfter=3)
SMALL = ParagraphStyle("SMALL", parent=SUB, fontSize=7.5, leading=10)
CELL = ParagraphStyle("CELL", parent=BODY, fontSize=8, leading=10)
KPI_V = ParagraphStyle("KPI_V", parent=BODY, fontName="Helvetica-Bold", fontSize=16, leading=19)
KPI_L = ParagraphStyle("KPI_L", parent=SUB, fontSize=7.5, leading=9)


def esc(s: str) -> str:
    """XML-escape and fold to what the built-in PDF fonts can draw (cp1252)."""
    return escape(str(s).encode("cp1252", "replace").decode("cp1252"))


def eur(x: Decimal | float, dp: int = 0) -> str:
    x = Decimal(x)
    s = f"{abs(x):,.{dp}f}"
    return f"-€{s}" if x < 0 else f"€{s}"


def _p(text: str, style=CELL) -> Paragraph:
    return Paragraph(esc(text), style)


def _table(header: list[str], rows: list[list], widths: list[float], numeric_cols: set[int] = frozenset(), zebra: bool = True) -> Table:
    data = [[_p(h, ParagraphStyle("th", parent=CELL, fontName="Helvetica-Bold", textColor=MUTED,
                                   alignment=2 if i in numeric_cols else 0)) for i, h in enumerate(header)]]
    for r in rows:
        data.append([_p(str(c), ParagraphStyle("td", parent=CELL, alignment=2 if i in numeric_cols else 0)) for i, c in enumerate(r)])
    t = Table(data, colWidths=widths, repeatRows=1)
    style = [("LINEBELOW", (0, 0), (-1, 0), 0.8, INK), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
             ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
    if zebra:
        style += [("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, TINT])]
    t.setStyle(TableStyle(style))
    return t


def _img(png: bytes, width: float = CONTENT_W) -> Image:
    from reportlab.lib.utils import ImageReader
    iw, ih = ImageReader(io.BytesIO(png)).getSize()
    return Image(io.BytesIO(png), width=width, height=width * ih / iw)


def _kpi(a: Analysis) -> Table:
    net = a.income - a.spending
    rate = f"{a.savings_rate:.0%} of income" if a.savings_rate is not None else ""
    cells = [(eur(a.income), "Income", BLUE), (eur(a.spending), "Spending", ORANGE),
             (eur(a.invested), "Invested", AQUA), (eur(net), f"Net after spending  {rate}".strip(), INK)]
    row = [[Paragraph(esc(v), KPI_V), Paragraph(esc(label), KPI_L)] for v, label, _ in cells]
    t = Table([[ [r[0], r[1]] for r in row ]], colWidths=[CONTENT_W / 4] * 4)
    st = [("BACKGROUND", (0, 0), (-1, -1), TINT), ("VALIGN", (0, 0), (-1, -1), "TOP"),
          ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
          ("LEFTPADDING", (0, 0), (-1, -1), 10)]
    for i, (_, _, c) in enumerate(cells):
        st.append(("LINEABOVE", (i, 0), (i, 0), 3, c))
        if i:
            st.append(("LINEBEFORE", (i, 0), (i, 0), 2, colors.white))
    t.setStyle(TableStyle(st))
    return t


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(MUTED)
    canvas.drawString(1.8 * cm, 1.1 * cm, "hishob · generated locally · contains personal financial data – do not share")
    canvas.drawRightString(A4[0] - 1.8 * cm, 1.1 * cm, f"Page {doc.page}")
    canvas.restoreState()


def build_pdf(a: Analysis, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc = BaseDocTemplate(str(out_path), pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm,
                          topMargin=1.6 * cm, bottomMargin=1.8 * cm, title="Spending report", author="hishob")
    doc.addPageTemplates([PageTemplate(id="p", frames=[Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="f")], onPage=_footer)])
    s: list = []

    # ------------------------------------------------------------ overview
    s += [Paragraph("Spending report", H1),
          Paragraph(esc(f"{a.start:%d %b %Y} – {a.end:%d %b %Y}  ·  {a.n_transactions:,} transactions  ·  "
                        f"{len({f.source for f in a.files})} sources  ·  generated {a.generated:%d %b %Y}"
                        + ("  ·  Habits view: one-offs left out" if a.view == "habits" else "")), SUB),
          Spacer(1, 10), _kpi(a), Spacer(1, 8)]
    s.append(Paragraph("Key observations", H2))
    for o in a.observations:
        s.append(Paragraph(esc(o), BUL, bulletText="•"))
    s.append(Paragraph(esc("Internal transfers between your own accounts and credit-card repayments are excluded from "
                           "income and spending, so nothing is counted twice. * = partial month (data does not cover it fully); "
                           "partial months are shaded in charts and left out of monthly averages."), SMALL))
    if a.one_offs:
        rows = [[f"{t.date:%d %b %Y}", t.merchant, t.category, eur(sum((x.amount for x in pieces(t)), Decimal(0)))] for t in a.one_offs]   # as the total counts it
        s.append(KeepTogether([
            Paragraph("One-offs", H2),
            Paragraph(esc(f"{len(a.one_offs)} transactions you marked one-off: {eur(a.one_off_spending)} spending"
                          + (f", {eur(a.one_off_income)} income" if a.one_off_income else "")
                          + (". They are left out of every number in this report." if a.view == "habits"
                             else ". They are included in the numbers above; the Habits view leaves them out.")), SMALL),
            Spacer(1, 3),
            _table(["Date", "Merchant", "Category", "Amount"], rows, [2.6 * cm, CONTENT_W - 10.1 * cm, 4.5 * cm, 3 * cm], {3})]))

    # --------------------------------------------------------- monthly flow
    s.append(Paragraph("Monthly cash flow", H2))
    s.append(_img(charts.monthly_flow(a)))
    rows = [[m.label, eur(m.income), eur(m.spending), eur(m.invested), eur(m.net)] for m in a.months]
    rows.append(["Total", eur(a.income), eur(a.spending), eur(a.invested), eur(a.income - a.spending)])
    s += [Spacer(1, 4), _table(["Month", "Income", "Spending", "Invested", "Net (income - spending)"], rows,
                               [3 * cm] + [(CONTENT_W - 3 * cm) / 4] * 4, {1, 2, 3, 4})]

    # ----------------------------------------------------------- categories
    s.append(KeepTogether([Paragraph("Where the money goes", H2), _img(charts.category_bars(a))]))
    full_keys = [m.month for m in a.months if not m.partial] or [m.month for m in a.months]
    total = a.spending or Decimal(1)
    rows = []
    for c, v in a.spend_by_category:
        per_m = sum((a.category_by_month.get(c, {}).get(k, Decimal(0)) for k in full_keys), Decimal(0)) / len(full_keys)
        rows.append([c, eur(v), f"{v / total:.1%}", eur(per_m)])
    if a.credits_net:
        per_m = sum((a.category_by_month.get(c, {}).get(k, Decimal(0)) for c in a.credit_categories for k in full_keys), Decimal(0)) / len(full_keys)
        rows.append(["Refunds & reimbursements (net)", eur(a.credits_net), f"{a.credits_net / total:.1%}", eur(per_m)])
    s += [Spacer(1, 4), _table(["Category", "Total", "Share", "Avg / full month"], rows,
                               [CONTENT_W - 9 * cm, 3 * cm, 2.5 * cm, 3.5 * cm], {1, 2, 3})]
    s.append(KeepTogether([Paragraph("Category trend", H2), _img(charts.category_stack(a))]))

    # ------------------------------------------------------------ merchants
    rows = [[r.merchant, r.category, eur(r.total), r.count, r.months] for r in a.top_merchants]
    s.append(KeepTogether([Paragraph("Top merchants", H2), _table(
        ["Merchant", "Category", "Total", "Payments", "Months"], rows,
        [CONTENT_W - 12 * cm, 4.5 * cm, 3 * cm, 2.5 * cm, 2 * cm], {2, 3, 4})]))

    if a.recurring:
        fixed = sum((r.monthly for r in a.recurring), Decimal(0))
        rows = [[r.merchant, r.category, eur(r.monthly, 2), eur(r.monthly * 12), r.months] for r in a.recurring]
        s.append(KeepTogether([
            Paragraph("Recurring payments", H2),
            Paragraph(esc(f"Merchants charged in at least half of the months with a steady amount: about {eur(fixed)} a month, "
                          f"{eur(fixed * 12)} a year."), SUB), Spacer(1, 4),
            _table(["Merchant", "Category", "Per month", "Per year", "Months seen"], rows,
                   [CONTENT_W - 13 * cm, 4.5 * cm, 2.7 * cm, 2.7 * cm, 3.1 * cm], {2, 3, 4})]))
    else:
        s += [Paragraph("Recurring payments", H2), Paragraph("No steady recurring payments detected in this period.", SUB)]

    # --------------------------------------------------------------- habits
    wd_img = _img(charts.weekday_bars(a), CONTENT_W * 0.46)
    wd_rows = [[d, eur(v), n] for d, v, n in a.weekday]
    wd_tbl = _table(["Day", "Outflow", "Payments"], wd_rows, [1.8 * cm, 2.6 * cm, 2.4 * cm], {1, 2})
    s.append(KeepTogether([
        Paragraph("Habits", H2),
        Table([[wd_img, wd_tbl]], colWidths=[CONTENT_W * 0.5, CONTENT_W * 0.5],
              style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]),
        Paragraph("Spending by day of week (outflows only).", SMALL)]))

    rows = [[f"{t.date:%d %b %Y}", t.merchant, t.category, pretty(t.account), eur(-t.amount, 2)] for t in a.largest]
    s.append(KeepTogether([Paragraph("Ten largest single expenses (excluding recurring payments)", H2), _table(
        ["Date", "Merchant", "Category", "Account", "Amount"], rows,
        [2.4 * cm, CONTENT_W - 12.9 * cm, 3.8 * cm, 3.2 * cm, 3.5 * cm], {4})]))

    # ------------------------------------------------------------- accounts
    rows_acc = [[pretty(k), eur(v), n] for k, v, n in a.spend_by_account]
    rows_inc = [[c, eur(v)] for c, v in a.income_by_category]
    rows_exc = [["Moves between your own accounts (excluded)", a.transfer_count, eur(a.transfer_volume)],
                ["Credit-card repayments (excluded)", a.card_payment_count, eur(a.card_payment_volume)]]
    s.append(KeepTogether([
        Paragraph("Accounts & income", H2),
        _table(["Spending by account / card", "Net spend", "Payments"], rows_acc, [CONTENT_W - 6.5 * cm, 3.5 * cm, 3 * cm], {1, 2}),
        Spacer(1, 8),
        _table(["Income source", "Total"], rows_inc, [CONTENT_W - 3.5 * cm, 3.5 * cm], {1}),
        Spacer(1, 8),
        _table(["Excluded from the totals above", "Payments", "Volume"], rows_exc, [CONTENT_W - 6 * cm, 2.5 * cm, 3.5 * cm], {1, 2})]))

    # ---------------------------------------------------------- data notes
    s.append(Paragraph("Data & categorisation notes", H2))
    rows = [[f.name, {"abn": "ABN AMRO", "bunq": "bunq", "amex": "Amex"}[f.source], f.rows] for f in a.files]
    s.append(_table(["File", "Format", "Rows"], rows, [CONTENT_W - 6 * cm, 3 * cm, 3 * cm], {2}))
    if a.unrecognised:
        s.append(Paragraph(esc("Skipped (unrecognised format): " + ", ".join(a.unrecognised)), SMALL))
    if a.unmapped_accounts:
        s.append(Paragraph(esc("Account numbers not found in your .env (shown by last 4 characters): "
                               + ", ".join(a.unmapped_accounts) + ". Add them as ACCOUNT_<NAME>=… so transfers resolve correctly."), SMALL))
    checks = a.integrity
    if checks.findings:
        s.append(Paragraph("Integrity checks", BODY))
        for f in checks.findings:
            s.append(Paragraph(esc(("Warning: " if f.level == "warn" else "Note: ") + f.text), SMALL))
    else:
        s.append(Paragraph(esc("Integrity checks: " + checks.all_clear()), SMALL))
    s.append(Spacer(1, 6))
    if a.uncategorised:
        share = f"{a.uncategorised_total / a.spending:.1%}" if a.spending else "0%"
        s.append(KeepTogether([
            Paragraph(esc(f"Uncategorised spending: {eur(a.uncategorised_total)} ({share} of total). "
                          "Add a rule for the biggest ones in rules.local.toml:"), BODY), Spacer(1, 3),
            _table(["Merchant", "Total", "Payments"], [[r.merchant, eur(r.total), r.count] for r in a.uncategorised],
                   [CONTENT_W - 6 * cm, 3 * cm, 3 * cm], {1, 2})]))
    else:
        s.append(Paragraph("Every spending transaction matched a category rule.", SUB))

    doc.build(s)
    return out_path
