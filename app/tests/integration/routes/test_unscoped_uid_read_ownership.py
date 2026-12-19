"""Ownership coverage for the two confirmed cross-tenant reads found by the
bare-``require_authenticated_user`` sweep.

Both handlers authenticated the request and **discarded** the user, then read an
entity by UID with no scoping:

- ``GET /api/groups/{uid}/members`` (``groups_api.py::list_members``) — any
  authenticated user could enumerate any group's membership roster (user UID,
  name, role, join timestamp), while the handler's own docstring promised
  "Accessible to owner and members".
- ``GET /teaching/forms/submission?uid=`` (``teaching_forms_ui.py::
  teaching_forms_submission_detail``) — the TEACHER *role* was checked but not
  *authority over that particular student*, so any teacher could read any
  student's form submission, including students in another teacher's classroom.

The forms gate has since moved one step finer, and these pin the newer form.
Authority over the *student* was still too coarse: a student may belong to
several groups, so a submission shared with one teacher's group stayed readable
by another teacher of the same student. Access now follows the submission's own
share edges (the Model B gate), and the list and card count carry the same
predicate — an unscoped list hands over the UIDs and content previews that make
the detail page reachable.

These tests pin the closed form. Both services are real (``GroupService``,
``FormSubmissionService``) with only the Neo4j backend mocked, so they exercise
route → service → gate end to end: a handler that forgets the gate reaches the
backend and returns the victim's data, failing the ``_foreign`` cases.
``tests/integration/test_form_submission_access_gate.py`` runs the same
scenarios against real Neo4j, since a query matching zero rows is
indistinguishable from a refusal at this layer.

The asserted property for a refusal is **indistinguishability** — a foreign
entity and a nonexistent one must produce the same response, so a UID cannot be
probed for existence (per docs/patterns/OWNERSHIP_VERIFICATION.md, 404 never
403). Preservation cases (owner, member, admin) assert the fixes did not simply
close the pages.

Companion to ``test_lateral_route_ownership.py`` (the same defect class in
``LateralRouteFactory``) and ``test_teacher_review_idor_isolation.py`` (the
backend-level half of the teacher-authority gate).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import FtResponse, to_xml
from starlette.responses import Response

import adapters.inbound.teaching_forms_ui as tfu
from adapters.inbound.groups_api import create_groups_api_routes
from core.models.enums.entity_enums import EntityType
from core.models.enums.user_enums import UserRole
from core.models.forms.form_submission import FormSubmission
from core.models.forms.form_template import FormTemplate
from core.models.group.group import Group
from core.ports.query_types import TemplateSubmissionRow
from core.services.forms.form_submission_service import FormSubmissionService
from core.services.forms.form_template_service import FormTemplateService
from core.services.groups.group_service import GroupService
from core.utils.result_simplified import Errors, Result
from tests.helpers.route_collector import RegisteredHandlers, route_collector
from tests.helpers.seed_uids import seed_user_uid

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

# --- groups ---------------------------------------------------------------
OWNER = seed_user_uid("group_owner")
MEMBER = seed_user_uid("group_member")
INTRUDER = seed_user_uid("group_intruder")
GROUP_UID = "group.physics-101"

# --- forms ----------------------------------------------------------------
TEACHER_A = seed_user_uid("teacher_a")
TEACHER_B = seed_user_uid("teacher_b")
ADMIN = seed_user_uid("admin")
STUDENT_1 = seed_user_uid("student_1")
STUDENT_2 = seed_user_uid("student_2")
SUBMISSION_UID = "fs.student1-survey"
SUBMISSION_2_UID = "fs.student2-survey"
TEMPLATE_UID = "ft.survey"
# The payloads that must never reach a teacher outside their author's classroom.
SECRET_ANSWER = "my-private-reflection-text"
SECRET_ANSWER_2 = "student-2-private-reflection"


def _make_request(user_uid: str | None = OWNER, path: str = "/api/groups/x/members") -> Any:
    """Minimal session-backed request stub for ``require_authenticated_user``."""
    return SimpleNamespace(
        method="GET",
        session={"user_uid": user_uid} if user_uid is not None else {},
        url=SimpleNamespace(path=path),
        query_params={},
        cookies={},
    )


# ============================================================================
# GET /api/groups/{uid}/members — owner OR member only
# ============================================================================

# Roster rows shaped as the real Cypher returns them, so a missing gate shows up
# as a 200 carrying real member identities rather than an incidental empty list.
_MEMBER_ROWS = [
    {"user_uid": MEMBER, "user_name": "A Student", "role": "student", "joined_at": "2026-01-01"},
    {"user_uid": OWNER, "user_name": "A Teacher", "role": "teacher", "joined_at": "2026-01-01"},
]


@pytest.fixture
def group_backend() -> Any:
    """Backend where GROUP_UID exists, is owned by OWNER, and has MEMBER in it."""
    backend = MagicMock()

    async def get(uid: str) -> Result[Group | None]:
        if uid == GROUP_UID:
            return Result.ok(Group(uid=uid, name="Physics 101", owner_uid=OWNER))
        return Result.ok(None)

    backend.get = AsyncMock(side_effect=get)
    backend.get_members = AsyncMock(return_value=Result.ok(_MEMBER_ROWS))
    return backend


@pytest.fixture
def group_handlers(group_backend: Any) -> RegisteredHandlers:
    """Register the real groups API routes against the real GroupService."""
    rt, registered = route_collector()

    service = GroupService(backend=group_backend)
    create_groups_api_routes(rt, service, MagicMock())
    return registered


def _members_route(handlers: RegisteredHandlers) -> Any:
    return handlers["/api/groups/{uid}/members", "GET"]


def _body(response: Any) -> Any:
    """Decode a ``boundary_handler`` JSONResponse body."""
    return json.loads(bytes(response.body).decode())


class TestGroupRosterIsScoped:
    """The membership roster is classroom data, not public directory data."""

    async def test_owner_sees_roster(self, group_handlers: RegisteredHandlers) -> None:
        response = await _members_route(group_handlers)(request=_make_request(OWNER), uid=GROUP_UID)

        assert response.status_code == 200
        assert {row["user_uid"] for row in _body(response)} == {MEMBER, OWNER}

    async def test_member_sees_roster(self, group_handlers: RegisteredHandlers) -> None:
        """The docstring promises owner AND members — not owner only."""
        response = await _members_route(group_handlers)(
            request=_make_request(MEMBER), uid=GROUP_UID
        )

        assert response.status_code == 200
        assert {row["user_uid"] for row in _body(response)} == {MEMBER, OWNER}

    async def test_non_member_cannot_enumerate_roster(
        self, group_handlers: RegisteredHandlers
    ) -> None:
        """The pre-fix failure mode: a 200 carrying every member's identity."""
        response = await _members_route(group_handlers)(
            request=_make_request(INTRUDER), uid=GROUP_UID
        )

        assert response.status_code == 404
        # No member identity may survive in the error payload.
        body = json.dumps(_body(response)).lower()
        assert MEMBER.lower() not in body
        assert "a student" not in body

    async def test_foreign_and_missing_are_indistinguishable(
        self, group_handlers: RegisteredHandlers, group_backend: Any
    ) -> None:
        """A real-but-forbidden group must look exactly like a nonexistent one.

        Otherwise the endpoint is a group-existence oracle: an attacker walks
        UIDs and reads which ones come back "forbidden" instead of "missing".

        The comparison holds the **UID fixed** and changes the world — asking
        for two different UIDs would differ merely because the caller-supplied
        UID is echoed back, which proves nothing.
        """
        foreign = await _members_route(group_handlers)(
            request=_make_request(INTRUDER), uid=GROUP_UID
        )

        # Same UID, but now the group does not exist for anyone.
        group_backend.get = AsyncMock(return_value=Result.ok(None))
        missing = await _members_route(group_handlers)(
            request=_make_request(INTRUDER), uid=GROUP_UID
        )

        assert foreign.status_code == missing.status_code == 404
        # The toast header carries the developer message — client-visible too.
        assert foreign.headers["X-Toast-Message"] == missing.headers["X-Toast-Message"]

        foreign_body = _body(foreign)
        missing_body = _body(missing)
        # ``timestamp`` is wall-clock, carries nothing about the group, and is
        # the only field allowed to differ. Pinning the key set here is
        # deliberate: the two refusals are raised from *different lines* of
        # GroupService, so a future payload carrying source_location (or any
        # other provenance field) would leak which branch fired.
        assert set(foreign_body) == {"category", "code", "message", "severity", "timestamp"}
        foreign_body.pop("timestamp")
        missing_body.pop("timestamp")
        assert foreign_body == missing_body
        # 404, never 403 — nothing may hint the group is real but withheld.
        assert "forbidden" not in json.dumps(foreign_body).lower()
        # The UID must not survive into the code — that was the sentence-as-
        # resource bug this fix also cleared (code was NOT_FOUND_GROUP <UID>...).
        assert foreign_body["code"] == "NOT_FOUND_GROUP"

    async def test_backend_failure_is_not_reported_as_not_found(
        self, group_handlers: RegisteredHandlers, group_backend: Any
    ) -> None:
        """Routing the roster through the access gate must not convert a Neo4j
        outage into a confident 404 — before this route used the gate,
        ``get_members`` surfaced the real database error. Only a successful
        no-access answer is not-found."""
        group_backend.get = AsyncMock(
            return_value=Result.fail(
                Errors.database(operation="get_group", message="Neo4j unavailable")
            )
        )

        response = await _members_route(group_handlers)(request=_make_request(OWNER), uid=GROUP_UID)

        assert response.status_code != 404
        assert _body(response)["category"] == "database"

    async def test_unauthenticated_is_refused(self, group_handlers: RegisteredHandlers) -> None:
        from starlette.exceptions import HTTPException

        with pytest.raises(HTTPException) as exc:
            await _members_route(group_handlers)(request=_make_request(None), uid=GROUP_UID)
        assert exc.value.status_code == 401


