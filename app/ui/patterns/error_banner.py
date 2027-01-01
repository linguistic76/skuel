"""Error Banner Pattern - User-Friendly Error Rendering

Reusable error banner component for displaying Result[T] errors to users.

Usage:
    from ui.patterns.error_banner import render_error_banner

    if result.is_error:
        return BasePage(
            content=render_error_banner(
                "Unable to load tasks",
                result.error.message
            ),
            title="Tasks",
            request=request
        )

WCAG Compliance:
    - role="alert" for an error or warning, role="status" for info (set by Alert);
      role="status" for any banner its caller makes polite (``polite=True``)
    - Semantic color coding (error=red, warning=yellow, info=blue)
    - Clear, actionable messages
"""

from typing import TYPE_CHECKING

from fasthtml.common import Details, Div, P, Summary

from ui.feedback import Alert, AlertT

if TYPE_CHECKING:
    from fasthtml.common import FT

# Map severity strings to AlertT variants
_SEVERITY_TO_ALERTT: dict[str, AlertT] = {
    "error": AlertT.error,
    "warning": AlertT.warning,
    "info": AlertT.info,
    "success": AlertT.success,
}


def render_error_banner(
    user_message: str,
    technical_details: str | None = None,
    severity: str = "error",
    show_details: bool = False,
    polite: bool = False,
) -> FT:
    """
    Render user-friendly error banner.

    Args:
        user_message: User-facing error message (clear, actionable)
        technical_details: Developer/debug information (optional)
        severity: Alert severity ('error', 'warning', 'info')
        show_details: Whether to render technical_details. Callers at the
            route boundary decide (typically ``get_settings().application.debug``) —
            this component never reads config itself.
        polite: Announce the banner as ``role="status"`` instead of the
            severity's role (an error or warning is ``role="alert"``): for a
            warning beside content that re-renders often, such as a search that
            could not search every kind. The default keeps the severity's role.

    Returns:
        Alert component with error message

    Example:
        # Simple error
        render_error_banner("Unable to save task")

        # With technical details (rendered only when the caller opts in)
        render_error_banner(
            "Unable to save task",
            technical_details="Database connection timeout",
            severity="error"
        )

        # Warning (non-critical)
        render_error_banner(
            "Some data may be incomplete",
            severity="warning"
        )
    """
    # Icon map for visual distinction
    icon_map = {
        "error": "❌",
        "warning": "⚠️",
        "info": "ℹ️",
        "success": "✅",
    }
    icon = icon_map.get(severity, "❌")

    # Build banner content
    content = [
        Div(
            Span(icon, cls="mr-2 shrink-0", **{"aria-hidden": "true"}),
            Span(user_message, cls="font-semibold min-w-0 break-words"),
            cls="flex items-start min-w-0 flex-1",
        )
    ]

    if technical_details and show_details:
        content.append(
            Details(
                Summary("Technical Details (Dev Mode)", cls="cursor-pointer text-sm mt-2"),
                P(
                    technical_details,
                    cls="text-sm mt-2 font-mono bg-secondary p-2 rounded-sm break-words",
                ),
                cls="mt-2 min-w-0",
            )
        )

    # Alert sets the live-region role from the severity — role="alert" for an
    # error or warning, which is already assertive; no aria-live on top — or
    # role="status" when the caller asks for a polite banner.
    return Alert(
        *content,
        variant=_SEVERITY_TO_ALERTT.get(severity, AlertT.error),
        cls="shadow-lg",
        polite=polite,
    )


def render_slot_error(slot_id: str, message: str) -> FT:
    """The error banner in a fragment's slot — the Div HTMX swaps ``outerHTML`` on.

    ``slot_id`` first so a route can bind it once (``partial(render_slot_error,
    "habit-insights")``) and hand the message-renderer to ``refuse``.
    """
    return Div(render_error_banner(message), id=slot_id)


def render_inline_error(message: str) -> FT:
    """
    Render inline error message for form fields.

    Args:
        message: Error message for specific field

    Returns:
        Small error text element

    Example:
        Div(
            Input(name="title", cls="border-error"),
            render_inline_error("Title is required"),
        )
    """
    return P(
        message,
        cls="text-error text-sm mt-1 break-words",
        role="alert",
    )


def render_empty_state_with_error(
    title: str,
    message: str,
    action_label: str | None = None,
    action_href: str | None = None,
) -> FT:
    """
    Render empty state with error context.

    Args:
        title: Empty state title
        message: Explanation of why it's empty (include error context)
        action_label: Optional call-to-action button label
        action_href: Optional call-to-action button link

    Returns:
        Empty state component with error context

    Example:
        render_empty_state_with_error(
            "No Tasks Found",
            "Unable to load tasks. Please refresh the page or try again later.",
            action_label="Refresh",
            action_href="/tasks"
        )
    """
    from fasthtml.common import H3

    from ui.components import ButtonT
    from ui.primitives import ButtonLink

    content = [
        H3(title, cls="text-xl font-bold text-muted-foreground mb-2"),
        P(message, cls="text-muted-foreground mb-4"),
    ]

    if action_label and action_href:
        content.append(ButtonLink(action_label, href=action_href, cls=ButtonT.primary, size="sm"))

    return Div(*content, cls="text-center py-12 px-4")


# Import Span for use in this module
from fasthtml.common import Span  # noqa: E402

__all__ = [
    "render_error_banner",
    "render_inline_error",
    "render_slot_error",
    "render_empty_state_with_error",
]
