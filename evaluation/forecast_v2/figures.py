"""Charts of the research report, drawn from the saved tables.

python -m evaluation.forecast_v2.figures
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from dashboard.theme import AMBER, CONTEXT, GRID, INK, MUTED, NAVY, TEAL

from evaluation.forecast_v2.study import OUTPUT

FIGURES = OUTPUT / "figures"
plt.rcParams.update(
    {"font.family": "DejaVu Sans", "font.size": 10, "text.color": INK, "axes.labelcolor": INK,
     "axes.edgecolor": GRID, "xtick.color": MUTED, "ytick.color": INK, "axes.grid": True,
     "grid.color": GRID, "axes.axisbelow": True, "svg.hashsalt": "pricepilot"}
)  # fmt: skip


def _finish(figure: plt.Figure, name: str) -> None:
    for axis in figure.axes:
        axis.spines[["top", "right", "left", "bottom"]].set_visible(False)
        axis.tick_params(length=0)
    figure.savefig(FIGURES / f"{name}.png", dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(figure)


def _bars(axis: plt.Axes, labels: list[str], values: list[float], colors: list[str]) -> None:
    axis.barh(labels[::-1], values[::-1], color=colors[::-1], height=0.62)
    for i, value in enumerate(values[::-1]):
        axis.text(value + max(values) * 0.015, i, f"{value:.1%}", va="center", color=INK)
    axis.set_xlim(0, max(values) * 1.15)
    axis.grid(visible=False)
    axis.xaxis.set_major_formatter(lambda v, _: f"{v:.0%}")


def before_and_after(results: dict) -> None:
    """The two test sets side by side. Scales differ, because the data differ."""
    figure, axes = plt.subplots(1, 2, figsize=(11, 2.9))
    titles = {
        "uci_test": "UK wholesaler (development data)",
        "m5_items": "Walmart M5 (external test, run once)",
    }
    for axis, (name, title) in zip(axes, titles.items(), strict=True):
        scores, names = results[name]["scores"], results[name]["names"]
        rows = [
            ("Original system", scores[names["original system"]]["wape"], CONTEXT),
            ("13-week average", scores["13-week average"]["wape"], CONTEXT),
            ("Strongest simple method", scores[names["strongest simple"]]["wape"], CONTEXT),
            ("New: expected demand", scores["new mean"]["wape"], AMBER),
            ("New: median (main)", scores["new median"]["wape"], TEAL),
        ]
        labels, values, colors = zip(*rows, strict=True)
        _bars(axis, list(labels), list(values), list(colors))
        axis.set_title(title, loc="left", color=NAVY, fontsize=11)
        axis.set_xlabel("WAPE, four-week product totals")
    figure.tight_layout(w_pad=3)
    _finish(figure, "before_and_after")


def error_and_bias() -> None:
    """All methods on the validation periods: absolute error against bias."""
    stages = [pd.read_csv(OUTPUT / f"experiments_{s}.csv") for s in ("models", "structure")]
    tried = pd.concat(stages).groupby("name")[["wape", "bias"]].mean()
    tried = tried.drop(["direct median", "two-stage expected demand"])  # shown as chosen
    simple = pd.read_csv(OUTPUT / "validation.csv").set_index("forecast")
    simple = simple.assign(wape=simple["mean_wape"])[["wape", "bias"]]
    figure, axis = plt.subplots(figsize=(8.5, 4.6))
    axis.axvspan(-0.05, 0.05, color=GRID, alpha=0.6, lw=0)
    old = simple[~simple.index.str.startswith("new") & (simple["wape"] < 0.7)]
    axis.scatter(old["bias"], old["wape"], s=42, color=CONTEXT, label="Simple and original")
    axis.scatter(tried["bias"], tried["wape"], s=42, color=NAVY, label="Tried")
    chosen = {
        "new median": ("Median", (0, -16)),
        "new balanced": ("Balanced", (0, -16)),
        "new mean": ("Expected demand", (58, -4)),
    }
    for name, (label, shift) in chosen.items():
        point = simple.loc[name]
        axis.scatter(point["bias"], point["wape"], s=90, color=TEAL, edgecolor="white", lw=1.5,
                     zorder=3, label="Chosen" if label == "Median" else None)  # fmt: skip
        axis.annotate(label, (point["bias"], point["wape"]), xytext=shift, ha="center",
                      textcoords="offset points", color=INK, fontweight="bold")  # fmt: skip
    axis.text(0, 0.662, "bias within 5%", ha="center", color=MUTED, fontsize=9)
    axis.set_ylim(0.455, 0.67)
    axis.set_yticks([0.5, 0.55, 0.6, 0.65])
    axis.yaxis.set_major_formatter(lambda v, _: f"{v:.0%}")
    axis.xaxis.set_major_formatter(lambda v, _: f"{v:+.0%}")
    axis.set_xlabel("Bias (forecast total against sales)")
    axis.set_ylabel("WAPE, mean of eight validation periods")
    axis.legend(frameon=False, loc="upper left", bbox_to_anchor=(1, 1))
    _finish(figure, "error_and_bias")


def main() -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    before_and_after(json.loads(Path(OUTPUT / "results.json").read_text(encoding="utf-8")))
    error_and_bias()


if __name__ == "__main__":
    main()
