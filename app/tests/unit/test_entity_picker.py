"""
Tests for EntityPicker — rendering, prefill, exclusions, type validation.
"""

from __future__ import annotations

import json
from html.parser import HTMLParser

import pytest
from fasthtml.common import to_xml

from ui.patterns.entity_picker import EntityPicker


def render(picker) -> str:
    return to_xml(picker)


class TestBasicRendering:
    """Smoke: the component renders an Alpine-bound dropdown with a hidden input."""

    def test_creates_hidden_input_with_name(self):
        html = render(EntityPicker(name="fulfills_goal_uid", target_type="goal"))
        assert 'type="hidden"' in html
        assert 'name="fulfills_goal_uid"' in html

    def test_attaches_alpine_data(self):
        html = render(EntityPicker(name="fulfills_goal_uid", target_type="goal"))
        assert 'x-data="entityPicker"' in html

    def test_visible_input_has_no_name(self):
        # The visible search input must NOT carry `name`, otherwise the parent
        # form would receive the search text on submit.
        html = render(EntityPicker(name="fulfills_goal_uid", target_type="goal"))
        # Exactly one element with name="fulfills_goal_uid" — the hidden input.
        assert html.count('name="fulfills_goal_uid"') == 1

    def test_search_input_has_alpine_refs(self):
        html = render(EntityPicker(name="parent_uid", target_type="task"))
        assert 'x-ref="hidden"' in html
        assert 'x-ref="search"' in html

    def test_results_panel_uses_unique_id(self):
        a = render(EntityPicker(name="parent_uid", target_type="task"))
        b = render(EntityPicker(name="parent_uid", target_type="task"))
        # Two pickers on the same page must have distinct result-panel ids.
        # The id includes a random hex token so adjacent renders differ.
        assert a != b


class TestTheSearchTakesNothingFromTheFormAroundIt:
    """htmx hands a form's hx-swap, hx-select and hx-disabled-elt down to the picker's
    search request, where each breaks it: the root stops all of them."""

    def test_the_root_stops_inheritance(self):
        html = render(EntityPicker(name="habit_uid", target_type="habit"))
        root = html[: html.index(">") + 1]
        assert 'x-data="entityPicker"' in root
        assert 'hx-disinherit="*"' in root


