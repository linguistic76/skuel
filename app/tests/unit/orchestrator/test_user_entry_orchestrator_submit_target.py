"""``UserEntryOrchestrator.get_submit_target`` — what the Submit page may name.

An Exercise through its audience-scoped read; a RevisedExercise through the
revision's own audience read (``get_visible_to_user``: its owner, or the student
it is addressed to), titled by its root; everything else one not-found. Who that
read admits is measured over a real graph in
``tests/integration/test_revision_addressee_audience.py``; here the read is a
double that admits ``STUDENT`` and ``TEACHER``. Its owner is told she sent it; its
student carries the turn-in door's refusal, when it would refuse.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.models.enums.learning_enums import TurnInRefusal
from core.orchestrator.user_entry_orchestrator import UserEntryOrchestrator
from core.utils.result_simplified import ErrorCategory, Errors, Result

STUDENT = "user_student"
TEACHER = "user_teacher"


def _not_found(uid: str, resource: str = "Exercise"):
    return Result.fail(Errors.not_found(resource=resource, identifier=uid))


def _orchestrator(*, exercises: dict[str, str], revision=None, revision_error=None, refusal=None):
    """``exercises`` maps uid → title for the scoped read; a revision is one model or none;
    ``refusal`` is what the turn-in door's refusal read answers."""

    async def scoped(uid: str, user_uid: str):
        if uid in exercises:
            return Result.ok(SimpleNamespace(uid=uid, title=exercises[uid]))
        return _not_found(uid)

    async def audience(uid: str, user_uid: str):
        if revision_error is not None:
            return revision_error
        if revision is None or uid != revision.uid or user_uid not in (STUDENT, TEACHER):
            return _not_found(uid, "RevisedExercise")
        return Result.ok(revision)

    exercise_service = MagicMock()
    exercise_service.get_exercise_for_user = AsyncMock(side_effect=scoped)
    revised = MagicMock()
    revised.get_visible_to_user = AsyncMock(side_effect=audience)
    entries = MagicMock()
    entries.read_turn_in_refusal = AsyncMock(return_value=Result.ok(refusal))
    return UserEntryOrchestrator(
        user_entry_service=entries,
        exercises_service=exercise_service,
        teacher_review_service=MagicMock(),
        user_service=MagicMock(),
        activity_report_service=MagicMock(),
        revised_exercise_service=revised,
        entry_report_service=MagicMock(),
        report_relationship_service=MagicMock(),
    )


def _revision(student: str = STUDENT, root: str | None = "ex.root"):
    return SimpleNamespace(
        uid="re_1",
        title="Revision 2",
        student_uid=student,
        user_uid=TEACHER,
        original_exercise_uid=root,
    )


@pytest.mark.asyncio
async def test_an_exercise_in_the_callers_audience_is_named_by_its_title() -> None:
    o = _orchestrator(exercises={"ex.root": "The Gentle Return"})
    result = await o.get_submit_target("ex.root", STUDENT)
    assert result.is_ok
    assert result.value.title == "The Gentle Return"
    assert result.value.is_revision is False


@pytest.mark.asyncio
async def test_a_revision_for_the_named_student_is_named_by_its_root() -> None:
    o = _orchestrator(exercises={"ex.root": "The Gentle Return"}, revision=_revision())
    result = await o.get_submit_target("re_1", STUDENT)
    assert result.is_ok
    assert result.value.title == "The Gentle Return"
    assert result.value.is_revision is True


@pytest.mark.asyncio
async def test_the_revision_is_read_as_the_caller() -> None:
    o = _orchestrator(exercises={"ex.root": "The Gentle Return"}, revision=_revision())
    await o.get_submit_target("re_1", STUDENT)
    o._revised_exercise.get_visible_to_user.assert_awaited_once_with("re_1", STUDENT)


