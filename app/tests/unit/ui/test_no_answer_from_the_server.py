"""The markup half of a send that gets no answer from the server.

``static/js/skuel.js`` says it on the page and hides the refusal of an earlier send
(``tests/js/no-answer.test.js``). Held here: the container that shows the toast, and the
inline ``after-request`` handlers, which htmx runs with status 0 when no answer came: none
throws away what was typed or writes a failure of its own.
"""

import re

import pytest
from fasthtml.common import Div, to_xml

from adapters.inbound.teaching_ui import _new_group_modal
from ui.askesis.chat import _composer_form
from ui.calendar.components import reschedule_form
from ui.journals import _Composer
from ui.layouts.base_page import BasePage


def _after_request(html: str) -> str:
    found = re.search(r'hx-on(?:::|--)after-request="([^"]*)"', html)
    assert found is not None
    return found.group(1)


def test_the_page_shows_a_toast_for_as_long_as_its_sender_asks() -> None:
    html = to_xml(BasePage(Div("content"), title="A page"))

    assert "show($event.detail.message, $event.detail.type, $event.detail.duration)" in html


def test_the_toast_is_above_every_modal() -> None:
    html = to_xml(BasePage(Div("content"), title="A page"))

    container = re.search(r'<div[^>]*x-data="toastManager"[^>]*>', html)
    assert container is not None
    assert "z-9999" in container.group(0)


@pytest.mark.parametrize(
    "composer",
    [_composer_form([], {}), _Composer("A title", "general")],
    ids=["askesis", "journals"],
)
def test_a_composer_empties_its_text_only_when_an_answer_came(composer: object) -> None:
    handler = _after_request(to_xml(composer))

    condition, separator, _ = handler.partition(".value='';")
    assert separator
    assert "event.detail.xhr.status" in condition


def test_the_new_group_form_writes_no_failure_of_its_own() -> None:
    handler = _after_request(to_xml(_new_group_modal()))

    assert re.search(r"event\.detail\.xhr\.status \? 'Failed to create group: .* : ''}$", handler)


def test_a_refused_reschedule_is_an_alert() -> None:
    """``role="alert"`` is what the script hides when the next send gets no answer."""
    refused = reschedule_form(
        "event-1", with_time=True, date_value="2027-01-04", error="Choose an earlier start time"
    )

    assert re.search(r'<p[^>]*role="alert"[^>]*>Choose an earlier start time</p>', to_xml(refused))
