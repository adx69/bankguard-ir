"""Chart geometry for server-rendered SVG. No script, no external assets; every chart also has a table view.

Marks follow one spec: bars at most 24 px thick with a 4 px rounded data end and a square baseline, a 2 px gap
between touching bars, hairline grid, dashed reference lines that carry their name and number. Colour is two
fixed categorical slots (classes s1 and s2), used in that order and never cycled.
"""

import math
from dataclasses import dataclass, field

FONT_W = 6.6  # average glyph width at 11-12 px, for measuring labels before placing them


def fmt(v: float | None, digits: int = 0) -> str:
    if v is None:
        return "unavailable"
    if digits == 0:
        v = round(v)
        return f"{v / 1000:.0f}K" if abs(v) >= 10_000 else f"{v:,.0f}"
    return f"{v:.{digits}f}"


def nice(top: float, steps: int = 4) -> tuple[float, float]:
    """A clean axis maximum and step: 1, 2 or 5 times a power of ten."""
    if top <= 0:
        return 1.0, 0.25 if steps else 1.0
    raw = top / steps
    mag = 10 ** math.floor(math.log10(raw))
    step = next(s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw)
    return math.ceil(top / step - 1e-9) * step, step


def col_path(x: float, y: float, w: float, h: float, r: float = 4) -> str:
    r = min(r, h, w / 2)
    b = y + h
    return f"M{x:.1f},{b:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}H{x + w - r:.1f}Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f}V{b:.1f}Z"


def bar_path(x: float, y: float, w: float, h: float, r: float = 4) -> str:
    r = min(r, w, h / 2)
    return f"M{x:.1f},{y:.1f}H{x + w - r:.1f}Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f}V{y + h - r:.1f}Q{x + w:.1f},{y + h:.1f} {x + w - r:.1f},{y + h:.1f}H{x:.1f}Z"


@dataclass
class Mark:
    path: str
    cls: str
    title: str
    hit: tuple[float, float, float, float]  # x, y, w, h: larger than the mark


@dataclass
class Text:
    x: float
    y: float
    text: str
    anchor: str = "middle"


@dataclass
class Rule:
    x1: float
    y1: float
    x2: float
    y2: float
    label: Text | None = None


@dataclass
class Chart:
    width: int
    height: int
    marks: list[Mark] = field(default_factory=list)
    grid: list[Rule] = field(default_factory=list)
    ticks: list[Text] = field(default_factory=list)
    xlabels: list[Text] = field(default_factory=list)
    values: list[Text] = field(default_factory=list)
    names: list[Text] = field(default_factory=list)
    refs: list[Rule] = field(default_factory=list)
    base: Rule | None = None
    series: list[tuple[str, str]] = field(default_factory=list)  # name, class
    columns: list[str] = field(default_factory=list)  # table view
    rows: list[list[str]] = field(default_factory=list)


def rect_path(x: float, y: float, w: float, h: float) -> str:
    return f"M{x:.1f},{y + h:.1f}V{y:.1f}H{x + w:.1f}V{y + h:.1f}Z"


