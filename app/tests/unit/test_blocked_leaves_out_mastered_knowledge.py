"""Blocked knowledge is knowledge the learner has not mastered, at each reader.

A Ku is blocked when the learner has not mastered it and one of its prerequisites is
unmastered too. A learner who mastered a Ku without its prerequisite is not blocked
on that Ku. ``UserContext.unmet_prerequisites_by_ku`` holds the rule; the
``blocked_knowledge_uids`` set and the ``is_blocked`` flag follow it, and so does
each reader of the three: the alert line Askesis hands the model, the next best
action, the key blocker, the state score, the state analysis, the "focus on key
prerequisites" optimisation, the knowledge predicted ready, the learning context and
its gap analysis, the context retrieved for a prerequisite question, the scope entity
extraction matches against, and the hub's unblocking order and the "unlocks" count on
a step it recommends.

Each state is a context built by hand and finished by the builder's last step, as a
build finishes it. ``EXPECTED`` is written by hand per state: the blocked Kus, each
with its unmastered prerequisites.

``unmet_prerequisites(ku_uid)`` answers for the one Ku it is asked about, mastered
or not: it is the question of a caller that already chose the Ku.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from unittest.mock import MagicMock, create_autospec

import pytest

from core.models.query_types import QueryIntent
from core.services.askesis.action_recommendation_engine import ActionRecommendationEngine
from core.services.askesis.context_retriever import ContextRetriever
from core.services.askesis.response_generator import ResponseGenerator
from core.services.askesis.state_scoring import find_key_blocker, score_current_state
from core.services.askesis.user_state_analyzer import UserStateAnalyzer
from core.services.ku_service import KuService
from core.services.ps_service import PsService
from core.services.tasks_service import TasksService
from core.services.user.intelligence import (
    UserContextIntelligence,
    UserContextIntelligenceFactory,
)
from core.services.user.unified_user_context import RichUserContext
from core.services.user.user_context_builder import UserContextBuilder
from core.utils.result_simplified import Result

MASTERED = "ku.t.mastered"
LEARNING = "ku.t.learning"
WAITING = "ku.t.waiting"
P = "ku.t.p"
Q = "ku.t.q"


@dataclass(frozen=True)
class State:
    """One learner: the prerequisite map, the two knowledge sets, and what is blocked."""

    prerequisites: dict[str, set[str]]
    mastered: set[str] = field(default_factory=set)
    in_progress: set[str] = field(default_factory=set)
    ready: set[str] = field(default_factory=set)
    blocked: dict[str, set[str]] = field(default_factory=dict)

    def context(self) -> RichUserContext:
        context = RichUserContext(
            user_uid="user_test",
            ku_prerequisites={ku: set(needs) for ku, needs in self.prerequisites.items()},
            mastered_knowledge_uids=set(self.mastered),
            in_progress_knowledge_uids=set(self.in_progress),
            ready_to_learn_uids=set(self.ready),
        )
        UserContextBuilder(query_executor=MagicMock())._finalize_context(context)
        return context


STATES: dict[str, State] = {
    # the state the rule is about: mastered, its prerequisite never mastered
    "mastered_alone": State({MASTERED: {P}}, mastered={MASTERED}),
    "in_progress": State({LEARNING: {P}}, in_progress={LEARNING}, blocked={LEARNING: {P}}),
    "both": State(
        {MASTERED: {P}, LEARNING: {Q}},
        mastered={MASTERED},
        in_progress={LEARNING},
        blocked={LEARNING: {Q}},
    ),
    "both_on_one_prerequisite": State(
        {MASTERED: {P}, LEARNING: {P}},
        mastered={MASTERED},
        in_progress={LEARNING},
        blocked={LEARNING: {P}},
    ),
    "prerequisite_mastered": State({LEARNING: {P}, P: set()}, mastered={P}, in_progress={LEARNING}),
    # the mastered Ku's prerequisite is the Ku the learner is on, and it is ready
    "mastered_ahead_of_the_ku_in_progress": State(
        {MASTERED: {LEARNING}, LEARNING: set()},
        mastered={MASTERED},
        in_progress={LEARNING},
        ready={LEARNING},
    ),
    # the neighbour: a Ku still being learned waits on the ready one
    "in_progress_behind_the_ready_ku": State(
        {WAITING: {LEARNING}, LEARNING: set()},
        in_progress={WAITING, LEARNING},
        ready={LEARNING},
        blocked={WAITING: {LEARNING}},
    ),
    # a Ku in both knowledge sets is a mastered one
    "mastered_and_in_progress": State({MASTERED: {P}}, mastered={MASTERED}, in_progress={MASTERED}),
    "its_own_prerequisite_unmastered": State(
        {LEARNING: {LEARNING}}, in_progress={LEARNING}, blocked={LEARNING: {LEARNING}}
    ),
    "its_own_prerequisite_mastered": State({MASTERED: {MASTERED}}, mastered={MASTERED}),
    # engaged at a score of 0: in neither set, and not mastered
    "in_neither_set": State({LEARNING: {P}}, blocked={LEARNING: {P}}),
    "no_prerequisite": State({LEARNING: set()}, in_progress={LEARNING}),
}

EACH = pytest.mark.parametrize("name", list(STATES))


def _prerequisites_of_the_blocked(state: State) -> list[str]:
    return sorted(set().union(*state.blocked.values())) if state.blocked else []


def _hub(context: RichUserContext) -> UserContextIntelligence:
    """The real hub over the context alone: no ZPD, no vector search, no application found."""
    ps = create_autospec(PsService, instance=True)
    ps.get_ready_to_learn_for_user.return_value = Result.ok([])
    ps.find_habits_reinforcing_knowledge.return_value = Result.ok([])
    ps.find_events_applying_knowledge.return_value = Result.ok([])
    tasks = create_autospec(TasksService, instance=True)
    tasks.get_learning_tasks_for_user.return_value = Result.ok([])
    ku = create_autospec(KuService, instance=True)
    ku.get_published_titles.return_value = Result.ok({})
    factory = UserContextIntelligenceFactory(
        tasks=tasks,
        goals=MagicMock(),
        habits=MagicMock(),
        events=MagicMock(),
        choices=MagicMock(),
        principles=MagicMock(),
        ku=ku,
        ps=ps,
        lp=MagicMock(),
        exercises=MagicMock(),
        report=MagicMock(),
        calendar=MagicMock(),
        vector_search_service=None,
        zpd_service=None,
    )
    return factory.create(context)


def _alert_lines(block: str) -> list[str]:
    lines = block.splitlines()
    if "--- Alerts ---" not in lines:
        return []
    return [line for line in lines[lines.index("--- Alerts ---") + 1 :] if line]


# ----------------------------------------------------------------------------
# The rule, where it is held
# ----------------------------------------------------------------------------


def test_the_states_cover_a_mastered_ku_with_an_unmastered_prerequisite() -> None:
    """The premise: the states that hold a mastered Ku whose prerequisite is unmastered."""
    ahead = {
        name
        for name, state in STATES.items()
        if any(state.prerequisites[ku] - state.mastered for ku in state.mastered)
    }

    assert ahead == {
        "mastered_alone",
        "both",
        "both_on_one_prerequisite",
        "mastered_ahead_of_the_ku_in_progress",
        "mastered_and_in_progress",
    }


@EACH
def test_the_blocked_map_holds_no_mastered_ku(name: str) -> None:
    state = STATES[name]
    context = state.context()

    assert context.unmet_prerequisites_by_ku() == state.blocked
    assert not set(context.unmet_prerequisites_by_ku()) & state.mastered


@EACH
def test_the_blocked_set_and_the_flag_follow_the_map(name: str) -> None:
    state = STATES[name]
    context = state.context()

    assert context.blocked_knowledge_uids == set(state.blocked)
    assert context.is_blocked is bool(state.blocked)


@EACH
def test_a_named_ku_is_answered_whether_or_not_it_is_mastered(name: str) -> None:
    """The one-Ku question keeps a mastered Ku's unmastered prerequisites."""
    state = STATES[name]
    context = state.context()

    for ku_uid, needs in state.prerequisites.items():
        assert context.unmet_prerequisites(ku_uid) == needs - state.mastered


