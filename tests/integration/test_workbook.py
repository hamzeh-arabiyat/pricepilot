"""The Excel file: figures that match the engine, input cells, and no runnable text."""

import io

import openpyxl
import pytest

from pricepilot.reporting.workbook import RECS, pricing_workbook

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def book(store) -> openpyxl.Workbook:
    return openpyxl.load_workbook(io.BytesIO(pricing_workbook(store)))


def column(sheet, title: str) -> str:
    return next(c.column_letter for c in sheet[1] if c.value == title)


def test_every_formula_can_be_recomputed_by_hand(book, store) -> None:
    """Contribution in the sheet uses the engine's formula with the inputs shown beside it."""
    sheet = book[RECS]
    frame = store.load("recommendations").reset_index(drop=True)
    cost = book["Assumptions"]["B5"].value
    names = ("Units now", "Units after", "Current price", "Recommended price", "Net/list",
             "Returns", "Fees", "Unit cost", "Handling")  # fmt: skip
    for r, item in enumerate(frame.itertuples(), start=2):
        v = {n: sheet[f"{column(sheet, n)}{r}"].value for n in names}

        def earned(units: float, price: float, v: dict = v) -> float:
            net = price * v["Net/list"] * (1 - v["Returns"] - v["Fees"])
            serve = v["Unit cost"] * (1 - v["Returns"]) + v["Handling"] * (1 + v["Returns"])
            return units * (net - serve)

        after = earned(v["Units after"], v["Recommended price"])
        change = after - earned(v["Units now"], v["Current price"])
        if v["Recommended price"] != v["Current price"]:
            change -= cost
        assert change == pytest.approx(item.profit_impact, abs=max(2, 0.02 * item.current_profit))


def test_decisions_and_filters_are_ready_to_use(book) -> None:
    sheet = book[RECS]
    assert sheet.freeze_panes == "C2"
    assert sheet.auto_filter.ref.startswith("A1:")
    rules = {v.type for v in sheet.data_validations.dataValidation}
    assert rules == {"list", "decimal"}
    assert len(sheet.conditional_formatting) >= 4
    assert book["Summary"]._charts


def test_text_from_data_is_never_a_formula(store, monkeypatch) -> None:
    load = type(store).load

    def hostile(self, name, product_id=None):
        frame = load(self, name, product_id)
        if name == "recommendations":
            frame = frame.assign(product_name='=HYPERLINK("http://bad.example")')
        return frame

    monkeypatch.setattr(type(store), "load", hostile)
    sheet = openpyxl.load_workbook(io.BytesIO(pricing_workbook(store)))[RECS]
    assert sheet["B2"].data_type == "s"
    assert sheet["B2"].value.startswith("'=")
