"""Import checks: every bad value is reported, nothing is guessed and good rows survive."""

import io

import pandas as pd
import pytest

from pricepilot.onboarding.checks import Options, check, safe_text
from pricepilot.onboarding.convert import to_source_tables
from pricepilot.onboarding.readers import UnreadableFileError, read_csv, read_uploads
from pricepilot.onboarding.readiness import assess
from pricepilot.onboarding.schema import SPEC, suggest_mapping
from pricepilot.onboarding.service import preview
from tests.company import TODAY, company_files, raw


@pytest.fixture(scope="module")
def files() -> dict[str, pd.DataFrame]:
    return company_files()


def rules(data) -> set[str]:
    return set(data.issues["rule"])


def changed(files, name: str, row: int, column: str, value: str) -> dict[str, pd.DataFrame]:
    frame = files[name].copy()
    frame.loc[frame.index[row], column] = value
    return raw({**files, name: frame})


def test_headings_are_recognised_and_codes_keep_their_zeros(files) -> None:
    data = check(raw(files), today=TODAY)
    assert data.blockers.empty
    assert data.mapping["sales"]["date"] == "Invoice Date"
    assert data.mapping["costs"]["effective_date"] == "Valid from"
    assert data.tables["products"]["sku"].iloc[0] == "00001"
    assert data.currency == "USD"
    assert data.rejected == 0


@pytest.mark.parametrize(
    ("name", "column", "value"),
    [
        ("sales", "Qty", "0"),
        ("sales", "Qty", "-2"),
        ("sales", "Qty", "1.5"),
        ("sales", "Net Price", "free"),
        ("sales", "Net Price", "-4.00"),
        ("sales", "Net Price", ""),
        ("sales", "Net Price", "$99,999.00"),
        ("sales", "Item", "UNKNOWN-1"),
        ("sales", "Invoice Date", "2031-01-01"),
        ("sales", "Invoice Date", "31/02/2026"),
        ("costs", "Landed cost", "0"),
        ("inventory", "Stock", "-5"),
    ],
)
def test_a_bad_value_rejects_only_its_row_and_names_it(files, name, column, value) -> None:
    data = check(changed(files, name, 7, column, value), today=TODAY)
    assert data.blockers.empty
    assert data.rejected == 1
    issue = data.issues[data.issues["effect"] == "row rejected"].iloc[0]
    assert (issue["file"], issue["row"]) == (name, 9)  # heading row plus seven rows above
    assert issue["message"]
    assert len(data.tables[name]) == len(files[name]) - 1


def test_repeated_lines_are_removed_and_reported(files) -> None:
    sales = files["sales"]
    data = check(raw({**files, "sales": pd.concat([sales, sales.iloc[[3]]])}), today=TODAY)
    assert data.rejected == 1
    assert len(data.tables["sales"]) == len(sales)


def test_ambiguous_dates_stop_the_import_until_the_user_decides(files) -> None:
    sales = files["sales"].assign(**{"Invoice Date": "03/04/2026"})
    tables = raw({**files, "sales": sales})
    assert "ambiguous_date" in set(check(tables, today=TODAY).blockers["rule"])
    first = check(tables, Options(day_first=True), TODAY).tables["sales"]["date"].iloc[0]
    second = check(tables, Options(day_first=False), TODAY).tables["sales"]["date"].iloc[0]
    assert (first, second) == (pd.Timestamp("2026-04-03"), pd.Timestamp("2026-03-04"))


def test_mixed_date_orders_stop_the_import(files) -> None:
    sales = files["sales"].assign(**{"Invoice Date": "25/03/2026"})
    sales.loc[sales.index[0], "Invoice Date"] = "03/25/2026"
    assert "mixed_date_order" in rules(check(raw({**files, "sales": sales}), today=TODAY))


def test_two_currencies_stop_the_import(files) -> None:
    data = check(changed(files, "sales", 5, "Net Price", "€45.00"), today=TODAY)
    assert "mixed_currency" in set(data.blockers["rule"])
    costs = files["costs"].assign(**{"Landed cost": lambda d: "€" + d["Landed cost"]})
    assert "mixed_currency" in rules(check(raw({**files, "costs": costs}), today=TODAY))


