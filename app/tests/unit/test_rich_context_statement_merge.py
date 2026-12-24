"""
``execute_mega_query`` merges the registry's partials and refuses a half-answer.

Every ``RICH_CONTEXT_STATEMENTS`` entry returns one row for a user that exists
and none for one that does not; the executor merges the one-row partials into
the ``mega_data`` map. The verdicts on the row counts are the point of this
module: no row anywhere is the unknown-user sentinel, and a row from some
statements but not others is a statement whose aggregation collapsed to zero
rows — a row filter after a grouped ``WITH`` does exactly that — so it fails
loudly rather than merging what arrived as "this learner has none of that".
"""

from __future__ import annotations

import copy
import re
from typing import Any

import pytest

from adapters.persistence.neo4j import user_context_queries
from adapters.persistence.neo4j.user_context_queries import (
    RICH_CONTEXT_STATEMENTS,
    UserContextQueryExecutor,
    merge_partial_context,
)
from core.models.ku.ku import Ku
from core.models.task.task import Task
from core.models.type_hints import UserUID
from core.utils.result_simplified import Errors, Result
from tests.helpers.stored_node import STAMPS

_USER_UID = UserUID("user_test")


class _FakeExecutor:
    """Answers each registered statement with the rows scripted for it."""

    def __init__(self, rows_by_statement: dict[str, list[dict[str, Any]] | Exception]) -> None:
        self._rows = rows_by_statement
        self.params_seen: list[dict[str, Any]] = []

    async def execute_query(
        self, query: str, params: dict[str, Any] | None = None
    ) -> Result[list[dict[str, Any]]]:
        self.params_seen.append(params or {})
        name = next(name for name, text in RICH_CONTEXT_STATEMENTS if text == query)
        scripted = self._rows[name]
        if isinstance(scripted, Exception):
            return Result.fail(Errors.database(operation="execute_query", message=str(scripted)))
        return Result.ok(scripted)


def _one_row(partial: dict[str, Any]) -> list[dict[str, Any]]:
    # A fresh row each time, as the driver hands one: the executor reads it in place.
    return [{"result": copy.deepcopy(partial)}]


_PARTIALS: dict[str, dict[str, Any]] = {
    "tasks_and_goals": {
        "uids": {"active_task_uids": ["t1"], "active_goal_uids": ["g1"]},
        "entities": {
            "tasks": [
                {
                    "entity": {
                        "uid": "t1",
                        "title": "T1",
                        "entity_type": "task",
                        "user_uid": _USER_UID,
                        **STAMPS,
                    },
                    "graph_context": {},
                }
            ],
            "goals": [],
        },
        "progress_counts": {"tasks_completed": 0, "tasks_total": 1},
    },
    "habits_and_events": {
        "uids": {
            "active_habit_uids": ["h1"],
            "upcoming_event_uids": [],
            "event_standing": [
                {
                    "uid": "e1",
                    "event_date": "2026-10-01",
                    "status": "completed",
                    "recurrence_pattern": "weekly",
                }
            ],
        },
        "entities": {
            "habits": [
                {
                    "entity": {
                        "uid": "h1",
                        "title": "H1",
                        "entity_type": "habit",
                        "user_uid": _USER_UID,
                        **STAMPS,
                    },
                    "graph_context": {},
                }
            ],
            "events": [],
        },
    },
    "habit_adherence": {
        "uids": {
            "habit_adherence": [
                {
                    "uid": "h1",
                    "completion_stamps": ["2026-10-01T12:00:00"],
                    "recurrence_pattern": "daily",
                    "target_days_per_week": None,
                }
            ]
        },
    },
    "principles_and_choices": {
        "uids": {
            "core_principle_uids": [],
            "pending_choice_uids": [],
            "resolved_choice_uids": ["c1"],
        },
        "entities": {"principles": [], "choices": []},
    },
    "principle_support": {
        "rich": {
            "principle_support": [
                {"uid": "p1", "goal_uids": ["g1"], "task_uids": [], "habit_uids": []}
            ]
        },
    },
    "principle_choice_outcomes": {
        "rich": {
            "principle_choice_outcomes": [
                {
                    "uid": "p1",
                    "choices_guided": 2,
                    "choices_rated": 1,
                    "rating_total": 4,
                    "choices_rated_good": 1,
                }
            ],
            "choices_owned": 3,
            "choices_principle_informed": 2,
            "choices_against_a_principle": 1,
        },
    },
    "knowledge": {
        "uids": {
            "knowledge_mastery": [{"uid": "ku1", "edge": "MASTERED", "score": 0.9}],
            "ku_view_data": [],
        },
        "rich": {
            "knowledge": [
                {
                    "uid": "ku1",
                    "ku": {"uid": "ku1", "title": "K1", "entity_type": "ku", **STAMPS},
                    "graph_context": {},
                }
            ]
        },
    },
    "curriculum": {
        "uids": {
            "enrolled_path_uids": ["lp1"],
            "enrollments": [{"uid": "lp1", "status": "completed", "enrolled_at": None}],
            "active_moc_uids": [],
        },
        "entities": {"learning_paths": [], "path_steps": []},
        "rich": {"learning_paths": [], "path_steps": []},
    },
    "learner_state": {
        "life_path": {"uid": "lp.life", "alignment_score": 0.5, **STAMPS},
        "activity_report": None,
        "active_insights_raw": [],
    },
    "life_path_knowledge": {
        "rich": {
            "life_path_knowledge": [{"uid": "ku1", "prerequisite_uids": []}],
            "life_path_goal_uids": ["g1"],
        },
    },
}


