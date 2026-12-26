import pandas as pd

from pricepilot.data.validation import validate_competitor_prices, validate_transaction_items


def _feed(prices: list, **overrides) -> pd.DataFrame:
    n = len(prices)
    frame = pd.DataFrame(
        {
            "competitor_id": range(1, n + 1),
            "product_id": 1,
            "observed_date": "2026-01-05",
            "price": prices,
        }
    )
    return frame.assign(**overrides)


def test_bad_competitor_rows_are_quarantined_with_reasons() -> None:
    result = validate_competitor_prices(_feed([20.0, 21.0, 19.0, None, -5.0, 2000.0]))
    assert result.clean["price"].tolist() == [20.0, 21.0, 19.0]
    assert sorted(result.issues["rule"]) == [
        "implausible_price",
        "missing_price",
        "non_positive_price",
    ]


def test_duplicates_keep_the_latest_row() -> None:
    result = validate_competitor_prices(_feed([20.0, 21.0], competitor_id=1))
    assert result.clean["price"].tolist() == [21.0]
    assert result.issues["rule"].tolist() == ["duplicate_key"]


def test_single_week_feed_is_checked_against_history() -> None:
    history = pd.Series({1: 20.0})
    assert validate_competitor_prices(_feed([200.0])).issues.empty
    assert len(validate_competitor_prices(_feed([200.0]), history).issues) == 1


def test_clean_feed_reports_nothing() -> None:
    assert validate_competitor_prices(_feed([20.0, 21.0])).issues.empty


def test_transaction_rules() -> None:
    items = pd.DataFrame(
        {
            "line_id": [1, 2, 3, 4],
            "quantity": [1, 0, 1, 1],
            "list_price": [10.0, 10.0, 10.0, 10.0],
            "unit_price": [9.0, 9.0, 11.0, 9.0],
            "unit_cost": [5.0, 5.0, 5.0, 0.0],
        }
    )
    result = validate_transaction_items(items)
    assert result.clean["line_id"].tolist() == [1]
    assert set(result.issues["rule"]) == {
        "non_positive_quantity",
        "net_above_list",
        "non_positive_cost",
    }
