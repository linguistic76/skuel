"""Unified base page wrapper for SKUEL.

Provides consistent HTML structure, head includes, and layout for all pages.

Usage:
    from ui.layouts.base_page import BasePage
    from ui.layouts.page_types import PageType

    # Standard page (centered content)
    return BasePage(
        content,
        title="Tasks",
        request=request,
    )

    # Custom page (full-width, page manages its own layout — e.g. SidebarPage)
    return BasePage(
        content,
        page_type=PageType.CUSTOM,
        title="Study",
        request=request,
    )
"""

from typing import TYPE_CHECKING

from fasthtml.common import (
    FT,
    A,
    Body,
    Button,
    Div,
    Head,
    Html,
    Link,
    Main,
    Meta,
    P,
    Script,
    Template,
    Title,
)

from ui.layouts.navbar import (
    create_bottom_nav,
    create_bottom_nav_for_request,
    create_navbar,
    create_navbar_for_request,
)
from ui.layouts.page_types import PAGE_CONFIG, PageType
from ui.theme import dark_mode_script, pwa_headers, skuel_headers

if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import Request

# A full page: the doctype tag and the `html` element. `Html()` returns this pair
# unless it is told `doctype=False`, so a page is never one FT.
type HtmlDocument = tuple[FT, FT]

# Cache SKUEL headers at import time (output.css + HTMX + Alpine + main.css + skuel.js).
_SKUEL_HEADERS = skuel_headers()


def build_head(
    title: str,
    extra_css: list[str] | None = None,
    extra_scripts: list[str] | None = None,
) -> FT:
    """Build complete HTML head for any SKUEL page.

    This is the single source of truth for <head> content. Used by BasePage
    and any code that returns a full Html document.

    Args:
        title: Page title (appended with " - SKUEL")
        extra_css: Additional CSS file paths to include
        extra_scripts: Additional JS file paths to include. They render after
            skuel.js; Alpine loads with ``defer``, so a page library is defined
            before any Alpine component initialises.

    Returns:
        Head element with all required includes

    Note:
        BasePage returns complete Html() documents, so it provides its own <head>.
        Routes that return partial HTML use fast_app headers instead.
    """
    css_links = []
    if extra_css:
        css_links = [Link(rel="stylesheet", href=path) for path in extra_css]

    script_tags = []
    if extra_scripts:
        script_tags = [Script(src=path) for path in extra_scripts]

    return Head(
        Meta(charset="UTF-8"),
        Meta(name="viewport", content="width=device-width, initial-scale=1.0, viewport-fit=cover"),
        Title(f"{title} - SKUEL"),
        # Theme restore runs first (before CSS/scripts) so dark mode applies
        # without a flash of light theme.
        dark_mode_script(),
        # output.css + HTMX + Alpine + main.css + skuel.js — cached at import
        *_SKUEL_HEADERS,
        # Vis.js Network (self-hosted, v9.1.9) - Lateral Relationships
        Link(rel="stylesheet", href="/static/vendor/vis-network/vis-network.min.css"),
        Script(src="/static/vendor/vis-network/vis-network.min.js"),
        # SKUEL CSS
        Link(rel="stylesheet", href="/static/css/hierarchy.css"),
        # Extra CSS for specific pages
        *css_links,
        # Extra JS for specific pages
        *script_tags,
        # PWA: manifest, icons, meta tags
        *pwa_headers(),
    )


def _build_navbar(
    request: Request | None,
    active_page: str,
    user_display_name: str,
    is_authenticated: bool,
    is_admin: bool,
) -> FT:
    """Build slim top navbar, preferring request-based for auto-detection."""
    if request is not None:
        return create_navbar_for_request(request, active_page=active_page)
    return create_navbar(
        current_user=user_display_name,
        is_authenticated=is_authenticated,
        active_page=active_page,
        is_admin=is_admin,
    )


def _build_bottom_nav(
    request: Request | None,
    active_page: str,
    is_authenticated: bool,
) -> FT:
    """Build the phone bottom nav, preferring request-based for auto-detection."""
    if request is not None:
        return create_bottom_nav_for_request(request, active_page=active_page)
    return create_bottom_nav(is_authenticated=is_authenticated, active_page=active_page)


