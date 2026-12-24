"""
A task's prerequisites are what it requires
===========================================

    requires   a Ku in the task's ``required_knowledge``    a prerequisite, met when mastered
    depends    a task in its ``dependencies``               a prerequisite, met when completed
    applies    a Ku in its ``applied_knowledge``            what the task practises: never a
                                                            prerequisite

The daily plan's task read (``TasksPlanningService.get_actionable_tasks_for_user``) offers
a task at ``PrerequisiteReadiness.SHARE_MET_WHEN_READY`` (0.7) of its prerequisites met.

One learner: ``low``, ``high`` and ``unscored`` mastered, ``study`` in study, ``none``
untouched; ``done-1``, ``done-2`` and ``done-3`` completed tasks, ``first`` an open one.

    task            applies   requires                    depends on             met   read
    app-none        none                                                         0/0   offered at 1.0
    app-low         low                                                          0/0   offered at 1.0
    req-low                   low                                                1/1   offered at 1.0
    req-study                 study                                              0/1   withheld
    two-of-three              low high none                                      2/3   withheld
    three-of-four             low high unscored none                             3/4   offered at 0.75
    both-none       none      none                                               0/1   withheld
    low-and-first             low                         first                  1/2   withheld
    none-and-done   low       none                        done-1 done-2 done-3   3/4   offered at 0.75

Two of three is 0.667, under the share; three of four is over it.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from core.models.context_types import ContextualTask
from core.models.task.task import Task
from core.services.tasks.tasks_planning_service import TasksPlanningService
from core.services.user.unified_user_context import RichUserContext, UserContext

USER = "user_test"
MASTERED = {"ku.low", "ku.high", "ku.unscored"}
COMPLETED = {"task.done-1", "task.done-2", "task.done-3"}

# task -> (applies, requires, depends on)
TASKS: dict[str, tuple[list[str], list[str], list[str]]] = {
    "task.first": ([], [], []),
    "task.app-none": (["ku.none"], [], []),
    "task.app-low": (["ku.low"], [], []),
    "task.req-low": ([], ["ku.low"], []),
    "task.req-study": ([], ["ku.study"], []),
    "task.two-of-three": ([], ["ku.low", "ku.high", "ku.none"], []),
    "task.three-of-four": ([], ["ku.low", "ku.high", "ku.unscored", "ku.none"], []),
    "task.both-none": (["ku.none"], ["ku.none"], []),
    "task.low-and-first": ([], ["ku.low"], ["task.first"]),
    "task.none-and-done": (
        ["ku.low"],
        ["ku.none"],
        ["task.done-1", "task.done-2", "task.done-3"],
    ),
}
OFFERED = {
    "task.first": 1.0,
    "task.app-none": 1.0,
    "task.app-low": 1.0,
    "task.req-low": 1.0,
    "task.three-of-four": 3 / 4,
    "task.none-and-done": 3 / 4,
}
WITHHELD = {"task.req-study", "task.two-of-three", "task.both-none", "task.low-and-first"}


def _refs(uids: list[str]) -> list[dict[str, str]]:
    return [{"uid": uid, "title": uid} for uid in uids]


def _context(tasks: dict[str, tuple[list[str], list[str], list[str]]]) -> RichUserContext:
    context = RichUserContext(user_uid=USER)
    context.active_task_uids = list(tasks)
    context.mastered_knowledge_uids = set(MASTERED)
    context.completed_task_uids = set(COMPLETED)
    context.entities_rich = {
        "tasks": [
            {
                "entity": Task(uid=uid, title=uid, user_uid=USER),
                "graph_context": {
                    "applied_knowledge": _refs(applies),
                    "required_knowledge": _refs(requires),
                    "dependencies": _refs(depends),
                },
            }
            for uid, (applies, requires, depends) in tasks.items()
        ]
    }
    return context


def _planner() -> TasksPlanningService:
    return TasksPlanningService(backend=MagicMock(), cross_domain_query=MagicMock())


async def _read(context: RichUserContext) -> dict[str, ContextualTask]:
    read = await _planner().get_actionable_tasks_for_user(context, limit=50)
    assert read.is_ok, read
    return {task.uid: task for task in read.value}


def _required(task: ContextualTask) -> list[str]:
    assert task.learning_requirements is not None
    knowledge = task.learning_requirements["knowledge_requirements"]
    return [row["uid"] for row in knowledge["required_knowledge"]]


def _gaps(task: ContextualTask) -> list[str]:
    assert task.learning_requirements is not None
    knowledge = task.learning_requirements["knowledge_requirements"]
    return [row["uid"] for row in knowledge["knowledge_gaps"]]


async def test_the_table_is_offered_by_what_each_task_requires() -> None:
    offered = await _read(_context(TASKS))

    assert {uid: task.readiness_score for uid, task in offered.items()} == OFFERED
    assert not WITHHELD & set(offered)
    assert set(OFFERED) | WITHHELD == set(TASKS)
    assert all(task.can_start for task in offered.values())


async def test_a_task_applying_knowledge_the_learner_has_not_mastered_is_offered() -> None:
    task = (await _read(_context(TASKS)))["task.app-none"]

    assert task.readiness_score == 1.0
    assert task.can_start is True
    assert task.learning_gaps == ()
    assert task.blocking_reasons == ()
    # it requires nothing and depends on nothing
    assert _required(task) == []
    assert _gaps(task) == []
    assert task.dependency_count == 0
    # and it still practises the Ku
    assert task.applies_knowledge == ("ku.none",)


async def test_an_offered_task_names_what_it_practises_and_requires_nothing_of_it() -> None:
    """``app-low`` applies a mastered Ku: practised, and no prerequisite of the task."""
    task = (await _read(_context(TASKS)))["task.app-low"]

    assert task.applies_knowledge == ("ku.low",)
    assert _required(task) == []
    assert task.dependency_count == 0
    assert task.learning_requirements is not None
    assert task.learning_requirements["knowledge_requirements"]["total_required"] == 0


async def test_an_offered_task_speaks_of_the_kus_it_requires() -> None:
    """``three-of-four``: three of its four required Kus are mastered, ``none`` is not."""
    task = (await _read(_context(TASKS)))["task.three-of-four"]

    assert task.readiness_score == 0.75
    assert task.can_start is True
    assert task.learning_gaps == ("ku.none",)
    assert task.blocking_reasons == ("Missing knowledge: ku.none",)
    assert _required(task) == ["ku.low", "ku.high", "ku.unscored", "ku.none"]
    assert _gaps(task) == ["ku.none"]
    # four required Kus, no dependency task
    assert task.dependency_count == 4
    # it applies nothing
    assert task.applies_knowledge == ()


async def test_required_kus_and_dependency_tasks_are_one_share() -> None:
    """``none-and-done``: one required Ku unmet, three dependency tasks completed.

    Three of four prerequisites met. The applied Ku (``low``, mastered) is not one of
    the four.
    """
    task = (await _read(_context(TASKS)))["task.none-and-done"]

    assert task.readiness_score == 0.75
    assert task.learning_gaps == ("ku.none",)
    assert task.blocking_reasons == ("Missing knowledge: ku.none",)
    assert _required(task) == ["ku.none"]
    # one required Ku and three dependency tasks
    assert task.dependency_count == 4
    assert task.applies_knowledge == ("ku.low",)


async def test_mastering_the_required_ku_offers_the_task_and_mastering_the_applied_does_not() -> (
    None
):
    """``both-none`` applies and requires the same Ku: the requirement withholds it.

    ``apart`` applies ``none`` and requires ``study``: mastering the Ku it applies
    leaves it withheld, mastering the Ku it requires offers it.
    """
    tasks = {
        "task.both-none": TASKS["task.both-none"],
        "task.apart": (["ku.none"], ["ku.study"], []),
    }

    context = _context(tasks)
    assert await _read(context) == {}

    context.mastered_knowledge_uids = {*MASTERED, "ku.none"}
    (task,) = (await _read(context)).values()
    assert task.uid == "task.both-none"
    assert task.readiness_score == 1.0
    assert task.learning_gaps == ()
    assert task.applies_knowledge == ("ku.none",)
    assert task.dependency_count == 1

    context.mastered_knowledge_uids = {*MASTERED, "ku.study"}
    (task,) = (await _read(context)).values()
    assert task.uid == "task.apart"
    assert task.readiness_score == 1.0
    assert task.applies_knowledge == ("ku.none",)
    assert _required(task) == ["ku.study"]


async def test_completing_the_task_it_depends_on_offers_the_task() -> None:
    """``low-and-first``: one of two met while ``first`` is open, two of two once done."""
    tasks = {"task.low-and-first": TASKS["task.low-and-first"]}

    context = _context(tasks)
    assert await _read(context) == {}

    context.completed_task_uids = {*COMPLETED, "task.first"}
    (task,) = (await _read(context)).values()
    assert task.readiness_score == 1.0
    assert task.dependency_count == 2


async def test_an_offered_task_names_the_goals_it_contributes_to() -> None:
    context = _context({name: TASKS[name] for name in ("task.app-low", "task.req-low")})
    context.tasks_by_goal = {
        "goal.one": ["task.app-low"],
        "goal.two": ["task.app-low", "task.req-low"],
        "goal.other": ["task.elsewhere"],
    }

    offered = await _read(context)

    assert offered["task.app-low"].contributes_to_goals == ("goal.one", "goal.two")
    assert offered["task.req-low"].contributes_to_goals == ("goal.two",)


async def test_a_standard_context_is_refused_by_name() -> None:
    """The read asks for the depth it needs: a context built by ``build()`` is refused."""
    for context in (UserContext(user_uid=USER), _standard_with_a_task()):
        read = await _planner().get_actionable_tasks_for_user(context)

        assert read.is_error
        message = read.expect_error().message
        assert "requires rich context" in message
        assert "build_rich()" in message


async def test_a_rich_context_with_no_task_under_a_goal_is_not_refused() -> None:
    """The control: the refusal is of the depth, not of an empty ``tasks_by_goal``."""
    context = _context({"task.app-low": TASKS["task.app-low"]})
    assert context.tasks_by_goal == {}

    offered = await _read(context)

    assert set(offered) == {"task.app-low"}
    assert offered["task.app-low"].contributes_to_goals == ()


def _standard_with_a_task() -> UserContext:
    context = UserContext(user_uid=USER)
    context.active_task_uids = ["task.app-low"]
    return context
