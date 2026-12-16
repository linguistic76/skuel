"""``entities_rich["ku"]`` lists only Kus the knowledge statement read.

The window list is derived from three reads: the mastery stamps, the VIEWED stamps
(``ku_view_data``) and the knowledge statement's rows, each holding its Ku's model. A
VIEWED stamp's target need not be a Ku (the learning-state writer stamps a view onto a
PathStep), and a stamp whose target has no knowledge row lists nothing. A Ku that has a
row and a stamp in the window is listed with the stamp's interaction data.
"""

from __future__ import annotations

from datetime import UTC, datetime

from core.models.ku.ku import Ku
from core.services.user.unified_user_context import UserContext
from core.services.user.user_context_populator import UserContextPopulator

_WINDOW_OPENS = datetime(2026, 9, 28, 12, 0)
_INSIDE = "2026-09-28T13:00:00Z"
_MASTERED_INSIDE = datetime(2026, 9, 28, 13, 0, tzinfo=UTC)


def _populate(context: UserContext, views: list[dict[str, object]], *kus: str) -> None:
    knowledge = [
        {"uid": uid, "ku": Ku(uid=uid, title=uid.title()), "graph_context": {}} for uid in kus
    ]
    UserContextPopulator().populate_ku_window_entities(
        context, {"ku_view_data": views}, {"knowledge": knowledge}, _WINDOW_OPENS
    )


def test_a_viewed_node_with_no_knowledge_row_is_no_ku_item() -> None:
    context = UserContext(user_uid="u")
    _populate(
        context,
        [{"uid": "ps.test.viewed-step", "last_viewed_at": _INSIDE, "view_count": 3}],
        "ku.test.other",
    )

    assert context.entities_rich["ku"] == []


def test_a_mastered_uid_with_no_knowledge_row_is_no_ku_item() -> None:
    context = UserContext(user_uid="u")
    context.mastery_timestamps = {"ku.test.unread": _MASTERED_INSIDE}
    _populate(context, [])

    assert context.entities_rich["ku"] == []


def test_a_ku_with_a_row_and_a_view_stamp_is_kept_with_its_interaction_data() -> None:
    context = UserContext(user_uid="u")
    context.knowledge_mastery = {"ku.test.viewed": 0.4}
    _populate(
        context,
        [
            {"uid": "ku.test.viewed", "last_viewed_at": _INSIDE, "view_count": 3},
            {"uid": "ps.test.viewed-step", "last_viewed_at": _INSIDE, "view_count": 1},
        ],
        "ku.test.viewed",
    )

    [item] = context.entities_rich["ku"]
    assert isinstance(item["entity"], Ku)
    assert item["entity"].uid == "ku.test.viewed"
    assert item["graph_context"] == {
        "interaction_type": "viewed",
        "last_viewed_at": _INSIDE,
        "view_count": 3,
        "score": 0.4,
    }


def test_a_ku_mastered_in_the_window_is_kept_once_as_mastered() -> None:
    context = UserContext(user_uid="u")
    context.mastery_timestamps = {"ku.test.mastered": _MASTERED_INSIDE}
    context.knowledge_mastery = {"ku.test.mastered": 0.9}
    _populate(
        context,
        [{"uid": "ku.test.mastered", "last_viewed_at": _INSIDE, "view_count": 2}],
        "ku.test.mastered",
    )

    [item] = context.entities_rich["ku"]
    assert item["entity"].uid == "ku.test.mastered"
    assert item["graph_context"] == {
        "interaction_type": "mastered",
        "mastered_at": _MASTERED_INSIDE,
        "score": 0.9,
    }
