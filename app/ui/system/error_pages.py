"""Error pages: what a page navigation is shown when the app refuses it (404, 403, 405).

Drawn by the status handlers (``adapters/inbound/status_pages.py``) for a page navigation only,
in the one page shell every page has: the signed-in reader's chrome, or the visitor's with
Login and Sign Up. Each page names no address and no role. Every wording is a placeholder.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fasthtml.common import Div

from ui.components import ButtonT
from ui.layouts.base_page import BasePage, HtmlDocument
from ui.patterns.page_header import PageHeader
from ui.primitives import ButtonLink

if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import Request


def _error_page(
    request: Request, *, status: int, heading: str, line: str, search: bool
) -> HtmlDocument:
    """A heading, one line, Go Home and (where the reader may look for the page) Search."""
    buttons = [ButtonLink("Go Home", href="/", cls=ButtonT.primary)]
    if search:
        buttons.append(ButtonLink("Search", href="/search", cls=ButtonT.secondary))
    return BasePage(
        Div(
            PageHeader(heading, subtitle=line),
            Div(*buttons, cls="flex flex-wrap gap-2"),
            id="error-page",
            data_status=str(status),
        ),
        title=heading,
        request=request,
    )


def render_404_page(request: Request) -> HtmlDocument:
    """The not-found page: an address no route owns, opened as a page."""
    return _error_page(
        request,
        status=404,
        heading="Page Not Found",
        line="Sorry, the page you're looking for doesn't exist.",
        search=True,
    )


def render_403_page(request: Request) -> HtmlDocument:
    """A signed-in reader on a page their role does not open."""
    return _error_page(
        request,
        status=403,
        heading="You don't have access to this page",
        line="Your account can't open this page.",
        search=False,
    )


def render_405_page(request: Request) -> HtmlDocument:
    """An address that takes only a form's answer, opened as a page."""
    return _error_page(
        request,
        status=405,
        heading="This page can't be opened directly",
        line="This address only takes a form's answer, so there is nothing to show here.",
        search=True,
    )