# ============================================================================
# GET /teaching/forms/submission?uid= — TEACHER role AND authority over student
# ============================================================================


def _fake_user(uid: str, role: UserRole) -> Any:
    """Stand-in for the ``User`` entity ``@require_role`` injects."""
    return SimpleNamespace(
        uid=uid,
        role=role,
        has_permission=lambda required: role.has_permission(required),
    )


@pytest.fixture
def forms_submission_service() -> MagicMock:
    """The submission service under the teaching-forms routes, with a real authority predicate."""
    submission = FormSubmission(
        uid=SUBMISSION_UID,
        user_uid=STUDENT_1,
        title="Student 1 reflection",
        form_template_uid="ft.survey",
        form_data={"reflection": SECRET_ANSWER},
    )

    submission_service = MagicMock()

    async def get_submission_admin(uid: str) -> Result[FormSubmission]:
        if uid == SUBMISSION_UID:
            return Result.ok(submission)
        return Result.fail(Errors.not_found(resource="FormSubmission", identifier=uid))

    submission_service.get_submission_admin = AsyncMock(side_effect=get_submission_admin)

    # Real access semantics, at *entity* granularity: this submission was shared
    # into Teacher A's classroom. Teacher B teaches Student 1 too — a
    # student-granularity predicate would admit them — but holds no share on
    # this response, so they are refused. See
    # tests/integration/test_form_submission_access_gate.py for the same
    # scenario against real Neo4j.
    async def verify_teacher_access(uid: str, teacher_uid: str) -> Result[bool]:
        if uid == SUBMISSION_UID and teacher_uid == TEACHER_A:
            return Result.ok(True)
        return Result.fail(
            Errors.forbidden(
                action="read form submission",
                reason=f"Submission {uid} is not shared with a group owned by {teacher_uid}",
            )
        )

    submission_service.verify_teacher_access = AsyncMock(side_effect=verify_teacher_access)
    return submission_service


