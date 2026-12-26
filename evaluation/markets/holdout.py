"""Sealed test markets for a small automotive and motorcycle parts distributor.

One engine (``_Market``) runs both the recorded history and the evaluation, so managers in the past
worked in exactly the market the evaluated system meets. Subclasses change parameters and a few hooks.

Order of events in a week: deliveries are in, a quote is available, a list price is set, customers buy,
the buyer reorders, then costs, rivals, shocks and customers' habits move on to the next week.
All randomness is drawn before the weeks are played and never depends on prices.
Prices, costs and rivals are handled in logs; ``cpi`` is the log general price level.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
from scipy import special

from evaluation.interface import (
    CATALOGUE_COLUMNS,
    EVALUATION_WEEKS,
    HISTORY_COLUMNS,
    HISTORY_WEEKS,
    OUTCOME_COLUMNS,
    QUOTE_COLUMNS,
    World,
)

BURN_IN = 30  # unrecorded weeks that settle stock, prices and shocks
LATER_WEEKS = 13
LATER_DRAWS = 8
MAX_WAIT = 30  # longest possible delivery time in weeks

# category: (item noun, seasonal swing, week of the peak)
CATEGORIES = {
    "Brakes": ("Brake pad set", 0.10, 40),
    "Filters": ("Filter", 0.08, 16),
    "Batteries": ("Battery", 0.32, 2),
    "Lighting": ("Lamp", 0.22, 48),
    "Suspension": ("Suspension arm", 0.10, 14),
    "Chains and sprockets": ("Chain kit", 0.38, 20),
    "Tyres": ("Motorcycle tyre", 0.40, 18),
    "Engine parts": ("Gasket set", 0.12, 24),
    "Oils and fluids": ("Oil", 0.15, 17),
    "Rider accessories": ("Rider accessory", 0.35, 22),
}


def _poisson(u: np.ndarray, mean: np.ndarray) -> np.ndarray:
    """Poisson quantile: the same ``u`` gives the same customers whatever the price."""
    mean = np.maximum(mean, 1e-9)
    k = np.maximum(np.ceil(special.pdtrik(u, mean)), 0)
    below = np.maximum(k - 1, 0)
    return np.where(special.pdtr(below, mean) >= u, below, k)


def _price_point(p: np.ndarray) -> np.ndarray:
    """Nearest usual shelf price: 7.49, 23.95, 119.00."""
    small = np.maximum(np.round(p * 2) / 2, 0.5) - 0.01
    middle = np.round(p) - 0.05
    large = np.round(p / 5) * 5 - 1
    return np.round(np.where(p < 10, small, np.where(p < 100, middle, large)), 2)


def _copy(st: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(**{k: v.copy() if isinstance(v, np.ndarray) else v for k, v in vars(st).items()})


class _Market(World):
    # --- products
    volume, volume_sd, volume_range = 4.0, 0.9, (0.3, 32.0)  # weekly units at the usual price
    elasticity, elasticity_sd, elasticity_range = 2.6, 0.25, (1.2, 5.0)
    curvature = 2.5  # demand becomes more elastic above the usual price
    n_suppliers, new_share, last_launch = 9, 0.06, 92
    return_rate = 0.015
    # --- demand
    shock_sd, shock_keep = 0.22, 0.94  # persistent product shocks
    group_sd = 0.08  # persistent category shocks
    lumpiness = 0.15  # variance of week-to-week order size noise
    rival_pull = 0.5  # effect of rivals' prices on our sales
    promo_rate, promo_lift = 0.07, 1.2
    # --- costs and rivals
    inflation, cost_sd, list_every = 0.025, 0.005, 13
    rival_react, rival_speed, rival_sd = 0.15, 0.15, 0.03
    tracked, seen, rival_error = 0.85, 0.85, 0.025
    # --- managers and buyer
    knows, markup_sd = 0.4, 0.08  # how far markups follow true price sensitivity
    review, reacts, rival_weight, smallest_move = 0.10, 0.12, 0.2, 0.025
    cover = 6.0
    anchor_at_best = False

    # ------------------------------------------------------------------ setting up
    def __init__(self, market_seed: int, n_products: int = 300) -> None:
        self.seed, self.n = int(market_seed), int(n_products)
        rng = np.random.default_rng([self.seed, 71, sum(map(ord, type(self).__name__))])
        self._products(rng)
        self._extra_products(rng)
        self._markups(rng)
        self.ex = self._draw(rng, BURN_IN + HISTORY_WEEKS + 1)
        self.st = self._first_state(rng)
        self._history = self._run_history()
        self._end = _copy(self.st)
        self.reset(0)

    def _products(self, rng) -> None:
        n = self.n
        names = list(CATEGORIES)
        self.n_cat = len(names)
        self.cat = rng.choice(self.n_cat, n, p=rng.dirichlet(np.full(self.n_cat, 8.0)))
        self.sup = (self.cat * 2 + rng.integers(0, 4, n)) % self.n_suppliers  # suppliers specialise
        dearness = rng.normal(0, 0.35, self.n_cat)
        self.cost0 = np.clip(np.exp(np.log(18) + dearness[self.cat] + rng.normal(0, 0.8, n)), 2.0, 320.0)
        self.var = np.round(0.45 + 0.045 * self.cost0 * np.exp(rng.normal(0, 0.15, n)), 2)
        size = np.log(self.volume) + self.volume_sd * rng.normal(size=n) - 0.25 * np.log(self.cost0 / 18)
        self.base = np.log(np.clip(np.exp(size), *self.volume_range))
        cat_e = rng.normal(0, 0.15, self.n_cat)
        self.e = np.clip(
            self.elasticity * np.exp(cat_e[self.cat] + self.elasticity_sd * rng.normal(size=n)),
            *self.elasticity_range,
        )
        self.believed_e = self.e  # what a perfectly informed manager would use
        self.lead = np.clip(rng.integers(1, 7, self.n_suppliers)[self.sup] + rng.integers(0, 2, n), 1, 8)
        self.launch = np.where(rng.random(n) < self.new_share, rng.integers(6, self.last_launch, n), 0)
        swing = np.array([CATEGORIES[c][1] for c in names])
        peak = np.array([CATEGORIES[c][2] for c in names])
        self.swing = swing[self.cat] * rng.uniform(0.7, 1.3, n)
        self.peak = peak[self.cat] + rng.normal(0, 1.5, n)
        self.pull = self.rival_pull * rng.uniform(0.6, 1.4, n)
        self.returns = np.clip(self.return_rate * np.exp(rng.normal(0, 0.4, n)), 0, 0.15)
        self.rival_gap = rng.normal(0.0, 0.06, n)  # rivals' usual position against us
        self.is_tracked = rng.random(n) < self.tracked
        self.pack = np.select([np.exp(self.base) > 15, np.exp(self.base) > 5], [10, 5], 1)
        self.slot = np.zeros(n, int)  # products sharing a slot do not affect each other's sales
        codes = rng.choice(np.arange(1000, 9999), n, replace=False)
        self._catalogue = pd.DataFrame(
            {
                "product_id": np.arange(1, n + 1),
                "product_name": [f"{CATEGORIES[names[c]][0]} {k}" for c, k in zip(self.cat, codes)],
                "category": [names[c] for c in self.cat],
                "supplier": [f"Supplier {s + 1:02d}" for s in self.sup],
                "launch_week": self.launch,
                "variable_cost": self.var,
                "lead_time_weeks": self.lead,
            }
        )[CATALOGUE_COLUMNS]

    def _extra_products(self, rng) -> None:
        """Hook: further product traits."""

    def _markups(self, rng) -> None:
        """Managers mix a category markup with what they know of each product."""
        best = np.log(np.clip(self.believed_e / (self.believed_e - 1), 1.22, 1.92))
        usual = np.array([best[self.cat == c].mean() if (self.cat == c).any() else 0 for c in range(self.n_cat)])
        mix = self.knows * best + (1 - self.knows) * usual[self.cat]
        self.markup = np.clip(mix + rng.normal(0, self.markup_sd, self.n), np.log(1.2), np.log(1.95))
        unit = np.log(self.cost0 + self.var)
        self.anchor = unit + (best if self.anchor_at_best else self.markup)  # customers' usual price

    def _draw(self, rng, weeks: int) -> SimpleNamespace:
        """Everything random in the coming weeks, independent of prices."""
        n, s, c = self.n, self.n_suppliers, self.n_cat
        normal, uniform = rng.standard_normal, rng.random
        ex = SimpleNamespace(
            shock=normal((weeks, n)), group=normal((weeks, c)), group2=normal((weeks, c)),
            buy=np.clip(uniform((weeks, n)), 1e-6, 1 - 1e-6), returned=np.clip(uniform((weeks, n)), 1e-6, 1 - 1e-6),
            lump=rng.gamma(1 / self.lumpiness, self.lumpiness, (weeks, n)),
            sup_cost=normal((weeks, s)), own_cost=normal((weeks, n)), late=uniform((weeks, s)),
            rival=normal((weeks, n)), rival_moves=uniform((weeks, n)),
            look=normal((weeks, n)), miss=uniform((weeks, n)),
            meeting=uniform((weeks, n)), hunch=normal((weeks, n)),
        )  # fmt: skip
        # Two-week category campaigns planned in advance for part of the range.
        ex.promo = np.zeros((weeks, n))
        begins = uniform((weeks, c)) < self.promo_rate
        joins = uniform((weeks, n)) < 0.35
        depth = rng.choice([0.05, 0.10, 0.15, 0.20], (weeks, n), p=[0.25, 0.4, 0.25, 0.1])
        for w in range(weeks):
            hit = begins[w][self.cat] & joins[w]
            ex.promo[w : w + 2, hit] = depth[w, hit]
        return ex

    def _first_state(self, rng) -> SimpleNamespace:
        n = self.n
        rate = np.exp(self.base)
        st = SimpleNamespace(
            t=-BURN_IN, k=0, cpi=0.0,
            shock=self.shock_sd * rng.normal(size=n), group=self.group_sd * rng.normal(size=self.n_cat),
            sup_cost=np.zeros(self.n_suppliers), own_cost=np.zeros(n), cost=np.round(self.cost0, 2),
            rival=self.anchor + self.rival_gap, price=_price_point(np.exp(np.log(self.cost0 + self.var) + self.markup)),
            speed=rate.copy(), stock=np.ceil(rate * (self.lead + self.cover) + 1), pipe=np.zeros((MAX_WAIT + 1, n)),
            usual=self.anchor.copy(), habit=np.ones(n),
        )  # fmt: skip
        self._extra_state(st, rng)
        st.book = st.cost.copy()
        return st

    def _extra_state(self, st, rng) -> None:
        """Hook: further state."""

    def _run_history(self) -> pd.DataFrame:
        rows = []
        while self.st.t < HISTORY_WEEKS:
            q, week = self.quote(), self.st.t
            price = self.management_prices()
            out = self.step(price)
            if week >= 0:
                on_sale = week >= self.launch
                rows.append(
                    pd.DataFrame(
                        {
                            "product_id": q.product_id, "week": week, "units": out.units, "list_price": price,
                            "discount": q.discount, "unit_cost": q.unit_cost, "competitor_price": q.competitor_price,
                            "on_hand_start": q.on_hand, "stockout": out.stockout,
                        }
                    )[on_sale]
                )  # fmt: skip
        full = pd.concat(rows).sort_values(["product_id", "week"], ignore_index=True)
        return full[HISTORY_COLUMNS]

    # ------------------------------------------------------------------ public interface
    @property
    def catalogue(self) -> pd.DataFrame:
        return self._catalogue.copy()

    @property
    def history(self) -> pd.DataFrame:
        return self._history.copy()

    def reset(self, luck_seed: int) -> None:
        self.luck = int(luck_seed)
        rng = np.random.default_rng([self.seed, self.luck, 5])
        self.st = _copy(self._end)
        self.st.k = 0
        self.ex = self._draw(rng, EVALUATION_WEEKS + 2 * LATER_WEEKS)
        self._plan_events(self.st, rng)

    def quote(self) -> pd.DataFrame:
        st = self.st
        return pd.DataFrame(
            {
                "product_id": np.arange(1, self.n + 1),
                "list_price": st.price,
                "discount": self.ex.promo[st.k],
                "unit_cost": st.book,
                "competitor_price": self._observed_rival(st, self.ex),
                "on_hand": st.stock.astype(int),
                "on_order": st.pipe.sum(axis=0).astype(int),
            }
        )[QUOTE_COLUMNS]

    def management_prices(self) -> np.ndarray:
        return self._manage(self.st, self.ex)

    def step(self, list_price: np.ndarray) -> pd.DataFrame:
        units, revenue, contribution, short = self._play(self.st, self.ex, list_price)
        return pd.DataFrame(
            {
                "product_id": np.arange(1, self.n + 1),
                "units": units.astype(int),
                "revenue": revenue,
                "contribution": contribution,
                "stockout": short,
            }
        )[OUTCOME_COLUMNS]

    def true_elasticity(self) -> np.ndarray:
        """Numerical derivative of this week's expected demand, one price per linked group at a time."""
        st, h, out = self.st, 0.01, np.zeros(self.n)
        lp = np.log(st.price * (1 - self.ex.promo[st.k]))
        for s in np.unique(self.slot):
            move = h * (self.slot == s)
            slope = (self._response(lp + move, st) - self._response(lp - move, st)) / (2 * h)
            out = np.where(self.slot == s, slope, out)
        return out

    def later_contribution(self) -> float:
        total = 0.0
        for d in range(LATER_DRAWS):  # the same futures for every pricing policy
            rng = np.random.default_rng([self.seed, self.luck, self.st.t, d, 13])
            st, ex = _copy(self.st), self._draw(rng, LATER_WEEKS + 1)
            st.k = 0
            for _ in range(LATER_WEEKS):
                total += self._play(st, ex, self._manage(st, ex))[2].sum()
        return float(total / LATER_DRAWS)

    # ------------------------------------------------------------------ people in the company
    def _observed_rival(self, st, ex) -> np.ndarray:
        """Web and catalogue checks: noisy, and missing for some products and weeks."""
        seen = self.is_tracked & (ex.miss[st.k] < self.seen)
        return np.where(seen, np.round(np.exp(st.rival + self.rival_error * ex.look[st.k]), 2), np.nan)

    def _manage(self, st, ex) -> np.ndarray:
        """Occasional reviews: cost plus, nudged by felt demand and rivals, in limited steps."""
        rival = np.log(self._observed_rival(st, ex)) - self.rival_gap
        target = np.log(st.book + self.var) + self.markup
        target = np.where(np.isnan(rival), target, target + self.rival_weight * (rival - target))
        felt = 0.6 * (st.shock + st.group[self.cat]) + 0.12 * ex.hunch[st.k]
        scarce = st.stock < 1.5 * st.speed  # nearly out of stock: no hurry to be cheap
        gap = target + self.reacts * felt + 0.02 * scarce - np.log(st.price)
        meeting = ex.meeting[st.k]
        due = (meeting < self.review) | ((np.abs(gap) > 0.07) & (meeting < 3 * self.review))
        move = np.clip(0.8 * gap, -0.10, 0.12)
        new = _price_point(st.price * np.exp(move))
        return np.where(due & (np.abs(gap) > self.smallest_move), new, st.price)

    def _reorder(self, st, ex, units, short) -> None:
        """Reorder point and order-up-to level from recent sales, with some feel for the season."""
        wanted = np.where(short, np.maximum(1.25 * units, st.speed), units)
        selling = st.t >= self.launch
        st.speed = np.where(selling, st.speed + 0.14 * (wanted - st.speed), st.speed)
        ahead = np.exp(0.7 * (self._season(st.t + self.lead + 2) - self._season(st.t)))
        pace = np.maximum(st.speed * ahead, 0.04)
        position = st.stock + st.pipe.sum(axis=0)
        trigger = pace * (self.lead + 1) + 1.3 * np.sqrt(pace * (self.lead + 1)) + 0.5
        order = np.where((position <= trigger) & selling, trigger + pace * self.cover - position, 0)
        order = np.ceil(order * self._fill_rate(st) / self.pack) * self.pack
        wait = self.lead + (ex.late[st.k][self.sup] < 0.12) * 2 + self._extra_wait(st)
        np.add.at(st.pipe, (np.minimum(wait, MAX_WAIT), np.arange(self.n)), order)

    # ------------------------------------------------------------------ the market
    def _season(self, week) -> np.ndarray:
        return self.swing * np.cos(2 * np.pi * (week - self.peak) / 52)

    def _log_level(self, st) -> np.ndarray:
        """Log weekly demand before any price effect."""
        level = self.base + self._season(st.t) + st.shock + st.group[self.cat]
        age = st.t - self.launch
        known = 1 - 0.8 * np.exp(-np.maximum(age, 0) / 8)  # new products become known gradually
        return np.where(self.launch > 0, level + np.log(known), level)

    def _curve(self, lp, st, e) -> np.ndarray:
        x = lp - self.anchor - st.cpi
        return -e * x - 0.5 * self.curvature * np.maximum(x, 0) ** 2

    def _rival_effect(self, st) -> np.ndarray:
        return self.pull * (st.rival - self.anchor - self.rival_gap - st.cpi)

    def _response(self, lp, st) -> np.ndarray:
        """Hook: log effect of all prices ``lp`` (after promotion) on each product's demand."""
        return self._curve(lp, st, self.e) + self._rival_effect(st)

    def _play(self, st, ex, list_price):
        k = st.k
        price = np.maximum(np.asarray(list_price, dtype=float).reshape(self.n), 0.01)
        paid = price * (1 - ex.promo[k])
        lp = np.log(paid)
        log_rate = self._log_level(st) + self._response(lp, st) + self.promo_lift * ex.promo[k]
        rate = np.exp(np.clip(log_rate, -12, 7)) * ex.lump[k] * (st.t >= self.launch)
        wanted = _poisson(ex.buy[k], rate)
        units = np.minimum(wanted, st.stock)
        short = wanted > st.stock
        back = np.minimum(_poisson(ex.returned[k], units * self.returns), units)
        revenue = paid * (units - back)
        # A returned part is refunded, costs half the handling again and loses 35% of its value.
        contribution = revenue - (st.cost + self.var) * units + back * (0.65 * st.cost - 0.5 * self.var)
        st.price = price.copy()
        st.stock = st.stock - units
        self._reorder(st, ex, units, short)
        self._move_on(st, ex, lp, price)
        return units, revenue, contribution, short

    def _move_on(self, st, ex, lp, price) -> None:
        k, keep = st.k, self.shock_keep
        fresh = np.sqrt(1 - keep**2)
        st.shock = keep * st.shock + self.shock_sd * fresh * ex.shock[k]
        st.group = 0.95 * st.group + self.group_sd * np.sqrt(1 - 0.95**2) * ex.group[k]
        self._customers(st, ex, lp, price)
        st.cpi += self._inflation_now(st) / 52
        # Rivals follow costs and, partly, our own price; only some move each week.
        cost_push = 0.6 * (np.log(st.cost / self.cost0) - st.cpi)
        ours = self.rival_react * (np.log(price) - self.anchor - st.cpi)
        aim = self.anchor + self.rival_gap + st.cpi + cost_push + ours
        moves = ex.rival_moves[k] < self.rival_speed
        st.rival = st.rival + moves * (0.7 * (aim - st.rival) + self.rival_sd * ex.rival[k])
        # Suppliers' underlying costs wander; new price lists come out at intervals.
        st.sup_cost = 0.995 * st.sup_cost + self.cost_sd * ex.sup_cost[k]
        st.own_cost = 0.99 * st.own_cost + 0.6 * self.cost_sd * ex.own_cost[k]
        st.t += 1
        st.k += 1
        new_list = (st.t + 3 * self.sup) % self.list_every == 0
        level = st.cpi + st.sup_cost[self.sup] + st.own_cost + self._surcharge(st)
        st.cost = np.where(new_list, np.round(self.cost0 * np.exp(level), 2), st.cost)
        self._update_book(st, ex)
        # Deliveries for the new week; launches arrive with an opening stock.
        st.stock = st.stock + st.pipe[1]
        st.pipe = np.vstack([st.pipe[:1] * 0, st.pipe[2:], st.pipe[:1] * 0])
        st.stock = np.where(st.t < self.launch, np.ceil(np.exp(self.base) * (self.lead + 3)) + 1, st.stock)

    # Hooks with neutral defaults
    def _plan_events(self, st, rng) -> None: ...
    def _customers(self, st, ex, lp, price) -> None: ...

    def _inflation_now(self, st) -> float:
        return self.inflation

    def _surcharge(self, st):
        return 0.0

    def _fill_rate(self, st):
        return 1.0

    def _extra_wait(self, st):
        return 0

    def _update_book(self, st, ex) -> None:
        st.book = st.cost


