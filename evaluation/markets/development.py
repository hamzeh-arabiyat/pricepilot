"""Five simulated markets of a small automotive and motorcycle parts distributor.

All randomness is drawn up front as raw noise (``z``), one row per week. Everything that does not
depend on our prices (costs, promotions, demand shocks) is a deterministic function of ``z``; sales
use inverse CDFs with fixed uniforms. Two pricing policies with the same seeds therefore meet
identical luck. The history is the same weekly loop with the managers' own rule in charge.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import numpy as np
import pandas as pd
from scipy.signal import lfilter
from scipy.stats import norm, poisson

from evaluation.interface import (
    CATALOGUE_COLUMNS,
    HISTORY_COLUMNS,
    HISTORY_WEEKS,
    OUTCOME_COLUMNS,
    QUOTE_COLUMNS,
    World,
)

LATER_WEEKS, LATER_DRAWS = 13, 8
TOTAL_WEEKS = HISTORY_WEEKS + 60  # evaluation, the 13 weeks after it and some slack

# name, fitment list, typical cost, usually sold in, season strength, peak week of the year,
# customary gross margin, typical own-price elasticity, return rate, relative popularity
CATEGORIES = [
    ("Front brake pads", "car", 19, 1, 0.08, 44, 0.38, 2.4, 0.03, 1.2),
    ("Brake disc", "car", 27, 2, 0.08, 44, 0.33, 2.8, 0.03, 0.7),
    ("Oil filter", "car", 4.5, 1, 0.06, 14, 0.44, 2.0, 0.01, 1.8),
    ("Engine oil 4L", "oil", 17, 1, 0.08, 15, 0.25, 3.7, 0.005, 1.8),
    ("Car battery", "car", 56, 1, 0.35, 2, 0.27, 3.3, 0.03, 0.6),
    ("Wiper blade", "car", 5.5, 1, 0.28, 46, 0.44, 2.1, 0.02, 1.4),
    ("Spark plug", "car", 3.8, 4, 0.05, 12, 0.42, 2.1, 0.01, 1.5),
    ("Shock absorber", "car", 41, 2, 0.08, 16, 0.32, 2.7, 0.04, 0.5),
    ("Air filter", "car", 7.5, 1, 0.08, 18, 0.42, 2.1, 0.015, 1.2),
    ("Motorcycle chain kit", "moto", 47, 1, 0.38, 15, 0.33, 2.6, 0.04, 0.6),
    ("Motorcycle brake pads", "moto", 13, 1, 0.32, 18, 0.40, 2.2, 0.03, 0.9),
    ("Motorcycle tyre", "moto", 63, 1, 0.42, 17, 0.25, 3.5, 0.02, 0.6),
]
FITMENTS = {
    "car": ["VW Golf VII", "Opel Corsa E", "Ford Focus III", "Skoda Octavia III", "BMW 3 F30",
            "Audi A4 B8", "Renault Clio IV", "Fiat 500", "Toyota Yaris III", "Peugeot 208"],
    "moto": ["Honda CB500F", "Yamaha MT-07", "Kawasaki Z650", "BMW R1200GS", "KTM Duke 390",
             "Suzuki SV650", "Honda CBR600", "Triumph Street Triple"],
    "oil": ["5W-30", "5W-40", "10W-40", "0W-20", "0W-30", "15W-40"],
}  # fmt: skip
SUPPLIERS = ["Norvex", "Teralo", "Belcor", "Kestrin", "Dumarq", "Hanlo", "Velmot", "Ostrik"]


def ar1(noise, rho, sd):
    """Stationary AR(1) paths down the weeks (axis 0) with long-run standard deviation sd."""
    x = noise * np.sqrt(1 - rho**2)
    x[0] = noise[0]
    return sd * lfilter([1.0], [1.0, -rho], x, axis=0)


def price_point(p):
    """Round to the x.x9, x.49/x.99 or whole-number endings used in the trade."""
    step = np.select([p < 10, p < 50, p < 200], [0.10, 0.50, 1.0], 5.0)
    return np.round(np.maximum(np.round(p / step), 1) * step - 0.01, 2)


class PartsMarket(World):
    """Everything the five markets share. Subclasses supply the demand mechanism."""

    stream = 0  # keeps the markets' random numbers apart
    typical_units, units_spread = 4.5, 0.85  # weekly units per product: median, log sd
    shock_sd, shock_rho, category_sd = 0.18, 0.92, 0.10  # persistent unobserved demand
    dispersion = 6.0  # gamma shape of week-to-week noise, lower is noisier
    inflation, supplier_sd = 0.025, 0.007  # yearly drift and weekly sd of supplier cost levels
    review, cost_trigger = 0.09, 0.25  # weekly chance of a routine review / after a cost move
    rival_weight, sees_demand, judgement = 0.30, 0.25, 0.03  # how managers form a price
    rival_speed, rival_follow = 0.12, 0.10  # how fast rivals adjust, how much they copy us
    rival_missing, late_launches = 0.08, 0.06
    promo_rate, service, returns_factor = 0.045, 1.1, 1.0

    # ---- the company and its products ---------------------------------------------------------
    def __init__(self, market_seed: int, n_products: int = 300) -> None:
        self.market_seed, self.n = int(market_seed), int(n_products)
        rng = np.random.default_rng([self.market_seed, self.stream, 1])
        self._products(rng)
        self._market(rng)
        self.z = self._noise(np.random.default_rng([self.market_seed, self.stream, 2]))
        self._paths()
        self._generate_history()
        self.reset(0)

    def _products(self, rng) -> None:
        n, cats = self.n, CATEGORIES
        popularity = np.array([c[9] for c in cats])
        group, cat, sup, names, vehicle = [], [], [], [], []
        used = np.zeros(len(cats), int)
        while len(cat) < n:  # a group is one part for one vehicle, offered in several brands
            c = int(rng.choice(len(cats), p=popularity**0.3 / (popularity**0.3).sum()))
            fits = FITMENTS[cats[c][1]]
            fit = fits[used[c] % len(fits)] + (" II" if used[c] >= len(fits) else "")
            size, factor, g = rng.integers(3, 7), rng.lognormal(0, 0.22), used.sum()
            used[c] += 1
            for s in rng.permutation(len(SUPPLIERS))[:size]:
                names.append(f"{cats[c][0]} {fit} {SUPPLIERS[s]} {rng.integers(1000, 9999)}")
                group.append(g), cat.append(c), sup.append(s), vehicle.append(factor)
        self.group, self.cat, self.sup = (np.array(a[:n]) for a in (group, cat, sup))
        self.n_groups = self.group.max() + 1
        col = lambda k: np.array([c[k] for c in cats], float)[self.cat]  # noqa: E731
        tier = np.linspace(0.78, 1.32, len(SUPPLIERS))[rng.permutation(len(SUPPLIERS))]
        self.cost0 = col(2) * np.array(vehicle[:n]) * tier[self.sup] * rng.lognormal(0, 0.06, n)
        self.variable_cost = np.round(0.45 + 0.055 * self.cost0, 2)
        self.pack, self.returns = col(3), col(8) * self.returns_factor
        self.elastic = np.clip(col(7) * rng.lognormal(0, 0.2, n), 1.3, 5.0)
        self.margin = np.clip(col(6) + rng.normal(0.02, 0.04, n), 0.18, 0.52)
        base = self.typical_units * col(9) * rng.lognormal(0, self.units_spread, n)
        self.base = np.clip(base, 0.08, 40.0)
        self.lead = rng.integers(1, 7, len(SUPPLIERS))[self.sup]
        late = rng.random(n) < self.late_launches
        self.launch = np.where(late, rng.integers(8, HISTORY_WEEKS - 8, n), 0)
        self.trend = rng.normal(0.0, 0.05, n)  # yearly growth of the product
        self.season = (col(4), col(5))
        self.never_quoted = rng.random(n) < self.rival_missing / 2
        self.list_period = rng.integers(13, 30, len(SUPPLIERS))  # weeks between price lists
        self.list_offset = rng.integers(0, 26, len(SUPPLIERS))
        self.names = names[:n]

    def _market(self, rng) -> None:
        """Starting prices, and in subclasses the parameters of demand."""
        self.price0 = self.cost0 / (1 - self.margin)
        self.rival0 = self.price0 * rng.lognormal(0.01, 0.06, self.n)

    # ---- everything that happens whatever we charge ------------------------------------------
    def _noise(self, rng) -> dict:
        t, n, c, s = TOTAL_WEEKS, self.n, len(CATEGORIES), len(SUPPLIERS)
        z = {k: rng.standard_normal((t, n)) for k in ("product", "cost", "rival", "judge", "scrape")}
        z |= {k: rng.random((t, n)) for k in ("sale", "spill", "back", "shelf", "review", "delay",
                                              "missing", "joins")}  # fmt: skip
        z |= {"category": rng.standard_normal((t, c)), "market": rng.standard_normal((t, 1))}
        z |= {"segment": rng.standard_normal((t, c, 3)), "supplier": rng.standard_normal((t, s))}
        z |= {"promo": rng.random((t, c)), "depth": rng.choice([0.1, 0.15, 0.2], (t, c))}
        z["gamma"] = rng.gamma(self.dispersion, 1 / self.dispersion, (t, n))
        return z

    def _cost_jumps(self) -> np.ndarray:
        """Exceptional log cost increases, weeks by suppliers."""
        return np.zeros((TOTAL_WEEKS, len(SUPPLIERS)))

    def _paths(self) -> None:
        z, week = self.z, np.arange(TOTAL_WEEKS)[:, None]
        # Demand: season, slow trend, launch ramp and persistent shocks nobody records.
        amplitude, peak = self.season
        self.seasonal = np.exp(amplitude * np.cos(2 * np.pi * (week - peak) / 52))
        category = ar1(z["category"], 0.95, self.category_sd)
        self.shock = ar1(z["product"], self.shock_rho, self.shock_sd) + category[:, self.cat]
        age = week - self.launch
        ramp = np.where(self.launch == 0, 1.0, 1 / (1 + np.exp(-(age - 6) / 3.0))) * (age >= 0)
        growth = np.exp(self.trend * week / 52 + 0.04 * z["market"])
        self.intensity = self.base * self.seasonal * growth * ramp * np.exp(self.shock) * z["gamma"]
        # Suppliers' own costs drift weekly but reach us when they publish a price list.
        latent = np.cumsum(self.inflation / 52 + self.supplier_sd * z["supplier"], axis=0)
        latest = np.maximum(week - (week - self.list_offset) % self.list_period, 0)
        self.supplier_level = np.take_along_axis(latent, latest, 0) + self._cost_jumps()
        freight = ar1(z["cost"], 0.97, 0.012)
        self.cost = np.round(self.cost0 * np.exp(self.supplier_level[:, self.sup] + freight), 2)
        self.cpi = np.exp(self.inflation * week[:, 0] / 52)
        # Two-week category promotions, likelier when the category looks weak.
        start = z["promo"] < self.promo_rate * np.exp(-4 * category)
        self.discount = np.zeros((TOTAL_WEEKS, self.n))
        for lag in (1, 0):
            deal = np.where(start[:, self.cat] & (z["joins"] < 0.45), z["depth"][:, self.cat], 0)
            deal = np.vstack([np.zeros((lag, self.n)), deal[: TOTAL_WEEKS - lag]])
            self.discount = np.where(deal > 0, deal, self.discount)

    # ---- the weekly loop ----------------------------------------------------------------------
    def _start(self) -> SimpleNamespace:
        s = SimpleNamespace(t=0, rival=self.rival0.copy())
        s.price = price_point(self.price0)
        s.plan, s.plan_cost = s.price.copy(), self.cost[0].copy()  # managers' own price list
        s.forecast = self.base * self.seasonal[self.launch, np.arange(self.n)]
        s.on_hand = np.ceil(s.forecast * (self.lead + 2) + 1)
        s.pipe = np.zeros((10, self.n))  # goods on order by weeks until arrival
        s.rival_known = np.where(self.never_quoted, np.nan, self.rival0)
        self._see_rivals(s)
        return s

    def _see_rivals(self, s) -> None:
        z, t = self.z, s.t
        hidden = self.never_quoted | (z["missing"][t] < self.rival_missing / 2)
        s.rival_seen = np.where(hidden, np.nan, np.round(s.rival * np.exp(0.01 * z["scrape"][t]), 2))
        s.rival_known = np.where(hidden, s.rival_known, s.rival_seen)

    def _wanted(self, s) -> np.ndarray:
        """The price a manager would like: cost plus, an eye on rivals, a feel for demand."""
        cost_plus = np.log(self.cost[s.t] / (1 - self.margin))
        versus = np.log(s.rival_known * self.price0 / self.rival0)
        want = np.where(np.isnan(versus), cost_plus,
                        (1 - self.rival_weight) * cost_plus + self.rival_weight * versus)  # fmt: skip
        feel = self.sees_demand * self.shock[s.t] + self.judgement * self.z["judge"][s.t]
        cover = s.on_hand / np.maximum(s.forecast, 0.1)
        return want + feel + 0.02 * (cover < 1) - 0.03 * (cover > 14 + self.lead)

    def _managers(self, s) -> np.ndarray:
        """Sticky: most products are left alone until a review, sooner if the cost has moved."""
        moved = np.abs(np.log(self.cost[s.t] / s.plan_cost)) > 0.05
        looks = self.z["review"][s.t] < np.where(moved, self.cost_trigger, self.review)
        gap = self._wanted(s) - np.log(s.plan)
        new = price_point(s.plan * np.exp(np.clip(gap, -0.12, 0.12)))
        return np.where(looks & (np.abs(gap) > 0.025), new, s.plan)

    def _expected(self, s, net, settled=False) -> np.ndarray:
        """Expected units at net prices as a multiple of the week's intensity."""
        raise NotImplementedError

    def _mean(self, s, net, settled=False) -> np.ndarray:
        lift = 1 + 0.6 * self.discount[s.t]  # promotions are also advertised
        return self.intensity[s.t] * lift * self._expected(s, net, settled)

    def _draw(self, uniforms, mean) -> np.ndarray:
        """Orders arrive at random and each takes a usual quantity (pairs of discs, four plugs)."""
        return np.maximum(poisson.ppf(uniforms, np.clip(mean, 0, 1e5) / self.pack), 0) * self.pack

    def _sell(self, s, net) -> tuple[np.ndarray, np.ndarray]:
        wanted = self._draw(self.z["sale"][s.t], self._mean(s, net))
        return np.minimum(wanted, s.on_hand), wanted > s.on_hand

    def _remember(self, s, net, units) -> None:
        """Update whatever customers remember."""

    def _advance(self, s, list_price) -> tuple:
        """One week of business. Changes ``s`` and returns the week's results."""
        z, t = self.z, s.t
        if t >= TOTAL_WEEKS - 1:
            raise RuntimeError("the simulated market has ended")
        plan = self._managers(s)
        s.plan_cost = np.where(plan != s.plan, self.cost[t], s.plan_cost)
        s.plan, s.price = plan, list_price.copy()
        net = list_price * (1 - self.discount[t])
        units, short = self._sell(s, net)
        s.on_hand = s.on_hand - units
        # Returned goods are refunded in full; about 70% can be sold again.
        back = np.clip(poisson.ppf(z["back"][t], units * self.returns), 0, units)
        good = np.floor(0.7 * back + z["shelf"][t])
        good = np.minimum(good, back)
        revenue = (units - back) * net
        contribution = (revenue - units * (self.cost[t] + self.variable_cost)
                        + good * self.cost[t] - back * (1 + 0.5 * self.variable_cost))  # fmt: skip
        s.on_hand = s.on_hand + good
        self._remember(s, net, units)
        # The buyer tops up from recent sales, knowing the season but not the lost sales.
        live = t >= self.launch
        smooth = s.forecast + 0.15 * (units - s.forecast)
        smooth = np.where(short, np.maximum(smooth, s.forecast), smooth)
        s.forecast = np.where(live, np.maximum(smooth, 0.02), s.forecast)
        ahead = np.minimum(t + self.lead, TOTAL_WEEKS - 1)
        rate = s.forecast * self.seasonal[ahead, np.arange(self.n)] / self.seasonal[t]
        point = rate * (self.lead + 1) + self.service * np.sqrt(rate * (self.lead + 1) * self.pack)
        position = s.on_hand + s.pipe.sum(axis=0)
        order = np.where(live & (position <= point), np.ceil(point + 2 * rate - position + 0.5), 0)
        late = (z["delay"][t] < 0.12).astype(int) + (z["delay"][t] < 0.03)
        s.pipe[self.lead - 1 + late, np.arange(self.n)] += order
        # Next week begins: goods arrive and rivals adjust to costs and a little to us.
        s.on_hand = s.on_hand + s.pipe[0]
        s.pipe = np.vstack([s.pipe[1:], np.zeros(self.n)])
        s.t = t + 1
        level = self.supplier_level[s.t][self.sup]
        ours = np.clip(np.log(net / self.price0) - level, -0.3, 0.3)
        target = np.log(self.rival0) + 0.85 * level + 0.15 * np.log(self.cpi[s.t])
        gap = target + self.rival_follow * ours - np.log(s.rival)
        s.rival = s.rival * np.exp(self.rival_speed * gap + 0.012 * z["rival"][s.t])
        self._see_rivals(s)
        return units, revenue, contribution, short

    # ---- records --------------------------------------------------------------------------------
    def _generate_history(self) -> None:
        s, rows = self._start(), []
        for t in range(HISTORY_WEEKS):
            price, stock, seen = self._managers(s), s.on_hand, s.rival_seen
            units, _, _, short = self._advance(s, price)
            rows.append((units, price, self.discount[t], self.cost[t], seen, stock, short))
        self.state0 = s
        product = np.tile(np.arange(1, self.n + 1), HISTORY_WEEKS)
        week = np.repeat(np.arange(HISTORY_WEEKS), self.n)
        columns = [np.concatenate(c) for c in zip(*rows, strict=True)]
        table = pd.DataFrame(dict(zip(HISTORY_COLUMNS, [product, week, *columns], strict=True)))
        table = table[week >= np.tile(self.launch, HISTORY_WEEKS)]
        table = table.astype({"units": int, "on_hand_start": int, "stockout": bool})
        table = table.sort_values(["product_id", "week"], ignore_index=True)
        rng = np.random.default_rng([self.market_seed, self.stream, 3])
        self._history = self._bookkeeping(table, rng)[HISTORY_COLUMNS]

    def _bookkeeping(self, table, rng) -> pd.DataFrame:
        """What reaches the company's files; accurate unless a market says otherwise."""
        return table

    @property
    def catalogue(self) -> pd.DataFrame:
        values = [np.arange(1, self.n + 1), self.names, [CATEGORIES[c][0] for c in self.cat],
                  [SUPPLIERS[k] for k in self.sup], self.launch, self.variable_cost, self.lead]  # fmt: skip
        return pd.DataFrame(dict(zip(CATALOGUE_COLUMNS, values, strict=True)))

    @property
    def history(self) -> pd.DataFrame:
        return self._history.copy()

    # ---- running forward ------------------------------------------------------------------------
    def _new_future(self, week: int, rng) -> None:
        """Keep all noise before ``week`` and draw the rest afresh."""
        fresh = self._noise(rng)
        self.z = {k: np.concatenate([v[:week], fresh[k][week:]]) for k, v in self.z.items()}
        self._paths()

    def reset(self, luck_seed: int) -> None:
        self.luck = int(luck_seed)
        # The coming week's costs, promotions and quotes are part of the future too.
        rng = np.random.default_rng([self.market_seed, self.stream, 4, self.luck])
        self._new_future(HISTORY_WEEKS, rng)
        self.s = copy.deepcopy(self.state0)
        self._see_rivals(self.s)

    def quote(self) -> pd.DataFrame:
        s = self.s
        values = [np.arange(1, self.n + 1), s.price, self.discount[s.t], self.cost[s.t],
                  s.rival_seen, s.on_hand.astype(int), s.pipe.sum(axis=0).astype(int)]  # fmt: skip
        return pd.DataFrame({k: np.array(v) for k, v in zip(QUOTE_COLUMNS, values, strict=True)})

    def management_prices(self) -> np.ndarray:
        """Next step of the managers' own price list, whatever prices are actually charged."""
        return self._managers(self.s)

    def step(self, list_price: np.ndarray) -> pd.DataFrame:
        p = np.asarray(list_price, float)
        if p.shape != (self.n,) or not np.isfinite(p).all() or (p <= 0).any():
            raise ValueError("list_price must hold one positive number per product")
        units, revenue, contribution, short = self._advance(self.s, p)
        values = [np.arange(1, self.n + 1), units.astype(int), revenue, contribution, short]
        return pd.DataFrame(dict(zip(OUTCOME_COLUMNS, values, strict=True)))

    def true_elasticity(self) -> np.ndarray:
        """Numerical, one product of a group at a time so that substitutes stay put."""
        net = self.s.price * (1 - self.discount[self.s.t])
        place = pd.Series(self.group).groupby(self.group).cumcount().to_numpy()
        out, h = np.zeros(self.n), 0.005
        for k in range(place.max() + 1):
            up, down = (net * np.exp(d * (place == k)) for d in (h, -h))
            ratio = [np.maximum(self._mean(self.s, p, settled=True), 1e-12) for p in (up, down)]
            out = np.where(place == k, np.log(ratio[0] / ratio[1]) / (2 * h), out)
        return out

    def later_contribution(self) -> float:
        s, noise, total = self.s, self.z, 0.0
        for k in range(LATER_DRAWS):
            rng = np.random.default_rng([self.market_seed, self.stream, 5, self.luck, s.t, k])
            self._new_future(s.t + 1, rng)  # this week's quote stands
            future = copy.deepcopy(s)
            for _ in range(LATER_WEEKS):
                total += self._advance(future, self._managers(future))[2].sum()
        self.z = noise
        self._paths()
        return float(total / LATER_DRAWS)


