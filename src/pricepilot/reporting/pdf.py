"""Two-page executive report as a PDF. Every number and sentence is computed from the store."""

from __future__ import annotations

import io
from pathlib import Path

import pandas as pd
from reportlab.graphics.shapes import Circle, Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    Flowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from pricepilot.ai.offline import WEEKLY_CALLS, weekly_report
from pricepilot.ai.tools import call_tool
from pricepilot.analytics.metrics import overview, recommendation_totals
from pricepilot.optimization.explanations import signed_dollars
from pricepilot.services.store import Store, data_origin, latest_run, require_run

NAVY = colors.HexColor("#14284b")
TEAL = colors.HexColor("#177f73")
BLUE = colors.HexColor("#2f5fa7")
SLATE = colors.HexColor("#52627a")
LIGHT = colors.HexColor("#eef2f6")
RULE = colors.HexColor("#c9d2dc")

WIDTH = letter[0] - 1.2 * inch
BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=9.2, leading=12.6, textColor=NAVY)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=7.8, leading=10.2, textColor=SLATE)
HEADING = ParagraphStyle(
    "heading", parent=BODY, fontName="Helvetica-Bold", fontSize=11.5, leading=14,
    spaceBefore=9, spaceAfter=3,
)  # fmt: skip
CELL = ParagraphStyle("cell", parent=BODY, fontSize=8, leading=9.6)
HIGHER_PRICES = "Cost-plus and 5% higher"
FOOTERS = {
    "synthetic": "All data is synthetic. The company, products and competitors are fictional.",
    "business": "Confidential company data. Projections are model estimates, not results.",
}


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _frame(canvas: Canvas, document: SimpleDocTemplate) -> None:
    """Header band and footer on every page."""
    width, height = letter
    canvas.saveState()
    canvas.setFillColor(NAVY)
    canvas.rect(0, height - 0.72 * inch, width, 0.72 * inch, stroke=0, fill=1)
    canvas.setFillColor(colors.white)
    canvas.setFont("Helvetica-Bold", 15)
    canvas.drawString(0.6 * inch, height - 0.46 * inch, "PricePilot Executive Pricing Report")
    canvas.setFont("Helvetica", 9)
    canvas.drawRightString(width - 0.6 * inch, height - 0.45 * inch, document.subtitle)
    canvas.setFillColor(SLATE)
    canvas.setFont("Helvetica", 7.5)
    canvas.drawString(0.6 * inch, 0.36 * inch, document.footer)
    canvas.drawRightString(
        width - 0.6 * inch, 0.36 * inch, f"Page {document.page} of {document.total}"
    )
    canvas.restoreState()


def _kpi_strip(store: Store) -> Table:
    metrics = overview(store)["metrics"]
    totals = recommendation_totals(store.load("recommendations"))

    def change(name: str) -> str:
        value = metrics[name]["vs_prior_year"]
        if metrics[name]["comparison_unit"] == "points":
            return f"{100 * value:+.1f} pts on last year"
        return f"{value:+.1%} on last year"

    cards = [
        ("Revenue", f"${metrics['revenue']['value']:,.0f}", change("revenue")),
        ("Contribution", f"${metrics['contribution']['value']:,.0f}", change("contribution")),
        ("Gross margin", f"{metrics['gross_margin_pct']['value']:.1%}", change("gross_margin_pct")),
        ("Units", f"{metrics['units']['value']:,.0f}", change("units")),
        ("Projected gain", signed_dollars(totals["profit_impact"]), "next 4 weeks, if approved"),
    ]
    label = ParagraphStyle("label", parent=SMALL, alignment=1)
    value = ParagraphStyle(
        "value", parent=BODY, fontName="Helvetica-Bold", fontSize=13.5, leading=17, alignment=1
    )
    cells = [[Paragraph(name, label), Paragraph(v, value), Paragraph(c, label)]
             for name, v, c in cards]  # fmt: skip
    table = Table([cells], colWidths=[WIDTH / 5] * 5)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), LIGHT),
                ("INNERGRID", (0, 0), (-1, -1), 3, colors.white),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return table