@EACH
def test_the_extraction_scope_holds_every_engaged_ku(name: str) -> None:
    """A mastered Ku stays in the scope entity extraction matches against: it is mastered."""
    state = STATES[name]

    assert state.context().known_or_engaged_ku_uids() == (
        state.mastered | state.in_progress | set(state.blocked)
    )


# ----------------------------------------------------------------------------
# The readers of the flag
# ----------------------------------------------------------------------------


@EACH
def test_the_model_is_told_blocked_only_for_unmastered_knowledge(name: str) -> None:
    state = STATES[name]

    block = ResponseGenerator().build_llm_context(state.context())

    assert _alert_lines(block) == (["Blocked by prerequisites"] if state.blocked else [])


@EACH
async def test_the_next_best_action_unblocks_only_unmastered_knowledge(name: str) -> None:
    state = STATES[name]

    result = await ActionRecommendationEngine().get_next_best_action(state.context())

    assert result.is_ok, result
    action = result.value
    if state.blocked:
        (prerequisite,) = _prerequisites_of_the_blocked(state)
        assert (action.title, action.target_entity) == (
            "Unblock your progress",
            ("knowledge", prerequisite),
        )
    else:
        assert action.title != "Unblock your progress"


@EACH
def test_the_key_blocker_holds_back_unmastered_knowledge(name: str) -> None:
    state = STATES[name]

    blocker = find_key_blocker(state.context())

    if state.blocked:
        assert [blocker] == _prerequisites_of_the_blocked(state)
    else:
        assert blocker is None