class SettledTrade(_Market):
    name = "Settled local trade"
    description = (
        "A quiet, long-established market. Demand is smooth, costs rise slowly and managers know each "
        "product well: their markups already sit close to the profit-maximising level. Rivals hardly "
        "react. The right answer is mostly to leave prices alone and pass on cost changes."
    )
    volume, elasticity, elasticity_range = 6.0, 3.0, (2.1, 4.8)
    shock_sd, group_sd, lumpiness = 0.15, 0.05, 0.08
    promo_rate, cost_sd, rival_react = 0.03, 0.003, 0.05
    knows, markup_sd, reacts, rival_weight = 1.0, 0.02, 0.03, 0.05
    review, smallest_move, anchor_at_best = 0.14, 0.015, True


class TradeAccounts(_Market):
    name = "Garage accounts and walk-in customers"
    description = (
        "Two customer groups. Garages with accounts barely react to a price in the week it changes, but "
        "prices above what they are used to make them move their buying elsewhere, product by product and, "
        "when a whole category gets dearer, as accounts; they come back slowly. Walk-in customers compare "
        "prices at once. Short-run sensitivity therefore understates the lasting cost of increases. "
        "Garages also return many parts."
    )
    volume, elasticity, elasticity_range = 5.0, 1.35, (1.0, 2.2)  # garages, within the week
    return_rate, promo_rate, knows = 0.05, 0.06, 0.45

    def _extra_products(self, rng) -> None:
        self.garage = rng.beta(5, 3.5, self.n)  # garages' share of sales at the usual price
        self.walk_e = np.clip(rng.normal(3.6, 0.5, self.n), 2.4, 5.0)
        self.believed_e = self.garage * (self.e + 1.0) + (1 - self.garage) * self.walk_e

    def _extra_state(self, st, rng) -> None:
        st.accounts = np.ones(self.n_cat)

    def _response(self, lp, st) -> np.ndarray:
        loyal = self.garage * st.habit * st.accounts[self.cat] * np.exp(self._curve(lp, st, self.e))
        walk_in = (1 - self.garage) * np.exp(self._curve(lp, st, self.walk_e) + 1.5 * self._rival_effect(st))
        return np.log(loyal + walk_in)

    def _customers(self, st, ex, lp, price) -> None:
        above = np.log(price) - st.usual  # garages judge list prices, not promotions
        annoyed = np.maximum(above - 0.02, 0)
        pleased = np.maximum(-above - 0.02, 0)
        st.habit = np.clip(st.habit * (1 - 0.18 * annoyed) + 0.08 * pleased + 0.015 * (1 - st.habit), 0.05, 1.2)
        weight = np.exp(self.base + self.anchor)
        size = np.maximum(np.bincount(self.cat, weight, self.n_cat), 1e-9)
        basket = np.bincount(self.cat, weight * above, self.n_cat) / size
        lost = 0.09 * np.maximum(basket - 0.02, 0)
        st.accounts = np.clip(st.accounts * (1 - lost) + 0.01 * (1 - st.accounts), 0.1, 1.0)
        st.usual = st.usual + 0.04 * above + self.inflation / 52