def _table(rows: list[list[str]], widths: list[float], left_columns: int = 1) -> Table:
    header = ParagraphStyle(
        "header", parent=CELL, fontName="Helvetica-Bold", textColor=colors.white
    )
    right = ParagraphStyle("right", parent=CELL, alignment=2)
    header_right = ParagraphStyle("header_right", parent=header, alignment=2)
    body = [
        [
            Paragraph(
                _escape(value),
                (header if r == 0 else CELL)
                if c < left_columns
                else (header_right if r == 0 else right),
            )
            for c, value in enumerate(row)
        ]
        for r, row in enumerate(rows)
    ]
    table = Table(body, colWidths=[w * WIDTH for w in widths], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("LINEBELOW", (0, 1), (-1, -1), 0.4, RULE),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 2.6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.2),
            ]
        )
    )
    return table


def _trend_chart(weekly: pd.DataFrame, height: float = 108) -> Drawing:
    """Revenue and gross profit, four-week averages, labeled at the line ends."""
    drawing = Drawing(WIDTH, height)
    left, right, bottom, top = 34, WIDTH - 74, 14, height - 8
    limit = weekly["revenue_4w_avg"].max() * 1.05
    step = 200_000 if limit > 400_000 else 50_000 if limit > 100_000 else 20_000

    def y(value: float) -> float:
        return bottom + (top - bottom) * value / limit

    for level in range(0, int(limit) + 1, step):
        drawing.add(Line(left, y(level), right, y(level), strokeColor=RULE, strokeWidth=0.4))
        drawing.add(
            String(left - 4, y(level) - 2.5, f"${level / 1000:,.0f}K", fontSize=7,
                   fillColor=SLATE, textAnchor="end")
        )  # fmt: skip
    n = len(weekly)
    xs = [left + (right - left) * i / (n - 1) for i in range(n)]
    for i in range(0, n, 13):
        label = f"{pd.Timestamp(weekly['week_start'].iloc[i]):%b %Y}"
        drawing.add(String(xs[i], 3, label, fontSize=7, fillColor=SLATE))
    for column, name, color in (
        ("revenue_4w_avg", "Revenue", BLUE),
        ("gross_profit_4w_avg", "Gross profit", TEAL),
    ):
        ys = [y(v) for v in weekly[column]]
        for i in range(1, n):
            drawing.add(
                Line(xs[i - 1], ys[i - 1], xs[i], ys[i], strokeColor=color, strokeWidth=1.6,
                     strokeLineCap=1)
            )  # fmt: skip
        drawing.add(Rect(right + 5, ys[-1] - 1, 7, 2, fillColor=color, strokeColor=None))
        drawing.add(String(right + 15, ys[-1] - 2.6, name, fontSize=8, fillColor=NAVY))
    return drawing


def _strategy_chart(rows: pd.DataFrame, height: float = 118) -> Drawing:
    """Contribution change per strategy with 95% intervals."""
    drawing = Drawing(WIDTH, height)
    left, right = 118, WIDTH - 60
    low = min(rows["ci_low"].min(), 0) * 1.05
    high = max(rows["ci_high"].max(), 0) * 1.15

    def x(value: float) -> float:
        return left + (right - left) * (value - low) / (high - low)

    drawing.add(Line(x(0), 4, x(0), height - 4, strokeColor=NAVY, strokeWidth=0.8))
    gap = (height - 10) / len(rows)
    for i, row in enumerate(rows.itertuples()):
        y = height - 5 - gap * (i + 0.5)
        color = (
            TEAL
            if row.strategy == "PricePilot"
            else SLATE
            if row.strategy == "Perfect information"
            else BLUE
        )
        drawing.add(Line(left, y, right, y, strokeColor=LIGHT, strokeWidth=0.6))
        drawing.add(Line(x(row.ci_low), y, x(row.ci_high), y, strokeColor=color, strokeWidth=1.6))
        drawing.add(
            Circle(x(row.contribution_change_pct), y, 3.2, fillColor=color, strokeColor=None)
        )
        drawing.add(
            String(left - 8, y - 2.8, row.strategy, fontSize=8.4, fillColor=NAVY, textAnchor="end")
        )
        drawing.add(
            String(right + 8, y - 2.8, f"{row.contribution_change_pct:+.1%}", fontSize=8.4,
                   fillColor=NAVY)
        )  # fmt: skip
    return drawing


