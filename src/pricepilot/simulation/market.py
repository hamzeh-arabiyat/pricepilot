"""Simulate the market: costs, competitor prices, our prices, demand and inventory.

Array convention: ``P`` products x ``R`` regions x ``T`` weeks.

Structural demand equation (the ground truth)::

    log E[D_irt] = a_i + r_ir + season_irt + trend_ct + event_irt + xi_it
                 + e_i * log(p_it / p_i0) + g_i * log(c_it / c_i0) + b * promo_it

``xi`` is seen by management when it sets prices but never recorded, so a naive regression of
units on price is biased towards zero. Cost changes move price but not demand directly, which
is what the instrumental-variable estimator exploits.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pricepilot.simulation.parameters import (
    BRAND_TIER_SHARE,
    BRAND_TIERS,
    CATEGORIES,
    COMPETITORS,
    PART_COST_SIGMA,
    REGIONS,
    RETURN_RATES,
    SimulationConfig,
)

WEEKS_PER_YEAR = 52.18


def _empty() -> np.ndarray:
    return np.empty((0, 0, 0))


@dataclass
class Market:
    """Everything the simulator knows, observable or not."""

    config: SimulationConfig
    weeks: pd.DatetimeIndex
    products: pd.DataFrame
    suppliers: pd.DataFrame
    unit_cost: np.ndarray  # P x T
    list_price: np.ndarray  # P x T
    price_review: np.ndarray  # P x T bool, weeks in which management revisits a price
    price_noise: np.ndarray  # P x T, discretion in each management decision
    promo_discount: np.ndarray  # P x T
    promotions: pd.DataFrame
    promotion_products: pd.DataFrame
    competitor_price: np.ndarray  # C x P x T, NaN where not carried
    competitor_mean: np.ndarray  # P x T
    launched: np.ndarray  # P x T bool
    # --- hidden from the analytics layer ---
    elasticity: np.ndarray
    cross_elasticity: np.ndarray
    log_base: np.ndarray  # P x R x T, demand excluding price terms and xi
    xi: np.ndarray  # P x T
    latent_demand: np.ndarray  # P x R x T, demand before stockouts
    events: list[dict] = field(default_factory=list)
    # --- inventory outcomes ---
    # Filled by simulate_inventory. Nothing reads a market before that step.
    sales: np.ndarray = field(default_factory=_empty)
    on_hand_start: np.ndarray = field(default_factory=_empty)
    on_hand_end: np.ndarray = field(default_factory=_empty)
    received: np.ndarray = field(default_factory=_empty)
    on_order: np.ndarray = field(default_factory=_empty)

    @property
    def net_price(self) -> np.ndarray:
        """List price after promotions, before customer-specific discounts."""
        return self.list_price * (1 - self.promo_discount)


def retail_round(price: np.ndarray) -> np.ndarray:
    """Round to a .99 price point (.49/.99 below $20)."""
    price = np.asarray(price, dtype=float)
    low = np.round(price * 2) / 2 - 0.01
    high = np.round(price) - 0.01
    return np.maximum(np.where(price < 20, low, high), 0.99)


def _ar1(rng: np.random.Generator, shape: tuple[int, int], phi: float, sd: float) -> np.ndarray:
    """Stationary AR(1) paths along the last axis with marginal standard deviation ``sd``."""
    out = np.empty(shape)
    out[:, 0] = rng.normal(0, sd, shape[0])
    innovations = rng.normal(0, sd * np.sqrt(1 - phi**2), shape)
    for t in range(1, shape[1]):
        out[:, t] = phi * out[:, t - 1] + innovations[:, t]
    return out


def _make_catalogue(cfg: SimulationConfig, rng: np.random.Generator) -> tuple:
    n_suppliers = 24 if cfg.n_products >= 500 else 12
    suppliers = pd.DataFrame(
        {
            "supplier_id": np.arange(1, n_suppliers + 1),
            "supplier_name": [f"Supplier {i:02d} (synthetic)" for i in range(1, n_suppliers + 1)],
            "country": rng.choice(["US", "MX", "TW", "DE", "KR"], n_suppliers),
            "lead_time_weeks": rng.integers(2, 6, n_suppliers),
        }
    )
    shares = np.array([c.share for c in CATEGORIES])
    counts = np.floor(shares / shares.sum() * cfg.n_products).astype(int)
    counts[: cfg.n_products - counts.sum()] += 1

    rows = []
    for cat_id, (spec, count) in enumerate(zip(CATEGORIES, counts, strict=True), start=1):
        parts = list(spec.parts.items())
        tiers = rng.choice(list(BRAND_TIER_SHARE), count, p=list(BRAND_TIER_SHARE.values()))
        for k in range(count):
            brands, cost_mult, markup_mult, shift = BRAND_TIERS[tiers[k]]
            part, typical_cost = parts[k % len(parts)]
            cost = typical_cost * cost_mult * np.exp(rng.normal(0, PART_COST_SIGMA))
            rows.append(
                {
                    "sku": f"{spec.code}-{k + 1:04d}",
                    "product_name": f"{rng.choice(brands)} {part} {rng.integers(100, 999)}",
                    "category_id": cat_id,
                    "supplier_id": int(rng.integers(1, n_suppliers + 1)),
                    "brand_tier": tiers[k],
                    "base_cost": round(float(cost), 2),
                    # freight, picking and packing: grows slowly with item value
                    "variable_cost": round(0.60 + 0.045 * float(cost), 2),
                    "markup": spec.markup
                    * markup_mult
                    * np.exp(rng.normal(0, cfg.markup_dispersion)),
                    "market_markup": spec.markup * markup_mult,
                    "elasticity": min(
                        spec.elasticity + shift + rng.normal(0, cfg.elasticity_sd), -1.05
                    ),
                    "cross_elasticity": max(
                        spec.cross_elasticity + rng.normal(0, cfg.cross_elasticity_sd), 0.05
                    ),
                    "base_units": spec.weekly_units * np.exp(rng.normal(0, 0.85)),
                }
            )
    products = pd.DataFrame(rows)
    products.insert(0, "product_id", np.arange(1, len(products) + 1))
    launch = np.zeros(len(products), dtype=int)
    new = rng.choice(len(products), int(0.06 * len(products)), replace=False)
    launch[new] = rng.integers(20, 70, len(new))
    products["launch_week"] = launch
    return products, suppliers


def _simulate_costs(
    cfg: SimulationConfig, products: pd.DataFrame, n_suppliers: int, rng: np.random.Generator
) -> tuple[np.ndarray, list[dict]]:
    """Landed cost paths: supplier announcements, category commodity drift, small SKU steps."""
    n, t_max = len(products), cfg.n_weeks
    log_cost = np.zeros((n, t_max))
    events = []
    supplier = products["supplier_id"].to_numpy()
    for s in range(1, n_suppliers + 1):
        for week in np.sort(rng.choice(np.arange(8, t_max - 4), rng.integers(2, 5), False)):
            pct = rng.uniform(0.04, 0.13) * (1 if rng.random() < 0.8 else -0.7)
            affected = (supplier == s) & (rng.random(n) < 0.8)
            log_cost[affected, week:] += np.log1p(pct)
            events.append(
                {"type": "supplier_cost_change", "supplier_id": s, "week": int(week), "pct": pct}
            )
    commodity = np.cumsum(rng.normal(0, 0.004, (len(CATEGORIES), t_max)), axis=1)
    log_cost += commodity[products["category_id"].to_numpy() - 1]
    for i in range(n):  # SKU-specific renegotiations
        for week in rng.choice(np.arange(4, t_max), rng.integers(1, 4), False):
            log_cost[i, week:] += rng.normal(0, 0.035)
    # Costs are contract prices: they change at the first week of each 4-week period.
    log_cost = log_cost[:, (np.arange(t_max) // 4) * 4]
    return np.round(products["base_cost"].to_numpy()[:, None] * np.exp(log_cost), 2), events


def _simulate_competitors(
    cfg: SimulationConfig, products: pd.DataFrame, unit_cost: np.ndarray, rng: np.random.Generator
) -> tuple[np.ndarray, list[dict]]:
    n, t_max = unit_cost.shape
    category = products["category_id"].to_numpy()
    reference = products["base_cost"].to_numpy() * (1 + products["market_markup"].to_numpy())
    reference = reference * np.exp(rng.normal(0, 0.06, n))
    cost_index = unit_cost / unit_cost[:, [0]]
    prices = np.empty((len(COMPETITORS), n, t_max))
    events = []
    for c, (name, (position, carried, _)) in enumerate(COMPETITORS.items()):
        noise = _ar1(rng, (n, t_max), 0.9, 0.04)
        log_p = np.log(reference * position)[:, None] + 0.6 * np.log(cost_index) + noise
        for _ in range(4):  # category-wide discount campaigns
            week, length = int(rng.integers(6, t_max - 6)), int(rng.integers(3, 9))
            cat, depth = int(rng.integers(1, len(CATEGORIES) + 1)), rng.uniform(0.08, 0.18)
            log_p[category == cat, week : week + length] += np.log1p(-depth)
            events.append(
                {
                    "type": "competitor_price_cut",
                    "competitor": name,
                    "category_id": cat,
                    "week": week,
                    "weeks": length,
                    "pct": -depth,
                }
            )
        # Competitors reprice every other week.
        prices[c] = np.round(np.exp(log_p)[:, (np.arange(t_max) // 2) * 2], 2)
        prices[c, rng.random(n) > carried] = np.nan
    uncovered = np.isnan(prices[:, :, 0]).all(axis=0)
    prices[0, uncovered] = np.round(reference[uncovered, None] * cost_index[uncovered] ** 0.6, 2)
    return prices, events


# name, (month, day), weeks, share of eligible SKUs, category codes (None = all)
_CAMPAIGNS = (
    ("Spring Riding Season", (4, 6), 3, 0.30, ("MOT", "TIR", "OIL")),
    ("Memorial Day Sale", (5, 18), 2, 0.22, None),
    ("Independence Day Sale", (6, 29), 2, 0.22, None),
    ("Labor Day Sale", (8, 31), 2, 0.20, None),
    ("Winter Readiness", (10, 12), 3, 0.30, ("BAT", "TIR", "COL")),
    ("Black Friday", (11, 23), 2, 0.35, None),
)


def _simulate_promotions(
    cfg: SimulationConfig, products: pd.DataFrame, weeks: pd.DatetimeIndex, rng: np.random.Generator
) -> tuple[np.ndarray, pd.DataFrame, pd.DataFrame]:
    n, t_max = len(products), cfg.n_weeks
    discount = np.zeros((n, t_max))
    codes = products["sku"].str[:3].to_numpy()
    promos: list[tuple] = []
    links: list[tuple] = []

    def add(name: str, start: int, length: int, members: np.ndarray) -> None:
        length = min(length, t_max - start)
        free = members[discount[members, start : start + length].max(axis=1) == 0]
        if len(free) == 0:
            return
        depth = np.round(rng.uniform(0.06, 0.22, len(free)), 2)
        discount[free, start : start + length] = depth[:, None]
        promo_id = len(promos) + 1
        end = weeks[start] + pd.Timedelta(days=7 * length - 1)
        promos.append((promo_id, name, weeks[start].date(), end.date()))
        links.extend((promo_id, int(i) + 1, float(d)) for i, d in zip(free, depth, strict=True))

    for year in sorted(set(weeks.year)):
        for name, (month, day), length, share, eligible in _CAMPAIGNS:
            start = int(weeks.searchsorted(pd.Timestamp(year, month, day)))
            if weeks[0] > pd.Timestamp(year, month, day) or start >= t_max:
                continue
            pool = np.arange(n) if eligible is None else np.flatnonzero(np.isin(codes, eligible))
            add(f"{name} {year}", start, length, pool[rng.random(len(pool)) < share])
    for k in range(16):  # tactical promotions at arbitrary times
        members = rng.choice(n, max(2, int(0.03 * n)), replace=False)
        add(f"Tactical Promo {k + 1:02d}", int(rng.integers(3, t_max - 3)), 2, members)

    return (
        discount,
        pd.DataFrame(promos, columns=["promotion_id", "promotion_name", "start_date", "end_date"]),
        pd.DataFrame(links, columns=["promotion_id", "product_id", "discount_pct"]),
    )


def _set_prices(
    cfg: SimulationConfig,
    products: pd.DataFrame,
    unit_cost: np.ndarray,
    competitor_mean: np.ndarray,
    xi: np.ndarray,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Management's historical pricing rule: sticky cost-plus with discretion.

    Prices are reviewed every 4-9 weeks. At a review they follow cost, partly follow
    competitors, and lean on the demand shock management can see (the endogeneity channel).
    Returns prices, review weeks and the random part of each decision.
    """
    n, t_max = unit_cost.shape
    cadence, offset = np.asarray(rng.integers(4, 10, n)), np.asarray(rng.integers(0, 9, n))
    noise = np.zeros((n, t_max))
    noise[:, 1:] = rng.normal(0, cfg.price_noise_sd, (t_max - 1, n)).T
    review = (np.arange(t_max)[None, :] + offset[:, None]) % cadence[:, None] == 0
    price = np.empty((n, t_max))
    price[:, 0] = retail_round(unit_cost[:, 0] * (1 + products["markup"].to_numpy()))
    for t in range(1, t_max):
        rival_move = competitor_mean[:, t] / competitor_mean[:, 0]
        target = management_price(cfg, products, unit_cost[:, t], rival_move, xi[:, t], noise[:, t])
        price[:, t] = np.where(review[:, t], target, price[:, t - 1])
    return price, review, noise


