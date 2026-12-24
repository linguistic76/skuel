"""
A prerequisite is met when the learner has mastered it
======================================================

    met       the required Ku is in ``context.mastered_knowledge_uids`` (the learner holds
              a ``MASTERED`` edge to it)
    not met   anything else

The score says how well, never whether. One learner, worked by hand:

    low           MASTERED at 0.4                       met
    high          MASTERED at 0.95                      met
    unscored      MASTERED, no score (the map says 1.0)  met
    both          both edges (the MASTERED edge's 0.7)   met
    study         IN_PROGRESS at 0.9                    not met
    early         IN_PROGRESS at 0.3                    not met
    scored-only   a score of 0.95 and no edge           not met
    never         nothing anywhere                      not met

``scored-only`` is a state no build of the context produces (the map holds a Ku of
either set and no other). It is held here so no reader falls back on the score.

A reader that asked the score at 0.7 answered ``low`` and ``study`` the other way round
and counted ``scored-only`` met.

Readiness is the share of prerequisites met, and a thing is ready at
``PrerequisiteReadiness.SHARE_MET_WHEN_READY`` of them. That share is not a cut of any
score, and no caller sets it.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.models.context_types import (
    ContextualExercise,
    ContextualGoal,
    ContextualKnowledge,
    ContextualTask,
)
from core.models.pathways.path_step import PathStep
from core.models.task.task import Task
from core.ports.query_types import PrereqMasteryResult
from core.services.exercises.exercise_service import ExerciseService
from core.services.goals.goals_planning_service import GoalsPlanningService
from core.services.infrastructure import prerequisite_checker
from core.services.infrastructure.prerequisite_checker import (
    PrerequisiteChecker,
    build_learning_requirements,
)
from core.services.ps.ps_graph_service import PsGraphService
from core.services.tasks.tasks_planning_service import TasksPlanningService
from core.services.user.unified_user_context import RichUserContext, UserContext
from core.utils.result_simplified import Result

SCORES = {
    "ku.low": 0.4,
    "ku.high": 0.95,
    "ku.unscored": 1.0,
    "ku.both": 0.7,
    "ku.study": 0.9,
    "ku.early": 0.3,
    "ku.scored-only": 0.95,
}
MASTERED = {"ku.low", "ku.high", "ku.unscored", "ku.both"}
IN_PROGRESS = {"ku.study", "ku.early"}

TABLE = [
    "ku.low",
    "ku.high",
    "ku.unscored",
    "ku.both",
    "ku.study",
    "ku.early",
    "ku.scored-only",
    "ku.never",
]
MET = ["ku.low", "ku.high", "ku.unscored", "ku.both"]
NOT_MET = ["ku.study", "ku.early", "ku.scored-only", "ku.never"]


def _rich() -> UserContext:
    """The learner as the rich depth holds them: a score for each Ku of either set."""
    return UserContext(
        user_uid="user_test",
        knowledge_mastery=dict(SCORES),
        mastered_knowledge_uids=set(MASTERED),
        in_progress_knowledge_uids=set(IN_PROGRESS),
        completed_task_uids={"task.done"},
    )


def _standard() -> UserContext:
    """The same learner as the standard depth holds them: scores for mastered Kus only."""
    return UserContext(
        user_uid="user_test",
        knowledge_mastery={uid: score for uid, score in SCORES.items() if uid in MASTERED},
        mastered_knowledge_uids=set(MASTERED),
        in_progress_knowledge_uids=set(IN_PROGRESS),
        completed_task_uids={"task.done"},
    )


Depth = Callable[[], UserContext]
DEPTHS: list[Depth] = [_rich, _standard]


def _mastered_only(*uids: str) -> UserContext:
    """A learner who holds the edge to each Ku and a score for none of them."""
    return UserContext(user_uid="user_test", mastered_knowledge_uids=set(uids))


# --------------------------------------------------------------------------------------
# the check
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("depth", DEPTHS)
def test_the_check_answers_the_table(depth: Depth) -> None:
    answer = PrerequisiteChecker.check_prerequisites(TABLE, [], depth())
    # four of the eight
    assert answer.score == 4 / 8
    assert answer.is_ready is False
    assert answer.missing_knowledge == tuple(NOT_MET)
    assert answer.missing_tasks == ()
    # the first three not met, and no score in the reason
    assert answer.blocking_reasons == (
        "Missing knowledge: ku.study",
        "Missing knowledge: ku.early",
        "Missing knowledge: ku.scored-only",
    )


@pytest.mark.parametrize("depth", DEPTHS)
@pytest.mark.parametrize(("uid", "met"), [(u, True) for u in MET] + [(u, False) for u in NOT_MET])
def test_the_check_answers_each_row(depth: Depth, uid: str, met: bool) -> None:
    answer = PrerequisiteChecker.check_prerequisites([uid], [], depth())
    assert answer.score == (1.0 if met else 0.0)
    assert answer.is_ready is met
    assert answer.missing_knowledge == (() if met else (uid,))
    assert answer.blocking_reasons == (() if met else (f"Missing knowledge: {uid}",))


def test_the_check_reads_no_score_at_all() -> None:
    """The edge alone is enough: a context holding the set and an empty score map."""
    answer = PrerequisiteChecker.check_prerequisites(
        ["ku.a", "ku.b"], [], _mastered_only("ku.a", "ku.b")
    )
    assert answer.score == 1.0
    assert answer.missing_knowledge == ()


def test_the_check_counts_tasks_beside_knowledge() -> None:
    # low met, study not; task.done met, task.open not: two of four
    answer = PrerequisiteChecker.check_prerequisites(
        ["ku.low", "ku.study"], ["task.done", "task.open"], _rich()
    )
    assert answer.score == 2 / 4
    assert answer.missing_knowledge == ("ku.study",)
    assert answer.missing_tasks == ("task.open",)
    assert answer.blocking_reasons == (
        "Missing knowledge: ku.study",
        "Incomplete prerequisite: task.open",
    )


def test_the_convenience_readers_answer_the_same_check() -> None:
    assert PrerequisiteChecker.calculate_readiness_score(TABLE, [], _rich()) == 4 / 8
    assert PrerequisiteChecker.identify_blocking_reasons(TABLE, [], _rich(), max_reasons=2) == [
        "Missing knowledge: ku.study",
        "Missing knowledge: ku.early",
    ]
    assert TasksPlanningService._calculate_readiness_score(TABLE, ["task.open"], _rich()) == 4 / 9


# --------------------------------------------------------------------------------------
# ready is a share of the prerequisites met, and no caller sets it
# --------------------------------------------------------------------------------------


def _of(met: int, total: int) -> tuple[list[str], UserContext]:
    """``total`` required Kus of which the learner has mastered ``met``."""
    required = [f"ku.n{n}" for n in range(total)]
    return required, _mastered_only(*required[:met])


@pytest.mark.parametrize(
    ("met", "total", "ready"),
    [
        (7, 10, True),  # exactly the share
        (69, 100, False),  # just under it
        (2, 3, False),
        (3, 4, True),
        (0, 1, False),
        (1, 1, True),
    ],
)
def test_ready_is_the_share_of_prerequisites_met(met: int, total: int, ready: bool) -> None:
    required, context = _of(met, total)
    answer = PrerequisiteChecker.check_prerequisites(required, [], context)
    assert answer.score == met / total
    assert answer.is_ready is ready
    assert answer.is_blocked is (not ready)

    task = ContextualTask.from_entity_and_context(
        "task.t", "T", context, prerequisite_knowledge=required
    )
    assert task.readiness_score == met / total
    assert task.can_start is ready
    assert task.is_ready() is ready

    goal = ContextualGoal.from_entity_and_context(
        "goal.g", "G", context, required_knowledge_uids=required
    )
    assert goal.readiness_score == met / total
    assert goal.is_ready() is ready
    assert goal.to_dict()["is_ready"] is ready

    exercise = ContextualExercise(uid="ex.e", title="E", readiness_score=met / total)
    assert exercise.is_ready is ready


def test_can_start_follows_a_readiness_the_caller_overrides() -> None:
    """``can_start`` is the share against the readiness in effect, not the check's own."""
    required, context = _of(0, 2)
    raised = ContextualTask.from_entity_and_context(
        "task.t", "T", context, prerequisite_knowledge=required, readiness_override=0.8
    )
    assert (raised.readiness_score, raised.can_start) == (0.8, True)
    assert raised.learning_gaps == tuple(required)

    required, context = _of(2, 2)
    lowered = ContextualTask.from_entity_and_context(
        "task.t", "T", context, prerequisite_knowledge=required, readiness_override=0.5
    )
    assert (lowered.readiness_score, lowered.can_start) == (0.5, False)