@EACH
def test_the_state_score_takes_its_tenth_only_from_a_blocked_learner(name: str) -> None:
    """0.5, 0.2 for no habit at risk, 0.1 for an idle day; 0.1 more when not blocked."""
    state = STATES[name]

    assert score_current_state(state.context()) == pytest.approx(0.8 if state.blocked else 0.9)


@EACH
async def test_the_state_analysis_names_the_prerequisites_of_unmastered_knowledge(
    name: str,
) -> None:
    state = STATES[name]

    result = await UserStateAnalyzer().analyze_user_state(state.context())

    assert result.is_ok, result
    analysis = result.value
    assert analysis.context_summary["capacity"]["is_blocked"] is bool(state.blocked)
    named = [
        insight.entities_involved["prerequisites"]
        for insight in analysis.insights
        if insight.title == "Progress blocked"
    ]
    assert named == ([_prerequisites_of_the_blocked(state)] if state.blocked else [])


# ----------------------------------------------------------------------------
# The readers of the set and of the map
# ----------------------------------------------------------------------------


@EACH
async def test_the_knowledge_predicted_ready_is_not_already_mastered(name: str) -> None:
    """A blocked Ku one prerequisite from ready: each blocked Ku here waits on one."""
    state = STATES[name]

    result = await ActionRecommendationEngine().predict_future_state(state.context(), 7)

    assert result.is_ok, result
    assert sorted(result.value["knowledge_ready"]) == sorted(state.blocked)


@EACH
async def test_the_learning_context_lists_a_mastered_ku_once_as_mastered(name: str) -> None:
    state = STATES[name]

    result = await ContextRetriever().get_learning_context(state.context())

    assert result.is_ok, result
    learning = result.value
    assert sorted((row["uid"], row["mastery_level"]) for row in learning["knowledge_units"]) == (
        sorted(
            [(uid, 1.0) for uid in state.mastered]
            + [(uid, 0.5) for uid in state.in_progress]
            + [(uid, 0.0) for uid in state.blocked]
        )
    )
    blocked_rows = learning["knowledge_by_status"]["blocked"]
    assert sorted(row["uid"] for row in blocked_rows) == sorted(state.blocked)


