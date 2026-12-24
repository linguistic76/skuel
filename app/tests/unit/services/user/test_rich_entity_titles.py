"""``rich_entity_titles`` — every title the rich context carries, by uid.

The Insights cards and the schedule-aware recommendations name entities by it.
It must read the activity domains' rich items, the engaged-Ku window, the
learner's knowledge units and the three path-step collections, skip anything
without a title, and leave a uid the context lacks absent (the caller's Ku batch).
"""

from __future__ import annotations

from core.models.goal.goal import Goal
from core.models.ku.ku import Ku
from core.models.pathways.path_step import PathStep
from core.models.task.task import Task
from core.services.user.rich_context import rich_entity_titles
from core.services.user.unified_user_context import RichUserContext


def test_reads_every_collection_the_context_names_titles_in() -> None:
    context = RichUserContext(user_uid="user_titles")
    context.entities_rich = {
        "tasks": [
            {
                "entity": Task(uid="task_1", title="Pay bills", user_uid="user_titles"),
                "graph_context": {},
            }
        ],
        "ku": [{"entity": Ku(uid="ku.window", title="Window concept"), "graph_context": {}}],
    }
    context.knowledge_units_rich = {
        "ku.known": {"ku": Ku(uid="ku.known", title="Known"), "graph_context": {}}
    }
    context.active_path_steps_rich = [
        {"step": PathStep(uid="ps.active", title="Active step"), "graph_context": {}}
    ]
    context.current_path_steps = [
        {"uid": "ps.current", "title": "Current step", "started_at": None, "path_uids": []}
    ]
    context.mastered_path_steps = [
        {"uid": "ps.done", "title": "Mastered step", "entity_type": "path_step"}
    ]

    assert rich_entity_titles(context) == {
        "task_1": "Pay bills",
        "ku.window": "Window concept",
        "ku.known": "Known",
        "ps.active": "Active step",
        "ps.current": "Current step",
        "ps.done": "Mastered step",
    }


def test_an_item_without_a_title_contributes_nothing() -> None:
    context = RichUserContext(user_uid="user_titles")
    context.entities_rich = {
        "goals": [
            {"entity": Goal(uid="goal_1", title="", user_uid="user_titles"), "graph_context": {}}
        ]
    }
    context.knowledge_units_rich = {
        "ku.bare": {"ku": Ku(uid="ku.bare", title=""), "graph_context": {}}
    }
    assert rich_entity_titles(context) == {}


def test_no_context_is_no_titles() -> None:
    assert rich_entity_titles(None) == {}
