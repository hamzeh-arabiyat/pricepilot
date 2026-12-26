"""Run pricing systems through test markets they were not built for (PROTOCOL.md, part B).

    python -m evaluation.run_markets path/to/worlds.py --label v4

A worlds file defines ``WORLDS``, a list of classes that follow interface.py.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from evaluation.interface import EVALUATION_WEEKS, World
from pricepilot.econometrics.bootstrap import supplier_bootstrap
from pricepilot.econometrics.elasticity import estimate_elasticities
from pricepilot.econometrics.panel import enough_opening_stock
from pricepilot.forecasting.features import as_forecast, build_features
from pricepilot.forecasting.models import CANDIDATES
from pricepilot.forecasting.training import (
    forecast_next_weeks,
    relative_error_by_volume,
    train_and_select,
)
from pricepilot.optimization import PricingPolicy, optimize_prices
from pricepilot.optimization.engine import to_price_points
from pricepilot.optimization.inputs import (
    available_supply,
    data_quality_flags,
    demand_error_for,
    usual_margin_price,
)
from pricepilot.optimization.portfolio import InfeasiblePortfolioError
from pricepilot.parallel import default_workers, worker_pool

OUTPUT = Path("docs/results/markets")
CYCLE_WEEKS = 4
MARKET_SEEDS = (11, 12, 13)
LUCK_SEEDS = (1, 2, 3, 4, 5)
REPRICING_COST = 5.0
MONDAY = pd.Timestamp("2023-01-02")
FORECASTERS = [name for name in CANDIDATES if name != "Random forest"]  # slowest, never chosen
MANAGERS, COST_PLUS, FIXED, PRICEPILOT = "Managers", "Cost-plus", "Fixed prices", "PricePilot"
INFORMED = "PricePilot with true elasticities"  # diagnostic only: no company could know them


def load_worlds(path: Path) -> list[type[World]]:
    """Import a worlds file from anywhere on disk."""
    spec = importlib.util.spec_from_file_location("test_worlds", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["test_worlds"] = module
    spec.loader.exec_module(module)
    return module.WORLDS


def to_panel(catalogue: pd.DataFrame, records: pd.DataFrame) -> pd.DataFrame:
    """Company records in the layout of the product's own estimation panel."""
    info = pd.DataFrame(
        {
            "product_id": catalogue["product_id"],
            "category_id": pd.factorize(catalogue["category"], sort=True)[0] + 1,
            "supplier_id": pd.factorize(catalogue["supplier"], sort=True)[0] + 1,
            "launch_date": MONDAY + pd.to_timedelta(catalogue["launch_week"] * 7, unit="D"),
        }
    )
    panel = records.merge(info, on="product_id").sort_values(
        ["product_id", "week"], ignore_index=True
    )
    panel["week_start"] = MONDAY + pd.to_timedelta(panel["week"] * 7, unit="D")
    panel["region_id"], panel["brand_tier"] = 1, "Standard"
    rival = panel.groupby("product_id")["competitor_price"].transform(lambda s: s.ffill().bfill())
    panel["competitor_observed"] = rival.notna()
    panel["competitor_price"] = rival.fillna(panel["list_price"].median())
    panel["promo_discount_pct"] = panel["discount"]
    panel["promo"] = (panel["discount"] > 0).astype(float)
    panel["is_stockout"] = panel["stockout"].astype(bool)
    panel["log_list_price"] = np.log(panel["list_price"])
    panel["log_price"] = panel["log_list_price"] + np.log1p(-panel["discount"])
    panel["log_competitor"] = np.log(panel["competitor_price"])
    panel["log_cost"] = np.log(panel["unit_cost"])
    cost = panel.groupby("product_id")["unit_cost"]
    panel["log_cost_lag"] = np.log(cost.shift(5).fillna(cost.transform("first")))
    age = panel["week"] - panel["product_id"].map(catalogue.set_index("product_id")["launch_week"])
    launched_later = panel["launch_date"] > MONDAY
    panel["usable"] = enough_opening_stock(panel) & ~(launched_later & (age < 10))
    return panel


def limited(target: np.ndarray, current: np.ndarray, policy: PricingPolicy) -> np.ndarray:
    """The same change limits and price points for every contestant."""
    low, high = current * (1 - policy.max_decrease), current * (1 + policy.max_increase)
    return to_price_points(np.clip(target, low, high))