@pytest.mark.asyncio
async def test_the_revisions_owner_is_told_she_sent_it_and_nothing_more_is_read() -> None:
    o = _orchestrator(exercises={"ex.root": "The Gentle Return"}, revision=_revision())
    result = await o.get_submit_target("re_1", TEACHER)
    assert result.is_ok and result.value.sent_by_reader is True
    assert result.value.refusal is None
    o._entries.read_turn_in_refusal.assert_not_awaited()
    # the scoped exercise read ran once, for the uid itself; the root is not read
    o._exercises.get_exercise_for_user.assert_awaited_once_with("re_1", TEACHER)


@pytest.mark.asyncio
async def test_a_revision_the_door_refuses_carries_the_refusal_and_reads_no_root() -> None:
    refused = {"refusal": TurnInRefusal.REVISION_CLOSED, "newer_revision": None}
    o = _orchestrator(
        exercises={"ex.root": "The Gentle Return"}, revision=_revision(), refusal=refused
    )
    result = await o.get_submit_target("re_1", STUDENT)
    assert result.is_ok and result.value.refusal == refused
    assert result.value.sent_by_reader is False
    o._entries.read_turn_in_refusal.assert_awaited_once_with("re_1", STUDENT)
    o._exercises.get_exercise_for_user.assert_awaited_once_with("re_1", STUDENT)


@pytest.mark.asyncio
async def test_a_revision_the_door_admits_is_named_by_its_root_with_no_refusal() -> None:
    o = _orchestrator(exercises={"ex.root": "The Gentle Return"}, revision=_revision())
    result = await o.get_submit_target("re_1", STUDENT)
    assert result.is_ok and result.value.refusal is None and not result.value.sent_by_reader
    o._entries.read_turn_in_refusal.assert_awaited_once_with("re_1", STUDENT)


@pytest.mark.asyncio
async def test_a_revision_whose_root_is_gone_keeps_its_own_title() -> None:
    o = _orchestrator(exercises={}, revision=_revision())
    result = await o.get_submit_target("re_1", STUDENT)
    assert result.is_ok and result.value.title == "Revision 2"


@pytest.mark.asyncio
async def test_a_stranger_gets_one_not_found_for_a_revision() -> None:
    o = _orchestrator(exercises={"ex.root": "The Gentle Return"}, revision=_revision())
    stranger = await o.get_submit_target("re_1", "user_stranger")
    unknown = await o.get_submit_target("re_unknown", STUDENT)
    assert stranger.is_error and unknown.is_error
    assert stranger.expect_error().category is ErrorCategory.NOT_FOUND
    # Not-yours and absent are one answer, naming the page's resource.
    assert stranger.expect_error().message == unknown.expect_error().message.replace(
        "re_unknown", "re_1"
    )


@pytest.mark.asyncio
async def test_an_unknown_uid_is_not_found() -> None:
    o = _orchestrator(exercises={})
    result = await o.get_submit_target("nothing", STUDENT)
    assert result.is_error
    assert result.expect_error().category is ErrorCategory.NOT_FOUND


@pytest.mark.asyncio
async def test_a_backend_failure_on_the_revision_read_is_not_masked_as_not_found() -> None:
    o = _orchestrator(
        exercises={},
        revision_error=Result.fail(Errors.database(operation="get", message="down")),
    )
    result = await o.get_submit_target("re_1", STUDENT)
    assert result.is_error
    assert result.expect_error().category is ErrorCategory.DATABASE


@pytest.mark.asyncio
async def test_a_backend_failure_on_the_exercise_read_is_not_masked_as_not_found() -> None:
    o = _orchestrator(exercises={})
    o._exercises.get_exercise_for_user = AsyncMock(
        return_value=Result.fail(Errors.database(operation="get", message="down"))
    )
    result = await o.get_submit_target("ex.root", STUDENT)
    assert result.is_error
    assert result.expect_error().category is ErrorCategory.DATABASE
    o._revised_exercise.get_visible_to_user.assert_not_awaited()