class _Inputs(HTMLParser):
    """The attributes of each ``<input>``, as a browser reads them."""

    def __init__(self) -> None:
        super().__init__()
        self.inputs: list[dict[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "input":
            self.inputs.append(dict(attrs))


def search_box(html: str) -> dict[str, str | None]:
    parser = _Inputs()
    parser.feed(html)
    (box,) = [attrs for attrs in parser.inputs if attrs.get("role") == "combobox"]
    return box


class TestTheSearchSendsWhatIsInTheBox:
    """htmx 1.9 evaluates a ``js:`` value as a bare function (``this`` is the window, so
    ``this.value`` sent ``q=undefined``): the search reads the box, found by the list it
    controls."""

    def test_the_value_sent_is_read_from_the_search_box(self):
        box = search_box(render(EntityPicker(name="parent_goal_uid", target_type="goal")))
        selector = json.dumps(f'[aria-controls="{box["aria-controls"]}"]')
        assert box["hx-vals"] == f"js:{{q: document.querySelector({selector}).value}}"

    def test_only_the_search_box_controls_its_list(self):
        html = render(EntityPicker(name="parent_goal_uid", target_type="goal"))
        controls = search_box(html)["aria-controls"]
        assert html.count(f'aria-controls="{controls}"') == 1
        assert html.count(f'id="{controls}"') == 1

    def test_two_pickers_read_their_own_boxes(self):
        values = [
            search_box(render(EntityPicker(name="parent_goal_uid", target_type="goal")))["hx-vals"]
            for _ in range(2)
        ]
        assert values[0] != values[1]

    def test_the_search_box_is_not_in_the_forms_body(self):
        """No ``name``, and no ``id``: FastHTML names an input after its id."""
        box = search_box(render(EntityPicker(name="parent_goal_uid", target_type="goal")))
        assert "name" not in box
        assert "id" not in box


class TestTargetTypeRouting:
    """Each target_type bakes its own /api/picker/search URL."""

    def test_goal_picker_url(self):
        html = render(EntityPicker(name="fulfills_goal_uid", target_type="goal"))
        assert "/api/picker/search?type=goal" in html

    def test_habit_picker_url(self):
        html = render(EntityPicker(name="reinforces_habit_uid", target_type="habit"))
        assert "/api/picker/search?type=habit" in html

    def test_task_picker_url(self):
        html = render(EntityPicker(name="parent_uid", target_type="task"))
        assert "/api/picker/search?type=task" in html

    def test_event_picker_url(self):
        html = render(EntityPicker(name="triggered_by_event_uid", target_type="event"))
        assert "/api/picker/search?type=event" in html

    def test_choice_picker_url(self):
        html = render(EntityPicker(name="informs_choice_uid", target_type="choice"))
        assert "/api/picker/search?type=choice" in html

    def test_principle_picker_url(self):
        html = render(EntityPicker(name="guided_by_principle_uid", target_type="principle"))
        assert "/api/picker/search?type=principle" in html

    def test_unsupported_type_raises(self):
        with pytest.raises(ValueError, match="unsupported target_type"):
            EntityPicker(name="x", target_type="not_a_type")


class TestPrefillForEditMode:
    """value + display populate hidden + visible inputs for edit forms."""

    def test_value_lands_in_hidden_input(self):
        html = render(
            EntityPicker(
                name="fulfills_goal_uid",
                target_type="goal",
                value="goal:abc123",
                display="Get fit",
            )
        )
        assert 'value="goal:abc123"' in html

    def test_display_lands_in_visible_input(self):
        html = render(
            EntityPicker(
                name="fulfills_goal_uid",
                target_type="goal",
                value="goal:abc123",
                display="Get fit",
            )
        )
        assert 'value="Get fit"' in html

    def test_no_value_renders_empty_hidden(self):
        html = render(EntityPicker(name="fulfills_goal_uid", target_type="goal"))
        assert 'value=""' in html


class TestExclusions:
    """Self-referential pickers pass exclusion params via the HTMX URL."""

    def test_exclude_uid_in_url(self):
        html = render(
            EntityPicker(
                name="parent_uid",
                target_type="task",
                exclude_uid="task:abc",
            )
        )
        assert "exclude_uid=task" in html  # urlencoded ':' may become %3A
        # Confirm the value made it through encoding
        assert "task%3Aabc" in html or "task:abc" in html

    def test_exclude_descendants_of_in_url(self):
        html = render(
            EntityPicker(
                name="parent_uid",
                target_type="task",
                exclude_descendants_of="task:xyz",
            )
        )
        assert "exclude_descendants_of=" in html

    def test_no_exclusions_when_omitted(self):
        html = render(EntityPicker(name="fulfills_goal_uid", target_type="goal"))
        assert "exclude_uid=" not in html
        assert "exclude_descendants_of=" not in html


class TestClearButton:
    """A clear (x) button is rendered, hidden until the picker holds a value,
    and wired to the Alpine ``clear()`` handler."""

    def test_clear_button_present(self):
        html = render(EntityPicker(name="fulfills_goal_uid", target_type="goal"))
        assert 'x-on:click="clear()"' in html
        assert 'aria-label="Clear goal selection"' in html

    def test_clear_button_hidden_when_empty(self):
        html = render(EntityPicker(name="fulfills_goal_uid", target_type="goal"))
        # x-show binds to hasValue() so Alpine hides it on initial empty state.
        assert 'x-show="hasValue()"' in html


class TestRequired:
    """required=True propagates to the form-submitted hidden input."""

    def test_required_set_on_hidden_input(self):
        html = render(EntityPicker(name="fulfills_goal_uid", target_type="goal", required=True))
        assert "required" in html

    def test_required_default_false(self):
        html = render(EntityPicker(name="fulfills_goal_uid", target_type="goal"))
        # No required attribute on the hidden input by default.
        # We can't simply check `'required' not in html` because Alpine attribute
        # spelling sometimes mentions it; instead look for the explicit attribute.
        assert " required" not in html or 'required="' in html.replace("aria-required", "")
