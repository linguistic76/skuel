"""The choice page lists the principles that bear on a choice in two lists, with controls.

"Informed by" holds the principles that informed the choice and "Went against" the
ones it went against. Each row carries a Remove button named with its principle, the
form below adds one of the learner's principles to either list, and the read-only
Connections block leaves out what the section lists. Each control swaps the section
alone, so text typed into another form of the page stays.
"""

from __future__ import annotations

import re

import pytest
from fasthtml.common import to_xml

from core.models.choice.choice import Choice
from core.models.enums import EntityStatus
from core.models.enums.choice_enums import ChoicePrincipleRelation
from core.ports.query_types import EntityConnection
from ui.activities.choices_views import ChoiceDetailView, PrinciplesSection

CHOICE = Choice(uid="choice_page", user_uid="user_page", title="A choice")


def _link(
    heading: str, rel_type: str, uid: str, title: str, kind: str = "principle"
) -> EntityConnection:
    return EntityConnection(
        heading=heading,
        rel_type=rel_type,
        connected_uid=uid,
        title=title,
        connected_type=kind,
        inferred=False,
        confidence=None,
    )


INFORMED = _link("Principles that inform this choice", "INFORMS_CHOICE", "principle_a", "Be honest")
AGAINST = _link(
    "Principles this choice went against", "CONFLICTS_WITH_PRINCIPLE", "principle_b", "Rest well"
)
HABIT = _link(
    "Habits that inform this choice", "INFORMS_CHOICE", "habit_a", "Morning walk", "habit"
)
GOAL = _link("Goals this choice affects", "AFFECTS_GOAL", "goal_a", "Run a race", "goal")

# A control takes the section out of the door's answer and swaps the section it sits in.
SWAPS_THE_SECTION_ALONE = {
    'hx-target="#choice-principles-choice_page"',
    'hx-select="#choice-principles-choice_page"',
    'hx-swap="outerHTML"',
}


def _list(html: str, relation: ChoicePrincipleRelation) -> str:
    start = html.index(f'data-choice-principles="{relation.value}"')
    end = html.find("data-choice-principles=", start + 1)
    return html[start : end if end != -1 else html.index("data-choice-add-principle")]


def test_each_principle_is_listed_once_under_its_own_heading() -> None:
    html = to_xml(PrinciplesSection(CHOICE, [INFORMED, AGAINST, HABIT, GOAL]))

    informed = _list(html, ChoicePrincipleRelation.INFORMED_BY)
    against = _list(html, ChoicePrincipleRelation.WENT_AGAINST)
    assert ">Informed by<" in informed and ">Went against<" in against
    assert "Be honest" in informed and "Rest well" not in informed
    assert "Rest well" in against and "Be honest" not in against
    assert 'href="/principles/detail?uid=principle_a"' in informed
    # a habit that informs the choice, and a goal, are not principles
    assert "Morning walk" not in html and "Run a race" not in html


def test_each_row_carries_a_remove_button_named_with_its_principle() -> None:
    html = to_xml(PrinciplesSection(CHOICE, [INFORMED, AGAINST]))

    buttons = re.findall(r"<button[^>]*data-choice-principle-remove=[^>]*>", html)
    assert len(buttons) == 2
    for button, uid, name in (
        (buttons[0], "principle_a", "Remove principle Be honest from Informed by"),
        (buttons[1], "principle_b", "Remove principle Rest well from Went against"),
    ):
        assert f'aria-label="{name}"' in button
        assert 'hx-post="/api/choices/choice_page/principles/unlink"' in button
        assert f'"principle_uid": "{uid}"' in button
        assert set(button.split()) >= SWAPS_THE_SECTION_ALONE
        assert 'type="button"' in button


def test_a_choice_with_no_principle_says_so_in_each_list_and_offers_the_form() -> None:
    html = to_xml(PrinciplesSection(CHOICE, [HABIT]))

    assert "No principle informs this choice yet." in _list(
        html, ChoicePrincipleRelation.INFORMED_BY
    )
    assert "This choice goes against none of your principles." in _list(
        html, ChoicePrincipleRelation.WENT_AGAINST
    )
    assert "data-choice-principle-remove" not in html
    assert "data-choice-add-principle" in html