class PricePilotPricing:
    """The whole product: re-estimate, forecast, optimise, and leave reviewed items alone."""

    def __init__(
        self,
        catalogue: pd.DataFrame,
        forecaster: str,
        shared_error: float,
        truth: Callable[[], np.ndarray] | None = None,
    ) -> None:
        self.catalogue, self.forecaster, self.shared_error = catalogue, forecaster, shared_error
        self.truth = truth
        self.policy = PricingPolicy()

    def inputs(self, records: pd.DataFrame, quote: pd.DataFrame) -> pd.DataFrame:
        """What the product's own pipeline would hand to the optimizer today."""
        panel = to_panel(self.catalogue, records)
        estimates = estimate_elasticities(panel, False, self.shared_error).products
        if self.truth is not None:
            known = pd.Series(np.asarray(self.truth(), dtype=float), self.catalogue["product_id"])
            estimates = estimates.assign(
                elasticity=estimates["product_id"].map(known), std_error=0.01, reliability="high"
            )
        frame = build_features(panel)
        data = frame[frame["trainable"]]
        cutoff = panel["week_start"].max() - pd.Timedelta(weeks=7)
        early, late = data[data["week_start"] < cutoff], data[data["week_start"] >= cutoff]
        make = CANDIDATES[self.forecaster]
        check = make().fit(early, early["units"].to_numpy(dtype=float))
        error = relative_error_by_volume(late.assign(prediction=check.predict(as_forecast(late))))
        model = make().fit(data, data["units"].to_numpy(dtype=float))
        base = forecast_next_weeks(model, panel).groupby("product_id")["forecast_units"].sum()

        year = records[records["week"] > records["week"].max() - 52].assign(
            net=lambda d: d["list_price"] * (1 - d["discount"]),
            margin=lambda d: 1 - d["unit_cost"] / d["list_price"],
        )
        by_product = year.groupby("product_id")
        recent = records[records["week"] > records["week"].max() - 13]
        products = quote.merge(
            self.catalogue[["product_id", "variable_cost", "lead_time_weeks"]], on="product_id"
        ).merge(estimates.drop(columns="category_id"), on="product_id")
        ids = products["product_id"]
        elasticity = products["elasticity"]
        last = panel.drop_duplicates("product_id", keep="last").set_index("product_id")
        # The forecast assumes last week's price and rivals; move it to today's quote.
        rival = products["competitor_price"].fillna(ids.map(last["competitor_price"]))
        products = products.assign(
            current_price=products["list_price"],
            price_realization=1.0,
            competitor_avg_price=products["competitor_price"],
            competitor_count=products["competitor_price"].notna() * 3,
            competitor_last_seen=MONDAY,
            units_13w=ids.map(recent.groupby("product_id")["units"].sum()),
            base_units=ids.map(base).fillna(0.0)
            * (products["list_price"] / ids.map(last["list_price"])) ** elasticity
            * (rival / ids.map(last["competitor_price"])) ** products["cross_elasticity"],
            available_units=available_supply(
                products["on_hand"], products["on_order"], products["lead_time_weeks"], CYCLE_WEEKS
            ),
            min_observed_price=ids.map(by_product["net"].min()),
            max_observed_price=ids.map(by_product["list_price"].max()),
            usual_cost=ids.map(by_product["unit_cost"].median()),
            reference_price=usual_margin_price(
                products["unit_cost"], ids.map(by_product["margin"].median())
            ),
        )
        products["demand_error"] = demand_error_for(products["base_units"], error)
        products["data_quality_flag"] = data_quality_flags(products, MONDAY)
        # Cost at the time of the last price change, for rules that react to cost jumps.
        products["cost_at_last_price"] = ids.map(cost_at_last_price(records)).fillna(
            products["unit_cost"]
        )
        return products

    def prices(self, records: pd.DataFrame, quote: pd.DataFrame, seed: int) -> pd.DataFrame:
        """Recommendations for every product; reviewed items keep their price."""
        products = self.inputs(records, quote)
        try:
            result = optimize_prices(products, self.policy, n_draws=100, seed=seed)
        except InfeasiblePortfolioError:
            return pd.DataFrame(
                {"price": quote["list_price"], "projected": 0.0, "action": "infeasible"}
            )
        applied = result["action"].isin(["increase", "decrease"])
        return pd.DataFrame(
            {
                "price": np.where(applied, result["recommended_price"], result["current_price"]),
                "projected": np.where(applied, result["profit_impact"], 0.0),
                "action": result["action"],
            }
        )