@pytest.fixture
def forms_handlers(
    monkeypatch: pytest.MonkeyPatch, forms_submission_service: MagicMock
) -> RegisteredHandlers:
    """Register the real teaching-forms routes with a real authority predicate.

    ``require_role`` is applied at route-creation time, so it is patched to an
    identity decorator and ``current_user`` is injected by the caller instead —
    the same technique as ``tests/unit/test_teaching_forms_ui.py``. This keeps
    the *role* gate out of the way so the tests below can prove the *authority*
    gate independently: the two are different checks and only one existed.
    """

    def _identity_decorator(fn: Any) -> Any:
        return fn

    def _fake_require_role(*_a: Any, **_kw: Any) -> Any:
        return _identity_decorator

    def _fake_render(content: Any, active: str, request: Any) -> Any:
        return content

    monkeypatch.setattr(tfu, "require_role", _fake_require_role)
    monkeypatch.setattr(tfu, "render_teaching_sidebar_page", _fake_render)

    template_service = MagicMock()
    template_service.get = AsyncMock(return_value=Result.ok(None))

    rt, registered = route_collector()

    tfu.create_teaching_forms_ui_routes(
        rt,
        template_service,
        forms_submission_service,
        MagicMock(),
    )
    return registered


def _submission_route(handlers: RegisteredHandlers) -> Any:
    return handlers["/teaching/forms/submission", "GET"]