def _recommendation_rows(store: Store, count: int = 6) -> list[list[str]]:
    frame = store.load("recommendations")
    frame = frame[frame["action"].isin(["increase", "decrease"])]
    rows = [["Product", "Now", "Proposed", "Change", "4-week gain", "90% range", "Risk"]]
    for r in frame.nlargest(count, "profit_impact").itertuples():
        rows.append(
            [
                f"{r.product_name} ({r.sku})",
                f"${r.current_price:,.2f}",
                f"${r.recommended_price:,.2f}",
                f"{r.price_change_pct:+.1%}",
                signed_dollars(r.profit_impact),
                f"{signed_dollars(r.profit_impact_low)} to {signed_dollars(r.profit_impact_high)}",
                r.risk.title(),
            ]
        )
    return rows


def _simulation(store: Store) -> list[Flowable]:
    run = latest_run(store, "simulation")
    if data_origin(store) == "business":
        text = (
            "What each strategy would have earned cannot be known from past sales alone, so no "
            "gain is claimed here. Compare approved products with similar unchanged ones first."
        )
        return [Paragraph(text, BODY)]
    if run is None:
        text = "The strategy simulation has not been run. Use `pricepilot evaluate`."
        return [Paragraph(text, BODY)]
    summary = pd.DataFrame(run["metrics"]["strategy_summary"])
    baseline = summary[
        (summary["scenario"] == "Baseline") & (summary["strategy"] != "Existing pricing")
    ].sort_values("contribution_change_pct", ascending=False)
    own = summary[summary["strategy"] == "PricePilot"].set_index("scenario")
    base = own.loc["Baseline"]
    weakest = own["contribution_change_pct"].idxmin()
    text = (
        f"Over 24 simulated weeks and {int(base['seeds'])} random demand paths, PricePilot changed "
        f"contribution by <b>{base['contribution_change_pct']:+.1%}</b> against existing pricing "
        f"(95% interval {base['ci_low']:+.1%} to {base['ci_high']:+.1%}), with units "
        f"{base['units_change_pct']:+.1%}. Its weakest test was "
        f"'{_escape(weakest.lower())}' at {own.loc[weakest, 'contribution_change_pct']:+.1%}. "
        "Perfect information is the same engine given the true demand model."
    )
    simple = summary[
        ~summary["strategy"].isin(
            ["Existing pricing", "Perfect information", "PricePilot", HIGHER_PRICES]
        )
    ]
    rivals = simple.loc[simple.groupby("scenario")["contribution_change_pct"].idxmax()]
    rivals = rivals.set_index("scenario")
    ahead = rivals["contribution_change_pct"] - own["contribution_change_pct"]
    lost = (ahead > 0).sum()
    higher = summary[summary["strategy"] == HIGHER_PRICES]["units_change_pct"]
    if len(higher):
        text += (
            f" '{HIGHER_PRICES}' earns the most almost everywhere but gives up "
            f"{-higher.max():.0%} to {-higher.min():.0%} of units, and simulated customers never "
            "leave for good. The table leaves it out."
        )
    text += f" Another simpler strategy earned more in {lost} of {len(own)} conditions."
    names = [
        "Competitor prices -10%",
        "Supplier costs +15%",
        "Demand -20%",
        "Supply disruption",
        "Elasticities overstated 30%",
        "No volume floor",
    ]
    names += [scenario for scenario in own.index if scenario not in names]
    rows = [
        [
            "PricePilot by condition",
            "Contribution",
            "95% interval",
            "Units",
            "Best simpler strategy",
        ]
    ]
    for name in [n for n in names if n in own.index]:
        r, rival = own.loc[name], rivals.loc[name]
        rows.append(
            [
                name,
                f"{r['contribution_change_pct']:+.1%}",
                f"{r['ci_low']:+.1%} to {r['ci_high']:+.1%}",
                f"{r['units_change_pct']:+.1%}",
                f"{rival['strategy']} {rival['contribution_change_pct']:+.1%}",
            ]
        )
    return [
        Paragraph(text, BODY),
        Spacer(1, 4),
        _strategy_chart(baseline),
        Spacer(1, 4),
        _table(rows, [0.33, 0.14, 0.17, 0.1, 0.26]),
    ]