def cost_at_last_price(records: pd.DataFrame) -> pd.Series:
    """Unit cost in the week each product's present list price took effect."""
    ordered = records.sort_values(["product_id", "week"])
    changed = ordered.groupby("product_id")["list_price"].diff().fillna(1.0).abs() > 1e-6
    return ordered[changed].groupby("product_id")["unit_cost"].last()


def observe(week: int, quote: pd.DataFrame, price: np.ndarray, outcome: pd.DataFrame):
    """One more week of company records."""
    return pd.DataFrame(
        {
            "product_id": quote["product_id"],
            "week": week,
            "units": outcome["units"].to_numpy(),
            "list_price": price,
            "discount": quote["discount"],
            "unit_cost": quote["unit_cost"],
            "competitor_price": quote["competitor_price"],
            "on_hand_start": quote["on_hand"],
            "stockout": outcome["stockout"].to_numpy(),
        }
    )


def run_once(
    world: World, contestant: str, luck: int, forecaster: str, shared_error: float
) -> dict[str, object]:
    """One contestant through the 24 test weeks."""
    world.reset(luck)
    catalogue, records = world.catalogue, world.history
    truth = world.true_elasticity if contestant == INFORMED else None
    policy, system = PricingPolicy(), PricePilotPricing(catalogue, forecaster, shared_error, truth)
    first_week = int(records["week"].max()) + 1
    year = records[records["week"] >= first_week - 52]
    usual = (1 - year["unit_cost"] / year["list_price"]).groupby(year["product_id"]).median()
    usual = usual.reindex(catalogue["product_id"]).to_numpy()
    totals = dict.fromkeys(("units", "revenue", "contribution"), 0.0)
    changes, projected, first_block, actions = 0, 0.0, 0.0, []
    for t in range(EVALUATION_WEEKS):
        quote = world.quote()
        current = quote["list_price"].to_numpy(dtype=float)
        price = current
        if contestant == MANAGERS:
            price = np.asarray(world.management_prices(), dtype=float)
        elif t % CYCLE_WEEKS == 0 and contestant == COST_PLUS:
            price = limited(quote["unit_cost"].to_numpy() / (1 - usual), current, policy)
        elif t % CYCLE_WEEKS == 0 and contestant in (PRICEPILOT, INFORMED):
            decision = system.prices(records, quote, seed=100 * luck + t)
            price = decision["price"].to_numpy(dtype=float)
            actions.append(decision["action"].value_counts().to_dict())
            projected += decision["projected"].sum() if t == 0 else 0.0
        changes += int((np.abs(price - current) > 0.004).sum())
        outcome = world.step(price)
        for key in totals:
            totals[key] += float(outcome[key].sum())
        first_block += float(outcome["contribution"].sum()) if t < CYCLE_WEEKS else 0.0
        records = pd.concat(
            [records, observe(first_week + t, quote, price, outcome)], ignore_index=True
        )
    return {
        "contestant": contestant,
        "luck": luck,
        **totals,
        "price_changes": changes,
        "net_contribution": totals["contribution"] - REPRICING_COST * changes,
        "later_contribution": float(world.later_contribution()),
        "first_block_contribution": first_block,
        "projected_first_gain": projected,
        "actions": json.dumps(actions),
    }


def run_market(
    path: Path,
    index: int,
    market_seed: int,
    lucks: tuple[int, ...] = LUCK_SEEDS,
    informed: bool = False,
) -> tuple[list[dict], dict]:
    """All contestants and luck seeds in one market, plus the accuracy of the first estimates."""
    with threadpool_limits(1):
        world = load_worlds(path)[index](market_seed)
        world.reset(LUCK_SEEDS[0])
        panel = to_panel(world.catalogue, world.history)
        chosen = train_and_select(panel, FORECASTERS)
        shared_error = supplier_bootstrap(panel, draws=60)["std_error"]
        products = estimate_elasticities(panel, False, shared_error).products
        truth = np.asarray(world.true_elasticity(), dtype=float)
        estimate = products["elasticity"].to_numpy()
        low, high = products["ci_low"].to_numpy(), products["ci_high"].to_numpy()
        base = {"world": index + 1, "name": world.name, "market": market_seed}
        test = chosen.comparison.set_index("model")["test_wape_4w"]
        accuracy = {
            **base,
            "true_mean": truth.mean(),
            "estimated_mean": estimate.mean(),
            "shared_std_error": shared_error,
            "mean_absolute_error": np.abs(estimate - truth).mean(),
            "rank_correlation": pd.Series(estimate).corr(pd.Series(truth), method="spearman"),
            "interval_coverage": ((low <= truth) & (truth <= high)).mean(),
            "low_reliability": (products["reliability"] == "low").mean(),
            "forecaster": chosen.model_name,
            "forecast_error_4w": test[chosen.model_name],
            "naive_error_4w": test["Seasonal naive"],
        }
        rows = [
            base | run_once(world, contestant, luck, chosen.model_name, shared_error)
            for luck in lucks
            for contestant in (
                MANAGERS,
                COST_PLUS,
                FIXED,
                PRICEPILOT,
                *([INFORMED] if informed else []),
            )
        ]
    return rows, accuracy


