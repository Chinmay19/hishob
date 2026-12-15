"""Matplotlib charts rendered to in-memory PNGs (nothing is written to disk, nothing leaves the machine)."""
from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

from .analysis import Analysis  # noqa: E402

# Validated categorical order (dataviz reference palette, light surface). Slot order is fixed.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
OTHER = "#9c9c9c"
INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 8, "text.color": INK,
    "axes.edgecolor": GRID, "axes.labelcolor": MUTED, "xtick.color": MUTED, "ytick.color": MUTED,
    "axes.spines.top": False, "axes.spines.right": False, "axes.facecolor": "white",
    "figure.facecolor": "white", "legend.frameon": False,
})

_EUR = FuncFormatter(lambda x, _: f"€{x:,.0f}")


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=200, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def _style(ax, axis="y"):
    ax.grid(axis=axis, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.tick_params(length=0)


def monthly_flow(a: Analysis) -> bytes:
    fig, ax = plt.subplots(figsize=(6.8, 2.7))
    n = len(a.months)
    w = 0.26
    x = range(n)
    series = [("Income", [float(m.income) for m in a.months], SERIES[0]),
              ("Spending", [float(m.spending) for m in a.months], SERIES[1]),
              ("Invested", [float(m.invested) for m in a.months], SERIES[2])]
    for i, (label, vals, color) in enumerate(series):
        bars = ax.bar([p + (i - 1) * (w + 0.02) for p in x], vals, w, label=label, color=color,
                      edgecolor="white", linewidth=1)
        for bar, m in zip(bars, a.months):
            if m.partial:
                bar.set_alpha(0.45)
        if label == "Spending":   # selective direct labels: spending only
            for bar, v in zip(bars, vals):
                if v > 0:
                    ax.text(bar.get_x() + bar.get_width() / 2, v, f"€{v:,.0f}", ha="center", va="bottom",
                            fontsize=6.5, color=INK,
                            bbox=dict(boxstyle="round,pad=0.1", fc="white", ec="none", alpha=0.85))
    ax.set_xticks(list(x), [m.short for m in a.months])
    ax.yaxis.set_major_formatter(_EUR)
    _style(ax)
    ax.legend(handles=[Patch(color=c, label=name) for name, _, c in series], ncol=3, loc="upper left", bbox_to_anchor=(0, 1.16))
    return _png(fig)


def category_bars(a: Analysis, top: int = 12) -> bytes:
    data = a.spend_by_category[:top]
    fig, ax = plt.subplots(figsize=(6.8, 0.28 * len(data) + 0.6))
    names = [c for c, _ in data][::-1]
    vals = [float(v) for _, v in data][::-1]
    bars = ax.barh(names, vals, color=SERIES[0], height=0.62)
    total = float(a.spending) if a.spending > 0 else (sum(v for v in vals if v > 0) or 1)   # refunds can net spending to 0
    for b, v in zip(bars, vals):
        ax.text(v, b.get_y() + b.get_height() / 2, f"  €{v:,.0f}  ({v / total:.0%})", va="center", fontsize=7)
    ax.xaxis.set_major_formatter(_EUR)
    ax.set_xlim(0, max([*vals, 0.0]) * 1.22 or 1)      # no spending in range: an empty chart, not a crash
    _style(ax, "x")
    return _png(fig)


def category_stack(a: Analysis, top: int = 6) -> bytes:
    cats = [c for c, _ in a.spend_by_category[:top]]
    keys = [m.month for m in a.months]
    fig, ax = plt.subplots(figsize=(6.8, 2.8))
    bottom = [0.0] * len(keys)
    layers = [(c, [float(a.category_by_month.get(c, {}).get(k, 0)) for k in keys], SERIES[i]) for i, c in enumerate(cats)]
    other = [float(m.spending) - sum(vals[i] for _, vals, _ in layers) for i, m in enumerate(a.months)]
    layers.append(("Other", [max(v, 0.0) for v in other], OTHER))
    for name, vals, color in layers:
        bars = ax.bar([m.short for m in a.months], vals, bottom=bottom, label=name, color=color,
                      edgecolor="white", linewidth=1, width=0.62)
        for bar, m in zip(bars, a.months):
            if m.partial:
                bar.set_alpha(0.45)
        bottom = [b + v for b, v in zip(bottom, vals)]
    ax.yaxis.set_major_formatter(_EUR)
    _style(ax)
    ax.legend(handles=[Patch(color=c, label=n) for n, _, c in layers], ncol=4, loc="upper left",
              bbox_to_anchor=(0, 1.22), fontsize=7)
    return _png(fig)


def weekday_bars(a: Analysis) -> bytes:
    fig, ax = plt.subplots(figsize=(3.3, 2.2))
    names = [d for d, _, _ in a.weekday]
    vals = [float(v) for _, v, _ in a.weekday]
    bars = ax.bar(names, vals, color=SERIES[0], width=0.62)
    for b, v in zip(bars, vals):
        ax.text(b.get_x() + b.get_width() / 2, v, f"€{v:,.0f}", ha="center", va="bottom", fontsize=6.5)
    ax.yaxis.set_major_formatter(_EUR)
    ax.set_ylim(0, max(vals) * 1.15 if vals else 1)
    _style(ax)
    return _png(fig)