def test_merge_folds_shared_sections_and_takes_owned_ones_whole() -> None:
    merged: dict[str, Any] = {}
    for partial in _PARTIALS.values():
        merge_partial_context(merged, partial)

    assert sorted(merged) == [
        "active_insights_raw",
        "activity_report",
        "entities",
        "life_path",
        "progress_counts",
        "rich",
        "uids",
    ]
    # a section six statements contribute to holds every key, from every one of them
    assert sorted(merged["uids"]) == [
        "active_goal_uids",
        "active_habit_uids",
        "active_moc_uids",
        "active_task_uids",
        "core_principle_uids",
        "enrolled_path_uids",
        "enrollments",
        "event_standing",
        "habit_adherence",
        "knowledge_mastery",
        "ku_view_data",
        "pending_choice_uids",
        "resolved_choice_uids",
        "upcoming_event_uids",
    ]
    assert sorted(merged["entities"]) == [
        "choices",
        "events",
        "goals",
        "habits",
        "learning_paths",
        "path_steps",
        "principles",
        "tasks",
    ]
    assert sorted(merged["rich"]) == [
        "choices_against_a_principle",
        "choices_owned",
        "choices_principle_informed",
        "knowledge",
        "learning_paths",
        "life_path_goal_uids",
        "life_path_knowledge",
        "path_steps",
        "principle_choice_outcomes",
        "principle_support",
    ]
    # a section one statement owns arrives as is — including a null
    assert merged["life_path"] == {"uid": "lp.life", "alignment_score": 0.5, **STAMPS}
    assert merged["activity_report"] is None
    assert merged["active_insights_raw"] == []


_STATEMENT_COMMENT = re.compile(r"//[^\n]*")
# A node returned whole: ``properties(n)``, or a projection of every property.
_WHOLE_NODE = re.compile(r"\bproperties\(\s*\w+\s*\)|\b\w+\s*\{\s*\.\*[^}]*\}")
_WITHOUT_ITS_VECTOR = re.compile(r"\w+ \{\.\*, embedding: null\}")