def _page(result: Any) -> tuple[int, str]:
    """Normalise a handler return into ``(status_code, html)``.

    The success path returns a bare FT node, which FastHTML serves as 200;
    refusals return an explicit ``Response`` carrying a status. Asserting on
    markup alone cannot tell those apart — a denied read that rendered
    "Submission not found" inside an HTTP 200 would pass a text-only check
    while telling every client and intermediary the request succeeded.
    """
    if isinstance(result, FtResponse):
        # A rendered refusal: the page with its chrome, at the status it earns.
        return result.status_code, to_xml(result.content)
    if isinstance(result, Response):
        return result.status_code, bytes(result.body).decode()
    return 200, to_xml(result)


class TestFormSubmissionDetailRequiresAuthority:
    """The TEACHER role is not authority over a particular student."""

    async def test_teacher_in_classroom_sees_submission(
        self, forms_handlers: RegisteredHandlers
    ) -> None:
        status, rendered = _page(
            await _submission_route(forms_handlers)(
                request=_make_request(TEACHER_A, path="/teaching/forms/submission"),
                uid=SUBMISSION_UID,
                current_user=_fake_user(TEACHER_A, UserRole.TEACHER),
            )
        )

        assert status == 200
        assert SECRET_ANSWER in rendered

    async def test_teacher_outside_classroom_gets_not_found(
        self, forms_handlers: RegisteredHandlers
    ) -> None:
        """The pre-fix failure mode: Teacher B reading Student 1's answers."""
        status, rendered = _page(
            await _submission_route(forms_handlers)(
                request=_make_request(TEACHER_B, path="/teaching/forms/submission"),
                uid=SUBMISSION_UID,
                current_user=_fake_user(TEACHER_B, UserRole.TEACHER),
            )
        )

        # A real 404, not a 200 that merely says "not found" in its body.
        assert status == 404
        assert SECRET_ANSWER not in rendered
        assert STUDENT_1 not in rendered
        assert "not found" in rendered.lower()

    async def test_foreign_and_missing_are_indistinguishable(
        self, forms_handlers: RegisteredHandlers
    ) -> None:
        """Same response for "another classroom's" and "does not exist".

        Asserted as response equality rather than absence-of-a-word: the page
        must not become a submission-existence oracle for a curious teacher.
        """
        foreign_status, foreign = _page(
            await _submission_route(forms_handlers)(
                request=_make_request(TEACHER_B, path="/teaching/forms/submission"),
                uid=SUBMISSION_UID,
                current_user=_fake_user(TEACHER_B, UserRole.TEACHER),
            )
        )
        missing_status, missing = _page(
            await _submission_route(forms_handlers)(
                request=_make_request(TEACHER_B, path="/teaching/forms/submission"),
                uid="fs.does-not-exist",
                current_user=_fake_user(TEACHER_B, UserRole.TEACHER),
            )
        )

        assert foreign_status == missing_status == 404
        # The UID is echoed in the banner, so compare with it neutralised.
        assert foreign.replace(SUBMISSION_UID, "UID") == missing.replace("fs.does-not-exist", "UID")

    async def test_backend_failure_is_not_reported_as_not_found(
        self, forms_handlers: RegisteredHandlers, forms_submission_service: MagicMock
    ) -> None:
        """An infrastructure fault is not an access decision.

        If the authority query itself fails (Neo4j down), a legitimate teacher
        must not be handed a confident "no such submission" — that hides the
        outage and misinforms the caller. Only a FORBIDDEN verdict is a denial.
        """
        forms_submission_service.verify_teacher_access = AsyncMock(
            return_value=Result.fail(
                Errors.database(operation="verify_teacher_access", message="Neo4j unavailable")
            )
        )

        status, rendered = _page(
            await _submission_route(forms_handlers)(
                request=_make_request(TEACHER_A, path="/teaching/forms/submission"),
                uid=SUBMISSION_UID,
                current_user=_fake_user(TEACHER_A, UserRole.TEACHER),
            )
        )

        assert status == 503
        assert "not found" not in rendered.lower()
        # Still fails closed — the submission body never renders.
        assert SECRET_ANSWER not in rendered

    async def test_fetch_failure_is_not_reported_as_not_found(
        self, forms_handlers: RegisteredHandlers, forms_submission_service: MagicMock
    ) -> None:
        """The submission *fetch* obeys the same rule as the authority check.

        ``get_submission_admin`` propagates backend errors with their own
        category, so the handler must not collapse them into 404 — the two
        error sites in one handler have to agree.
        """
        forms_submission_service.get_submission_admin = AsyncMock(
            return_value=Result.fail(
                Errors.database(operation="get_submission", message="Neo4j unavailable")
            )
        )

        status, rendered = _page(
            await _submission_route(forms_handlers)(
                request=_make_request(TEACHER_A, path="/teaching/forms/submission"),
                uid=SUBMISSION_UID,
                current_user=_fake_user(TEACHER_A, UserRole.TEACHER),
            )
        )

        assert status == 503
        assert "not found" not in rendered.lower()
        assert SECRET_ANSWER not in rendered

    async def test_admin_retains_cross_classroom_view(
        self, forms_handlers: RegisteredHandlers, forms_submission_service: MagicMock
    ) -> None:
        """This page is documented as the Admin/Teacher view — the authority
        gate must not lock admins out of submissions outside their own groups."""
        status, rendered = _page(
            await _submission_route(forms_handlers)(
                request=_make_request(ADMIN, path="/teaching/forms/submission"),
                uid=SUBMISSION_UID,
                current_user=_fake_user(ADMIN, UserRole.ADMIN),
            )
        )

        assert status == 200
        assert SECRET_ANSWER in rendered
        # Admins short-circuit the predicate rather than being granted by it.
        forms_submission_service.verify_teacher_access.assert_not_awaited()

    async def test_authority_checked_against_the_submission(
        self, forms_handlers: RegisteredHandlers, forms_submission_service: MagicMock
    ) -> None:
        """The gate must ask about the *submission* and the session teacher.

        Pins the granularity, not just the outcome: handed the author's UID
        instead of the submission's, the gate cannot tell one classroom's share
        from another's — which is the hole this replaced.
        """
        await _submission_route(forms_handlers)(
            request=_make_request(TEACHER_A, path="/teaching/forms/submission"),
            uid=SUBMISSION_UID,
            current_user=_fake_user(TEACHER_A, UserRole.TEACHER),
        )

        forms_submission_service.verify_teacher_access.assert_awaited_once_with(
            SUBMISSION_UID, TEACHER_A
        )