def management_price(
    cfg: SimulationConfig,
    products: pd.DataFrame,
    unit_cost: np.ndarray,
    rival_move: np.ndarray,
    shock: np.ndarray,
    noise: np.ndarray,
) -> np.ndarray:
    """The price management sets at a review, given what it sees in that week."""
    follow = rival_move**cfg.competitor_follow
    discretion = np.exp(cfg.price_on_shock * shock + noise)
    markup = products["markup"].to_numpy()
    return retail_round(unit_cost * (1 + markup) * follow * discretion)


def _demand_base(
    cfg: SimulationConfig, products: pd.DataFrame, weeks: pd.DatetimeIndex, rng: np.random.Generator
) -> tuple[np.ndarray, list[dict]]:
    """Everything in log demand except price terms and the unobserved shock."""
    n, t_max = len(products), cfg.n_weeks
    category = products["category_id"].to_numpy() - 1
    week_of_year = weeks.isocalendar().week.to_numpy(dtype=float)
    base = np.log(products["base_units"].to_numpy())[:, None, None] + np.zeros(
        (n, len(REGIONS), t_max)
    )
    years = np.arange(t_max) / WEEKS_PER_YEAR
    region_fit = rng.normal(0, 0.20, (n, len(REGIONS)))
    for r, (_, share, intensity) in enumerate(REGIONS.values()):
        for c, spec in enumerate(CATEGORIES):
            season = sum(
                amp * np.cos(2 * np.pi * (k + 1) * (week_of_year - peak) / WEEKS_PER_YEAR)
                for k, (amp, peak) in enumerate(spec.season)
            )
            rows = category == c
            base[rows, r] += np.log(share) + intensity * season + spec.annual_trend * years
        base[:, r] += region_fit[:, [r]]

    events = []
    for _ in range(8):  # temporary regional demand shocks (storms, plant closures, ...)
        c, r = int(rng.integers(len(CATEGORIES))), int(rng.integers(len(REGIONS)))
        week, length = int(rng.integers(4, t_max - 6)), int(rng.integers(2, 6))
        size = rng.uniform(0.2, 0.5) * rng.choice([1, -1])
        base[category == c, r, week : week + length] += size
        events.append(
            {
                "type": "demand_shock",
                "category_id": c + 1,
                "region": list(REGIONS)[r],
                "week": week,
                "weeks": length,
                "log_effect": float(size),
            }
        )
    launch = products["launch_week"].to_numpy()
    age = np.arange(t_max)[None, :] - launch[:, None]
    ramp = np.where(launch[:, None] > 0, np.log(np.clip((age + 1) / 9, 0.2, 1.0)), 0.0)
    return base + ramp[:, None, :], events