class OnlineRivals(_Market):
    name = "Online price comparison"
    description = (
        "Customers check prices online. Below or level with the rivals' price demand is not very "
        "sensitive, but once a product is noticeably dearer than rivals sales fall away quickly, so demand "
        "has a bend that moves with rivals' prices. Rivals run short sales, answer our cuts within weeks "
        "and follow increases only partly. Rival prices are collected with small errors and gaps."
    )
    volume, elasticity, elasticity_range = 6.0, 1.7, (1.1, 2.6)
    rival_speed, rival_sd, rival_error = 0.3, 0.035, 0.02
    promo_rate, rival_weight, knows, review = 0.08, 0.35, 0.3, 0.14

    def _extra_products(self, rng) -> None:
        self.tolerance = rng.normal(0.04, 0.03, self.n)  # how much dearer we may be unnoticed
        self.bend = np.clip(rng.normal(2.8, 0.7, self.n), 1.0, 4.5)  # extra elasticity beyond that
        self.believed_e = self.e + 0.5 * self.bend
        self.pull = self.pull * 0.6

    def _extra_state(self, st, rng) -> None:
        st.sale = np.zeros(self.n)  # rivals' short sales, included in the price customers compare

    def _observed_rival(self, st, ex) -> np.ndarray:
        return np.round(super()._observed_rival(st, ex) * np.exp(-st.sale), 2)

    def _response(self, lp, st) -> np.ndarray:
        beyond = (lp - (st.rival - st.sale) - self.tolerance) / 0.025
        normal = -self.rival_gap - self.tolerance
        penalty = self.bend * 0.025 * (np.logaddexp(0, beyond) - np.logaddexp(0, normal / 0.025))
        return super()._response(lp, st) - penalty

    def _customers(self, st, ex, lp, price) -> None:
        begins = ex.group2[st.k][self.cat] + ex.look[st.k] > 3.0  # sales often cover a category
        st.sale = np.where(begins, 0.12, np.where(st.sale > 0.07, st.sale - 0.025, 0.0))
        undercut = np.maximum(st.rival - self.rival_gap - np.log(price) - 0.03, 0)
        st.rival = st.rival - 0.12 * undercut  # rivals answer when we become clearly cheaper


