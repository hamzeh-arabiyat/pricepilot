"""Colours and chart styling. Categorical colours were checked for colour-vision deficiency."""

from __future__ import annotations

import plotly.graph_objects as go
import plotly.io as pio

NAVY = "#14284b"
INK = "#33415c"
MUTED = "#64748b"
GRID = "#e6ebf1"
CONTEXT = "#a9b4c2"  # reference series and "no change"

# Fixed order. A series keeps its colour whichever filters are applied.
BLUE = "#2f5fa7"
TEAL = "#1f9e8f"
AMBER = "#cf7a22"
PURPLE = "#8b5fa8"
SERIES = [BLUE, TEAL, AMBER, PURPLE]

POSITIVE = TEAL
NEGATIVE = AMBER
DIVERGING = [[0.0, TEAL], [0.5, "#f1f3f6"], [1.0, AMBER]]

ACTION_COLORS = {
    "increase": TEAL,
    "decrease": BLUE,
    "manual_review": AMBER,
    "maintain": CONTEXT,
}

_axis = {
    "gridcolor": GRID,
    "zerolinecolor": CONTEXT,
    "linecolor": GRID,
    "tickfont": {"color": MUTED, "size": 12},
    "title": {"font": {"color": INK, "size": 12}},
    "automargin": True,
}
pio.templates["pricepilot"] = go.layout.Template(
    layout={
        "font": {"family": "Source Sans Pro, Segoe UI, sans-serif", "color": INK, "size": 13},
        "colorway": SERIES,
        "paper_bgcolor": "white",
        "plot_bgcolor": "white",
        "xaxis": _axis,
        "yaxis": _axis,
        "margin": {"l": 8, "r": 16, "t": 12, "b": 8},
        "legend": {"orientation": "h", "y": 1.02, "yanchor": "bottom", "x": 0},
        "hoverlabel": {"bgcolor": "white", "font": {"color": NAVY}},
        "bargap": 0.35,
    }
)

CSS = """
<style>
  .block-container {padding-top: 2.6rem; padding-bottom: 3rem; max-width: 1320px;}
  h1 {font-size: 1.75rem !important; font-weight: 650 !important; padding-bottom: 0 !important;}
  h3 {font-size: 1.1rem !important; font-weight: 600 !important;}
  [data-testid="stMetricLabel"] p {color: #52627a; font-size: 0.86rem;}
  [data-testid="stMetricValue"] {font-size: 1.55rem; font-weight: 620;}
  [data-testid="stSidebarNav"] a span {color: #f3f6f9;}
  [data-testid="stSidebar"] [data-testid="stCaptionContainer"] * {color: #d3dce8 !important;}
  [data-testid="stSidebar"] [data-testid="stCaptionContainer"] {opacity: 1;}
  .pp-note {color: #52627a; font-size: 0.92rem; margin: 0 0 0.9rem 0;}
  .pp-tag {display: inline-block; padding: 0.1rem 0.55rem; border-radius: 0.3rem;
           background: #e8eef5; color: #14284b; font-size: 0.78rem; font-weight: 600;}
</style>
"""