def _plan_context(tasks: dict[str, list[str]], mastered: set[str]) -> RichUserContext:
    """A rich context holding each task with the Kus it applies."""
    context = RichUserContext(user_uid="user_test")
    context.active_task_uids = list(tasks)
    context.mastered_knowledge_uids = mastered
    context.entities_rich = {
        "tasks": [
            {
                "entity": Task(uid=uid, title=uid, user_uid="user_test"),
                "graph_context": {"applied_knowledge": [{"uid": ku} for ku in kus]},
            }
            for uid, kus in tasks.items()
        ]
    }
    return context


@pytest.mark.anyio
async def test_the_plans_task_read_offers_a_task_at_the_share() -> None:
    """The read takes the Kus a task applies as its knowledge prerequisites.

    Seven of ten mastered is the share exactly: offered. Six of nine is under it:
    withheld. A task that applies nothing is offered.
    """
    ten = [f"ku.n{n}" for n in range(10)]
    nine = [f"ku.m{n}" for n in range(9)]
    context = _plan_context(
        {"task.at": ten, "task.under": nine, "task.free": []},
        mastered={*ten[:7], *nine[:6]},
    )
    planner = TasksPlanningService(backend=MagicMock(), cross_domain_query=MagicMock())

    read = await planner.get_actionable_tasks_for_user(context)

    assert read.is_ok, read
    assert {task.uid: task.readiness_score for task in read.value} == {
        "task.at": 7 / 10,
        "task.free": 1.0,
    }