class SubstitutionMarket(PartsMarket):
    """Nested logit per part and vehicle: our brands, the rival's same brands, or not buying."""

    name = "substitution"
    description = "Customers choose among close alternatives, ours and a rival's"
    stream, rival_missing = 1, 0.10
    nest = 0.7  # 1 = brands no closer to each other than to the rival; 0 = perfect substitutes

    def _market(self, rng) -> None:
        super()._market(rng)
        g, count = self.group, self.n_groups
        ours, rivals = rng.uniform(0.18, 0.36, count), rng.uniform(0.30, 0.45, count)
        self.value = np.log(ours / (1 - ours - rivals))[g]
        self.rival_value = np.log(rivals / (1 - ours - rivals))[g]
        self.base_share = self.base / np.bincount(g, self.base)[g]
        self.group_base = np.bincount(g, self.base)[g] / ours[g]  # customers looking for the part
        typical = np.bincount(g, self.price0)[g] / np.bincount(g)[g]
        self.price_scale = np.sqrt(typical * self.price0)  # premium buyers mind an euro less
        slope = rng.uniform(2.4, 3.6, count) * (np.bincount(g, self.elastic) / np.bincount(g) / 2.5) ** 0.6
        self.slope = slope[g]

    def _shares(self, s, net) -> tuple[np.ndarray, np.ndarray]:
        """Each product's share of its nest and of all customers looking for the part."""
        g, real = self.group, self.price_scale * self.cpi[s.t]
        start = self.nest * np.log(self.base_share)
        mine = np.exp((start - self.slope * (net / real - self.price0 / self.price_scale)) / self.nest)
        rival = np.exp((start - self.slope * (s.rival / real - self.rival0 / self.price_scale)) / self.nest)
        nest_mine, nest_rival = np.bincount(g, mine)[g], np.bincount(g, rival)[g]
        a = np.exp(self.value) * nest_mine**self.nest
        b = np.exp(self.rival_value) * nest_rival**self.nest
        inside = mine / np.maximum(nest_mine, 1e-300)
        return inside, inside * a / (1 + a + b)

    def _expected(self, s, net, settled=False):
        return self._shares(s, net)[1] * self.group_base / self.base

    def _sell(self, s, net):
        wanted = self._draw(self.z["sale"][s.t], self._mean(s, net))
        units = np.minimum(wanted, s.on_hand)
        # Disappointed customers take a sister brand, go to the rival or give up, in the
        # proportions the nested logit gives for losing a product from the shelf.
        inside, share = self._shares(s, net)
        close = (1 - self.nest) / self.nest
        weight = (wanted - units) / (1 / self.nest - close * inside - share)
        switch = np.maximum(np.bincount(self.group, weight)[self.group] - weight, 0)
        extra = self._draw(self.z["spill"][s.t], (close * inside + share) * switch)
        total = np.minimum(units + extra, s.on_hand)
        return total, wanted + extra > s.on_hand


