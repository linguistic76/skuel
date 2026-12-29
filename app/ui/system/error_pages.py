"""Error pages: what a person is shown when the app refuses a request.

Three are for a page navigation (404, 403, 405), drawn by the status handlers
(``adapters/inbound/status_pages.py``) in the one page shell every page has: the signed-in
reader's chrome, or the visitor's with Login and Sign Up. The fourth is for a posted form the
CSRF check refused, and has no chrome. Each page names no address and no role. Every wording
is a placeholder.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fasthtml.common import H1, Div, P

from ui.components import ButtonT
from ui.layouts.base_page import AuthPage, BasePage, HtmlDocument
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


def render_form_not_sent_page() -> HtmlDocument:
    """A form the CSRF check refused. It names no cause, for several lead here, and shows no
    chrome and nothing of any account: the browser keeps the answer to a form in the tab's
    history, where the next account to sign in can come back to it."""
    return AuthPage(
        Div(
            H1("This form was not sent", cls="text-2xl font-bold"),
            P(
                "Nothing was saved. Go back and copy anything you typed, then reload the page "
                "and send the form again.",
                cls="text-muted-foreground",
            ),
            ButtonLink("Go to SKUEL", href="/", cls=ButtonT.primary),
            id="error-page",
            data_status="403",
            cls="mx-auto w-full max-w-sm space-y-4 px-6 py-12",
        ),
        title="This form was not sent",
    )