def test_the_share_is_seven_tenths() -> None:
    from core.constants import PrerequisiteReadiness

    assert PrerequisiteReadiness.SHARE_MET_WHEN_READY == 0.7


def test_no_reader_takes_a_threshold_from_its_caller() -> None:
    for reader in (
        PrerequisiteChecker.check_prerequisites,
        PrerequisiteChecker.calculate_readiness_score,
        PrerequisiteChecker.identify_blocking_reasons,
        build_learning_requirements,
        TasksPlanningService._calculate_readiness_score,
    ):
        assert "mastery_threshold" not in inspect.signature(reader).parameters, reader
    assert "DEFAULT_MASTERY_THRESHOLD" not in vars(prerequisite_checker)
    # the goals read asks the check: it holds no arithmetic of its own
    assert "_calculate_readiness_score_static" not in vars(GoalsPlanningService)


# --------------------------------------------------------------------------------------
# the learning-requirements payload
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("depth", DEPTHS)
def test_learning_requirements_split_by_the_edge(depth: Depth) -> None:
    payload = build_learning_requirements(TABLE, [], depth())
    knowledge = payload["knowledge_requirements"]
    assert [row["uid"] for row in knowledge["mastered_knowledge"]] == MET
    assert [row["uid"] for row in knowledge["knowledge_gaps"]] == NOT_MET
    assert knowledge["total_required"] == 8
    assert knowledge["total_mastered"] == 4
    assert knowledge["mastery_percentage"] == 50.0
    # four gaps at two hours each
    assert payload["learning_paths"]["estimated_learning_time"] == 8
    assert payload["learning_analysis"]["ready_to_start"] is False
    assert payload["learning_analysis"]["knowledge_complete"] is False


# --------------------------------------------------------------------------------------
# a task, a goal
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("depth", DEPTHS)
def test_a_task_is_ready_by_what_the_learner_mastered(depth: Depth) -> None:
    context = depth()
    # mastered at 0.4: met
    low = ContextualTask.from_entity_and_context(
        "task.low", "T", context, prerequisite_knowledge=["ku.low"]
    )
    assert (low.readiness_score, low.can_start) == (1.0, True)
    assert low.learning_gaps == ()
    assert low.blocking_reasons == ()
    assert low.learning_requirements is not None
    assert low.learning_requirements["learning_analysis"]["ready_to_start"] is True

    # studied to 0.9: not met
    study = ContextualTask.from_entity_and_context(
        "task.study", "T", context, prerequisite_knowledge=["ku.study"]
    )
    assert (study.readiness_score, study.can_start) == (0.0, False)
    assert study.learning_gaps == ("ku.study",)
    assert study.blocking_reasons == ("Missing knowledge: ku.study",)
    assert study.learning_requirements is not None
    assert study.learning_requirements["learning_analysis"]["ready_to_start"] is False


@pytest.mark.parametrize("depth", DEPTHS)
def test_a_goal_is_ready_by_what_the_learner_mastered(depth: Depth) -> None:
    context = depth()
    # low and both met, study and never not: two of four
    goal = ContextualGoal.from_entity_and_context(
        "goal.g",
        "G",
        context,
        required_knowledge_uids=["ku.low", "ku.study", "ku.both", "ku.never"],
    )
    assert goal.readiness_score == 2 / 4
    assert goal.learning_gaps == ("ku.study", "ku.never")
    assert goal.learning_requirements is not None
    knowledge = goal.learning_requirements["knowledge_requirements"]
    assert [row["uid"] for row in knowledge["mastered_knowledge"]] == ["ku.low", "ku.both"]
    assert knowledge["mastery_percentage"] == 50.0


# --------------------------------------------------------------------------------------
# a Ku to learn next
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("depth", DEPTHS)
@pytest.mark.parametrize(("uid", "met"), [(u, True) for u in MET] + [(u, False) for u in NOT_MET])
def test_a_kus_prerequisite_is_met_by_the_edge(depth: Depth, uid: str, met: bool) -> None:
    item = ContextualKnowledge.from_entity_and_context(
        "ku.next", "Next", depth(), prerequisite_uids=[uid]
    )
    assert item.prerequisites_met is met
    # 1.0 with every prerequisite met, 0.3 with one missing
    assert item.readiness_score == (1.0 if met else 0.3)
    assert item.blocking_reasons == (() if met else (f"Missing prerequisite: {uid}",))