def BasePage(
    content: FT,
    title: str = "SKUEL",
    page_type: PageType = PageType.STANDARD,
    request: Request | None = None,
    active_page: str = "",
    extra_css: list[str] | None = None,
    extra_scripts: list[str] | None = None,
    user_display_name: str = "",
    is_authenticated: bool = True,
    is_admin: bool = False,
) -> HtmlDocument:
    """Unified page wrapper for consistent UX across SKUEL.

    Provides:
    - Consistent HTML head (output.css, HTMX, Alpine.js; icons are server-rendered inline SVG)
    - Navbar with active page highlighting
    - Page layout based on type (STANDARD centered, CUSTOM full-width)
    - Modal container for overlays
    - Consistent theming

    Args:
        content: Main page content
        title: Page title (shown in browser tab as "Title - SKUEL")
        page_type: Layout type (STANDARD centered, CUSTOM full-width)
        request: Starlette request (preferred - auto-detects auth/admin)
        active_page: Current page key for navbar highlighting
        extra_css: Additional CSS file paths to include
        extra_scripts: Additional JS file paths to include (forwarded to build_head)
        user_display_name: Fallback user name if no request
        is_authenticated: Fallback auth state if no request
        is_admin: Fallback admin state if no request

    Returns:
        Complete Html document with consistent structure
    """
    config = PAGE_CONFIG[page_type]

    # With a request, both chrome builders read the middleware-set auth
    # context themselves; the explicit flags are the no-request fallback.
    navbar = _build_navbar(
        request=request,
        active_page=active_page,
        user_display_name=user_display_name,
        is_authenticated=is_authenticated,
        is_admin=is_admin,
    )

    bottom_nav = _build_bottom_nav(
        request=request,
        active_page=active_page,
        is_authenticated=is_authenticated,
    )

    # The fixed bottom nav covers the bottom of the viewport: its 4rem plus the
    # device's home-indicator inset (the nav grows by the same env() value).
    # Pad main content by that height so nothing ends under the bar. Every
    # viewer gets the bar below sm; sm:pb-0 removes the padding at the width
    # the bar disappears.
    bottom_pad = "pb-[calc(4rem+env(safe-area-inset-bottom))] sm:pb-0"

    # Build main content area based on page type
    if page_type == PageType.CUSTOM:
        # Custom layout: page manages its own container and padding
        main_area = Main(content, id="main-content", cls=bottom_pad)
    else:
        # Standard layout: centered content. No viewport min-height: the
        # sticky navbar already occupies 3.5rem of it, so a full-viewport
        # main scrolls by that much on every short page.
        main_area = Main(
            Div(
                content,
                cls=f"{config['container']} {config['content_padding']}",
            ),
            id="main-content",
            cls=bottom_pad,
        )

    return Html(
        build_head(title, extra_css, extra_scripts),
        Body(
            # Skip link for keyboard navigation (WCAG 2.1 Level AA)
            A(
                "Skip to main content",
                href="#main-content",
                cls="skip-link",
            ),
            navbar,
            # PWA: offline status banner — sticky below the h-14 navbar (in flow,
            # behind the fixed desktop sidebar at z-40 and modals at z-50) so it
            # never covers bottom form submit buttons or chat composers.
            Div(
                P(
                    "You are offline. Some features may be unavailable.",
                    cls="text-sm font-medium text-center",
                ),
                cls="sticky top-14 z-30 bg-yellow-500 text-yellow-950 px-4 py-2",
                **{"x-data": "offlineIndicator", "x-show": "isOffline", "x-cloak": ""},
            ),
            main_area,
            bottom_nav,
            # Modal container for overlays
            Div(id="modal"),
            # Live region for screen reader announcements
            Div(
                id="live-region",
                role="status",
                cls="sr-only",
                **{"aria-live": "polite", "aria-atomic": "true"},
            ),
            # Toast notification container
            Div(
                **{
                    "x-data": "toastManager",
                    "x-cloak": True,
                    "x-show": "toasts.length > 0",
                    # Render toasts dispatched via the `toast` Alpine event (e.g. hierarchyTree
                    # bulk actions). `.window` because the dispatcher is not a DOM ancestor.
                    "@toast.window": "show($event.detail.message, $event.detail.type)",
                },
                # Above every modal, one appended to the body after this container included.
                cls="fixed top-4 right-4 z-9999 space-y-2",
            )(
                # x-for MUST live on a <template> — Alpine only creates the `toast` iteration
                # variable for template elements (on a plain Div the child bindings evaluate in
                # the parent scope → "toast is not defined").
                Template(
                    **{"x-for": "toast in toasts", ":key": "toast.id"},
                )(
                    # The toast floats over the page: an opaque surface behind its tint,
                    # or the content under it shows through the dark twin's wash.
                    Div(
                        Div(
                            Div(
                                P(**{"x-text": "toast.message"}, cls="text-sm font-medium"),
                                Button(
                                    "x",
                                    **{"@click": "dismiss(toast.id)"},
                                    cls="ml-4 text-lg hover:opacity-70 transition-opacity",
                                    type="button",
                                ),
                                cls="flex items-center justify-between",
                            ),
                            cls="rounded-lg border px-4 py-3",
                            **{
                                ":class": """{
                                'bg-green-50 dark:bg-green-400/10 border-green-200 dark:border-green-400/30 text-green-800 dark:text-green-300': toast.type === 'success',
                                'bg-red-50 dark:bg-red-400/10 border-red-200 dark:border-red-400/30 text-red-800 dark:text-red-300': toast.type === 'error',
                                'bg-blue-50 dark:bg-blue-400/10 border-blue-200 dark:border-blue-400/30 text-blue-800 dark:text-blue-300': toast.type === 'info',
                                'bg-yellow-50 dark:bg-yellow-400/10 border-yellow-200 dark:border-yellow-400/30 text-yellow-800 dark:text-yellow-300': toast.type === 'warning'
                            }""",
                            },
                        ),
                        cls="rounded-lg bg-background shadow-lg max-w-sm transition-all",
                    )
                )
            ),
            # PWA: service worker registration
            Script("""
                if ('serviceWorker' in navigator) {
                    navigator.serviceWorker.register('/service-worker.js');
                }
            """),
            cls="bg-background text-foreground",
        ),
    )


def AuthPage(
    content: FT,
    title: str = "SKUEL",
) -> HtmlDocument:
    """Lightweight page wrapper for unauthenticated pages (login, register).

    Loads the full SKUEL CSS stack via build_head() but renders no navbar,
    no modals, no toasts, no PWA. Use for auth flows where users are not
    logged in.

    Args:
        content: Page content (centered card/form)
        title: Page title (shown in browser tab as "Title - SKUEL")

    Returns:
        Complete Html document with minimal chrome
    """
    return Html(
        build_head(title),
        Body(
            content,
            cls="bg-background text-foreground",
        ),
    )


__all__ = ["AuthPage", "BasePage", "build_head"]