class SupplyShock(_Market):
    name = "Supply disruption and inflation"
    description = (
        "In the second year freight and import problems hit about two fifths of the range: landed costs "
        "jump, deliveries take longer and orders are only partly filled, while general inflation "
        "accelerates and customers become more price sensitive. Customers judge prices partly against "
        "what they recently paid, so the first reaction to an increase is stronger than the lasting one. "
        "Managers pass costs on slowly. The disruption eases, and a second wave may follow."
    )
    volume, elasticity, elasticity_range = 5.0, 2.1, (1.3, 3.4)
    cost_sd, list_every, promo_rate = 0.009, 5, 0.05
    review, smallest_move, knows = 0.07, 0.035, 0.4
    memory = 0.35  # weight of recent prices in customers' judgement

    def _extra_products(self, rng) -> None:
        self.imported = rng.random(self.n_suppliers) < 0.4
        self.imported[rng.integers(self.n_suppliers)] = True
        self.exposed = self.imported[self.sup]
        self.hit = rng.uniform(0.15, 0.30, self.n_suppliers)[self.sup]
        self.breaks = int(rng.integers(56, 72))
        self.eases = self.breaks + int(rng.integers(26, 40))

    def _extra_state(self, st, rng) -> None:
        st.sens, st.trouble, st.second = 1.0, 0.0, 10_000

    def _plan_events(self, st, rng) -> None:
        if rng.random() < 0.5:
            st.second = HISTORY_WEEKS + int(rng.integers(2, 18))

    def _customers(self, st, ex, lp, price) -> None:
        first = self.breaks <= st.t < self.eases
        second = st.second <= st.t < st.second + 14
        aim = 1.0 if first else 0.7 if second else 0.25 if st.t >= self.eases else 0.0
        st.trouble += 0.14 * (aim - st.trouble)
        st.sens += 0.04 * ((1.35 if st.t >= self.breaks else 1.0) - st.sens)
        market = 0.5 * lp + 0.5 * (st.rival - self.rival_gap)
        st.usual = st.usual + 0.09 * (market - st.usual)

    def _response(self, lp, st) -> np.ndarray:
        e = self.e * st.sens
        lasting = self._curve(lp, st, (1 - self.memory) * e)
        return lasting - self.memory * e * (lp - st.usual) + self._rival_effect(st)

    def _inflation_now(self, st) -> float:
        return 0.03 + 0.05 * (st.t >= self.breaks) - 0.02 * (st.t >= self.eases)

    def _surcharge(self, st):
        return self.exposed * self.hit * st.trouble

    def _fill_rate(self, st):
        return 1 - 0.35 * self.exposed * st.trouble

    def _extra_wait(self, st):
        return np.round(self.exposed * st.trouble * (1 + 0.8 * self.lead)).astype(int)