def summarize(runs: pd.DataFrame) -> pd.DataFrame:
    """Paired comparison with the managers, by market type and contestant."""
    keys = ["world", "name", "market", "luck"]
    wide = runs.set_index([*keys, "contestant"])
    managers = wide.xs(MANAGERS, level="contestant")
    fixed = wide.xs(FIXED, level="contestant")
    rows = []
    for (index, name, contestant), group in runs.groupby(
        ["world", "name", "contestant"], sort=False
    ):
        if contestant == MANAGERS:
            continue
        group = group.set_index(keys)
        ours, hold = managers.loc[group.index], fixed.loc[group.index]
        gain = group["net_contribution"] / ours["net_contribution"] - 1
        realised = (group["first_block_contribution"] - hold["first_block_contribution"]).mean()
        rows.append(
            {
                "world": index,
                "name": name,
                "contestant": contestant,
                "net_contribution_change": gain.mean(),
                "worst_run": gain.min(),
                "share_of_runs_better": (gain > 0).mean(),
                "units_change": (group["units"] / ours["units"] - 1).mean(),
                "later_contribution_change": (
                    group["later_contribution"] / ours["later_contribution"] - 1
                ).mean(),
                "price_changes": group["price_changes"].mean(),
                "managers_price_changes": ours["price_changes"].mean(),
                "projected_first_gain": group["projected_first_gain"].mean(),
                "realised_first_gain": realised,
            }
        )
    return pd.DataFrame(rows)


def main() -> None:
    """Run every market in parallel and save runs, summary, accuracy and settings."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("worlds", type=Path)
    parser.add_argument("--set", default="development", choices=["development", "holdout"])
    parser.add_argument("--label", required=True)
    parser.add_argument("--workers", type=int, default=default_workers())
    parser.add_argument("--quick", action="store_true", help="one luck seed, for development")
    parser.add_argument(
        "--informed", action="store_true", help="add a run that knows the true elasticities"
    )
    args = parser.parse_args()
    lucks = LUCK_SEEDS[:1] if args.quick else LUCK_SEEDS
    count = len(load_worlds(args.worlds))
    with worker_pool(args.workers) as pool:
        jobs = [
            pool.submit(run_market, args.worlds, index, seed, lucks, args.informed)
            for index in range(count)
            for seed in MARKET_SEEDS
        ]
        results = [job.result() for job in jobs]
    runs = pd.DataFrame([row for rows, _ in results for row in rows])
    accuracy = pd.DataFrame([a for _, a in results])
    summary = summarize(runs)
    folder = OUTPUT / f"{args.set}_{args.label}"
    folder.mkdir(parents=True, exist_ok=True)
    runs.round(4).to_csv(folder / "runs.csv", index=False)
    summary.round(5).to_csv(folder / "summary.csv", index=False)
    accuracy.round(4).to_csv(folder / "accuracy.csv", index=False)
    policy = PricingPolicy().model_dump(mode="json")
    settings = {
        "worlds_sha256": hashlib.sha256(args.worlds.read_bytes()).hexdigest(),
        "policy_sha256": hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest(),
        "code": subprocess.run(
            ["git", "describe", "--always", "--dirty"], capture_output=True, text=True, check=False
        ).stdout.strip(),
        "market_seeds": MARKET_SEEDS,
        "luck_seeds": lucks,
        "repricing_cost": REPRICING_COST,
        "policy": policy,
    }
    (folder / "settings.json").write_text(json.dumps(settings, indent=2) + "\n")
    print(summary.drop(columns="name").round(3).to_string(index=False))
    print(accuracy.drop(columns="name").round(2).to_string(index=False))


if __name__ == "__main__":
    main()
