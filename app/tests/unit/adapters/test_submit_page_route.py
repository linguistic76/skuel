"""``GET /submissions/submit`` — the one Submit page (Submit & Share arc PR 7).

The route names the preselected exercise, offers "Which class?" from the
student's classes, and reuses the Share panel's targets read for "Share with".
A revision its reader cannot turn in draws why in place of the form.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastcore.xml import to_xml

from adapters.inbound.user_entry_ui import create_user_entry_ui_routes
from core.models.enums.learning_enums import TurnInRefusal
from core.models.exercises.revision_turn_in import (
    EXERCISE_REMOVED_FOR_STUDENT,
    REVISION_CLOSED_FOR_STUDENT,
    SENT_BY_YOU,
)
from core.orchestrator.user_entry_orchestrator import SubmitTarget
from core.utils.result_simplified import Errors, Result
from tests.helpers.route_collector import route_collector

_TARGETS = {
    "groups": [{"uid": "g_class", "name": "Physics 101"}],
    "people": [{"uid": "user_a", "username": "alice", "display_name": "Alice"}],
}


def _request(query: dict[str, str] | None = None) -> SimpleNamespace:
    request = SimpleNamespace()
    request.session = {"user_uid": "user_student"}
    request.url = SimpleNamespace(path="/submissions/submit")
    request.method = "GET"
    request.cookies = {}
    request.headers = {}
    request.query_params = query or {}
    return request


def _handler(*, groups: list[SimpleNamespace] | None = None, targets=None, exercise=None):
    rt, registry = route_collector()
    orchestrator = SimpleNamespace(
        get_submit_target=AsyncMock(
            return_value=(
                Result.ok(exercise)
                if exercise is not None
                else Result.fail(Errors.not_found(resource="Exercise", identifier="ex_missing"))
            )
        )
    )
    groups_service = SimpleNamespace(
        get_user_groups=AsyncMock(return_value=Result.ok(groups or []))
    )
    sharing = SimpleNamespace(
        targets=AsyncMock(return_value=Result.ok(targets if targets is not None else _TARGETS))
    )
    create_user_entry_ui_routes(
        rt,
        SimpleNamespace(),
        orchestrator=orchestrator,
        groups_service=groups_service,
        entry_sharing=sharing,
        journal_batch=SimpleNamespace(),
    )
    return registry["/submissions/submit", "GET"], orchestrator, groups_service, sharing


@pytest.mark.asyncio
async def test_the_page_names_the_exercise_and_offers_the_share_targets() -> None:
    handler, orchestrator, groups_service, sharing = _handler(
        groups=[SimpleNamespace(uid="g_a", name="Physics")],
        exercise=SubmitTarget(uid="ex_1", title="The Gentle Return", is_revision=False),
    )

    html = to_xml(await handler(_request({"exercise_uid": "ex_1", "from_ps": "ps.a.b"})))

    orchestrator.get_submit_target.assert_awaited_once_with("ex_1", "user_student")
    groups_service.get_user_groups.assert_awaited_once_with("user_student", role="student")
    sharing.targets.assert_awaited_once_with("user_student")
    assert "Answering: " in html and "The Gentle Return" in html
    assert 'name="fulfills_exercise_uid" value="ex_1"' in html
    assert 'name="about_path_step_uid" value="ps.a.b"' in html
    assert 'value="group:g_class"' in html and 'value="user:alice"' in html
    assert "selectFeedback('ai')" in html  # AI is offered with an exercise


@pytest.mark.asyncio
async def test_without_an_exercise_teacher_still_works_and_several_classes_get_a_select() -> None:
    handler, orchestrator, _groups, _sharing = _handler(
        groups=[SimpleNamespace(uid="g_a", name="Physics"), SimpleNamespace(uid="g_b", name="Chem")]
    )

    html = to_xml(await handler(_request()))

    orchestrator.get_submit_target.assert_not_awaited()
    assert "x-data=\"submit('teacher', true)\"" in html
    assert 'name="teacher_group"' in html
    assert '<option value="g_b">Chem</option>' in html
    assert "Needs an exercise" in html


@pytest.mark.asyncio
async def test_an_exercise_outside_the_callers_audience_is_a_404_not_a_title() -> None:
    """A stranger's PERSONAL exercise uid discloses nothing (ADR-085): the page is not found."""
    handler, _o, _g, _s = _handler()

    response = await handler(_request({"exercise_uid": "ex_missing"}))

    assert response.status_code == 404
    html = to_xml(response.content)
    assert "Exercise not found" in html
    assert "fulfills_exercise_uid" not in html


_BACK = 'href="/revised-exercises/detail?uid=re_1"'


@pytest.mark.asyncio
async def test_the_teacher_who_sent_the_revision_is_told_only_its_student_turns_it_in() -> None:
    handler, _o, groups_service, sharing = _handler(
        exercise=SubmitTarget(uid="re_1", title="Revision 1", is_revision=True, sent_by_reader=True)
    )

    response = await handler(_request({"exercise_uid": "re_1"}))
    html = to_xml(response)

    assert SENT_BY_YOU in html and "← Back to the revision" in html and _BACK in html
    assert "<form" not in html and "fulfills_exercise_uid" not in html
    assert 'data-turn-in-withheld="sent-by-you"' in html
    # nothing the form would need is read
    groups_service.get_user_groups.assert_not_awaited()
    sharing.targets.assert_not_awaited()


@pytest.mark.parametrize(
    ("refusal", "words"),
    [
        (TurnInRefusal.REVISION_CLOSED, REVISION_CLOSED_FOR_STUDENT),
        (TurnInRefusal.EXERCISE_REMOVED, EXERCISE_REMOVED_FOR_STUDENT),
    ],
)
@pytest.mark.asyncio
async def test_a_revision_the_door_refuses_draws_the_refusal_not_the_form(
    refusal: TurnInRefusal, words: str
) -> None:
    handler, _o, _g, _s = _handler(
        exercise=SubmitTarget(
            uid="re_1",
            title="Revision 1",
            is_revision=True,
            refusal={"refusal": refusal, "newer_revision": None},
        )
    )

    html = to_xml(await handler(_request({"exercise_uid": "re_1"})))

    assert words in html and "← Back to the revision" in html and _BACK in html
    assert "<form" not in html
    assert f'data-turn-in-withheld="{refusal.value}"' in html
    assert "Open revision" not in html


@pytest.mark.asyncio
async def test_a_newer_revision_sent_is_named_and_linked_as_the_successor_line_does() -> None:
    handler, _o, _g, _s = _handler(
        exercise=SubmitTarget(
            uid="re_1",
            title="Revision 1",
            is_revision=True,
            refusal={
                "refusal": TurnInRefusal.NEWER_REVISION_SENT,
                "newer_revision": {"uid": "re_2", "revision_number": 2},
            },
        )
    )

    html = to_xml(await handler(_request({"exercise_uid": "re_1"})))

    assert (
        "Your teacher has sent a newer revision of this exercise, revision 2. "
        "Turn in against it instead." in html
    )
    assert '<a href="/revised-exercises/detail?uid=re_2"' in html and "Open revision 2 →" in html
    assert _BACK in html and "<form" not in html