# ============================================================================
# GET /teaching/forms/detail?uid= — the BULK sibling of the gate above
# ============================================================================
#
# The detail page checks authority for the one submission it opens. The list
# page reached the same data a row at a time, so the per-row gate above was one
# click away from being bypassed by simply reading the list: every row carried
# the submitter's UID, display name, and a preview of `form_data`.
#
# Scoping happens in the backend query rather than by filtering rendered rows,
# so these tests drive route -> real FormSubmissionService -> backend with only
# the Neo4j call replaced. A route that drops the scope, or a service that fails
# to thread it, reaches the stand-in with `teacher_uid=None` and returns the
# other classroom's answers — failing the `_foreign` cases below.


class _FormsBackendStandIn:
    """Backend stand-in whose scoping mirrors the real Cypher.

    ``teacher_uid=None`` returns every classroom (ADMIN); otherwise a row
    survives only if its author is in an active group the teacher owns — the
    Python form of the EXISTS predicate in ``forms_backends``. Deliberately a
    faithful predicate rather than an ``AsyncMock`` returning a fixed list: a
    canned list is satisfied by a route that never passes the scope at all.
    """

    def __init__(self) -> None:
        self.rows = [
            TemplateSubmissionRow(
                submission=FormSubmission(
                    uid=SUBMISSION_UID,
                    user_uid=STUDENT_1,
                    title="Student 1 reflection",
                    form_data={"reflection": SECRET_ANSWER},
                    created_at=datetime(2026, 7, 1, 10, 0, tzinfo=UTC),
                ),
                submitter_uid=STUDENT_1,
                submitter_name="Student One",
            ),
            TemplateSubmissionRow(
                submission=FormSubmission(
                    uid=SUBMISSION_2_UID,
                    user_uid=STUDENT_2,
                    title="Student 2 reflection",
                    form_data={"reflection": SECRET_ANSWER_2},
                    created_at=datetime(2026, 7, 2, 10, 0, tzinfo=UTC),
                ),
                submitter_uid=STUDENT_2,
                submitter_name="Student Two",
            ),
        ]
        # Teacher A owns an active group Student 1 is in; Teacher B, Student 2.
        self.classrooms: dict[str, set[str]] = {TEACHER_A: {STUDENT_1}, TEACHER_B: {STUDENT_2}}
        self.calls: list[Any] = []

    def _visible(self, teacher_uid: str | None) -> list[TemplateSubmissionRow]:
        if teacher_uid is None:
            return list(self.rows)
        roster = self.classrooms.get(teacher_uid, set())
        return [row for row in self.rows if row.submitter_uid in roster]

    async def get_submissions_for_template(
        self, form_template_uid: str, teacher_uid: str | None
    ) -> Result[list[TemplateSubmissionRow]]:
        self.calls.append((form_template_uid, teacher_uid))
        if form_template_uid != TEMPLATE_UID:
            return Result.ok([])
        return Result.ok(self._visible(teacher_uid))

    async def count_submissions(self, template_uid: str, teacher_uid: str | None) -> Result[int]:
        self.calls.append((template_uid, teacher_uid))
        if template_uid != TEMPLATE_UID:
            return Result.ok(0)
        return Result.ok(len(self._visible(teacher_uid)))