@EACH
async def test_the_gap_analysis_counts_only_unmastered_knowledge(name: str) -> None:
    state = STATES[name]

    result = await ContextRetriever().analyze_knowledge_gaps(state.context())

    assert result.is_ok, result
    assert result.value["total_gaps"] == len(state.blocked)
    assert sorted(gap["uid"] for gap in result.value["gaps"]) == sorted(state.blocked)


@EACH
async def test_a_prerequisite_question_retrieves_counts_of_unmastered_knowledge(
    name: str,
) -> None:
    state = STATES[name]

    retrieved = await ContextRetriever().retrieve_relevant_context(
        state.context(), "What do I need first?", QueryIntent.PREREQUISITE
    )

    counts = {
        key: retrieved[key]
        for key in ("unmet_prerequisites", "blocked_knowledge")
        if key in retrieved
    }
    assert counts == (
        {
            "unmet_prerequisites": len(_prerequisites_of_the_blocked(state)),
            "blocked_knowledge": len(state.blocked),
        }
        if state.blocked
        else {}
    )


@EACH
async def test_the_unblocking_order_ranks_what_holds_unmastered_knowledge_back(
    name: str,
) -> None:
    state = STATES[name]

    result = await _hub(state.context()).get_unblocking_priority_order()

    assert result.is_ok, result
    assert sorted(result.value) == [
        (prerequisite, 1) for prerequisite in _prerequisites_of_the_blocked(state)
    ]


@pytest.mark.parametrize(
    ("name", "unlocks", "score", "rationale"),
    [
        ("mastered_ahead_of_the_ku_in_progress", 0, 0.5, "Ready to learn"),
        ("in_progress_behind_the_ready_ku", 1, 0.55, "Unlocks 1 blocked items"),
    ],
)
async def test_a_recommended_step_unlocks_only_unmastered_knowledge(
    name: str, unlocks: int, score: float, rationale: str
) -> None:
    """The ready Ku is the step; what waits on it counts when it is not yet mastered."""
    result = await _hub(STATES[name].context()).get_optimal_next_path_steps(consider_capacity=False)

    assert result.is_ok, result
    (step,) = result.value
    assert step.ku_uid == LEARNING
    assert (step.unlocks_count, step.rationale) == (unlocks, rationale)
    assert step.priority_score == pytest.approx(score)


# ----------------------------------------------------------------------------
# "More than five blocked": the optimisation that reads the set's size
# ----------------------------------------------------------------------------


def _many(in_progress: int, mastered: int) -> RichUserContext:
    """``mastered`` mastered Kus, then ``in_progress`` Kus being learned, each with an
    unmastered prerequisite of its own. The mastered ones are first in the map."""
    ahead = {f"ku.t.m{n}": {f"ku.t.mp{n}"} for n in range(mastered)}
    learning = {f"ku.t.i{n}": {f"ku.t.ip{n}"} for n in range(in_progress)}
    return State(ahead | learning, mastered=set(ahead), in_progress=set(learning)).context()


@pytest.mark.parametrize(
    ("in_progress", "mastered", "unlocked"),
    [
        (5, 0, None),
        (6, 0, 6),
        (5, 1, None),  # five blocked and one mastered is not more than five blocked
        (0, 6, None),
        (6, 3, 6),
    ],
)
async def test_focus_on_key_prerequisites_counts_only_unmastered_knowledge(
    in_progress: int, mastered: int, unlocked: int | None
) -> None:
    result = await ActionRecommendationEngine().optimize_workflow(_many(in_progress, mastered))

    assert result.is_ok, result
    found = [entry for entry in result.value if entry["type"] == "learning_path"]
    if unlocked is None:
        assert found == []
        return
    (entry,) = found
    assert entry["expected_benefit"] == f"Unlock {unlocked} knowledge areas"
    # the three key prerequisites are prerequisites of Kus still being learned
    assert len(entry["implementation"]) == 3
    assert set(entry["implementation"]) <= {f"ku.t.ip{n}" for n in range(in_progress)}
