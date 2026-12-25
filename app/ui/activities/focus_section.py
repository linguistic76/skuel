"""The focus section of a task's and a goal's detail page.

A learner marks one task as their focus and one goal as primary. Each detail page
carries a small section with the one control for it: a shell the page renders, and
the content the shell loads and every press of the control swaps back in.

See: /docs/domains/tasks.md § Focus
"""

from typing import NamedTuple

from fasthtml.common import FT, A, Div, P, Span

from core.models.enums.entity_enums import EntityStatus, EntityType
from core.ports.query_types import FocusState
from ui.activities._shared import safe_id
from ui.components import Button, ButtonT


class _FocusWords(NamedTuple):
    """What the section says for one kind of focus, and where its routes live."""

    domain: str
    make: str
    held: str
    clear: str
    elsewhere: str
    not_eligible: str


_WORDS: dict[EntityType, _FocusWords] = {
    EntityType.TASK: _FocusWords(
        domain="tasks",
        make="Make this my focus",
        held="This is your focus",
        clear="Clear focus",
        elsewhere="Your focus now:",
        not_eligible="Only an open task can be your focus.",
    ),
    EntityType.GOAL: _FocusWords(
        domain="goals",
        make="Make this my primary goal",
        held="This is your primary goal",
        clear="Clear primary goal",
        elsewhere="Your primary goal now:",
        not_eligible="Only an active goal can be your primary goal.",
    ),
}


def focus_section_id(uid: str) -> str:
    """The id of the region a thing's focus control lives in and swaps into."""
    return f"focus-{safe_id(uid)}"


def FocusSection(entity_type: EntityType, uid: str, status: EntityStatus) -> FT | str:
    """The region of a detail page that holds the focus control, loading its content.

    The region is stable: it loads its content once it is on the page and each press
    swaps the content inside it, so a screen reader hears the change (``aria-live``).
    It reserves one button's height, which is what a state of one row fills; the line
    that names another focus, and a row that wraps on a phone, grow it when they load.
    A finished thing has no region: it cannot be a focus.
    """
    if status.is_terminal():
        return ""
    return Div(
        id=focus_section_id(uid),
        hx_get=f"/{_WORDS[entity_type].domain}/{uid}/focus",
        hx_trigger="load",
        hx_swap="innerHTML",
        aria_live="polite",
        cls="min-h-11 mt-3 mb-3",
        data_focus_section=entity_type.value,
    )


def FocusSectionContent(entity_type: EntityType, state: FocusState) -> FT:
    """What the region shows for one thing: the state the graph holds, and its control.

    The statement decided whether the thing may be a focus (``eligible``); nothing
    here reads the stored status.
    """
    words = _WORDS[entity_type]
    if not state["eligible"]:
        return P(words.not_eligible, cls="text-sm text-muted-foreground py-3")
    uid = state["uid"]
    target = f"#{focus_section_id(uid)}"
    set_door = f"/api/{words.domain}/{uid}/focus"
    clear_door = f"/api/{words.domain}/{uid}/focus/clear"
    if state["is_focus"]:
        return Div(
            Span("\U0001f3af", cls="text-lg", aria_hidden="true"),
            Span(words.held, cls="text-sm font-medium"),
            Button(words.clear, hx_post=clear_door, hx_target=target, **_PRESS),
            cls="flex flex-wrap items-center gap-x-3 gap-y-2",
        )
    make = Button(words.make, hx_post=set_door, hx_target=target, **_PRESS)
    other_uid = state["other_uid"]
    if other_uid is None:
        return Div(make)
    return Div(
        make,
        P(
            f"{words.elsewhere} ",
            A(
                state["other_title"] or "Untitled",
                href=f"/{words.domain}/detail?uid={other_uid}",
                cls="text-primary underline-offset-4 hover:underline break-words",
            ),
            cls="mt-2 text-sm text-muted-foreground min-w-0 break-words",
        ),
    )


# One press: post to a focus door and put its answer in the region. ``field`` is 44px
# high on a phone.
_PRESS: dict[str, str] = {
    "type": "button",
    "cls": ButtonT.default,
    "size": "field",
    "hx_swap": "innerHTML",
    "hx_disabled_elt": "this",
}
