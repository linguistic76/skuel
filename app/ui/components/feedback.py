from enum import StrEnum
from typing import Any

from fasthtml.common import FT, Div, Span

from ui.components._util import _cls

__all__ = ["Alert", "AlertT", "Loading", "Progress"]


class AlertT(StrEnum):
    info = "info"
    success = "success"
    warning = "warning"
    error = "error"


_ALERT_CLASSES: dict[str, str] = {
    "info": "bg-blue-50 dark:bg-blue-400/10 border-blue-200 dark:border-blue-400/30 text-blue-800 dark:text-blue-300",
    "success": "bg-green-50 dark:bg-green-400/10 border-green-200 dark:border-green-400/30 text-green-800 dark:text-green-300",
    "warning": "bg-yellow-50 dark:bg-yellow-400/10 border-yellow-200 dark:border-yellow-400/30 text-yellow-800 dark:text-yellow-300",
    "error": "bg-red-50 dark:bg-red-400/10 border-red-200 dark:border-red-400/30 text-red-800 dark:text-red-300",
}

# An error or warning interrupts (role="alert", implicitly assertive); an info or
# success message waits its turn (role="status", implicitly polite).
_ALERT_ROLES: dict[str, str] = {
    "info": "status",
    "success": "status",
    "warning": "alert",
    "error": "alert",
}

# CSS-only spinner — no DaisyUI dependency.
_LOADING_BASE = (
    "inline-block animate-spin rounded-full border-2 border-current border-t-transparent"
)

_LOADING_SIZES: dict[str, str] = {
    "xs": "w-3 h-3",
    "sm": "w-4 h-4",
    "md": "w-6 h-6",
    "lg": "w-8 h-8",
}


def Alert(
    *c: Any, variant: AlertT = AlertT.info, cls: str = "", polite: bool = False, **kwargs: Any
) -> FT:  # boundary: fasthtml-elements
    """Semantic alert box with icon-and-text layout.

    The live-region role follows the variant: an error or warning is
    ``role="alert"``, an info or success message ``role="status"``.

    Args:
        *c: Alert content (text, icons, etc.)
        variant: Visual style — info, success, warning, or error.
        cls: Additional Tailwind classes.
        polite: Announce the box as ``role="status"`` whatever its variant — a
            warning that must not interrupt, such as one a search re-renders on
            every keystroke. Its look is the variant's.
        **kwargs: Any HTML attribute passes through.
    """
    color_cls = _ALERT_CLASSES.get(str(variant), _ALERT_CLASSES["info"])
    role = "status" if polite else _ALERT_ROLES.get(str(variant), "status")
    return Div(
        *c,
        cls=_cls("flex items-start gap-3 rounded-lg border p-4 text-sm", color_cls, cls),
        role=role,
        **kwargs,
    )


def Loading(cls: str = "", size: str = "md", **kwargs: Any) -> Any:
    """CSS-only loading spinner.

    Args:
        cls: Additional Tailwind classes.
        size: "xs", "sm", "md", or "lg". Controls the spinner dimensions.
        **kwargs: Any HTML attribute passes through.
    """
    size_cls = _LOADING_SIZES.get(size, _LOADING_SIZES["md"])
    return Span(
        cls=_cls(_LOADING_BASE, size_cls, cls),
        role="status",
        **{"aria-label": "Loading"},
        **kwargs,
    )


_PROGRESS_COLORS: dict[str, str] = {
    "primary": "bg-primary",
    "secondary": "bg-secondary",
    "accent": "bg-violet-500",
    "info": "bg-blue-500",
    "success": "bg-green-500",
    "warning": "bg-yellow-500",
    "error": "bg-red-500",
    # No verdict: progress that is no longer being judged (a goal set aside).
    "neutral": "bg-muted-foreground/50",
}


def Progress(
    value: int | float | None = None,
    max_val: int = 100,
    cls: str = "",
    variant: str = "primary",
    **kwargs: Any,
) -> Any:  # boundary: fasthtml-elements
    """Horizontal progress bar.

    Args:
        value: Current progress (0–max_val). None renders an empty bar.
        max_val: Maximum value (default 100).
        cls: Additional Tailwind classes applied to the track.
        variant: Color token — primary, secondary, accent, info, success, warning, error,
            neutral.
        **kwargs: Any HTML attribute passes through (aria-*, data-*, etc.)
    """
    pct = round(value / max_val * 100) if value is not None else 0
    fill_cls = _PROGRESS_COLORS.get(variant, _PROGRESS_COLORS["primary"])
    return Div(
        Div(cls=_cls("h-full rounded-full transition-all", fill_cls), style=f"width:{pct}%"),
        cls=_cls("w-full bg-secondary rounded-full overflow-hidden h-2", cls),
        role="progressbar",
        **{"aria-valuenow": str(pct), "aria-valuemin": "0", "aria-valuemax": "100"},
        **kwargs,
    )
