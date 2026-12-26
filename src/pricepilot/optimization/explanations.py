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
    """How well the evidence supports the advice. For a held price: how good the evidence is."""
    if row.action == "maintain":
        return reliability
    if reliability == "low" or row.probability_of_gain < 0.70:
        return "low"
    if reliability == "high" and row.probability_of_gain >= 0.95:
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
    if row.action == "maintain" and row.binding_constraints:
        return (
            f"Hold at ${row.current_price:,.2f}. {index}On its own, ${row.price_without_limit:,.2f}"
            f" would add about {signed_dollars(row.gain_without_limit)} over "
            f"{policy.horizon_weeks} weeks, but it is held back to keep total sales volume above "
            "the limit set for the whole range."
        )
    if row.action == "maintain":
        return (
            f"Hold at ${row.current_price:,.2f}. {index}No permitted change offers a large "
            "enough expected gain to justify acting."
        )
    if row.price_change_pct == 0:  # in review, and no useful step is permitted
        return (
            f"Manual review: {'; '.join(row.review_reasons)}. {index}Today's contribution margin "
            f"is {row.current_margin_pct:.1%}. No permitted price change would help."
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
    margin = f"{row.current_margin_pct:.1%} to {row.projected_margin_pct:.1%}"
    text += f"Contribution margin moves from {margin}. "
    if row.basis == "cost pass-through":
        text = (
            "Passes the latest supplier increase on, dollar for dollar, because the evidence on "
            f"demand supports no better price. {text}"
        )
    if row.binding_constraints:
        text += f"Limited by: {', '.join(row.binding_constraints)}. "
    if row.action != "manual_review" and row.profit_impact < 0:
        text += "Accepts a lower expected contribution to meet the objective or a policy limit. "
    if row.review_reasons:
        text = f"Manual review: {'; '.join(row.review_reasons)}. Indicative only: {text}"
    return text.strip()


def failure_conditions(row, policy: PricingPolicy) -> str:
    """What would have to be true for this recommendation to lose money."""
    if row.price_change_pct == 0:
        return ""
    if row.projected_margin_pct < 0:
        return "Each sale still loses money at this price. The step reduces the loss only."
    parts = []
    if row.breakeven_elasticity == row.breakeven_elasticity:  # not NaN
        raising = row.price_change_pct > 0
        parts.append(
            f"Loses money if customers are {'more' if raising else 'less'} price-sensitive than "
            f"{row.breakeven_elasticity:.1f} (estimate {row.elasticity:.1f})."
        )
    if row.price_change_pct > 0:
        parts.append("Also fails if customers who leave do not come back.")
    else:
        parts.append("Also fails if rivals match the cut or the sales come from similar products.")
    return " ".join(parts)