def test_decimal_commas_are_understood(files) -> None:
    prices = files["sales"]["Net Price"].str.replace("$", "").str.replace(",", "")
    comma = files["sales"].assign(**{"Net Price": prices.str.replace(".", ",")})
    data = check(raw({**files, "sales": comma}), today=TODAY)
    normal = check(raw(files), today=TODAY)
    assert (
        data.tables["sales"]["unit_price"].tolist() == normal.tables["sales"]["unit_price"].tolist()
    )


def test_missing_file_and_column_say_what_to_do(files) -> None:
    without = {k: v for k, v in files.items() if k != "products"}
    assert "Provide products" in check(raw(without), today=TODAY).blockers["message"].iloc[0]
    unnamed = files["sales"].rename(columns={"Qty": "Column 7"})
    tables = raw({**files, "sales": unnamed})
    blocked = check(tables, today=TODAY).blockers
    assert "quantity" in blocked["message"].iloc[0]
    mapped = check(tables, Options({"sales": {"quantity": "Column 7"}}), TODAY)
    assert mapped.blockers.empty


def test_unreadable_files_are_refused_with_advice() -> None:
    with pytest.raises(UnreadableFileError, match="CSV"):
        read_csv(b"PK\x00\x00\x00", "sales.csv")
    with pytest.raises(UnreadableFileError, match="empty"):
        read_csv(b"", "sales.csv")
    with pytest.raises(UnreadableFileError, match="does not say"):
        read_uploads([("export1.csv", b"a,b\n1,2\n")])
    with pytest.raises(UnreadableFileError, match="not a CSV"):
        read_uploads([("sales.pdf", b"x")])
    with pytest.raises(UnreadableFileError, match="cannot be opened"):
        read_uploads([("sales.xlsx", b"not a workbook")])


def test_excel_and_csv_give_the_same_tables(files) -> None:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, frame in files.items():
            frame.to_excel(writer, sheet_name=name.replace("_", " ").title(), index=False)
    workbook = read_uploads([("export.xlsx", buffer.getvalue())])
    expected = raw(files)
    assert workbook.keys() == expected.keys()
    for name, frame in expected.items():
        pd.testing.assert_frame_equal(workbook[name], frame, check_index_type=False)


@pytest.mark.parametrize("text", ["=1+1", "+SUM(A1)", "-2+3", "@cmd", "\t=1"])
def test_text_cannot_become_a_formula(text: str) -> None:
    assert safe_text(text) == "'" + text
    assert safe_text("Brake pad") == "Brake pad"


def test_revenue_and_units_survive_the_conversion(files) -> None:
    data = check(raw(files), today=TODAY)
    tables, _ = to_source_tables(data)
    items, sales = tables["transaction_items"], data.tables["sales"]
    assert items["quantity"].sum() == sales["quantity"].sum()
    revenue = (items["quantity"] * items["unit_price"]).sum()
    assert revenue == pytest.approx((sales["quantity"] * sales["unit_price"]).sum(), rel=1e-4)
    prices = tables["product_prices"]
    assert not prices.duplicated(["product_id", "week_start"]).any()
    assert (prices[["list_price", "unit_cost"]] > 0).all().all()


def test_known_numbers_are_kept_for_later_imports(files) -> None:
    data = check(raw(files), today=TODAY)
    known = {"products": {"00005": 1, "gone": 2}}
    products = to_source_tables(data, known)[0]["products"].set_index("sku")["product_id"]
    assert products["00005"] == 1
    assert 2 not in products.to_list()
    assert products.is_unique


def test_readiness_explains_what_is_missing(files) -> None:
    full = assess(check(raw(files), today=TODAY))
    status = {c.analysis: c.status for c in full.capabilities}
    assert full.can_price
    assert status["Competitor position"] == "unavailable"
    assert status["Demand forecast"] == "limited"  # 80 weeks are less than two years
    only = {k: files[k] for k in ("sales", "products")}
    poor = assess(check(raw(only), today=TODAY))
    assert not poor.can_price
    assert poor.score < full.score
    assert all(c.reason for c in poor.capabilities)


def test_preview_lists_problems_without_raising(files) -> None:
    result = preview(raw({"sales": files["sales"]}), today=TODAY)
    assert any("products" in p for p in result.problems)
    assert result.readiness is None


def test_every_field_has_help_and_an_example() -> None:
    for spec in SPEC.values():
        assert spec.purpose
        assert all(f.help and f.example for f in spec.fields)
        headings = [f.name for f in spec.fields]
        assert suggest_mapping(spec, headings) == {h: h for h in headings}