def test_one_list_empty_and_the_other_not() -> None:
    html = to_xml(PrinciplesSection(CHOICE, [AGAINST]))

    assert "No principle informs this choice yet." in html
    assert "This choice goes against none of your principles." not in html


def test_the_form_names_its_picker_and_its_select_and_posts_the_door() -> None:
    html = to_xml(PrinciplesSection(CHOICE, []))
    form = html[html.index("<form") : html.index("</form>")]

    assert 'hx-post="/api/choices/choice_page/principles"' in form
    assert set(form[: form.index(">")].split()) >= SWAPS_THE_SECTION_ALONE
    # the picker: a hidden required field the door reads, and a named search box
    assert re.search(r'<input[^>]*type="hidden"[^>]*name="principle_uid"', form)
    assert re.search(
        r'<input[^>]*role="combobox"[^>]*aria-label="Principle to add"', form
    ) or re.search(r'<input[^>]*aria-label="Principle to add"[^>]*role="combobox"', form)
    assert "/api/picker/search?type=principle" in form
    select = form[form.index("<select") : form.index("</select>")]
    assert 'name="relation"' in select
    assert 'aria-label="How the principle bears on this choice"' in select
    assert re.findall(r'<option value="([a-z_]+)"[^>]*>([^<]+)</option>', select) == [
        ("informed_by", "Informed this choice"),
        ("went_against", "This choice went against it"),
    ]
    assert re.search(r'<button[^>]*type="submit"[^>]*>Add principle</button>', form)


@pytest.mark.parametrize(
    "status", [EntityStatus.ACTIVE, EntityStatus.COMPLETED, EntityStatus.ARCHIVED]
)
def test_the_section_and_its_controls_show_on_a_choice_in_any_state(status: EntityStatus) -> None:
    choice = Choice(uid="choice_page", user_uid="user_page", title="A choice", status=status)

    html = to_xml(ChoiceDetailView(choice, [INFORMED, AGAINST]))

    assert html.count("data-choice-principle-remove") == 2
    assert "data-choice-add-principle" in html


def test_the_detail_page_lists_the_principles_in_the_section_alone() -> None:
    html = to_xml(ChoiceDetailView(CHOICE, [INFORMED, AGAINST, HABIT, GOAL]))

    assert html.count('id="choice-principles-choice_page"') == 1, "what the controls select"

    assert html.count("Be honest") == html.count("Rest well") == 2  # the link and the button's name
    # each registry heading names its list in the section, and Connections has neither
    section, connections = html.split("data-choice-add-principle")
    for heading in ("Principles that inform this choice", "Principles this choice went against"):
        assert section.count(f'aria-label="{heading}"') == 1
        assert heading not in connections
    # every other link stays where it was
    assert "Habits that inform this choice" in html and "Morning walk" in html
    assert "Goals this choice affects" in html and "Run a race" in html


def test_the_keyboard_reaches_the_controls_in_reading_order() -> None:
    """No control takes itself out of the tab order or reorders it: links, Remove
    buttons, the search box, the select, then the Add button, as they read."""
    html = to_xml(PrinciplesSection(CHOICE, [INFORMED, AGAINST]))

    stops = [
        next(group for group in match.groups() if group)
        for match in re.finditer(
            r'<a [^>]*href="(/principles/[^"]+)"'
            r'|<button[^>]*(?:aria-label="(Remove[^"]+)"|type="(submit)")'
            r'|<input[^>]*role="(combobox)"|<(select)',
            html,
        )
    ]
    assert stops == [
        "/principles/detail?uid=principle_a",
        "Remove principle Be honest from Informed by",
        "/principles/detail?uid=principle_b",
        "Remove principle Rest well from Went against",
        "combobox",
        "select",
        "submit",
    ]
    # only the picker's clear button, which the Escape key and the box itself cover, is skipped
    assert re.findall(r'<(\w+)[^>]*tabindex="-1"', html) == ["button"]
    assert "tabindex=" not in html.replace('tabindex="-1"', "", 1)
