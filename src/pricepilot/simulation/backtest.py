"""Walk-forward counterfactual evaluation in the simulated market.

At each decision date, models are re-estimated on data available up to that date. Every strategy
then faces the same future: identical demand shocks, customer randomness, costs, competitor
prices and replenishment rules. Differences between strategies come only from price.

The reference strategy is not a frozen price list. Management keeps applying its own rule, so it
reacts to the same costs, rivals and demand as everyone else.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import special, stats
from threadpoolctl import threadpool_limits

from pricepilot.econometrics.bootstrap import supplier_bootstrap
from pricepilot.econometrics.elasticity import estimate_elasticities
from pricepilot.forecasting.features import as_forecast, build_features
from pricepilot.forecasting.models import CANDIDATES
from pricepilot.forecasting.training import forecast_next_weeks, relative_error_by_volume
from pricepilot.optimization import PricingPolicy
from pricepilot.optimization.economics import unit_contribution
from pricepilot.optimization.inputs import (
    available_supply,
    demand_error_for,
    usual_margin_price,
)
from pricepilot.parallel import worker_pool
from pricepilot.simulation.market import Market, management_price, return_rates
from pricepilot.simulation.parameters import PAYMENT_FEE_RATE
from pricepilot.simulation.strategies import EXISTING, PERFECT, STRATEGIES, Decision

logger = logging.getLogger(__name__)

CYCLES = 6
CYCLE_WEEKS = 4
WINDOW = CYCLES * CYCLE_WEEKS


@dataclass(frozen=True)
class Scenario:
    """A stress applied to the evaluation window. Neutral defaults mean "business as usual"."""

    name: str
    competitor_factor: float = 1.0
    cost_factor: float = 1.0
    demand_factor: float = 1.0
    seasonal_boost: float = 0.0  # extra demand for seasonal categories
    starting_stock_factor: float = 1.0
    extra_lead_weeks: int = 0
    # Robustness checks: ways in which PricePilot's beliefs could be wrong.
    elasticity_belief_factor: float = 1.0
    demand_form: str = "constant elasticity"
    competitor_reaction: float = 0.0  # share of our price moves that rivals copy
    # Policy checks. The volume floor is measured at "usual margin" prices as in production, at
    # the "starting prices" of the window, or is "off".
    volume_floor: str = "usual margin"
    reviewers_restore_margin: bool = False  # otherwise items in manual review keep their price


SCENARIOS: tuple[Scenario, ...] = (
    Scenario("Baseline"),
    Scenario("Competitor prices -10%", competitor_factor=0.90),
    Scenario("Supplier costs +15%", cost_factor=1.15),
    Scenario("Demand -20%", demand_factor=0.80),
    Scenario("Strong season", seasonal_boost=0.25),
    Scenario("Excess inventory", starting_stock_factor=3.0),
    Scenario("Supply disruption", starting_stock_factor=0.5, extra_lead_weeks=6),
)
ROBUSTNESS: tuple[Scenario, ...] = (
    Scenario("Elasticities understated 30%", elasticity_belief_factor=0.70),
    Scenario("Elasticities overstated 30%", elasticity_belief_factor=1.30),
    Scenario("True demand is linear", demand_form="linear"),
    Scenario("True demand is kinked at rivals' price", demand_form="kinked"),
    Scenario("Rivals copy half of our moves", competitor_reaction=0.5),
    Scenario("Volume floor at starting prices", volume_floor="starting prices"),
    Scenario("No volume floor", volume_floor="off"),
    Scenario("Costs +15%, reviews done", cost_factor=1.15, reviewers_restore_margin=True),
)
SEASONAL_CATEGORIES = (4, 6, 9, 10)  # batteries, motorcycle, tires, cooling


@dataclass(frozen=True)
class CycleModel:
    """What the analytics stack believed at one decision date."""

    week: int
    elasticity: np.ndarray
    std_error: np.ndarray
    reliability: np.ndarray
    cross_elasticity: np.ndarray
    base_units: np.ndarray  # forecast at the price actually in force
    forecast_price: np.ndarray
    forecast_competitor: np.ndarray
    demand_error: np.ndarray


@dataclass(frozen=True)
class Environment:
    """Fixed inputs shared by every simulated run."""

    market: Market
    products: pd.DataFrame  # observable attributes, one row per product
    history: pd.DataFrame
    price_range: pd.DataFrame
    realization: np.ndarray
    true_costs: pd.DataFrame  # what each sale really costs, including the hidden return rate
    shared_error: float  # uncertainty of the average elasticity before the window
    cycles: list[CycleModel] = field(repr=False)

    @property
    def start(self) -> int:
        return self.market.config.n_weeks - WINDOW


def _fit_cycle(
    panel: pd.DataFrame, market: Market, week: int, model_name: str, shared_error: float
) -> CycleModel:
    """Re-estimate everything using only weeks before ``week``."""
    with threadpool_limits(2):  # parallel workers must not each claim every core
        return _fit_cycle_models(panel, market, week, model_name, shared_error)


def _fit_cycle_models(
    panel: pd.DataFrame, market: Market, week: int, model_name: str, shared_error: float
) -> CycleModel:
    known = panel[panel["week_start"] < market.weeks[week]]
    estimates = estimate_elasticities(known, False, shared_error).products.set_index("product_id")
    frame = build_features(known)
    data = frame[frame["trainable"]]
    # Forecast error is measured out of sample on the last eight known weeks.
    cutoff = market.weeks[week - 8]
    early, late = data[data["week_start"] < cutoff], data[data["week_start"] >= cutoff]
    make = CANDIDATES[model_name]
    check = make().fit(early, early["units"].to_numpy(dtype=float))
    error = relative_error_by_volume(late.assign(prediction=check.predict(as_forecast(late))))
    model = make().fit(data, data["units"].to_numpy(dtype=float))

    ids = market.products["product_id"]
    base = forecast_next_weeks(model, known).groupby("product_id")["forecast_units"].sum()
    base = base.reindex(ids).fillna(0.0)
    last = known[known["week_start"] == market.weeks[week - 1]].drop_duplicates("product_id")
    last = last.set_index("product_id").reindex(ids)
    estimates = estimates.reindex(ids)
    return CycleModel(
        week=week,
        elasticity=estimates["elasticity"].to_numpy(),
        std_error=estimates["std_error"].to_numpy(),
        reliability=estimates["reliability"].to_numpy(),
        cross_elasticity=estimates["cross_elasticity"].to_numpy(),
        base_units=base.to_numpy(),
        forecast_price=last["list_price"].to_numpy(dtype=float),
        forecast_competitor=last["competitor_price"].to_numpy(dtype=float),
        demand_error=demand_error_for(base, error),
    )


def build_environment(
    panel: pd.DataFrame,
    market: Market,
    snapshot: pd.DataFrame,
    model_name: str = "Poisson regression",
    workers: int = 1,
) -> Environment:
    """Fit all decision-date models and collect observable history.

    ``snapshot`` supplies the rates a company reads from its own records: price realization,
    return rate, payment fee and the deepest customer discount.
    """
    known_rates = snapshot.set_index("product_id")
    start = market.config.n_weeks - WINDOW
    weeks = [start + CYCLE_WEEKS * k for k in range(CYCLES)]
    slim = panel[panel["week_start"] < market.weeks[weeks[-1]]]
    before = panel[panel["week_start"] < market.weeks[start]]
    shared_error = supplier_bootstrap(before, draws=60, workers=workers)["std_error"]
    if workers > 1:
        with worker_pool(min(workers, CYCLES)) as pool:
            jobs = [
                pool.submit(_fit_cycle, slim, market, w, model_name, shared_error) for w in weeks
            ]
            cycles = [job.result() for job in jobs]
    else:
        cycles = [_fit_cycle(slim, market, w, model_name, shared_error) for w in weeks]

    prices = before.drop_duplicates(["product_id", "week_start"])
    net = prices["list_price"] * (1 - prices["promo_discount_pct"])
    margin = 1 - prices["unit_cost"] / prices["list_price"]
    ids = market.products["product_id"]
    recent = prices["week_start"] >= market.weeks[start - 52]
    price_range = pd.DataFrame(
        {
            "min_observed_price": net[recent].groupby(prices["product_id"]).min(),
            "max_observed_price": prices.loc[recent].groupby("product_id")["list_price"].max(),
        }
    ).reindex(ids)
    lead = market.suppliers["lead_time_weeks"].to_numpy()[
        market.products["supplier_id"].to_numpy() - 1
    ]
    products = pd.DataFrame(
        {
            "product_id": ids,
            "category_id": market.products["category_id"],
            "variable_cost": market.products["variable_cost"],
            "lead_time_weeks": lead,
        }
    )
    for column in ("return_rate", "fee_rate", "lowest_realization"):
        products[column] = products["product_id"].map(known_rates[column])
    history = pd.DataFrame(
        {
            "usual_margin": margin[recent].groupby(prices["product_id"]).median().reindex(ids),
            "usual_cost": prices.loc[recent]
            .groupby("product_id")["unit_cost"]
            .median()
            .reindex(ids),
            "company_margin": float(margin.median()),
        }
    ).reset_index(drop=True)
    return Environment(
        market=market,
        products=products,
        history=history,
        price_range=price_range.reset_index(drop=True),
        realization=known_rates["price_realization"].reindex(ids).fillna(1.0).to_numpy(),
        true_costs=products[["variable_cost"]].assign(
            return_rate=return_rates(market), fee_rate=PAYMENT_FEE_RATE
        ),
        shared_error=shared_error,
        cycles=cycles,
    )


def _cost_at_last_price(market: Market, start: int) -> np.ndarray:
    """Unit cost in the week each product's price at ``start`` took effect."""
    price = market.list_price[:, :start]
    changed = np.abs(np.diff(price, axis=1, prepend=0.0)) > 1e-6
    last = start - 1 - np.argmax(changed[:, ::-1], axis=1)
    return market.unit_cost[np.arange(len(price)), last]


