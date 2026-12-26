"""Colors and chart styling. Categorical colors were checked for color-vision deficiency."""

from __future__ import annotations

import plotly.graph_objects as go
import plotly.io as pio

NAVY = "#14284b"
INK = "#33415c"
MUTED = "#64748b"
GRID = "#e6ebf1"
CONTEXT = "#a9b4c2"  # reference series and "no change"

# Fixed order. A series keeps its color whichever filters are applied.
BLUE = "#2f5fa7"
TEAL = "#1f9e8f"
AMBER = "#cf7a22"
PURPLE = "#8b5fa8"
SERIES = [BLUE, TEAL, AMBER, PURPLE]

POSITIVE = TEAL
NEGATIVE = AMBER
# Light ends, so that dark labels stay readable in every cell.
DIVERGING = [[0.0, "#8fd0c7"], [0.5, "#f7f8fa"], [1.0, "#eab98a"]]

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
  [data-testid="stMain"] [data-testid="stCaptionContainer"] {opacity: 1;}
  [data-testid="stMain"] [data-testid="stCaptionContainer"] p {color: #52627a;}
  /* Below a wide desktop, columns wrap: charts and tables take a full row, cards share one. */
  @media (max-width: 1250px) {
    [data-testid="stHorizontalBlock"] {flex-wrap: wrap;}
    [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {min-width: 11.5rem;}
    [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:has([data-testid="stPlotlyChart"],
      [data-testid="stDataFrame"]) {min-width: 100%;}
  }
</style>
"""