class RangeAndFashion(_Market):
    name = "Competing variants, new products and changing taste"
    description = (
        "Most products belong to small families of alternatives for the same job, so a price change "
        "mainly moves sales between our own products. Fitting parts sell along with the family. A quarter "
        "of the range was launched during the two years and is still becoming known, and customers drift "
        "from premium to value variants. Pricing products one by one overstates what cuts earn."
    )
    volume, new_share, last_launch = 4.5, 0.25, 97
    promo_rate, knows, rival_pull = 0.08, 0.35, 0.4

    def _extra_products(self, rng) -> None:
        n = self.n
        self.family, self.slot, self.fitting = np.zeros(n, int), np.zeros(n, int), np.zeros(n, bool)
        f = 0
        for c in range(self.n_cat):  # split each category into families of 3 to 6
            members = rng.permutation(np.flatnonzero(self.cat == c))
            while len(members):
                take, members = np.split(members, [int(rng.integers(3, 7))])
                self.family[take], self.slot[take] = f, np.arange(len(take))
                self.fitting[take[3:4]] = True  # larger families include one fitting part
                f += 1
        self.n_fam = f
        self.switch = rng.uniform(2.6, 4.6, f)[self.family]  # between variants
        self.leave = rng.uniform(1.6, 2.6, f)[self.family]  # out of the family altogether
        self.e = np.where(self.fitting, np.clip(rng.normal(1.5, 0.2, n), 1.1, 2.0), self.e)
        size = np.exp(self.base) * ~self.fitting
        self.share = size / np.maximum(np.bincount(self.family, size, f), 1e-9)[self.family]
        own = self.switch * (1 - self.share) + self.leave * self.share
        self.believed_e = np.where(self.fitting, self.e + 0.6, own)
        premium = np.argsort(np.argsort(self.cost0)) / n - 0.5
        self.drift = -0.35 * premium + rng.normal(0, 0.12, n)  # yearly change in appeal

    def _response(self, lp, st) -> np.ndarray:
        x = lp - self.anchor - st.cpi
        taste = self.drift * st.t / 52
        appeal = taste - self.switch * x - 0.5 * self.curvature * np.maximum(x, 0) ** 2
        there = (st.t >= self.launch) & ~self.fitting
        total = np.bincount(self.family, there * self.share * np.exp(np.clip(appeal, -30, 30)), self.n_fam)
        pull = np.log(np.maximum(total, 1e-6))[self.family]  # value of the family to a customer
        variant = appeal + (self.leave / self.switch - 1) * pull
        fitting = taste + self._curve(lp, st, self.e) + 0.8 * self.leave / self.switch * pull
        return np.where(self.fitting, fitting, variant) + self._rival_effect(st)