def _run_inventory(market: Market, rng: np.random.Generator) -> list[dict]:
    """Weekly (s, S) replenishment with lead times, shortages and over-buying."""
    demand = market.latent_demand
    n, n_regions, t_max = demand.shape
    supplier = market.products["supplier_id"].to_numpy()
    lead = market.suppliers["lead_time_weeks"].to_numpy()[supplier - 1]
    launched = market.launched
    typical = demand.sum(axis=2) / launched.sum(axis=1)[:, None]  # buyers know rough run-rates
    overbuy = np.where(rng.random((n, n_regions)) < 0.08, rng.uniform(2.5, 4.5, (n, n_regions)), 1)
    safety = rng.uniform(0.9, 1.6, (n, n_regions))

    disruptions = []
    extra_lead = np.zeros((n, t_max), dtype=int)
    for s in rng.choice(market.suppliers["supplier_id"], max(3, len(market.suppliers) // 4), False):
        week, length = int(rng.integers(10, t_max - 12)), int(rng.integers(4, 9))
        extra_lead[supplier == s, week : week + length] = int(rng.integers(4, 8))
        disruptions.append(
            {"type": "supply_disruption", "supplier_id": int(s), "week": week, "weeks": length}
        )

    horizon = t_max + 24
    pipeline = np.zeros((n, n_regions, horizon))
    on_hand = np.ceil(typical * (lead[:, None] + 5) * safety * overbuy)
    shape = (n, n_regions, t_max)
    sales, start_qty, end_qty = np.zeros(shape), np.zeros(shape), np.zeros(shape)
    received, on_order = np.zeros(shape), np.zeros(shape)
    recent = typical.copy()
    rows = np.arange(n)
    for t in range(t_max):
        live = launched[:, t][:, None]
        received[:, :, t] = pipeline[:, :, t] * live
        on_hand = on_hand + received[:, :, t]
        start_qty[:, :, t] = on_hand * live
        sales[:, :, t] = np.minimum(demand[:, :, t], on_hand) * live
        on_hand = on_hand - sales[:, :, t]
        end_qty[:, :, t] = on_hand * live
        if t > 0:  # initial stock of a product launched mid-history is a receipt that week
            launching = live & ~launched[:, t - 1][:, None]
            received[:, :, t] = np.where(launching, start_qty[:, :, t], received[:, :, t])
        recent = 0.85 * recent + 0.15 * np.where(live, sales[:, :, t], recent)
        outstanding = pipeline[:, :, t + 1 :].sum(axis=2)
        rate = 0.5 * recent + 0.5 * typical
        reorder_point = rate * (lead[:, None] + 1.5) * safety
        target = rate * (lead[:, None] + 6) * safety * overbuy
        qty = np.where(
            (on_hand + outstanding <= reorder_point) & live,
            np.ceil(target - on_hand - outstanding),
            0,
        )
        arrival = t + lead + extra_lead[:, t]
        pipeline[rows[:, None], np.arange(n_regions)[None, :], arrival[:, None]] += qty
        on_order[:, :, t] = (outstanding + qty) * live
    market.sales, market.on_hand_start, market.on_hand_end = sales, start_qty, end_qty
    market.received, market.on_order = received, on_order
    return disruptions


def simulate_market(cfg: SimulationConfig) -> Market:
    """Run the full data-generating process. Same config and seed give identical output."""
    root = np.random.SeedSequence(cfg.seed)
    rngs = [np.random.default_rng(s) for s in root.spawn(8)]
    weeks = pd.date_range(cfg.start, periods=cfg.n_weeks, freq="7D")

    products, suppliers = _make_catalogue(cfg, rngs[0])
    unit_cost, cost_events = _simulate_costs(cfg, products, len(suppliers), rngs[1])
    competitor_price, competitor_events = _simulate_competitors(cfg, products, unit_cost, rngs[2])
    competitor_mean = np.nanmean(competitor_price, axis=0)
    discount, promotions, promotion_products = _simulate_promotions(cfg, products, weeks, rngs[3])
    xi = _ar1(rngs[4], (len(products), cfg.n_weeks), cfg.shock_persistence, cfg.shock_sd)
    list_price, price_review, price_noise = _set_prices(
        cfg, products, unit_cost, competitor_mean, xi, rngs[5]
    )
    log_base, demand_events = _demand_base(cfg, products, weeks, rngs[6])

    launched = np.arange(cfg.n_weeks)[None, :] >= products["launch_week"].to_numpy()[:, None]
    links = promotion_products
    launch_dates = weeks[products["launch_week"].to_numpy()]
    promo_start = promotions.set_index("promotion_id")["start_date"]
    valid = (
        pd.to_datetime(links["promotion_id"].map(promo_start)).to_numpy()
        >= (launch_dates[links["product_id"].to_numpy() - 1])
    )
    promotion_products = links[valid].reset_index(drop=True)
    starts_promo = {(p, i) for p, i in zip(links["promotion_id"], links["product_id"], strict=True)}
    kept = set(
        zip(promotion_products["promotion_id"], promotion_products["product_id"], strict=True)
    )
    for promo_id, product_id in starts_promo - kept:  # not on sale yet: cancel the discount
        promo = promotions.loc[promotions["promotion_id"] == promo_id].iloc[0]
        window = (weeks >= pd.Timestamp(promo["start_date"])) & (
            weeks <= pd.Timestamp(promo["end_date"])
        )
        discount[product_id - 1, window] = 0

    market = Market(
        config=cfg,
        weeks=weeks,
        products=products,
        suppliers=suppliers,
        unit_cost=unit_cost,
        list_price=list_price,
        price_review=price_review,
        price_noise=price_noise,
        promo_discount=discount,
        promotions=promotions,
        promotion_products=promotion_products,
        competitor_price=competitor_price,
        competitor_mean=competitor_mean,
        launched=launched,
        elasticity=products["elasticity"].to_numpy(),
        cross_elasticity=products["cross_elasticity"].to_numpy(),
        log_base=log_base,
        xi=xi,
        latent_demand=np.empty(0),
        events=cost_events + competitor_events + demand_events,
    )
    mean = expected_demand(
        market, market.net_price, market.competitor_mean, market.promo_discount > 0
    )
    size = 1 / cfg.dispersion
    gamma = rngs[7].gamma(size, 1 / size, mean.shape)
    market.latent_demand = rngs[7].poisson(mean * gamma) * launched[:, None, :]
    market.events += _run_inventory(market, rngs[7])
    return market


def return_rates(market: Market) -> np.ndarray:
    """True share of each product's units that customers send back."""
    codes = [CATEGORIES[c - 1].code for c in market.products["category_id"]]
    spread = np.random.default_rng([market.config.seed, 176]).normal(0, 0.3, len(codes))
    return np.array([RETURN_RATES[c] for c in codes]) * np.exp(spread)


def expected_demand(
    market: Market,
    net_price: np.ndarray,
    competitor_mean: np.ndarray,
    promo: np.ndarray,
    weeks: slice = slice(None),
) -> np.ndarray:
    """Structural mean demand (P x R x T) for arbitrary prices over a window of weeks."""
    ref_price = market.list_price[:, [0]]
    ref_competitor = market.competitor_mean[:, [0]]
    log_mean = (
        market.log_base[:, :, weeks]
        + (
            market.xi[:, weeks]
            + market.elasticity[:, None] * np.log(net_price / ref_price)
            + market.cross_elasticity[:, None] * np.log(competitor_mean / ref_competitor)
            + market.config.promo_lift * promo
        )[:, None, :]
    )
    return np.exp(log_mean)