class SegmentMarket(PartsMarket):
    """Retail shoppers compare, workshops are loyal, fleets renegotiate every quarter. Customers
    remember prices, and rises that costs or rivals do not explain drive some away for long."""

    name = "segments"
    description = "Retail, workshops and fleets with memory of past prices"
    stream, review, promo_rate = 2, 0.08, 0.05
    leaving, returning = np.array([0.05, 0.08, 0.04]), 0.012  # loss per unit of unfairness, recovery

    def _market(self, rng) -> None:
        super()._market(rng)
        c = len(CATEGORIES)
        mix = rng.dirichlet([9, 8, 4.5], c)
        self.mix = mix[self.cat] * rng.lognormal(0, 0.25, (self.n, 3))
        self.mix /= self.mix.sum(axis=1, keepdims=True)
        self.drift = rng.normal([0.10, -0.06, 0.0], [0.05, 0.05, 0.08], (c, 3))  # per year
        self.retail_share = rng.uniform(0.3, 0.5, self.n)
        relative = self.elastic / 2.4
        self.retail_slope = 3.3 * relative / (1 - self.retail_share)
        self.workshop_slope, self.fleet_slope = 1.3 * relative, 1.9 * relative
        self.renewal = rng.integers(0, 13, c)[self.cat]

    def _paths(self):
        super()._paths()
        years = np.arange(TOTAL_WEEKS)[:, None, None] / 52
        self.segment_size = np.exp(self.drift * years + ar1(self.z["segment"], 0.96, 0.08))

    def _start(self):
        s = super()._start()
        s.memory, s.rival_memory = s.price.copy(), s.rival.copy()
        s.loyal = np.ones((len(CATEGORIES), 3))  # customers kept, by category and segment
        s.contract = np.ones(self.n)
        return s

    def _fleet(self, s, net):
        """Agreed volume; well above the rival, the product drops out of many contracts."""
        x = np.log(net / s.rival * self.rival0 / self.price0)
        return np.exp(-self.fleet_slope * x) * 1.02 / (1 + np.exp((x - 0.16) / 0.04))

    def _unfair(self, s, net):
        excuse = 0.6 * np.maximum(np.log(s.rival / s.rival_memory), 0)
        return np.log(net / s.memory) - excuse

    def _expected(self, s, net, settled=False):
        x = np.log(net / s.rival * self.rival0 / self.price0)
        odds = (1 - self.retail_share) / self.retail_share
        retail = 1 / (self.retail_share * (1 + odds * np.exp(self.retail_slope * x)))
        real = net / self.price0 / np.sqrt(self.cpi[s.t] * s.rival / self.rival0)
        workshop = np.exp(-self.workshop_slope * (real - 1))
        fleet = self._fleet(s, net) if settled else s.contract  # settled: contracts caught up
        annoyance = np.exp(-0.8 * np.maximum(self._unfair(s, net) - 0.02, 0))
        parts = np.stack([retail * annoyance, workshop * annoyance, fleet], axis=1)
        return (parts * self.mix * (self.segment_size[s.t] * s.loyal)[self.cat]).sum(axis=1)

    def _remember(self, s, net, units):
        # Judged over the whole category, weighted by what customers spend there.
        spend = self.base * self.price0 * (s.t >= self.launch) + 1e-9
        gap = self._unfair(s, net)
        feeling = np.maximum(gap - 0.02, 0) - 0.25 * np.maximum(-gap - 0.02, 0)
        size = len(CATEGORIES)
        felt = np.bincount(self.cat, spend * feeling, size) / np.maximum(np.bincount(self.cat, spend, size), 1e-9)
        s.loyal = np.clip(s.loyal + self.returning * (1 - s.loyal) - np.outer(felt, self.leaving), 0.2, 1.15)
        s.memory = s.memory * (net / s.memory) ** 0.07
        s.rival_memory = s.rival_memory * (s.rival / s.rival_memory) ** 0.07
        s.contract = np.where(s.t % 13 == self.renewal, self._fleet(s, s.price), s.contract)