def columns(categories: list[str], series: list[tuple[str, list[float]]], *, digits: int = 0, unit: str = "",
            width: int = 680, height: int = 220, refs: list[tuple[float, str]] | None = None,
            stacked: bool = False) -> Chart:
    """Vertical columns, one or two series per category, side by side or stacked.
    refs: (position in category units, label)."""
    left, right, top, bottom = 44, 12, 22, 34
    pw, ph = width - left - right, height - top - bottom
    n, k = len(categories), len(series)
    totals = [sum(vals[i] for _, vals in series) for i in range(n)]
    peak = max(totals if stacked else [v for _, vals in series for v in vals], default=0)
    ymax, step = nice(peak)
    band = pw / max(n, 1)
    bar = min(24.0, band * 0.7) if stacked else min(24.0, (band * 0.7 - 2 * (k - 1)) / k)
    c = Chart(width, height, series=[(name, f"s{i + 1}") for i, (name, _) in enumerate(series)])
    y_of = lambda v: top + ph - (v / ymax) * ph  # noqa: E731
    t = 0.0
    while t <= ymax + 1e-9:
        c.grid.append(Rule(left, y_of(t), width - right, y_of(t)))
        c.ticks.append(Text(left - 6, y_of(t) + 4, fmt(t, digits if step < 1 else 0), "end"))
        t += step
    c.base = Rule(left, top + ph, width - right, top + ph)
    every = max(1, math.ceil(n * 7 * FONT_W / pw / 1.1)) if n else 1
    for i, cat in enumerate(categories):
        if stacked:  # bottom up, a 2 px surface gap between segments, the data end rounded on the top one only
            x, cum = left + band * (i + 0.5) - bar / 2, 0.0
            parts = [(j, name, vals[i]) for j, (name, vals) in enumerate(series) if vals[i] > 0]
            for p, (j, name, v) in enumerate(parts):
                low = y_of(cum) - (2 if p else 0)
                cum += v
                high = y_of(cum)
                if low - high > 0:
                    path = col_path(x, high, bar, low - high) if p == len(parts) - 1 else rect_path(x, high, bar, low - high)
                    title = f"{fmt(v, digits)}{unit} · {name} · {cat} (total {fmt(totals[i], digits)}{unit})"
                    c.marks.append(Mark(path, f"s{j + 1}", title, (left + band * i, top, band, ph)))
            if i % every == 0 or i == n - 1:
                c.xlabels.append(Text(left + band * (i + 0.5), height - bottom + 16, cat))
            continue
        group_w = k * bar + 2 * (k - 1)
        x0 = left + band * i + (band - group_w) / 2
        for j, (name, vals) in enumerate(series):
            v = vals[i]
            h = (v / ymax) * ph
            x = x0 + j * (bar + 2)
            title = f"{fmt(v, digits)}{unit} · {name} · {cat}" if k > 1 else f"{fmt(v, digits)}{unit} · {cat}"
            if h > 0:
                c.marks.append(Mark(col_path(x, top + ph - h, bar, h), f"s{j + 1}", title,
                                    (left + band * i, top, band, ph)))
        if i % every == 0 or i == n - 1:
            c.xlabels.append(Text(left + band * (i + 0.5), height - bottom + 16, cat))
    if k == 1 and n and peak > 0:  # label the peak only
        i = max(range(n), key=lambda i: series[0][1][i])
        c.values.append(Text(left + band * (i + 0.5), y_of(series[0][1][i]) - 6, fmt(series[0][1][i], digits) + unit))
    for pos, label in refs or []:
        x = left + band * pos
        c.refs.append(Rule(x, top - 4, x, top + ph, Text(x + 4, top + 6, label, "start")))
    c.columns = ["Category", *[name for name, _ in series], *(["Total"] if stacked else [])]
    c.rows = [[cat, *[fmt(vals[i], digits) + unit for _, vals in series], *([fmt(totals[i], digits) + unit] if stacked else [])]
              for i, cat in enumerate(categories)]
    return c


def bars(rows: list[tuple[str, float]], *, digits: int = 0, unit: str = "", width: int = 680,
         refs: list[tuple[float, str]] | None = None, value_head: str = "Value") -> Chart:
    """Horizontal bars, one series. The name sits above each bar, so long names never collide."""
    left, right, top, row_h, thick = 8, 64, 26 if refs else 8, 40, 14
    pw = width - left - right
    peak = max([v for _, v in rows] + [v for v, _ in refs or []], default=0)
    xmax, step = nice(peak)
    height = top + row_h * len(rows) + 8
    c = Chart(width, height, series=[("value", "s1")])
    x_of = lambda v: left + (v / xmax) * pw  # noqa: E731
    for i, (name, v) in enumerate(rows):
        y = top + row_h * i
        c.names.append(Text(left, y + 13, name, "start"))
        w = (v / xmax) * pw if v else 0
        if w > 0:
            c.marks.append(Mark(bar_path(left, y + 19, w, thick), "s1", f"{fmt(v, digits)}{unit} · {name}",
                                (left, y, pw, row_h)))
        c.values.append(Text(left + w + 6, y + 30, fmt(v, digits) + unit, "start"))
    c.base = Rule(left, top - 2, left, height - 8)
    for v, label in refs or []:
        x = x_of(v)
        c.refs.append(Rule(x, top - 6, x, height - 8, Text(x, top - 10, f"{label} {fmt(v, 2)}", "middle")))
    c.columns = ["Name", value_head]
    c.rows = [[name, fmt(v, digits) + unit] for name, v in rows]
    return c
