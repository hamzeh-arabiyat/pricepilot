"""Parameters of the synthetic market.

These numbers ARE the ground truth, so nothing outside ``pricepilot.simulation`` may import
this module (enforced by ``tests/unit/test_architecture.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class CategorySpec:
    """Economic profile of one product category."""

    name: str
    code: str
    share: float  # share of catalogue
    markup: float  # typical markup over landed cost
    elasticity: float  # mean own-price elasticity
    cross_elasticity: float  # mean elasticity w.r.t. competitor price
    weekly_units: float  # median weekly units per product-region
    season: tuple[tuple[float, float], ...]  # (log amplitude, peak week) for annual, semiannual
    annual_trend: float
    wholesale_share: float
    parts: dict[str, float]  # part -> typical landed cost in USD for a standard brand


# Elasticities are centred near the mean own-price elasticity of -2.6 reported in the
# Bijmolt, van Heerde & Pieters (2005) meta-analysis; category spread is our assumption.
# Part costs are round figures chosen so that shelf prices look like ordinary US retail prices.
# fmt: off
CATEGORIES: tuple[CategorySpec, ...] = (
    CategorySpec("Brake Components", "BRK", .13, .62, -2.60, 0.55, 1.6,
                 ((.08, 42), (.03, 10)), .02, .55,
                 {"Ceramic Brake Pad Set": 31, "Vented Brake Rotor": 40,
                  "Brake Caliper": 58, "Brake Hose": 15,
                  "Wheel Cylinder": 13.5, "Brake Drum": 37}),
    CategorySpec("Oil & Lubricants", "OIL", .09, .42, -3.50, 1.00, 3.4,
                 ((.06, 24), (.05, 15)), .03, .60,
                 {"Full Synthetic Motor Oil 5qt": 22.5, "Gear Oil 1qt": 10,
                  "ATF Fluid 1gal": 20, "Chain Lube": 10.5,
                  "Fork Oil 1L": 12.5, "Grease Cartridge": 6.3}),
    CategorySpec("Filters", "FLT", .12, .75, -2.30, 0.70, 3.0,
                 ((.05, 26), (.04, 16)), .02, .58,
                 {"Oil Filter": 6.3, "Engine Air Filter": 12.5,
                  "Cabin Air Filter": 11, "Fuel Filter": 14,
                  "Transmission Filter Kit": 19.5}),
    CategorySpec("Batteries", "BAT", .07, .42, -3.10, 0.80, 1.2,
                 ((.18, 2), (.10, 4)), .03, .45,
                 {"AGM Battery": 148, "Flooded Battery": 99,
                  "Powersports Battery": 67, "Deep Cycle Battery": 130}),
    CategorySpec("Suspension", "SUS", .10, .58, -2.60, 0.50, .9,
                 ((.07, 20), (.02, 12)), .01, .50,
                 {"Strut Assembly": 95, "Shock Absorber": 47,
                  "Control Arm": 60, "Ball Joint": 24, "Sway Bar Link": 16.5}),
    CategorySpec("Motorcycle Accessories", "MOT", .12, .85, -2.35, 0.60, 1.4,
                 ((.60, 23), (.08, 18)), .05, .25,
                 {"Handlebar Grip Set": 15, "Saddlebag": 103,
                  "LED Turn Signal Kit": 24, "Windshield": 76,
                  "Crash Bar": 86, "Phone Mount": 21.5, "Heated Grip Kit": 51}),
    CategorySpec("Engine Components", "ENG", .12, .66, -2.30, 0.45, .9,
                 ((.04, 22), (.02, 14)), .01, .52,
                 {"Timing Belt Kit": 84, "Valve Cover Gasket": 19,
                  "Engine Mount": 35, "Spark Plug Set": 23,
                  "Piston Ring Set": 54, "Oil Pump": 66}),
    CategorySpec("Electrical Components", "ELC", .10, .68, -2.45, 0.60, 1.1,
                 ((.07, 1), (.03, 5)), .04, .48,
                 {"Alternator": 125, "Starter Motor": 101,
                  "Ignition Coil": 33, "Oxygen Sensor": 34.5, "Relay Kit": 15,
                  "Regulator Rectifier": 56.5}),
    CategorySpec("Tires", "TIR", .08, .34, -3.60, 1.00, 1.6,
                 ((.10, 45), (.16, 17)), .02, .40,
                 {"All-Season Tire": 97, "Winter Tire": 108,
                  "Performance Tire": 138, "Motorcycle Rear Tire": 130,
                  "Motorcycle Front Tire": 104, "Light Truck Tire": 145}),
    CategorySpec("Cooling Systems", "COL", .07, .64, -2.40, 0.55, 1.0,
                 ((.28, 29), (.03, 3)), .02, .52,
                 {"Radiator": 100, "Water Pump": 46,
                  "Thermostat Housing": 25.5, "Cooling Fan Assembly": 82,
                  "Coolant 1gal": 11.5, "Radiator Hose Kit": 29}),
)
# fmt: on

# Share of units sent back: electrical parts and motorcycle accessories most, oil hardly ever.
RETURN_RATES = {"BRK": 0.04, "OIL": 0.01, "FLT": 0.02, "BAT": 0.05, "SUS": 0.05,
                "MOT": 0.07, "ENG": 0.05, "ELC": 0.09, "TIR": 0.02, "COL": 0.05}  # fmt: skip
PAYMENT_FEE_RATE = 0.025  # same rate as the demo's business_settings

# Spread of landed cost between products of the same part and brand tier (log scale).
PART_COST_SIGMA = 0.20

# Fictional brands: tier -> (names, cost multiplier, markup multiplier, elasticity shift)
BRAND_TIERS: dict[str, tuple[tuple[str, ...], float, float, float]] = {
    "Premium": (("Halcyon", "Torqline", "Apexion"), 1.30, 1.10, 0.25),
    "Standard": (("RoadForge", "Driveton", "Keystar", "MotoMeridian"), 1.00, 1.00, 0.00),
    "Value": (("EconoParts", "Baseline"), 0.75, 0.90, -0.30),
}
BRAND_TIER_SHARE = {"Premium": 0.25, "Standard": 0.50, "Value": 0.25}

# region -> (states, demand share multiplier, seasonal intensity)
REGIONS: dict[str, tuple[tuple[str, ...], float, float]] = {
    "West": (("CA", "WA", "OR", "AZ", "CO"), 1.10, 0.75),
    "South": (("TX", "FL", "GA", "NC", "TN"), 1.30, 0.65),
    "Midwest": (("IL", "OH", "MI", "MN", "WI"), 0.90, 1.30),
    "Northeast": (("NY", "PA", "MA", "NJ", "CT"), 0.80, 1.30),
}

# competitor -> (price position vs. market, share of catalogue carried, segment)
COMPETITORS: dict[str, tuple[float, float, str]] = {
    "PartsHarbor": (0.95, 0.85, "Online discounter"),
    "AutoSummit": (1.03, 0.80, "National chain"),
    "GearBarn": (0.99, 0.70, "National chain"),
    "MotoVault": (1.07, 0.55, "Powersports specialist"),
    "ValueWrench": (0.90, 0.65, "Online discounter"),
}


@dataclass(frozen=True)
class SimulationConfig:
    """Size and behavior of the simulated market."""

    n_products: int
    n_retail_customers: int
    n_wholesale_customers: int
    seed: int
    n_weeks: int = 104
    start: date = date(2024, 12, 2)  # a Monday

    # Demand
    elasticity_sd: float = 0.45  # product heterogeneity within category
    cross_elasticity_sd: float = 0.12
    dispersion: float = 0.15  # negative binomial alpha
    promo_lift: float = 0.12  # log lift beyond the price cut itself
    shock_sd: float = 0.15  # unobserved product-week demand shock (stationary sd)
    shock_persistence: float = 0.80

    # Management pricing behavior. price_on_shock > 0 is what makes price endogenous:
    # managers raise prices when they can see demand is strong, and the analyst cannot.
    price_on_shock: float = 0.25
    price_noise_sd: float = 0.035
    competitor_follow: float = 0.25
    markup_dispersion: float = 0.18

    # Feed quality
    competitor_missing_rate: float = 0.10
    competitor_error_rate: float = 0.001

    @classmethod
    def for_scale(cls, scale: str, seed: int) -> SimulationConfig:
        """Preset sizes: ``demo`` starts in seconds, ``full`` is the documented analysis."""
        if scale == "full":
            return cls(1000, 9000, 700, seed)
        if scale == "demo":
            return cls(120, 1500, 120, seed)
        raise ValueError(f"unknown scale {scale!r}")