class CostShockMarket(PartsMarket):
    """Demand is kinked around the rival's price: undercutting wins few customers, being dearer
    loses many. Buyers also postpone when the whole market outruns general inflation."""

    name = "cost shock"
    description = "Inflation, then a sudden supplier cost jump that rivals share with a lag"
    stream, inflation, supplier_sd = 3, 0.055, 0.009
    rival_speed, rival_weight, rival_missing = 0.14, 0.35, 0.08

    def _market(self, rng):
        super()._market(rng)
        k = len(SUPPLIERS)
        hit = rng.permutation(k) < 3  # three suppliers rise sharply, the others modestly
        self.jump = np.where(hit, rng.uniform(0.15, 0.30, k), rng.uniform(0.02, 0.07, k))
        self.jump_week = HISTORY_WEEKS + rng.integers(-1, 4, k)
        relative = self.elastic / 2.5
        self.below, self.above = 1.5 * relative, 3.6 * relative

    def _cost_jumps(self):
        return self.jump * (np.arange(TOTAL_WEEKS)[:, None] >= self.jump_week)

    def _expected(self, s, net, settled=False):
        x, width = np.log(net / s.rival * self.rival0 / self.price0), 0.05
        # Smooth kink, scaled to equal one at the usual price position.
        kink = width * (np.logaddexp(0, x / width) - np.log(2))
        market = 0.5 * np.log(net / self.price0) + 0.5 * np.log(s.rival / self.rival0)
        real = market - np.log(self.cpi[s.t])
        return np.exp(-self.below * x - (self.above - self.below) * kink - 0.6 * real)