@pytest.fixture
def forms_backend() -> _FormsBackendStandIn:
    """The submission backend under the teaching-forms routes; it records each scope it is read with."""
    return _FormsBackendStandIn()


@pytest.fixture
def forms_list_handlers(
    monkeypatch: pytest.MonkeyPatch, forms_backend: _FormsBackendStandIn
) -> RegisteredHandlers:
    """Register the teaching-forms routes over real services.

    Only the Neo4j-facing backend is replaced, so the scope travels the real
    route -> service -> backend path. ``require_role`` is patched out for the
    same reason as ``forms_handlers``: the role gate is not what is under test.
    """

    def _identity_decorator(fn: Any) -> Any:
        return fn

    def _fake_require_role(*_a: Any, **_kw: Any) -> Any:
        return _identity_decorator

    def _fake_render(content: Any, active: str, request: Any) -> Any:
        return content

    monkeypatch.setattr(tfu, "require_role", _fake_require_role)
    monkeypatch.setattr(tfu, "render_teaching_sidebar_page", _fake_render)

    template = FormTemplate(
        uid=TEMPLATE_UID,
        title="Weekly Survey",
        entity_type=EntityType.FORM_TEMPLATE,
        form_schema=({"name": "reflection", "type": "text", "label": "Reflection"},),
    )

    submission_backend = forms_backend
    template_backend = MagicMock()
    template_backend.count_submissions = submission_backend.count_submissions
    template_backend.get = AsyncMock(return_value=Result.ok(template))
    template_backend.list = AsyncMock(return_value=Result.ok(([template], 1)))

    template_service = FormTemplateService(backend=template_backend)
    submission_service = FormSubmissionService(
        backend=submission_backend, form_template_service=template_service
    )

    rt, registered = route_collector()

    tfu.create_teaching_forms_ui_routes(
        rt,
        template_service,
        submission_service,
        MagicMock(),
    )
    return registered


