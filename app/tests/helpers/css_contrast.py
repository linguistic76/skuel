"""Colours as the browser draws them, read from the stylesheets, and the contrast between two.

- ``token(theme, name)`` reads a theme variable (``--muted: 210 40% 96.1%``) from the
  ``:root`` (light) or ``.dark`` block of ``static/css/input.css``, the file Tailwind compiles.
- ``palette(name)`` reads a Tailwind palette colour (``--color-green-800: oklch(...)``) from the
  compiled ``static/css/output.css``, converted to sRGB and clipped to its gamut.
- ``drawn(classes, utility, theme, under)`` is the colour the ``bg`` or ``text`` utility in a
  class string draws in a theme (its ``dark:`` form under ``.dark``), at its alpha over
  ``under``: ``bg-muted/50`` compiles to ``color-mix(in oklab, hsl(var(--muted)) 50%,
  transparent)``, the colour at half alpha, composited in sRGB.
- ``contrast(a, b)`` is the WCAG 2 ratio; ``AA_TEXT`` is its floor for normal-size text.

Colours are sRGB channels from 0 to 1.
"""

import math
import re
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2]
INPUT_CSS = (APP_ROOT / "static" / "css" / "input.css").read_text()
OUTPUT_CSS = (APP_ROOT / "static" / "css" / "output.css").read_text()
AA_TEXT = 4.5
THEMES = (":root", ".dark")

RGB = tuple[float, float, float]


def theme_block(selector: str) -> str:
    """The body of the ``selector`` block in input.css (``:root``, ``.dark``, ``@theme inline``)."""
    match = re.search(
        rf"^\s*{re.escape(selector)} \{{(.*?)^\s*\}}", INPUT_CSS, re.MULTILINE | re.DOTALL
    )
    assert match, f"no {selector} block in input.css"
    return match.group(1)


def theme_var(block: str, name: str) -> str:
    """The value of ``--name`` in a block."""
    match = re.search(rf"--{name}:\s*([^;]+);", block)
    assert match, f"--{name} missing"
    return match.group(1).strip()


def hex_rgb(value: str) -> RGB:
    h = value.lstrip("#")
    return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255)


def hsl_rgb(value: str) -> RGB:
    """An HSL triplet as the tokens spell it (``210 40% 96.1%``)."""
    hue, sat, light = (float(part.rstrip("%")) for part in value.split())
    s, lum = sat / 100, light / 100
    c = (1 - abs(2 * lum - 1)) * s
    x = c * (1 - abs((hue / 60) % 2 - 1))
    m = lum - c / 2
    sector = int(hue // 60) % 6
    r, g, b = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][sector]
    return (r + m, g + m, b + m)


def token(theme: str, name: str) -> RGB:
    """A theme token (``muted``, ``foreground``) in the ``:root`` or ``.dark`` block."""
    return hsl_rgb(theme_var(theme_block(theme), name))


def _is_token(theme: str, name: str) -> bool:
    return re.search(rf"--{re.escape(name)}:", theme_block(theme)) is not None


def _encode(channel: float) -> float:
    channel = min(max(channel, 0.0), 1.0)
    return 12.92 * channel if channel <= 0.0031308 else 1.055 * channel ** (1 / 2.4) - 0.055


def palette(name: str) -> RGB:
    """A Tailwind palette colour (``green-800``) as output.css defines it, in sRGB."""
    match = re.search(
        rf"--color-{re.escape(name)}:oklch\(([\d.]+)% ([\d.]+) ([\d.]+)\)", OUTPUT_CSS
    )
    assert match, f"--color-{name} is not an oklch colour in output.css"
    lightness, chroma, hue = (float(part) for part in match.groups())
    lightness /= 100
    a = chroma * math.cos(math.radians(hue))
    b = chroma * math.sin(math.radians(hue))
    long = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    medium = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    short = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (
        _encode(4.0767416621 * long - 3.3077115913 * medium + 0.2309699292 * short),
        _encode(-1.2684380046 * long + 2.6097574011 * medium - 0.3413193965 * short),
        _encode(-0.0041960863 * long - 0.7034186147 * medium + 1.7076147010 * short),
    )


def over(top: RGB, under: RGB, alpha: float) -> RGB:
    """``top`` at ``alpha`` composited over ``under``."""
    r, g, b = (alpha * t + (1 - alpha) * u for t, u in zip(top, under, strict=True))
    return (r, g, b)


def linear(channel: float) -> float:
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def luminance(rgb: RGB) -> float:
    r, g, b = (linear(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: RGB, b: RGB) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _colour(theme: str, name: str) -> RGB | None:
    """A utility's colour name in a theme; None when it names no colour (``text-xs``)."""
    if _is_token(theme, name):
        return token(theme, name)
    if re.search(rf"--color-{re.escape(name)}:oklch\(", OUTPUT_CSS):
        return palette(name)
    return None


def drawn(classes: str, utility: str, theme: str, under: RGB) -> RGB:
    """The colour the ``utility`` (``bg`` or ``text``) in ``classes`` draws over ``under``.

    Under ``.dark`` a ``dark:`` utility wins over the plain one. ``bg-transparent``, or no
    background utility at all, draws ``under``. A class string with no colour for ``text``
    fails: a text colour is never inherited here.
    """
    candidates: dict[str, tuple[RGB | None, float]] = {}
    for cls in classes.split():
        variant, _, bare = cls.rpartition(":")
        if variant not in ("", "dark") or not bare.startswith(f"{utility}-"):
            continue
        name, _, percent = bare.removeprefix(f"{utility}-").partition("/")
        alpha = int(percent) / 100 if percent else 1.0
        if name == "transparent":
            candidates[variant] = (None, 0.0)
            continue
        rgb = _colour(theme, name)
        if rgb is not None:
            candidates[variant] = (rgb, alpha)
    chosen = candidates.get("dark") if theme == ".dark" and "dark" in candidates else None
    chosen = chosen or candidates.get("")
    if chosen is None:
        assert utility == "bg", f"no {utility} colour in {classes!r}"
        return under
    rgb, alpha = chosen
    return under if rgb is None else over(rgb, under, alpha)
