"""An entity nobody categorised holds no ``domain``; a chosen category is a subject area.

- **The model.** ``Entity.domain`` has no default category: every class reads ``None``
  for a node that stores none, and writes no ``domain`` for an entity that holds none.
  A stored category still reads as its member.
- **The door.** A Goal's and a Choice's requests take no category by default, any
  subject area when one is chosen, and refuse a system domain (``knowledge``,
  ``tasks``), on create and on update.
- **The DSL line.** A choice line with no energy state has no category.
- **The form.** The category control offers "No category" and the subject areas; a stored
  value that is no category stays selected, so a save never clears it unasked.
- **The vault door.** A file's ``domain:`` is refused when it is a system domain.
- **Learning alignment.** An entity with no category matches no path on category.
- **The lists.** The goals page keeps its category filter when one category sits beside
  goals with none; the path-step domains list is the subject areas.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from fasthtml.common import to_xml
from pydantic import BaseModel, ValidationError

from adapters.inbound.activity_ui_factory import _some_outside_every_category
from adapters.persistence.neo4j.neo4j_mapper import from_neo4j_node, to_neo4j_node
from core.models.choice.choice_request import ChoiceCreateRequest, ChoiceUpdateRequest
from core.models.entity import Entity
from core.models.entity_types import ENTITY_TYPE_CLASS_MAP
from core.models.enums.entity_enums import Domain, EntityType
from core.models.goal.goal import Goal
from core.models.goal.goal_request import GoalCreateRequest, GoalUpdateRequest
from core.models.pathways.learning_path import LearningPath
from core.models.pathways.lp_position import LpPosition
from core.models.task.task import Task
from core.models.type_hints import EntityUID, UserUID
from core.services.dsl import parse_activity_line
from core.services.dsl.activity_domain_converters import activity_to_choice_request
from core.services.infrastructure.learning_alignment_bridge import LearningAlignmentBridge
from core.services.ingestion.validator import validate_entity_data
from core.services.ps_service import PsService
from core.utils.activity_list_views import GOAL_LIST_VIEW
from core.utils.result_simplified import Result
from ui.patterns.activity_form_helper import FormFill, category_select

if TYPE_CHECKING:
    from core.models.goal.goal_update_intent import GoalUpdateIntent
    from core.ports.domain_protocols import GoalsOperations
    from core.services.base_service import BaseService

OWNER = "user_0123456789abcdef"
STAMPS = {"created_at": "2026-12-01T10:00:00+00:00", "updated_at": "2026-12-01T10:00:00+00:00"}


def _class_name(cls: type) -> str:
    return cls.__name__


def _member_value(member: Domain) -> str:
    return member.value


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
    @pytest.mark.parametrize("cls", [Entity, *ENTITY_TYPE_CLASS_MAP.values()], ids=_class_name)
    def test_no_class_names_a_default_category(self, cls: type) -> None:
        (domain,) = (f for f in fields(cls) if f.name == "domain")
        assert domain.default is None

    def test_a_node_with_no_domain_reads_none(self) -> None:
        assert from_neo4j_node(_node(), Task).domain is None

    def test_a_stored_category_reads_as_its_member(self) -> None:
        assert from_neo4j_node(_node(domain="health"), Task).domain is Domain.HEALTH
        # A stored system domain is a readable value: the read refuses no member.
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
    @pytest.mark.parametrize("model", list(CREATE), ids=_class_name)
    def test_a_create_with_no_category_holds_none(self, model: type[BaseModel]) -> None:
        assert model(**CREATE[model]).model_dump()["domain"] is None

    @pytest.mark.parametrize("model", list(CREATE), ids=_class_name)
    @pytest.mark.parametrize("area", Domain.subject_areas(), ids=_member_value)
    def test_a_create_takes_every_subject_area(self, model: type[BaseModel], area: Domain) -> None:
        assert model(**CREATE[model], domain=area.value).model_dump()["domain"] is area

    @pytest.mark.parametrize(
        "model",
        [GoalCreateRequest, ChoiceCreateRequest, GoalUpdateRequest, ChoiceUpdateRequest],
        ids=_class_name,
    )
    @pytest.mark.parametrize("word", ["knowledge", "tasks", "system", "all"])
    def test_a_system_domain_is_no_category(self, model: type[BaseModel], word: str) -> None:
        with pytest.raises(ValidationError, match="a category is one of"):
            model(**CREATE.get(model, {}), domain=word)

    @pytest.mark.parametrize("model", [GoalUpdateRequest, ChoiceUpdateRequest], ids=_class_name)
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


def _position(path_domain: Domain | None) -> LpPosition:
    path = LearningPath(uid="lp.t.breath", title="Breath", domain=path_domain)
    return LpPosition(
        user_uid=OWNER,
        active_paths=[path],
        current_steps={},
        completed_step_uids=set(),
        next_recommended=[],
        generated_at=datetime(2026, 12, 1, tzinfo=UTC),
        readiness_scores={},
    )


class _GoalsService:
    service_name = "goals.learning"
    model_class = Goal


class TestLearningAlignment:
    """An entity with no category matches no learning path on category."""

    def test_no_category_matches_no_path(self) -> None:
        for path_domain in (Domain.HEALTH, Domain.GOALS, None):
            alignment = _position(path_domain).assess_goal_alignment("Run a marathon", None)
            assert alignment["supporting_paths"] == []
            assert alignment["learning_path_support"] == 0.0

    def test_a_category_matches_the_path_that_shares_it(self) -> None:
        alignment = _position(Domain.HEALTH).assess_goal_alignment("Run a marathon", "health")
        assert alignment["supporting_paths"] == ["lp.t.breath"]

    @pytest.mark.anyio
    async def test_the_bridge_lends_an_uncategorised_goal_no_category(self) -> None:
        goal = Goal(uid="goal_0123456789abcdef", title="Run", user_uid=OWNER)

        async def get(_uid: EntityUID) -> Result[Goal]:
            return Result.ok(goal)

        async def get_user(_uid: UserUID) -> Result[list[Goal]]:
            return Result.ok([goal])

        bridge: LearningAlignmentBridge[Goal] = LearningAlignmentBridge(
            # The bridge reads two attributes of its service: this stand-in holds both.
            service=cast("BaseService[GoalsOperations, Goal, GoalUpdateIntent]", _GoalsService()),
            backend_get=get,
            backend_get_user=get_user,
            domain=Domain.GOALS,
            entity_name="goal",
        )
        # The path's domain is the bridge's own: a goal with no category is not lent it.
        assessed = await bridge.assess_learning_alignment(
            EntityUID(goal.uid), _position(Domain.GOALS)
        )

        assert assessed.is_ok, assessed.expect_error()
        assert assessed.value["supporting_learning_paths"] == []
        assert assessed.value["learning_path_support_score"] == 0.0


FILE = Path("goal.md")


class TestTheVaultDoor:
    """A file's ``domain:`` is a category on every type: a system domain is refused."""

    @pytest.mark.parametrize("entity_type", [EntityType.GOAL, EntityType.TASK, EntityType.KU])
    @pytest.mark.parametrize("word", ["knowledge", "tasks", "finance"])
    def test_a_system_domain_is_refused_against_its_field(
        self, entity_type: EntityType, word: str
    ) -> None:
        refused = validate_entity_data(entity_type, {"title": "Run", "domain": word}, FILE)
        assert refused.is_error
        error = refused.expect_error()
        assert error.details["field"] == "domain"
        assert "is a category, one of: tech" in error.message

    @pytest.mark.parametrize("entity_type", [EntityType.GOAL, EntityType.KU])
    def test_a_subject_area_and_no_domain_pass(self, entity_type: EntityType) -> None:
        assert validate_entity_data(entity_type, {"title": "Run", "domain": "health"}, FILE).is_ok
        assert validate_entity_data(entity_type, {"title": "Run", "domain": None}, FILE).is_ok
        assert validate_entity_data(entity_type, {"title": "Run"}, FILE).is_ok