def _detail_route(handlers: RegisteredHandlers) -> Any:
    return handlers["/teaching/forms/detail", "GET"]


async def _detail_page(handlers: RegisteredHandlers, actor: str, role: UserRole) -> str:
    return _page(
        await _detail_route(handlers)(
            request=_make_request(actor, path="/teaching/forms/detail"),
            uid=TEMPLATE_UID,
            current_user=_fake_user(actor, role),
        )
    )[1]


class TestFormSubmissionListIsScoped:
    """A teacher's submission list stops at their own classrooms."""

    async def test_teacher_sees_only_their_own_students(
        self, forms_list_handlers: RegisteredHandlers
    ) -> None:
        rendered = await _detail_page(forms_list_handlers, TEACHER_A, UserRole.TEACHER)

        assert SECRET_ANSWER in rendered
        assert "Student One" in rendered

    async def test_other_classrooms_answers_never_reach_the_page(
        self, forms_list_handlers: RegisteredHandlers
    ) -> None:
        """The pre-fix failure mode: Student 2's answers on Teacher A's page.

        Asserts on the answer text, the submitter's UID and their display name
        separately — the leak was all three, and a fix that merely stopped
        rendering the preview would still publish the roster.
        """
        rendered = await _detail_page(forms_list_handlers, TEACHER_A, UserRole.TEACHER)

        assert SECRET_ANSWER_2 not in rendered
        assert STUDENT_2 not in rendered
        assert "Student Two" not in rendered

    async def test_scoping_is_symmetric(self, forms_list_handlers: RegisteredHandlers) -> None:
        """Teacher B is confined the other way round.

        Guards against a stand-in that happens to hide Student 2 for everyone:
        the same page must show Student 2 to the teacher who does teach them.
        """
        rendered = await _detail_page(forms_list_handlers, TEACHER_B, UserRole.TEACHER)

        assert SECRET_ANSWER_2 in rendered
        assert SECRET_ANSWER not in rendered
        assert STUDENT_1 not in rendered

    async def test_teacher_with_no_classroom_sees_an_empty_list(
        self, forms_list_handlers: RegisteredHandlers
    ) -> None:
        """The accepted visible change: no active group means no rows.

        A teacher whose students are not in an active group they own sees the
        ordinary empty state, not another classroom's work.
        """
        rendered = await _detail_page(
            forms_list_handlers, seed_user_uid("teacher_unaffiliated"), UserRole.TEACHER
        )

        assert SECRET_ANSWER not in rendered
        assert SECRET_ANSWER_2 not in rendered
        assert "No submissions yet" in rendered

    async def test_admin_retains_cross_classroom_view(
        self, forms_list_handlers: RegisteredHandlers, forms_backend: _FormsBackendStandIn
    ) -> None:
        """ADMIN keeps the view this page is documented to provide."""
        rendered = await _detail_page(forms_list_handlers, ADMIN, UserRole.ADMIN)

        assert SECRET_ANSWER in rendered
        assert SECRET_ANSWER_2 in rendered
        assert forms_backend.calls[-1] == (TEMPLATE_UID, None)

    async def test_scope_passed_is_the_session_teacher(
        self, forms_list_handlers: RegisteredHandlers, forms_backend: _FormsBackendStandIn
    ) -> None:
        """The query is scoped by the caller, not by a default or the template.

        Pins the argument itself: a route that passed ``None`` would satisfy
        every assertion about ADMIN above while leaking to every teacher.
        """
        await _detail_page(forms_list_handlers, TEACHER_A, UserRole.TEACHER)

        assert forms_backend.calls[-1] == (TEMPLATE_UID, TEACHER_A)

    async def test_header_count_reflects_only_visible_rows(
        self, forms_list_handlers: RegisteredHandlers
    ) -> None:
        """The subtitle must not disclose the cross-classroom total."""
        rendered = await _detail_page(forms_list_handlers, TEACHER_A, UserRole.TEACHER)

        assert "1 submission" in rendered
        assert "2 submission" not in rendered

    async def test_backend_failure_is_not_rendered_as_an_empty_list(
        self, forms_list_handlers: RegisteredHandlers, forms_backend: _FormsBackendStandIn
    ) -> None:
        """An infrastructure fault is not "no submissions".

        A list page fails silently: the natural failure mode is an empty page,
        which is exactly what a legitimately-empty classroom looks like. The
        same rule the detail page applies to its gate applies here.
        """

        async def _fail(
            form_template_uid: str, teacher_uid: str | None
        ) -> Result[list[TemplateSubmissionRow]]:
            return Result.fail(Errors.database(operation="get_submissions", message="Neo4j down"))

        forms_backend.get_submissions_for_template = _fail

        rendered = await _detail_page(forms_list_handlers, TEACHER_A, UserRole.TEACHER)

        assert "No submissions yet" not in rendered
        assert "Failed to load submissions" in rendered

    async def test_template_list_count_badge_is_scoped(
        self, forms_list_handlers: RegisteredHandlers, forms_backend: _FormsBackendStandIn
    ) -> None:
        """The /teaching/forms badge counts what the caller can open.

        An unscoped total both signals other classrooms' activity and
        contradicts the page it links to.
        """
        rendered = _page(
            await forms_list_handlers["/teaching/forms", "GET"](
                request=_make_request(TEACHER_A, path="/teaching/forms"),
                current_user=_fake_user(TEACHER_A, UserRole.TEACHER),
            )
        )[1]

        assert "1 submission" in rendered
        assert "2 submissions" not in rendered
        assert forms_backend.calls[-1] == (TEMPLATE_UID, TEACHER_A)


class TestListAndDetailPagesAgree:
    """The two pages must admit the same set, or the gate is decorative."""

    async def test_row_absent_from_the_list_is_also_unopenable(
        self, forms_handlers: RegisteredHandlers, forms_list_handlers: RegisteredHandlers
    ) -> None:
        """Student 1's submission is withheld from Teacher B in both places.

        The list hiding a row is only a real boundary if the detail page
        refuses the same UID; otherwise hiding it is cosmetic.
        """
        listed = await _detail_page(forms_list_handlers, TEACHER_B, UserRole.TEACHER)
        assert SECRET_ANSWER not in listed

        status, opened = _page(
            await _submission_route(forms_handlers)(
                request=_make_request(TEACHER_B, path="/teaching/forms/submission"),
                uid=SUBMISSION_UID,
                current_user=_fake_user(TEACHER_B, UserRole.TEACHER),
            )
        )

        assert status == 404
        assert SECRET_ANSWER not in opened
