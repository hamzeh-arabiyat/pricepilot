"""Turn numbers the engine already computed into labels and plain English. No new figures."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from pricepilot.optimization.policy import PricingPolicy


@dataclass(frozen=True)
class PriceBounds:
    """Feasible interval per product and which rule sets each end."""

    low: np.ndarray
    high: np.ndarray
    low_rule: np.ndarray
    high_rule: np.ndarray


def confidence_label(row, reliability: str) -> str:
    if reliability == "low" or row.probability_of_gain < 0.70:
        return "low"
    if reliability == "high" and row.probability_of_gain >= 0.85:
        return "high"
    return "medium"


def risk_label(row, reliability: str) -> str:
    downside = -row.profit_impact_low / max(abs(row.current_profit), 1.0)
    if downside > 0.08 or reliability == "low":
        return "high"
    if downside > 0.03 or abs(row.price_change_pct) > 0.07:
        return "medium"
    return "low"


def binding_constraints(row, i: int, bounds: PriceBounds) -> list[str]:
    """Constraints that stop the price from moving further."""
    slack = max(0.012 * row.current_price, 0.51)
    if row.price_change_pct > 0 and bounds.high[i] - row.recommended_price < slack:
        return [str(bounds.high_rule[i])]
    if row.price_change_pct < 0 and row.recommended_price - bounds.low[i] < slack:
        return [str(bounds.low_rule[i])]
    return []


def signed_dollars(value: float) -> str:
    """Whole dollars with the sign first, for example -$1,250."""
    return f"{'-' if value < 0 else '+'}${abs(value):,.0f}"


def _position(gap: float) -> str:
    if gap != gap:  # NaN: no competitor sells the product or the feed is stale
        return "No current competitor price. "
    if abs(gap) < 0.005:
        return "Today's price matches the competitor average. "
    return f"Today's price is {abs(gap):.0%} {'above' if gap > 0 else 'below'} competitors. "


def rationale(row, policy: PricingPolicy) -> str:
    """One plain-English paragraph assembled only from computed fields."""
    index = _position(row.current_price / row.competitor_avg_price - 1)
    if row.action == "maintain":
        return (
            f"Hold at ${row.current_price:,.2f}. {index}No permitted change offers a large "
            "enough expected gain to justify acting."
        )
    direction = "Raising" if row.price_change_pct > 0 else "Cutting"
    volume = row.projected_demand / row.current_demand - 1 if row.current_demand > 0 else 0.0
    text = (
        f"{direction} price {abs(row.price_change_pct):.1%} to ${row.recommended_price:,.2f} is "
        f"expected to change units by {volume:+.1%} and contribution by "
        f"{signed_dollars(row.profit_impact)} over {policy.horizon_weeks} weeks "
        f"(90% range {signed_dollars(row.profit_impact_low)} to "
        f"{signed_dollars(row.profit_impact_high)}), using an "
        f"elasticity of {row.elasticity:.2f}. {index}"
    )
    if row.binding_constraints:
        text += f"Limited by: {', '.join(row.binding_constraints)}. "
    if row.action != "manual_review" and row.profit_impact < 0:
        text += "Accepts a lower expected contribution to meet the objective or a policy limit. "
    if row.review_reasons:
        text = f"Manual review: {'; '.join(row.review_reasons)}. Indicative only: {text}"
    return text.strip()
