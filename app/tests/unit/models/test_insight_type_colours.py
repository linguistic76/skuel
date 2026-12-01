"""``InsightType.get_color()`` — one colour per type, readable in both themes.

The type doughnut colours each slice by its type, so a type looks the same on every
visit. Each colour is pinned as Chart.js draws it, at ``ChartColor.FILL_ALPHA`` over
the chart's surface (``--card``, from ``static/css/input.css``) in the light and the
dark theme:

- every colour is at least 3:1 against both surfaces (WCAG 1.4.11, a graphical object);
- no two colours are closer than ``MIN_DELTA_E`` (CIE76, in CIE Lab) on either surface.
"""

import itertools
import math
import re

import pytest

from core.models.insight.persisted_insight import InsightType
from core.utils.palette import ChartColor
from tests.helpers.css_contrast import RGB, contrast, hex_rgb, linear, over, token

MIN_CONTRAST = 3.0
MIN_DELTA_E = 20.0

SURFACES = {"light": token(":root", "card"), "dark": token(".dark", "card")}


def _drawn(colour: str, surface: RGB) -> RGB:
    return over(hex_rgb(colour), surface, ChartColor.FILL_ALPHA)


def _lab(rgb: RGB) -> RGB:
    red, green, blue = (linear(c) for c in rgb)
    x = (0.4124 * red + 0.3576 * green + 0.1805 * blue) / 0.95047
    y = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    z = (0.0193 * red + 0.1192 * green + 0.9505 * blue) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116

    return (116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z)))


def test_every_type_has_a_six_digit_hex_colour() -> None:
    for insight_type in InsightType:
        assert re.fullmatch(r"#[0-9A-F]{6}", insight_type.get_color()), insight_type


def test_no_two_types_share_a_colour() -> None:
    colours = [insight_type.get_color() for insight_type in InsightType]
    assert len(set(colours)) == len(colours)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_every_colour_reaches_3_to_1_on_the_chart_surface(theme: str) -> None:
    surface = SURFACES[theme]
    low = {
        insight_type.value: round(contrast(_drawn(insight_type.get_color(), surface), surface), 2)
        for insight_type in InsightType
        if contrast(_drawn(insight_type.get_color(), surface), surface) < MIN_CONTRAST
    }
    assert low == {}


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_no_two_colours_are_close_on_the_chart_surface(theme: str) -> None:
    surface = SURFACES[theme]
    close = {
        (a.value, b.value): round(
            math.dist(_lab(_drawn(a.get_color(), surface)), _lab(_drawn(b.get_color(), surface))), 1
        )
        for a, b in itertools.combinations(InsightType, 2)
        if math.dist(_lab(_drawn(a.get_color(), surface)), _lab(_drawn(b.get_color(), surface)))
        < MIN_DELTA_E
    }
    assert close == {}


def test_the_surfaces_are_read_from_input_css() -> None:
    """The control: the light card is white and the dark card is #020817."""
    assert tuple(round(c * 255) for c in SURFACES["light"]) == (255, 255, 255)
    assert tuple(round(c * 255) for c in SURFACES["dark"]) == (2, 8, 23)