class SlowMovers(_Market):
    name = "Slow-moving specialist parts"
    description = (
        "A long tail of specialist parts, most selling less than one or two a week in uneven orders. "
        "Popularity wanders strongly and price sensitivity itself shifts by category over months. "
        "Managers raise prices when a part is in demand, so past prices and sales move together "
        "misleadingly. Rival prices are rarely known and book costs lag invoices. A new competitor "
        "often opens during the evaluation. Any data-driven method has little to learn from here."
    )
    volume, volume_sd, volume_range = 0.8, 0.8, (0.08, 5.0)
    elasticity, elasticity_sd, elasticity_range = 2.3, 0.3, (1.3, 4.5)
    shock_sd, shock_keep, group_sd, lumpiness = 0.45, 0.975, 0.14, 0.6
    tracked, seen, rival_error = 0.35, 0.6, 0.08
    reacts, knows, markup_sd, cost_sd = 0.28, 0.35, 0.09, 0.007
    promo_rate, cover, new_share = 0.05, 8.0, 0.08

    def _extra_products(self, rng) -> None:
        self.contested = rng.random(self.n) < 0.55  # parts the new competitor would also stock

    def _extra_state(self, st, rng) -> None:
        st.mood = 0.2 * rng.normal(size=self.n_cat)  # log shift in price sensitivity by category
        st.opens, st.entrant = 10_000, 0.0

    def _plan_events(self, st, rng) -> None:
        if rng.random() < 0.7:
            st.opens = HISTORY_WEEKS + int(rng.integers(2, 15))

    def _customers(self, st, ex, lp, price) -> None:
        st.mood = 0.97 * st.mood + 0.2 * np.sqrt(1 - 0.97**2) * ex.group2[st.k]
        st.entrant += 0.2 * ((st.t >= st.opens) - st.entrant)

    def _response(self, lp, st) -> np.ndarray:
        new = st.entrant * self.contested
        e = self.e * np.exp(st.mood[self.cat]) + 0.7 * new
        return self._curve(lp, st, e) + self._rival_effect(st) - 0.18 * new

    def _update_book(self, st, ex) -> None:
        if st.t % 8 == 0:  # the price file is refreshed every two months, with small slips
            st.book = np.round(st.cost * np.exp(0.015 * ex.look[st.k - 1]), 2)


WORLDS = [SettledTrade, TradeAccounts, OnlineRivals, SupplyShock, RangeAndFashion, SlowMovers]