class SparseMarket(PartsMarket):
    """Few customers a week, each with a private limit on what the part is worth (a lognormal
    willingness to pay), and careless records of what happened."""

    name = "sparse and messy"
    description = "Slow movers, new products, gaps and mistakes in the records"
    stream, typical_units, units_spread, dispersion = 4, 0.8, 1.0, 2.5
    shock_sd, late_launches, rival_missing = 0.25, 0.28, 0.45
    returns_factor, service, review, judgement = 1.8, 0.5, 0.05, 0.05

    def _market(self, rng):
        super()._market(rng)
        # Spread of willingness to pay chosen so that the usual elasticity is near self.elastic.
        self.accept = rng.uniform(0.35, 0.7, self.n)
        self.limit = norm.ppf(self.accept)
        self.spread = norm.pdf(self.limit) / self.accept / (1.08 * self.elastic)

    def _expected(self, s, net, settled=False):
        anchor = 0.5 * np.log(s.rival / self.rival0) + 0.5 * np.log(self.cpi[s.t])
        x = np.log(net / self.price0) - anchor
        return norm.cdf(self.limit - x / self.spread) / self.accept

    def _bookkeeping(self, table, rng):
        n, h = len(table), table.copy()
        some = lambda rate: rng.random(n) < rate  # noqa: E731
        by_product = h.groupby("product_id")
        # Prices: an old price left on file, or a slipped decimal point.
        h["list_price"] = np.where(some(0.012), by_product["list_price"].shift(5), h["list_price"])
        h["list_price"] = h["list_price"].fillna(table["list_price"])
        h["list_price"] *= np.where(some(0.003), rng.choice([0.1, 10.0], n), 1.0)
        # Costs: freight forgotten, a case price entered for a single piece, files not updated.
        h["unit_cost"] *= np.where(some(0.02), 0.93, 1.0)
        h["unit_cost"] *= np.where(some(0.004), rng.choice([0.1, 4.0, 10.0], n), 1.0)
        stale = np.isin(h["product_id"], rng.choice(self.n, self.n // 12, replace=False) + 1)
        old = h["unit_cost"].where(h["week"] % 26 == 0).groupby(h["product_id"]).ffill()
        h["unit_cost"] = np.where(stale, old.fillna(h["unit_cost"]), h["unit_cost"])
        # Units: returns booked against sales, extra digits, a week's sales entered a week late.
        returned = rng.binomial(table["units"], self.returns[h["product_id"] - 1])
        units = np.maximum(table["units"] - returned, 0).to_numpy().copy()
        late = some(0.006) & (h["product_id"].shift(-1) == h["product_id"]).to_numpy()
        where = np.flatnonzero(late)
        moved = units[where].copy()
        units[where] -= moved
        units[where + 1] += moved
        h["units"] = np.where(some(0.002), units * 10, units)
        # Stock counts drift; rivals' quotes are sometimes for the wrong item.
        h["on_hand_start"] = np.maximum(h["on_hand_start"] + some(0.03) * rng.integers(-3, 4, n), 0)
        wrong = np.where(some(0.008), rng.choice([0.5, 1.6, 2.0], n), 1.0)
        h["competitor_price"] = h["competitor_price"] * wrong
        for column in ("list_price", "unit_cost", "competitor_price"):
            h[column] = h[column].round(2)
        # One supplier's sales missed the transfer in a few weeks and show as zero.
        for week in rng.choice(HISTORY_WEEKS, 4, replace=False):
            part = self.sup[h["product_id"] - 1] == rng.integers(len(SUPPLIERS))
            h.loc[part & (h["week"] == week).to_numpy(), "units"] = 0
        # A server failure: these weeks are gone altogether, so their rows are missing.
        failure = rng.integers(20, HISTORY_WEEKS - 12)
        lost = [failure, failure + 1, rng.integers(5, 18)]
        return h[~h["week"].isin(lost)].reset_index(drop=True)


class OrdinaryMarket(PartsMarket):
    """Locally linear demand, stable costs, and managers whose margins already fit each product."""

    name = "ordinary"
    description = "A calm market in which prices are already sensible"
    stream, shock_sd, category_sd, dispersion = 5, 0.12, 0.06, 10.0
    inflation, supplier_sd, promo_rate = 0.02, 0.004, 0.03
    review, cost_trigger, judgement, sees_demand = 0.10, 0.45, 0.015, 0.10
    rival_speed, rival_follow, rival_missing = 0.10, 0.05, 0.05

    def _market(self, rng):
        self.elastic = np.clip(1.15 * self.elastic, 2.4, 5.0)
        best = (self.cost0 + self.variable_cost) / (1 - 1 / self.elastic)
        self.margin = np.clip(1 - self.cost0 / (best * rng.lognormal(0, 0.03, self.n)), 0.18, 0.52)
        super()._market(rng)

    def _expected(self, s, net, settled=False):
        usual = self.price0 * (s.rival / self.rival0) ** 0.7 * self.cpi[s.t] ** 0.3
        line = 1 - self.elastic * (net / usual - 1)
        return 0.2 * np.logaddexp(0, line / 0.2)  # a straight line that fades out near zero


WORLDS = [SubstitutionMarket, SegmentMarket, CostShockMarket, SparseMarket, OrdinaryMarket]