def _price_response(
    env: Environment, scenario: Scenario, price: np.ndarray, start_price: np.ndarray, rival
) -> np.ndarray:
    """True log response of demand to our own price, relative to the simulator's reference."""
    market = env.market
    elasticity = market.elasticity
    reference = elasticity * np.log(start_price / market.list_price[:, 0])
    ratio = price / start_price
    if scenario.demand_form == "linear":
        return reference + np.log(np.maximum(1 + elasticity * (ratio - 1), 0.02))
    if scenario.demand_form == "kinked":
        # Shoppers punish prices above the market more than they reward prices below it.
        def value(p: np.ndarray) -> np.ndarray:
            gap = np.log(p / rival)
            return elasticity * np.where(gap > 0, 1.4 * gap, 0.7 * gap)

        return reference + value(price) - value(start_price)
    return reference + elasticity * np.log(ratio)


def _poisson_quantile(u: np.ndarray, mean: np.ndarray) -> np.ndarray:
    """Inverse Poisson CDF. A fixed ``u`` gives every strategy the same customer luck."""
    return np.maximum(np.ceil(special.pdtrik(u, np.maximum(mean, 1e-9)) - 1e-9), 0)


def simulate_strategy(
    env: Environment, strategy: str, scenario: Scenario, policy: PricingPolicy, seed: int
) -> dict[str, float]:
    """Run one strategy through the evaluation window once."""
    market, cfg, start = env.market, env.market.config, env.start
    n, n_regions = len(env.products), market.log_base.shape[1]
    rng = np.random.default_rng([seed, 2024])
    # Fresh demand shocks, continuing from the level reached before the window.
    innovations = rng.normal(0, cfg.shock_sd * np.sqrt(1 - cfg.shock_persistence**2), (n, WINDOW))
    shape = 1 / cfg.dispersion
    luck = rng.gamma(shape, 1 / shape, (n, n_regions, WINDOW))
    uniform = rng.random((n, n_regions, WINDOW))

    xi = market.xi[:, start - 1].copy()
    price = market.list_price[:, start - 1].copy()
    start_price = price.copy()
    on_hand = np.ceil(market.on_hand_end[:, :, start - 1] * scenario.starting_stock_factor)
    lead = env.products["lead_time_weeks"].to_numpy() + scenario.extra_lead_weeks
    pipeline = np.zeros((n, n_regions, WINDOW + 40))
    pipeline[np.arange(n), :, np.minimum(lead, 30) // 2] += market.on_order[:, :, start - 1]
    typical = market.sales[:, :, start - 26 : start].mean(axis=2)
    recent = typical.copy()
    seasonal = np.isin(env.products["category_id"], SEASONAL_CATEGORIES)
    log_shift = np.log(scenario.demand_factor) + scenario.seasonal_boost * seasonal
    previous_cost = market.unit_cost[:, start - 1]
    cost_at_last_price = _cost_at_last_price(market, start)

    totals = dict.fromkeys(("revenue", "contribution", "gross_profit", "units"), 0.0)
    price_changes = 0
    supply, stockouts, cells = on_hand.sum(), 0, 0
    for t in range(WINDOW):
        week = start + t
        cost = market.unit_cost[:, week] * scenario.cost_factor
        rival = market.competitor_mean[:, week] * scenario.competitor_factor
        rival = rival * (price / start_price) ** scenario.competitor_reaction
        before, seen = price, xi
        xi = cfg.shock_persistence * xi + innovations[:, t]
        if strategy == EXISTING:
            target = management_price(
                cfg, market.products, cost, rival / market.competitor_mean[:, 0],
                xi, market.price_noise[:, week],
            )  # fmt: skip
            price = np.where(market.price_review[:, week], target, price)
        elif t % CYCLE_WEEKS == 0:
            decision = _decision(
                env, scenario, policy, seed, t // CYCLE_WEEKS, price, on_hand,
                pipeline[:, :, t:].sum(axis=2), cost, rival, previous_cost, cost_at_last_price,
                seen, strategy,
            )  # fmt: skip
            price = STRATEGIES[strategy](decision)
            previous_cost = cost
        changed = np.abs(price - before) > 1e-6
        price_changes += int(changed.sum())
        cost_at_last_price = np.where(changed, cost, cost_at_last_price)
        promo = market.promo_discount[:, week]
        net_price = price * (1 - promo)
        log_mean = (
            market.log_base[:, :, week]
            + (
                xi
                + log_shift
                + _price_response(env, scenario, net_price, start_price, rival)
                + market.cross_elasticity * np.log(rival / market.competitor_mean[:, 0])
                + cfg.promo_lift * (promo > 0)
            )[:, None]
        )
        demand = _poisson_quantile(uniform[:, :, t], np.exp(log_mean) * luck[:, :, t])

        arrivals = pipeline[:, :, t]
        on_hand = on_hand + arrivals
        sold = np.minimum(demand, on_hand)
        on_hand = on_hand - sold
        units = sold.sum(axis=1)
        revenue = units * net_price * env.realization
        totals["revenue"] += revenue.sum()
        totals["gross_profit"] += (revenue - units * cost).sum()
        margin = unit_contribution(
            env.true_costs.assign(unit_cost=cost), net_price * env.realization
        )
        totals["contribution"] += (units * margin).sum() - policy.repricing_cost * changed.sum()
        totals["units"] += units.sum()
        supply += arrivals.sum()
        stockouts += int((demand > sold).sum())
        cells += demand.size

        # The buyer's replenishment rule is the same for every strategy.
        recent = 0.85 * recent + 0.15 * sold
        rate = 0.5 * recent + 0.5 * typical
        outstanding = pipeline[:, :, t + 1 :].sum(axis=2)
        reorder = on_hand + outstanding <= rate * (lead[:, None] + 1.5) * 1.2
        target = rate * (lead[:, None] + 6) * 1.2
        order = np.where(reorder, np.ceil(np.maximum(target - on_hand - outstanding, 0)), 0)
        pipeline[np.arange(n), :, t + lead] += order

    return {
        "scenario": scenario.name,
        "strategy": strategy,
        "seed": seed,
        **totals,
        "stockout_rate": stockouts / cells,
        "inventory_utilization": totals["units"] / supply,
        "price_changes": price_changes,
    }


def _decision(
    env: Environment,
    scenario: Scenario,
    policy: PricingPolicy,
    seed: int,
    cycle: int,
    price: np.ndarray,
    on_hand: np.ndarray,
    on_order: np.ndarray,
    cost: np.ndarray,
    rival: np.ndarray,
    previous_cost: np.ndarray,
    cost_at_last_price: np.ndarray,
    xi: np.ndarray,
    strategy: str,
) -> Decision:
    """Build what the pricing team would see at this decision date."""
    model, market = env.cycles[cycle], env.market
    if strategy == PERFECT:
        elasticity, std_error = market.elasticity, np.full(len(price), 0.01)
        reliability = np.full(len(price), "high")
        window = slice(model.week, model.week + CYCLE_WEEKS)
        rivals = np.log(rival / market.competitor_mean[:, 0])
        response = _price_response(env, scenario, price, market.list_price[:, env.start - 1], rival)
        seasonal = np.isin(env.products["category_id"], SEASONAL_CATEGORIES)
        base = np.exp(
            market.log_base[:, :, window]
            + (
                xi * 0.6
                + response
                + market.cross_elasticity * rivals
                + np.log(scenario.demand_factor)
                + scenario.seasonal_boost * seasonal
            )[:, None, None]
        ).sum(axis=(1, 2))
    else:
        elasticity = model.elasticity * scenario.elasticity_belief_factor
        std_error, reliability = model.std_error, model.reliability
        # The forecast was made at historical prices; move it to this strategy's own price and
        # to the competitor prices now observed.
        base = (
            model.base_units
            * (price / model.forecast_price) ** elasticity
            * (rival / model.forecast_competitor) ** model.cross_elasticity
        )
    if scenario.volume_floor == "off":
        policy = policy.model_copy(update={"min_portfolio_volume": None})
    usual_price = usual_margin_price(cost, env.history["usual_margin"].to_numpy())
    anchored = scenario.volume_floor == "starting prices"
    stock, orders = on_hand.sum(axis=1), on_order.sum(axis=1)
    lead = env.products["lead_time_weeks"] + scenario.extra_lead_weeks
    products = env.products.assign(
        current_price=price,
        reference_price=market.list_price[:, env.start - 1] if anchored else usual_price,
        unit_cost=cost,
        cost_at_last_price=cost_at_last_price,
        usual_cost=env.history["usual_cost"].to_numpy(),
        price_realization=env.realization,
        competitor_avg_price=rival,
        base_units=base,
        on_hand=stock,
        available_units=available_supply(
            pd.Series(stock), pd.Series(orders), lead, policy.horizon_weeks
        ),
        elasticity=elasticity,
        std_error=std_error,
        reliability=reliability,
        demand_error=0.05 if strategy == PERFECT else model.demand_error,
        min_observed_price=env.price_range["min_observed_price"],
        max_observed_price=env.price_range["max_observed_price"],
    )
    return Decision(
        products,
        env.history,
        previous_cost,
        policy,
        seed * 100 + cycle,
        scenario.reviewers_restore_margin,
    )


_worker_env: Environment | None = None


def _init_worker(env: Environment) -> None:
    global _worker_env
    _worker_env = env


def _run_one(args: tuple[str, Scenario, PricingPolicy, int]) -> dict[str, float]:
    strategy, scenario, policy, seed = args
    assert _worker_env is not None  # set by _init_worker
    return simulate_strategy(_worker_env, strategy, scenario, policy, seed)


def run_backtest(
    env: Environment,
    scenarios: Iterable[Scenario] = SCENARIOS + ROBUSTNESS,
    policy: PricingPolicy | None = None,
    baseline_seeds: int = 20,
    scenario_seeds: int = 8,
    strategies: Iterable[str] = (EXISTING, *STRATEGIES),
    workers: int = 1,
) -> pd.DataFrame:
    """Simulate every strategy, scenario and seed; one row per run."""
    policy = policy or PricingPolicy()
    jobs = [
        (strategy, scenario, policy, seed)
        for scenario in scenarios
        for seed in range(baseline_seeds if scenario.name == "Baseline" else scenario_seeds)
        for strategy in strategies
    ]
    if workers > 1:
        with worker_pool(workers, initializer=_init_worker, initargs=(env,)) as pool:
            rows = list(pool.map(_run_one, jobs, chunksize=4))
    else:
        _init_worker(env)
        rows = [_run_one(job) for job in jobs]
    logger.info("backtest finished", extra={"runs": len(rows)})
    return pd.DataFrame(rows)


def summarize_backtest(results: pd.DataFrame, reference: str = EXISTING) -> pd.DataFrame:
    """Paired comparison with the reference strategy, seed by seed."""
    wide = results.set_index(["scenario", "strategy", "seed"])
    base = wide.xs(reference, level="strategy")
    rows = []
    for (scenario, strategy), group in results.groupby(["scenario", "strategy"], sort=False):
        runs = group.set_index("seed")
        ref = base.loc[scenario].loc[runs.index]
        lift = runs["contribution"] / ref["contribution"] - 1
        n = len(lift)
        half_width = stats.t.ppf(0.975, n - 1) * lift.std(ddof=1) / np.sqrt(n) if n > 1 else np.nan
        rows.append(
            {
                "scenario": scenario,
                "strategy": strategy,
                "revenue": runs["revenue"].mean(),
                "contribution": runs["contribution"].mean(),
                "gross_margin_pct": runs["gross_profit"].sum() / runs["revenue"].sum(),
                "units": runs["units"].mean(),
                "stockout_rate": runs["stockout_rate"].mean(),
                "inventory_utilization": runs["inventory_utilization"].mean(),
                "price_changes": runs["price_changes"].mean(),
                "revenue_change_pct": (runs["revenue"] / ref["revenue"] - 1).mean(),
                "units_change_pct": (runs["units"] / ref["units"] - 1).mean(),
                "contribution_change_pct": lift.mean(),
                "ci_low": lift.mean() - half_width,
                "ci_high": lift.mean() + half_width,
                "worst_seed": lift.min(),
                "share_of_seeds_worse": float((lift < 0).mean()),
                "seeds": n,
            }
        )
    return pd.DataFrame(rows)