def test_a_ku_names_its_first_three_missing_prerequisites() -> None:
    item = ContextualKnowledge.from_entity_and_context(
        "ku.next", "Next", _rich(), prerequisite_uids=TABLE
    )
    assert item.prerequisites_met is False
    assert item.blocking_reasons == (
        "Missing prerequisite: ku.study",
        "Missing prerequisite: ku.early",
        "Missing prerequisite: ku.scored-only",
    )
    assert item.prerequisite_count == 8


def test_a_ku_with_no_prerequisite_has_them_met() -> None:
    item = ContextualKnowledge.from_entity_and_context("ku.next", "Next", _rich())
    assert item.prerequisites_met is True
    assert item.blocking_reasons == ()


def test_how_well_a_ku_is_known_stays_its_score() -> None:
    """The score still says how well: a Ku mastered at 0.4 has that much mastery."""
    item = ContextualKnowledge.from_entity_and_context("ku.low", "Low", _rich())
    assert item.user_mastery == 0.4
    assert item.relevance_score == 1.0 - 0.4
    assert item.mastery_category() == "developing"


# --------------------------------------------------------------------------------------
# an exercise's prerequisites
# --------------------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("depth", DEPTHS)
async def test_an_exercise_is_blocked_by_what_is_not_mastered(depth: Depth) -> None:
    backend = AsyncMock()
    backend.get_required_knowledge.return_value = Result.ok(
        [{"uid": uid, "title": uid, "entity_type": "ku"} for uid in TABLE]
    )
    service = ExerciseService(backend=backend)
    blocking, readiness = await service._compute_prereq_readiness("ex.e", depth())
    assert blocking == tuple(NOT_MET)
    assert readiness == 4 / 8


# --------------------------------------------------------------------------------------
# the gap analysis on a target step
# --------------------------------------------------------------------------------------


def _row(uid: str, edge: str, score: float | None) -> PrereqMasteryResult:
    return {"ku_uid": uid, "edge": edge, "score": score, "confidence": None, "last_practiced": None}


STEP_ROWS = [
    _row("ps.done", "MASTERED", 1.0),
    # mastered at a score under any cut
    _row("ps.low", "MASTERED", 0.4),
    # mastered with no score at all
    _row("ps.unscored", "MASTERED", None),
    # both edges, the study further along than the mastery's score
    _row("ps.both", "MASTERED", 0.7),
    _row("ps.both", "IN_PROGRESS", 0.9),
    # in study to 0.9, and in study with no score
    _row("ps.study", "IN_PROGRESS", 0.9),
    _row("ps.started", "IN_PROGRESS", None),
    # a learner with no edge of one kind comes back as a row of nulls
    {"ku_uid": None, "edge": None, "score": None, "confidence": None, "last_practiced": None},
]
STEP_UIDS = ["ps.done", "ps.low", "ps.unscored", "ps.both", "ps.study", "ps.started", "ps.never"]


@pytest.mark.anyio
@pytest.mark.parametrize("rows", [STEP_ROWS, STEP_ROWS[::-1]], ids=["as read", "reversed"])
async def test_the_gap_analysis_sorts_by_the_edge(rows: list[PrereqMasteryResult]) -> None:
    repo = AsyncMock()
    repo.get.return_value = Result.ok(PathStep(uid="ps.target", title="Target"))
    repo.find_prerequisite_chain.return_value = Result.ok(
        [PathStep(uid=uid, title=uid) for uid in STEP_UIDS]
    )
    repo.query_user_mastery_for_prereqs.return_value = Result.ok(rows)

    read = await PsGraphService(repo=repo).analyze_knowledge_gaps("ps.target", "user_test")

    assert read.is_ok, read
    analysis = read.value
    # the four MASTERED edges, whatever they score; the both-edge step by its MASTERED row
    assert {row["uid"]: row["mastery_score"] for row in analysis["completed"]} == {
        "ps.done": 1.0,
        "ps.low": 0.4,
        "ps.unscored": None,
        "ps.both": 0.7,
    }
    assert {row["uid"]: row["progress"] for row in analysis["in_progress"]} == {
        "ps.study": 0.9,
        "ps.started": None,
    }
    assert [row["uid"] for row in analysis["gaps"]] == ["ps.never"]
    # four of seven completed
    assert analysis["total_prerequisites"] == 7
    assert analysis["readiness_score"] == 4 / 7
    assert analysis["status"] == "needs_work"