def _evidence(store: Store) -> str:
    forecast, elasticity = require_run(store, "forecast"), require_run(store, "elasticity")
    chosen = next(m for m in forecast["metrics"]["comparison"] if m["selected"])
    naive = next(m for m in forecast["metrics"]["comparison"] if m["model"] == "Seasonal naive")
    preferred = elasticity["metrics"]["specifications"][-1]
    reliability = elasticity["metrics"]["reliability"]
    return (
        f"<b>Forecast.</b> {chosen['model']} missed held-out four-week product demand by "
        f"{chosen['test_wape_4w']:.1%} on a weighted basis, against "
        f"{naive['test_wape_4w']:.1%} for a seasonal naive forecast. "
        f"<b>Price response.</b> The average elasticity is "
        f"{preferred['elasticity']:.2f} (95% interval {preferred['ci_low']:.2f} to "
        f"{preferred['ci_high']:.2f}), estimated from supplier cost changes "
        f"and resampled by supplier. "
        f"{reliability.get('low', 0)} products have too little evidence of their own, so their "
        "prices change only to pass on a supplier increase or after a manual review."
    )


def _bullets(items: list[str]) -> list[Paragraph]:
    style = ParagraphStyle("bullet", parent=BODY, leftIndent=10, bulletIndent=0, spaceAfter=1.5)
    return [Paragraph(_escape(item), style, bulletText="\u2022") for item in items]


def build_executive_report(store: Store) -> bytes:
    """Render the report and return the PDF bytes."""
    pages = _render(store, total=0)[1]  # a first pass counts the pages
    return _render(store, total=pages)[0]


def _render(store: Store, total: int) -> tuple[bytes, int]:
    results = {name: call_tool(store, name, {}) for name in WEEKLY_CALLS}
    text = weekly_report(results)
    week = pd.Timestamp(store.load("business_date")["last_week"].iloc[0])
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.88 * inch,
        bottomMargin=0.6 * inch,
        title="PricePilot Executive Pricing Report",
        author="PricePilot",
    )
    document.total = total
    document.footer = FOOTERS[data_origin(store)]
    document.subtitle = f"Data through week of {week:%B %d, %Y}"
    story: list[Flowable] = [
        _kpi_strip(store),
        Paragraph("Performance", HEADING),
        Paragraph(_escape(f"{text.headline} {text.performance}"), BODY),
        Spacer(1, 6),
        _trend_chart(store.load("weekly_kpis")),
        Paragraph("Weekly values, four-week moving average.", SMALL),
        Paragraph("Margin drivers", HEADING),
        Paragraph(_escape(text.margin_drivers), BODY),
        Paragraph("Competitors", HEADING),
        Paragraph(_escape(text.competitor_activity), BODY),
        Paragraph("Price recommendations", HEADING),
        Paragraph(_escape(text.recommendations), BODY),
        Spacer(1, 5),
        _table(_recommendation_rows(store), [0.33, 0.09, 0.1, 0.09, 0.14, 0.17, 0.08]),
        Paragraph("Evidence behind the recommendations", HEADING),
        Paragraph(_evidence(store), BODY),
        PageBreak(),
        Paragraph("How the approach performs in simulation", HEADING),
        *_simulation(store),
        Paragraph("Risks", HEADING),
        *_bullets(text.risks),
        Paragraph("Decisions needed", HEADING),
        *_bullets(text.decisions_needed),
        Paragraph("Method and limits", HEADING),
        Paragraph(
            "Recommendations maximize expected contribution less a penalty for uncertainty. Moves "
            "are capped at 10%, prices stay near last year's range unless cost has risen, and "
            "total volume stays within 3% of what usual margins would sell. Nothing changes until "
            "a person approves it. The simulator and the models share a similar demand shape. That "
            "favors the models.",
            BODY,
        ),
    ]
    document.build(story, onFirstPage=_frame, onLaterPages=_frame)
    return buffer.getvalue(), document.page


def write_executive_report(store: Store, path: Path) -> Path:
    """Build the report and save it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_executive_report(store))
    return path
