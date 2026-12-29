"""Server-side chart generation for PDF reports using matplotlib.

Generates bar charts as base64-encoded PNG images suitable
for embedding in HTML via data URIs.  WeasyPrint renders these in PDFs.

Colour palette follows WCAG 2.2 AA contrast requirements:
- All chart colours have at least 3:1 contrast against white backgrounds
- Patterns/labels supplement colour so information is not colour-dependent
- Text labels meet 4.5:1 contrast for normal text
"""
from __future__ import annotations

import base64
import io
import logging
import textwrap

from django.utils.formats import localize

logger = logging.getLogger(__name__)

# Attempt to import matplotlib; charts are degraded gracefully if missing
try:
    import matplotlib
    matplotlib.use("Agg")  # Non-interactive backend — no display needed
    import matplotlib.pyplot as plt
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False
    logger.warning("matplotlib not installed; PDF charts will be unavailable")


# Accessible colour palette — all meet WCAG 2.2 AA 3:1 contrast on white.
# Chosen for distinguishability across common colour-vision deficiencies.
CHART_COLOURS = [
    "#3176aa",  # Blue (brand primary) — 4.9:1 contrast
    "#b35900",  # Burnt orange — 4.6:1 contrast
    "#5b21b6",  # Deep purple — 7.3:1 contrast
    "#0369a1",  # Ocean blue — 4.7:1 contrast
    "#9d174d",  # Berry — 6.2:1 contrast
    "#065f46",  # Forest green — 6.8:1 contrast
    "#92400e",  # Amber brown — 4.5:1 contrast
    "#6b21a8",  # Violet — 6.9:1 contrast
]

# Hatch patterns for accessibility — distinguish bars without relying on colour
HATCH_PATTERNS = ["", "//", "\\\\", "xx", "..", "++", "oo", "**"]

# Chart text colour — 12.6:1 contrast on white
CHART_TEXT_COLOUR = "#1a202c"

# Chart dimensions (inches) — fits within PDF letter page with margins
CHART_WIDTH = 6.5
CHART_HEIGHT = 3.5


def is_chart_available() -> bool:
    """Check if chart generation is available."""
    return MATPLOTLIB_AVAILABLE


def _fig_to_base64(fig) -> str:
    """Convert a matplotlib figure to a base64-encoded PNG data URI."""
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight",
                facecolor="white", edgecolor="none")
    buf.seek(0)
    encoded = base64.b64encode(buf.read()).decode("utf-8")
    plt.close(fig)
    return f"data:image/png;base64,{encoded}"


def generate_bar_chart(
    labels: list[str],
    values: list[float],
    title: str = "",
    ylabel: str = "",
    value_suffix: str = "",
) -> str | None:
    """Generate a bar chart comparing values across categories.

    Suitable for single-period demographic comparisons (e.g., metric
    values by age group).

    Args:
        labels: Category labels (e.g., ["Age 13-17", "Age 18-24", "Age 25+"]).
        values: Numeric values for each category.
        title: Chart title.
        ylabel: Y-axis label.
        value_suffix: Suffix for value labels (e.g., "%" for percentages).

    Returns:
        Base64 data URI string, or None if chart generation unavailable.
    """
    if not MATPLOTLIB_AVAILABLE or not labels or not values:
        return None

    fig, ax = plt.subplots(figsize=(CHART_WIDTH, CHART_HEIGHT))

    colours = [CHART_COLOURS[i % len(CHART_COLOURS)] for i in range(len(labels))]
    hatches = [HATCH_PATTERNS[i % len(HATCH_PATTERNS)] for i in range(len(labels))]

    # Bars are placed by position, because two groups can have the same name.
    positions = range(len(labels))
    room = max(80 // len(labels), 8)
    bars = ax.bar(positions, values, color=colours, edgecolor=CHART_TEXT_COLOUR,
                  linewidth=0.5)
    ax.set_xticks(positions, [textwrap.fill(str(label), room) for label in labels])

    # Apply hatch patterns for accessibility
    for bar, hatch in zip(bars, hatches):
        bar.set_hatch(hatch)

    # Add value labels on top of each bar
    for bar, val in zip(bars, values):
        ax.annotate(
            f"{localize(val)}{value_suffix}",
            (bar.get_x() + bar.get_width() / 2, val),
            xytext=(0, 3 if val >= 0 else -3), textcoords="offset points",
            ha="center", va="bottom" if val >= 0 else "top",
            fontsize=9, color=CHART_TEXT_COLOUR, fontweight="bold",
        )

    if title:
        ax.set_title(title, fontsize=12, color=CHART_TEXT_COLOUR,
                      fontweight="bold", pad=10)
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=10, color=CHART_TEXT_COLOUR)

    ax.tick_params(axis="x", labelsize=9, labelcolor=CHART_TEXT_COLOUR)
    ax.tick_params(axis="y", labelsize=9, labelcolor=CHART_TEXT_COLOUR)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#d1d5db")
    ax.spines["bottom"].set_color("#d1d5db")

    # Always include zero, and leave room for the value labels. A fall in a
    # score is a negative change.
    low, high = min(0, *values), max(0, *values)
    margin = (high - low) * 0.15 or 1
    ax.set_ylim(low - margin if low else 0, high + margin)
    if low < 0:
        ax.axhline(0, color=CHART_TEXT_COLOUR, linewidth=0.8)

    fig.tight_layout()
    return _fig_to_base64(fig)


def generate_metric_charts(table: dict | None) -> list[dict]:
    """Draw one bar chart for each measure in a report's metric table.

    ``table`` comes from ``aggregation.metric_table``. Hidden figures are left
    out, and a measure with nothing to compare gets no chart.
    """
    if not MATPLOTLIB_AVAILABLE or not table:
        return []

    charts = []
    for row in table["rows"]:
        bars = [
            (label, cell["number"]) for label, cell in zip(table["groups"], row["cells"])
            if cell["number"] is not None
        ]
        if len(bars) < 2:
            continue
        chart_uri = generate_bar_chart(
            labels=[label for label, _value in bars],
            values=[float(value) for _label, value in bars],
            title=row["label"],
            value_suffix="%" if row["percent"] else "",
        )
        if chart_uri:
            charts.append({"label": row["label"], "chart_data_uri": chart_uri})
    return charts