def test_a_statement_returns_a_node_whole_without_its_vector() -> None:
    """A node a user-context statement returns whole is every property but ``embedding``.

    An embedded node stores a vector of ``EmbeddingGeometry.DIMENSION`` floats that no
    model holds (``core/models/node_state.py``); returned, it is most of the reply. The
    whole nodes are the nine kinds ``read_rich_context_nodes`` reads, one projection each.
    """
    statements = {
        name: text
        for name, text in vars(user_context_queries).items()
        if name.endswith("_QUERY") and isinstance(text, str)
    }
    assert set(statements.values()) >= {text for _, text in RICH_CONTEXT_STATEMENTS}
    whole = [
        (name, projection)
        for name, text in statements.items()
        for projection in _WHOLE_NODE.findall(_STATEMENT_COMMENT.sub("", text))
    ]

    assert [found for found in whole if not _WITHOUT_ITS_VECTOR.fullmatch(found[1])] == []
    assert len(whole) == 9


@pytest.mark.asyncio
async def test_every_statement_runs_with_the_one_parameter_map() -> None:
    fake = _FakeExecutor({name: _one_row(partial) for name, partial in _PARTIALS.items()})

    result = await UserContextQueryExecutor(fake).execute_mega_query(_USER_UID, min_confidence=0.5)

    assert result.is_ok, result.error
    assert len(fake.params_seen) == len(RICH_CONTEXT_STATEMENTS)
    assert all(params == fake.params_seen[0] for params in fake.params_seen)
    assert fake.params_seen[0]["user_uid"] == _USER_UID
    assert fake.params_seen[0]["min_confidence"] == 0.5
    assert result.value["uids"]["active_task_uids"] == ["t1"]
    assert result.value["uids"]["enrolled_path_uids"] == ["lp1"]
    assert result.value["uids"]["enrollments"] == [
        {"uid": "lp1", "status": "completed", "enrolled_at": None}
    ]
    assert result.value["life_path"]["uid"] == "lp.life"


@pytest.mark.asyncio
async def test_the_executor_hands_back_each_node_read_as_its_model() -> None:
    fake = _FakeExecutor({name: _one_row(partial) for name, partial in _PARTIALS.items()})

    result = await UserContextQueryExecutor(fake).execute_mega_query(_USER_UID)

    assert result.is_ok, result.error
    [task_item] = result.value["entities"]["tasks"]
    assert isinstance(task_item["entity"], Task)
    assert isinstance(result.value["rich"]["knowledge"][0]["ku"], Ku)
    assert result.value["unread_rich_nodes"] == ()


@pytest.mark.asyncio
async def test_no_row_from_any_statement_is_the_unknown_user_sentinel() -> None:
    fake = _FakeExecutor({name: [] for name in _PARTIALS})

    result = await UserContextQueryExecutor(fake).execute_mega_query(_USER_UID)

    assert result.is_ok
    assert result.value == {"uids": {}, "entities": {}, "rich": {}, "unread_rich_nodes": ()}


@pytest.mark.asyncio
async def test_a_row_from_some_statements_but_not_others_fails_loudly() -> None:
    """A collapsed aggregation must not merge as 'this learner has none of that'."""
    rows: dict[str, list[dict[str, Any]] | Exception] = {
        name: _one_row(partial) for name, partial in _PARTIALS.items()
    }
    rows["learner_state"] = []
    fake = _FakeExecutor(rows)

    result = await UserContextQueryExecutor(fake).execute_mega_query(_USER_UID)

    assert result.is_error
    message = result.expect_error().message
    assert "['learner_state']" in message
    assert "returned no row" in message


@pytest.mark.asyncio
async def test_a_failed_statement_fails_the_read() -> None:
    rows: dict[str, list[dict[str, Any]] | Exception] = {
        name: _one_row(partial) for name, partial in _PARTIALS.items()
    }
    rows["knowledge"] = RuntimeError("connection reset")
    fake = _FakeExecutor(rows)

    result = await UserContextQueryExecutor(fake).execute_mega_query(_USER_UID)

    assert result.is_error
    assert "connection reset" in result.expect_error().message