class TestAStoredValueThatIsNoCategory:
    """The edit form never clears a stored value unasked."""

    def test_a_stored_system_domain_stays_selected_and_is_labelled(self) -> None:
        html = to_xml(category_select(Domain.FINANCE))
        assert '<option value="finance" selected>finance (not a category)</option>' in html
        assert '<option value="">No category</option>' in html

    def test_saving_it_unchanged_is_refused_with_the_list(self) -> None:
        with pytest.raises(ValidationError, match="a category is one of"):
            GoalUpdateRequest(title="Renamed", domain="finance")

    def test_a_stored_knowledge_shows_as_no_category(self) -> None:
        html = to_xml(category_select(Domain.KNOWLEDGE))
        assert '<option value="" selected>No category</option>' in html
        assert "knowledge" not in html


class TestAWordThatIsNoCategory:
    """An unknown word gets the answer a system domain gets: the list of categories."""

    @pytest.mark.parametrize("model", [GoalCreateRequest, GoalUpdateRequest], ids=_class_name)
    def test_a_request_lists_only_what_it_accepts(self, model: type[BaseModel]) -> None:
        with pytest.raises(ValidationError) as refused:
            model(**CREATE.get(model, {}), domain="heath")
        message = str(refused.value)
        assert "a category is one of: tech" in message
        assert "knowledge" not in message

    def test_the_vault_door_lists_only_what_it_accepts(self) -> None:
        refused = validate_entity_data(EntityType.GOAL, {"title": "Run", "domain": "heath"}, FILE)
        message = refused.expect_error().message
        assert "is a category, one of: tech" in message
        assert "knowledge" not in message


class TestAVaultDomainThatIsNoWord:
    @pytest.mark.parametrize("value", [123, ["health"], True])
    def test_it_gets_the_category_answer(self, value: object) -> None:
        refused = validate_entity_data(EntityType.GOAL, {"title": "Run", "domain": value}, FILE)
        message = refused.expect_error().message
        assert "is a category, one of: tech" in message
        assert "knowledge" not in message


class TestTheGoalsCategoryFilter:
    """The goals page offers its category filter whenever it can narrow the list."""

    def _goal(self, suffix: str, domain: Domain | None) -> Goal:
        return Goal(uid=f"goal_00000000000000{suffix}", title="Run", user_uid=OWNER, domain=domain)

    def test_an_uncategorised_goal_is_outside_every_category(self) -> None:
        goals = [self._goal("a1", Domain.HEALTH), self._goal("a2", None)]
        assert _some_outside_every_category(GOAL_LIST_VIEW, goals, ["health"])

    def test_goals_that_all_hold_the_category_leave_nothing_to_narrow(self) -> None:
        goals = [self._goal("a1", Domain.HEALTH), self._goal("a2", Domain.HEALTH)]
        assert not _some_outside_every_category(GOAL_LIST_VIEW, goals, ["health"])


def test_the_path_step_domains_list_is_the_subject_areas() -> None:
    listed = PsService.list_step_domains(object.__new__(PsService))
    assert listed.value == [area.value for area in Domain.subject_areas()]
    assert "knowledge" not in listed.value
