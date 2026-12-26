"""Excel workbook for the pricing meeting: decisions, evidence and live formulas.

Everything a reviewer might want to trace is a formula, so changing a decision or an assumption
updates the totals. Text from files or feeds is written as text and can never run as a formula.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from typing import Any

import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.worksheet.worksheet import Worksheet

from pricepilot.analytics.metrics import EVIDENCE_NOTE
from pricepilot.onboarding.checks import safe_text
from pricepilot.optimization import PricingPolicy
from pricepilot.services.store import Store, latest_run, require_run

NAVY, INPUT = "1F3A5F", "FFF6D6"
GOOD, BAD, WAIT = "DDF2E3", "F9DEDC", "FCEFCF"
MONEY, WHOLE, PERCENT, NUMBER = "$#,##0.00", "$#,##0", "0.0%", "#,##0"
RECS = "Recommendations"

# Column title, source column or formula, format, width. ``{r}`` is the row number and names in
# braces are the letters of other columns.
_COLUMNS: list[tuple[str, str, str | None, int]] = [
    ("SKU", "sku", None, 12),
    ("Product", "product_name", None, 38),
    ("Category", "category_name", None, 20),
    ("Action", "action", None, 14),
    ("Current price", "current_price", MONEY, 12),
    ("Recommended price", "recommended_price", MONEY, 14),
    ("Change $", "={Recommended price}{r}-{Current price}{r}", MONEY, 10),
    ("Change %", "={Recommended price}{r}/{Current price}{r}-1", PERCENT, 10),
    ("Decision", "decision", None, 11),
    ("Other price", "other_price", MONEY, 11),
    ("Final price", "=IF({Decision}{r}=\"Approve\",IF({Other price}{r}=\"\","
     "{Recommended price}{r},{Other price}{r}),{Current price}{r})", MONEY, 11),
    ("Reviewer", "reviewer", None, 14),
    ("Note", "note", None, 24),
    ("Margin now", "={Contribution now}{r}/({Units now}{r}*{Current price}{r}*{Net/list}{r})",
     PERCENT, 11),
    ("Margin after", "={Contribution after}{r}/({Units after}{r}*{Recommended price}{r}"
     "*{Net/list}{r})", PERCENT, 11),
    ("Units now", "current_demand", "#,##0.0", 10),
    ("Units after", "projected_demand", "#,##0.0", 10),
    ("Revenue change", "=({Units after}{r}*{Recommended price}{r}-{Units now}{r}"
     "*{Current price}{r})*{Net/list}{r}", WHOLE, 12),
    ("Contribution now", "={Units now}{r}*({Current price}{r}*{Net/list}{r}*(1-{Returns}{r}"
     "-{Fees}{r})-{Unit cost}{r}*(1-{Returns}{r})-{Handling}{r}*(1+{Returns}{r}))", WHOLE, 14),
    ("Contribution after", "={Units after}{r}*({Recommended price}{r}*{Net/list}{r}*(1-{Returns}{r}"
     "-{Fees}{r})-{Unit cost}{r}*(1-{Returns}{r})-{Handling}{r}*(1+{Returns}{r}))"
     "-IF({Recommended price}{r}={Current price}{r},0,Assumptions!$B$5)", WHOLE, 14),
    ("Contribution change", "={Contribution after}{r}-{Contribution now}{r}", WHOLE, 14),
    ("Low (5%)", "profit_impact_low", WHOLE, 10),
    ("High (95%)", "profit_impact_high", WHOLE, 10),
    ("Chance of gain", "probability_of_gain", "0%", 10),
    ("Risk", "risk", None, 9),
    ("Confidence", "confidence", None, 11),
    ("Elasticity", "elasticity", "0.00", 10),
    ("Break-even elasticity", "breakeven_elasticity", "0.00", 12),
    ("Competitor average", "competitor_avg_price", MONEY, 12),
    ("Limits reached", "limits", None, 24),
    ("Why", "rationale", None, 70),
    ("When it fails", "failure_conditions", None, 50),
    ("Unit cost", "unit_cost", MONEY, 10),
    ("Handling", "variable_cost", MONEY, 10),
    ("Net/list", "price_realization", "0.000", 9),
    ("Returns", "return_rate", PERCENT, 9),
    ("Fees", "fee_rate", PERCENT, 9),
]  # fmt: skip
_LETTER = {title: get_column_letter(i) for i, (title, *_) in enumerate(_COLUMNS, start=1)}
_ACTIONS = {
    "increase": "Increase",
    "decrease": "Decrease",
    "maintain": "Keep",
    "manual_review": "Manual review",
}
_DECISIONS = {"approved": "Approve", "rejected": "Reject"}


def pricing_workbook(store: Store) -> bytes:
    """Build the workbook from the latest recommendations."""
    frame = _recommendations(store)
    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    last = _write_recommendations(book.create_sheet(RECS), frame)
    _assumptions(book.create_sheet("Assumptions"), store)
    _what_if(book.create_sheet("What if"), last)
    _write_summary(summary, frame, last, store)
    pages: list[tuple[str, str, Callable[[pd.DataFrame], pd.DataFrame]]] = [
        ("Profitability", "contribution_waterfall", _titled),
        ("Competitors", "competitor_price_index", _titled),
        ("Forecasts", "forecast_next", lambda f: _forecast(f, store)),
        ("Scenarios", "model_runs", lambda f: _simulated(store)),
        ("Data quality", "data_quality", _titled),
        ("Approval history", "recommendation_history", _titled),
    ]
    for title, dataset, shape in pages:
        _write_table(book.create_sheet(title), title, shape(store.load(dataset)))
    _profit_chart(book["Profitability"])
    book.move_sheet("Assumptions", offset=len(book.sheetnames))
    book.calculation.fullCalcOnLoad = True
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def approved_price_list(store: Store) -> pd.DataFrame:
    """Approved prices only, in a layout that other systems can import."""
    frame = store.load("recommendations")
    approved = frame[frame["status"] == "approved"]
    return pd.DataFrame(
        {
            "sku": approved["sku"].map(safe_text),
            "old_price": approved["current_price"],
            "new_price": approved["approved_price"],
            "effective_date": approved["effective_date"],
            "recommendation_id": approved["recommendation_id"],
        }
    ).reset_index(drop=True)


def _recommendations(store: Store) -> pd.DataFrame:
    rates = store.load("product_snapshot")[["product_id", "return_rate", "fee_rate"]]
    frame = store.load("recommendations").merge(rates, on="product_id", how="left")
    return frame.assign(
        action=frame["action"].map(_ACTIONS),
        limits=frame["binding_constraints"].map(", ".join),
        decision=frame["status"].map(_DECISIONS),
        other_price=frame["approved_price"].where(
            frame["approved_price"] != frame["recommended_price"]
        ),
        reviewer=None,
        note=None,
    )


def _heading(sheet: Worksheet, title: str, note: str) -> None:
    sheet["A1"], sheet["A2"] = title, note
    sheet["A1"].font = Font(size=16, bold=True, color=NAVY)
    sheet["A2"].font = Font(italic=True, color="5B6776")
    sheet.sheet_view.showGridLines = False


def _head_row(sheet: Worksheet, row: int, titles: list[str]) -> None:
    for column, title in enumerate(titles, start=1):
        cell = sheet.cell(row, column, title)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(wrap_text=True, vertical="center")


def _value(value: Any) -> Any:
    """A cell value: no NaN, no NumPy types and no text that Excel would run."""
    if value is None or value is pd.NaT or (isinstance(value, float) and value != value):
        return None
    if hasattr(value, "item"):
        return value.item()
    if isinstance(value, dict | list):
        return safe_text(str(value))
    if isinstance(value, pd.Timestamp):
        return value.tz_localize(None).to_pydatetime()
    if getattr(value, "tzinfo", None) is not None:
        return value.replace(tzinfo=None)
    return safe_text(value)


def _write_recommendations(sheet: Worksheet, frame: pd.DataFrame) -> int:
    """One row per product; returns the last row number."""
    _head_row(sheet, 1, [title for title, *_ in _COLUMNS])
    sheet.row_dimensions[1].height = 32
    for r, row in enumerate(frame.to_dict("records"), start=2):
        for c, (_, source, form, _) in enumerate(_COLUMNS, start=1):
            if source.startswith("="):
                content = source.replace("{r}", str(r))
                for title, letter in _LETTER.items():
                    content = content.replace(f"{{{title}}}", letter)
                cell = sheet.cell(r, c, content)
            else:
                cell = sheet.cell(r, c, _value(row[source]))
            if form:
                cell.number_format = form
    last = len(frame) + 1
    for c, (*_, width) in enumerate(_COLUMNS, start=1):
        sheet.column_dimensions[get_column_letter(c)].width = width
    sheet.freeze_panes = "C2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(_COLUMNS))}{last}"

    choice = DataValidation("list", formula1='"Approve,Reject,Discuss"', allow_blank=True)
    price = DataValidation("decimal", operator="greaterThan", formula1="0", allow_blank=True)
    price.error = "Enter a price above zero."
    for rule, title in ((choice, "Decision"), (price, "Other price")):
        sheet.add_data_validation(rule)
        rule.add(f"{_LETTER[title]}2:{_LETTER[title]}{last}")
    for title in ("Decision", "Other price", "Reviewer", "Note"):
        for r in range(2, last + 1):
            sheet[f"{_LETTER[title]}{r}"].fill = PatternFill("solid", fgColor=INPUT)

    def color(title: str, text: str, shade: str) -> None:
        area = f"{_LETTER[title]}2:{_LETTER[title]}{last}"
        rule = CellIsRule(operator="equal", formula=[f'"{text}"'], fill=_fill(shade))
        sheet.conditional_formatting.add(area, rule)

    for text, shade in (("Approve", GOOD), ("Reject", BAD), ("Discuss", WAIT)):
        color("Decision", text, shade)
    color("Action", "Manual review", WAIT)
    color("Risk", "high", BAD)
    # A price below the cost of serving the customer would lose money on every sale.
    final, cost, letters = _LETTER["Final price"], _LETTER["Unit cost"], _LETTER
    sheet.conditional_formatting.add(
        f"{final}2:{final}{last}",
        FormulaRule(
            formula=[f"{final}2*{letters['Net/list']}2<{cost}2+{letters['Handling']}2"],
            fill=_fill(BAD),
        ),
    )
    return last


def _fill(color: str) -> PatternFill:
    return PatternFill("solid", bgColor=color, fgColor=color)


def _column(title: str, last: int) -> str:
    letter = _LETTER[title]
    return f"{RECS}!${letter}$2:${letter}${last}"


def _write_summary(sheet: Worksheet, frame: pd.DataFrame, last: int, store: Store) -> None:
    as_of = store.load("business_date")["as_of_date"].iloc[0]
    company = store.load("business_settings").iloc[0]
    kind = "Simulated data" if company["origin"] == "synthetic" else "Company data"
    _heading(sheet, "Price recommendations", f"{kind}. Prices for the week of {as_of}.")
    action, change = _column("Action", last), _column("Contribution change", last)
    revenue, decision = _column("Revenue change", last), _column("Decision", last)
    _head_row(
        sheet, 4, ["Action", "Products", "Contribution, 4 weeks", "Revenue, 4 weeks", "Approved"]
    )
    for r, name in enumerate(_ACTIONS.values(), start=5):
        sheet.cell(r, 1, name)
        sheet.cell(r, 2, f"=COUNTIF({action},A{r})")
        sheet.cell(r, 3, f"=SUMIF({action},A{r},{change})")
        sheet.cell(r, 4, f"=SUMIF({action},A{r},{revenue})")
        sheet.cell(r, 5, f'=COUNTIFS({action},A{r},{decision},"Approve")')
    sheet["A9"], sheet["A10"] = "Proposed changes", "Approved so far"
    for column in "BCDE":
        sheet[f"{column}9"] = f"={column}5+{column}6"
    sheet["B10"] = "=SUM(E5:E8)"
    sheet["C10"] = f'=SUMIF({decision},"Approve",{change})'
    sheet["D10"] = f'=SUMIF({decision},"Approve",{revenue})'
    for r in (9, 10):
        for column in "ABCDE":
            sheet[f"{column}{r}"].font = Font(bold=True)
    for r in range(5, 11):
        for column, form in (("B", NUMBER), ("C", WHOLE), ("D", WHOLE), ("E", NUMBER)):
            sheet[f"{column}{r}"].number_format = form
    notes = [
        "Manual-review rows are indicative and are not part of the proposed total.",
        EVIDENCE_NOTE,
        "Totals use the recommended price. A different price from a reviewer is not re-forecast.",
        "Yellow cells are for input. Record final decisions in PricePilot as well: this file does "
        "not change any price.",
    ]
    for r, note in enumerate(notes, start=12):
        sheet.cell(r, 1, note).font = Font(color="5B6776")
    # Formulas in this file must give the engine's own total.
    moved = frame[frame["action"].isin(["Increase", "Decrease"])]
    sheet["A17"], sheet["B17"] = "Total stored by the engine", float(moved["profit_impact"].sum())
    sheet["A18"], sheet["B18"] = "Agrees with this file", '=IF(ABS(B17-C9)<5,"Yes","No")'
    sheet["B17"].number_format = WHOLE

    _head_row(sheet, 21, ["Category", "Products changed", "Contribution, 4 weeks"])
    names = sorted(frame["category_name"].dropna().unique())
    category = _column("Category", last)
    for r, name in enumerate(names, start=22):
        sheet.cell(r, 1, _value(name))
        sheet.cell(
            r, 2, f'=COUNTIFS({category},A{r},{action},"Increase")'
            f'+COUNTIFS({category},A{r},{action},"Decrease")',
        )  # fmt: skip
        gain = "+".join(
            f'SUMIFS({change},{category},A{r},{action},"{a}")' for a in ("Increase", "Decrease")
        )
        sheet.cell(r, 3, f"={gain}").number_format = WHOLE
    chart = BarChart()
    chart.type, chart.style, chart.legend = "bar", 10, None
    chart.title = "Projected contribution by category, 4 weeks"
    end = 21 + len(names)
    chart.add_data(Reference(sheet, min_col=3, min_row=22, max_row=end))
    chart.set_categories(Reference(sheet, min_col=1, min_row=22, max_row=end))
    chart.series[0].graphicalProperties.solidFill = NAVY
    chart.y_axis.numFmt, chart.y_axis.delete, chart.x_axis.delete = "$#,##0", False, False
    chart.x_axis.scaling.orientation = "maxMin"
    chart.height, chart.width = 9, 18
    sheet.add_chart(chart, "G4")
    for column, width in zip("ABCDE", (30, 18, 22, 18, 12), strict=True):
        sheet.column_dimensions[column].width = width


def _assumptions(sheet: Worksheet, store: Store) -> None:
    _heading(sheet, "Assumptions", "Limits and definitions behind every recommendation.")
    policy = PricingPolicy().model_dump(mode="json")
    descriptions = {n: f.description or "" for n, f in PricingPolicy.model_fields.items()}
    _head_row(sheet, 4, ["Setting", "Value", "Meaning"])
    # The cost of one price change comes first, because the formulas refer to this cell.
    order = ["repricing_cost", *(name for name in policy if name != "repricing_cost")]
    for r, name in enumerate(order, start=5):
        sheet.cell(r, 1, name.replace("_", " ").capitalize())
        sheet.cell(r, 2, _value(policy[name]) if policy[name] is not None else "off")
        sheet.cell(r, 3, descriptions[name])
    r = 6 + len(order)
    forecast, elasticity = require_run(store, "forecast"), require_run(store, "elasticity")
    facts = [
        ("Contribution", "", "Units x (net price x (1 - returns - fees) - unit cost x "
         "(1 - returns) - handling x (1 + returns)), less the cost of changing a price"),
        ("Forecast model", forecast["model_name"], f"Data through {forecast['trained_through']}"),
        ("Elasticity model", elasticity["model_name"],
         "Percent change in units for a 1% price change"),
        ("Demand after a change", "", "Units now x (new price / old price) ^ elasticity, limited "
         "by stock and averaged over the uncertainty of both estimates"),
    ]  # fmt: skip
    for offset, fact in enumerate(facts):
        for c, content in enumerate(fact, start=1):
            sheet.cell(r + offset, c, content)
    for column, width in zip("ABC", (34, 22, 110), strict=True):
        sheet.column_dimensions[column].width = width


def _what_if(sheet: Worksheet, last: int) -> None:
    """A small calculator over every product, with the same formula as the engine."""
    _heading(
        sheet, "What if", "Change the yellow cells. Every product is recalculated at once, without "
        "stock limits.",
    )  # fmt: skip
    _head_row(sheet, 4, ["Assumption", "Change"])
    for r, name in enumerate(
        ("All list prices", "Supplier costs", "Demand", "Price sensitivity"), start=5
    ):
        sheet.cell(r, 1, name)
        cell = sheet.cell(r, 2, 0.0)
        cell.number_format, cell.fill = "+0.0%;-0.0%;0.0%", PatternFill("solid", fgColor=INPUT)
    names = ("Units now", "Current price", "Net/list", "Returns", "Fees", "Unit cost", "Handling",
             "Elasticity")  # fmt: skip
    units, price, net, returns, fees, cost, handling, slope = (_column(n, last) for n in names)

    def total(p: str, c: str, d: str, e: str) -> str:
        sold = f"{units}*(1+{d})*(1+{p})^({slope}*(1+{e}))"
        each = (
            f"({price}*(1+{p})*{net}*(1-{returns}-{fees})-{cost}*(1+{c})*(1-{returns})"
            f"-{handling}*(1+{returns}))"
        )
        return f"SUMPRODUCT({sold}*{each})"

    _head_row(sheet, 11, ["Result, 4 weeks", "Today", "After", "Change"])
    sheet["A12"], sheet["A13"], sheet["A14"] = "Contribution", "Units", "Revenue"
    sheet["B12"] = f"={total('0', '0', '0', '0')}"
    sheet["C12"] = f"={total('$B$5', '$B$6', '$B$7', '$B$8')}"
    sold = f"{units}*(1+$B$7)*(1+$B$5)^({slope}*(1+$B$8))"
    sheet["B13"], sheet["C13"] = f"=SUM({units})", f"=SUMPRODUCT({sold})"
    sheet["B14"] = f"=SUMPRODUCT({units}*{price}*{net})"
    sheet["C14"] = f"=SUMPRODUCT({sold}*{price}*(1+$B$5)*{net})"
    for r, form in ((12, WHOLE), (13, NUMBER), (14, WHOLE)):
        sheet[f"B{r}"].number_format = sheet[f"C{r}"].number_format = form
        sheet[f"D{r}"] = f"=IF(B{r}=0,0,C{r}/B{r}-1)"
        sheet[f"D{r}"].number_format = PERCENT

    row = 18
    sheet.cell(row - 1, 1, "Sensitivity: contribution of the proposed changes if customers react "
               "differently").font = Font(bold=True, color=NAVY)  # fmt: skip
    _head_row(sheet, row, ["Price sensitivity compared with the estimate", "Contribution change"])
    new, action = _column("Recommended price", last), _column("Action", last)
    chosen = f'(({action}="Increase")+({action}="Decrease"))'
    for r, factor in enumerate((-0.4, -0.2, 0.0, 0.2, 0.4), start=row + 1):
        sheet.cell(r, 1, factor).number_format = "+0%;-0%;0%"
        after = (
            f"{units}*({new}/{price})^({slope}*(1+A{r}))*({new}*{net}*(1-{returns}-{fees})"
            f"-{cost}*(1-{returns})-{handling}*(1+{returns}))"
        )
        before = (
            f"{units}*({price}*{net}*(1-{returns}-{fees})-{cost}*(1-{returns})"
            f"-{handling}*(1+{returns}))"
        )
        sheet.cell(
            r, 2, f"=SUMPRODUCT({chosen}*({after}-{before}))-Assumptions!$B$5*SUMPRODUCT({chosen})"
        ).number_format = WHOLE
    for column, width in zip("ABCD", (48, 20, 16, 12), strict=True):
        sheet.column_dimensions[column].width = width


def _titled(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.drop(columns=[c for c in frame if c.endswith("_id")], errors="ignore").rename(
        columns=lambda c: c.replace("_", " ").replace(" pct", " %").capitalize()
    )


def _forecast(frame: pd.DataFrame, store: Store) -> pd.DataFrame:
    """Four-week forecast by product. Weekly regional rows would run to thousands."""
    names = store.load("product_snapshot")[["product_id", "sku", "product_name", "category_name"]]
    wide = frame.pivot_table(
        index="product_id", columns="week_start", values="forecast_units", aggfunc="sum"
    )
    wide.columns = [f"Week of {pd.Timestamp(c).date()}" for c in wide.columns]
    wide["Total"] = wide.sum(axis=1)
    table = names.merge(wide.reset_index(), on="product_id").drop(columns="product_id")
    return table.rename(
        columns={"sku": "SKU", "product_name": "Product", "category_name": "Category"}
    )


def _simulated(store: Store) -> pd.DataFrame:
    """Strategy comparison, only available for the simulated company."""
    run = latest_run(store, "simulation")
    if run is None:
        return pd.DataFrame(
            {"Note": ["Strategies can only be compared in the simulated demo market."]}
        )
    summary = pd.DataFrame(run["metrics"]["strategy_summary"])
    keep = ["scenario", "strategy", "contribution_change_pct", "ci_low", "ci_high",
            "units_change_pct", "revenue_change_pct", "price_changes"]  # fmt: skip
    return _titled(summary[keep])


def _write_table(sheet: Worksheet, title: str, frame: pd.DataFrame) -> None:
    """A filterable table under a heading."""
    _heading(sheet, title, f"{len(frame):,} rows")
    if frame.empty:
        sheet["A4"] = "Nothing to show."
        return
    _head_row(sheet, 4, list(frame.columns))
    for r, row in enumerate(frame.itertuples(index=False), start=5):
        for c, content in enumerate(row, start=1):
            cell = sheet.cell(r, c, _value(content))
            if isinstance(cell.value, float):
                name = frame.columns[c - 1].lower()
                share = any(w in name for w in ("%", "ci ", "share", "rate"))
                cell.number_format = PERCENT if share else "#,##0.00"
    last = get_column_letter(len(frame.columns))
    table = Table(displayName=title.replace(" ", ""), ref=f"A4:{last}{len(frame) + 4}")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=True)
    sheet.add_table(table)
    sheet.freeze_panes = "B5"
    for c, name in enumerate(frame.columns, start=1):
        longest = frame[name].astype(str).str.len().max()
        sheet.column_dimensions[get_column_letter(c)].width = min(max(len(name), longest) + 3, 60)


def _profit_chart(sheet: Worksheet) -> None:
    """Contribution by category beside the waterfall table."""
    column = next(c.column for c in sheet[4] if c.value == "Contribution")
    chart = BarChart()
    chart.type, chart.style, chart.legend = "bar", 10, None
    chart.title = "Contribution by category, last 13 weeks"
    chart.add_data(Reference(sheet, min_col=column, min_row=5, max_row=sheet.max_row))
    chart.set_categories(Reference(sheet, min_col=1, min_row=5, max_row=sheet.max_row))
    chart.series[0].graphicalProperties.solidFill = NAVY
    chart.y_axis.numFmt, chart.y_axis.delete, chart.x_axis.delete = "$#,##0", False, False
    chart.x_axis.scaling.orientation = "maxMin"
    chart.height, chart.width = 9, 18
    sheet.add_chart(chart, f"A{sheet.max_row + 3}")
