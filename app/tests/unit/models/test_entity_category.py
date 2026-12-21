"""An entity nobody categorised holds no ``domain``; a chosen category is a subject area.

- **The model.** ``Entity.domain`` has no default category: every class reads ``None``
  for a node that stores none, and writes no ``domain`` for an entity that holds none.
  A stored category still reads as its member.
- **The door.** A Goal's and a Choice's requests take no category by default, any
  subject area when one is chosen, and refuse a system domain (``knowledge``,
  ``tasks``), on create and on update.
- **The DSL line.** A choice line with no energy state has no category.
- **The form.** The category control offers "No category" and the subject areas, and
  nothing else.
"""

from __future__ import annotations

from dataclasses import fields

import pytest
from fasthtml.common import to_xml
from pydantic import BaseModel, ValidationError

from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node, to_neo4j_node
from core.models.choice.choice_request import ChoiceCreateRequest, ChoiceUpdateRequest
from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import Domain
from core.models.goal.goal import Goal
from core.models.goal.goal_request import GoalCreateRequest, GoalUpdateRequest
from core.models.task.task import Task
from core.services.dsl import parse_activity_line
from core.services.dsl.activity_domain_converters import activity_to_choice_request
from ui.patterns.activity_form_helper import FormFill, category_select

OWNER = "user_0123456789abcdef"
STAMPS = {"created_at": "2026-12-01T10:00:00+00:00", "updated_at": "2026-12-01T10:00:00+00:00"}


def _node(**properties: object) -> dict[str, object]:
    return {
        "uid": "task_0123456789abcdef",
        "title": "Write",
        "entity_type": "task",
        "user_uid": OWNER,
        **STAMPS,
        **properties,
    }


class TestTheModel:
    @pytest.mark.parametrize(
        "cls", [Entity, *ENTITY_TYPE_CLASS_MAP.values()], ids=lambda c: c.__name__
    )
    def test_no_class_names_a_default_category(self, cls: type) -> None:
        (domain,) = (f for f in fields(cls) if f.name == "domain")
        assert domain.default is None

    def test_a_node_with_no_domain_reads_none(self) -> None:
        assert from_neo4j_node(_node(), Task).domain is None

    def test_a_stored_category_reads_as_its_member(self) -> None:
        assert from_neo4j_node(_node(domain="health"), Task).domain is Domain.HEALTH
        # The default the base used to write is still a readable value.
        assert from_neo4j_node(_node(domain="knowledge"), Task).domain is Domain.KNOWLEDGE

    def test_an_entity_with_no_category_writes_none(self) -> None:
        task = Task(uid="task_0123456789abcdef", title="Write", user_uid=OWNER)
        assert to_neo4j_node(task, Task)["domain"] is None

    def test_a_chosen_category_is_written_as_its_value(self) -> None:
        goal = Goal(uid="goal_0123456789abcdef", title="Run", user_uid=OWNER, domain=Domain.HEALTH)
        assert to_neo4j_node(goal, Goal)["domain"] == "health"


CREATE: dict[type[BaseModel], dict[str, str]] = {
    GoalCreateRequest: {"title": "Run a marathon"},
    ChoiceCreateRequest: {"title": "Move?", "description": "Whether to move"},
}


class TestTheDoor:
    @pytest.mark.parametrize("model", list(CREATE), ids=lambda m: m.__name__)
    def test_a_create_with_no_category_holds_none(self, model: type[BaseModel]) -> None:
        assert model(**CREATE[model]).model_dump()["domain"] is None

    @pytest.mark.parametrize("model", list(CREATE), ids=lambda m: m.__name__)
    @pytest.mark.parametrize("area", Domain.subject_areas(), ids=lambda d: d.value)
    def test_a_create_takes_every_subject_area(self, model: type[BaseModel], area: Domain) -> None:
        assert model(**CREATE[model], domain=area.value).model_dump()["domain"] is area

    @pytest.mark.parametrize(
        "model",
        [GoalCreateRequest, ChoiceCreateRequest, GoalUpdateRequest, ChoiceUpdateRequest],
        ids=lambda m: m.__name__,
    )
    @pytest.mark.parametrize("word", ["knowledge", "tasks", "system", "all"])
    def test_a_system_domain_is_no_category(self, model: type[BaseModel], word: str) -> None:
        with pytest.raises(ValidationError, match="a category is one of"):
            model(**CREATE.get(model, {}), domain=word)

    @pytest.mark.parametrize(
        "model", [GoalUpdateRequest, ChoiceUpdateRequest], ids=lambda m: m.__name__
    )
    def test_an_update_may_clear_the_category(self, model: type[BaseModel]) -> None:
        cleared = model(domain=None)
        assert cleared.model_dump()["domain"] is None
        assert "domain" in cleared.model_fields_set

    def test_the_subject_areas_leave_out_every_system_domain(self) -> None:
        areas = Domain.subject_areas()
        assert Domain.KNOWLEDGE not in areas
        assert Domain.TASKS not in areas
        assert all(area.is_subject_area() for area in areas)
        assert {member for member in Domain if member.is_subject_area()} == set(areas)


class TestTheForm:
    def test_the_control_offers_no_category_and_the_subject_areas(self) -> None:
        html = to_xml(category_select(None))
        assert 'name="domain"' in html
        assert '<option value="" selected>No category</option>' in html
        for area in Domain.subject_areas():
            assert f'<option value="{area.value}">' in html
        assert 'value="knowledge"' not in html
        assert html.count("<option") == len(Domain.subject_areas()) + 1

    def test_an_edit_form_shows_the_stored_category(self) -> None:
        html = to_xml(category_select(Domain.HEALTH))
        assert '<option value="health" selected>' in html
        assert '<option value="">No category</option>' in html

    def test_what_a_refused_submit_posted_shows_in_place_of_the_stored_one(self) -> None:
        html = to_xml(category_select(Domain.HEALTH, FormFill(values={"domain": "tech"})))
        assert '<option value="tech" selected>' in html
        assert '<option value="health">' in html

    def test_a_refused_submit_that_posted_blank_shows_no_category(self) -> None:
        html = to_xml(category_select(Domain.HEALTH, FormFill(values={"domain": None})))
        assert '<option value="" selected>No category</option>' in html


class TestTheDslLine:
    """A choice written as a DSL line takes its category from an energy state, or has none."""

    def _category(self, line: str) -> Domain | None:
        parsed = parse_activity_line(line)
        assert parsed.is_ok, parsed.expect_error()
        converted = activity_to_choice_request(parsed.value)
        assert converted.is_ok, converted.expect_error()
        request = converted.value
        assert isinstance(request, ChoiceCreateRequest)
        return request.domain

    def test_a_line_with_no_energy_state_has_no_category(self) -> None:
        assert self._category("- [ ] Whether to move @context(choice)") is None

    def test_a_line_with_an_energy_state_has_its_category(self) -> None:
        line = "- [ ] Whether to run daily @context(choice) @energy(physical)"
        assert self._category(line) is Domain.HEALTH
