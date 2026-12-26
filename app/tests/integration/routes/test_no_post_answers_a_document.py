"""No signed-in door answers a form's POST with a whole document.

A browser keeps the answer to a form POST in the tab's history. After a sign-out and
another account's sign-in on the same browser, Back can show that answer, or offer to
send the POST again under the new session. So the fifteen doors a signed-in learner's
forms post to (the life-path vision and designation, the period report, and the six
Activity Domains' create and edit) answer a POST with nothing a browser could keep:

- sent by htmx, as each form's ``hx-post`` sends it: a write answers the
  ``HX-Redirect`` header to where it lands and no body; a refusal answers a fragment
  at the refusal's status, marked ``X-SKUEL-Refusal: rendered`` for the swap, holding
  the reason and what was typed;
- sent without htmx (a browser with scripting off): a 303 and no body, to where the
  write lands, or back to the form's own page when it is refused. That page starts
  the form again, without what was typed.

The read is the whole table: every door, both senders, a write and a refusal, a uid
on edit that is another learner's, no session, and no CSRF token. The routes are the
bootstrap's own, over the composed app's services and its private graph.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

import httpx
import pytest
import pytest_asyncio

from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from adapters.inbound.route_factories.route_helpers import REFUSAL_HEADER, REFUSAL_RENDERED
from core.models.enums.entity_enums import EntityType
from core.utils.report_periods import report_period_token
from core.utils.result_simplified import Errors, Result
from tests.helpers.run_clock import RUN_TODAY
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import (
    create,
    seed_published_learning_path,
    signed_in_client,
)
from tests.integration._app_boot import NEEDS_THE_APP
from ui.patterns.activity_form_helper import ACTIVITY_FORM_BLOCK_ID

if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    pytest.mark.usefixtures("held_run_clock"),
    NEEDS_THE_APP,
]

MARK = "postdoc"
OTHER_MARK = "postdocother"
CALLER = seed_user_uid(f"{MARK}_caller")
OTHER = seed_user_uid(f"{OTHER_MARK}_owner")
LEARNING_PATH = f"lp.{MARK}.patient-teaching"
#: A path only the stored-then-refused case chooses.
SECOND_PATH = f"lp.{MARK}.quiet-craft"
SECOND_PATH_TITLE = f"{MARK} quiet craft"

#: What the learner typed into a form the door refuses.
TYPED = f"{MARK} typed and refused"
#: A title no Activity request takes (200 characters at most), so the refusal is the
#: request model's and the title is the typed text the form must hold.
LONG_TITLE = f"{TYPED} {'x' * 220}"

SEGMENTS = tuple(t.plural_slug() for t in EntityType.activity_types())
WEEK = report_period_token("weekly", RUN_TODAY)
MONTH = report_period_token("monthly", RUN_TODAY)
#: A period only the cooldown case asks for.
LAST_WEEK = report_period_token("weekly", RUN_TODAY - timedelta(days=7))


@dataclass(frozen=True)
class World:
    """One signed-in learner, what they own, and what another learner owns."""

    client: httpx.AsyncClient
    owned: Mapping[str, str]
    foreign: Mapping[str, str]

    def without_session(self) -> httpx.AsyncClient:
        """The same app, a CSRF token, and nobody signed in."""
        token = self.client.cookies[CSRF_COOKIE_NAME]
        return httpx.AsyncClient(
            transport=self.client._transport,
            base_url="http://test",
            cookies={CSRF_COOKIE_NAME: token},
            headers={CSRF_HEADER_NAME: token},
        )

    def without_token(self) -> httpx.AsyncClient:
        """The learner's session, and no CSRF header on what it sends."""
        return httpx.AsyncClient(
            transport=self.client._transport,
            base_url="http://test",
            cookies=dict(self.client.cookies),
        )


@dataclass(frozen=True)
class Door:
    """One door: where its form posts, what it refuses and takes, and where each lands."""

    name: str
    address: Callable[[World], str]
    refused: Mapping[str, str]
    valid: Mapping[str, str]
    #: The form's own page: where a refused POST that htmx did not send goes.
    form_page: Callable[[World], str]
    #: Where a write lands.
    landing: str
    refused_status: int
    #: Text of the reason the refusal's fragment shows.
    reason: str
    #: The typed text the refusal's fragment holds (the report's form takes none).
    kept: str | None


def _fixed(address: str) -> Callable[[World], str]:
    def at(_world: World) -> str:
        return address

    return at


def _edit_address(segment: str) -> Callable[[World], str]:
    def at(world: World) -> str:
        return f"/{segment}/edit?uid={world.owned[segment]}"

    return at


#: A body each domain's create request and service take.
_VALID_CREATE: dict[str, dict[str, str]] = {
    "tasks": {"title": f"{MARK} task"},
    "goals": {"title": f"{MARK} goal"},
    "habits": {"title": f"{MARK} habit"},
    "events": {
        "title": f"{MARK} event",
        "event_date": RUN_TODAY.isoformat(),
        "start_time": "09:00",
        "end_time": "10:00",
    },
    "choices": {"title": f"{MARK} choice", "description": f"{MARK} choice described"},
    "principles": {"title": f"{MARK} principle", "statement": f"{MARK} principle stated"},
}

DOORS: tuple[Door, ...] = (
    Door(
        name="vision",
        address=_fixed("/lifepath/vision"),
        refused={"vision_statement": "short"},
        valid={"vision_statement": f"I want to become a patient teacher ({MARK})"},
        form_page=_fixed("/lifepath/vision"),
        landing=r"/lifepath/vision/recommendations",
        refused_status=400,
        reason="at least 10 characters",
        kept=">short</textarea>",
    ),
    Door(
        name="designate",
        address=_fixed("/lifepath/designate"),
        refused={"life_path_uid": ""},
        valid={"life_path_uid": LEARNING_PATH},
        form_page=_fixed("/lifepath/vision/recommendations"),
        landing=r"/lifepath/alignment",
        refused_status=400,
        reason="Please choose a Learning Path.",
        kept=None,
    ),
    Door(
        name="report",
        address=_fixed("/activity-reports/for"),
        refused={"time_period": "someday"},
        valid={"time_period": WEEK},
        form_page=_fixed("/submit-activity-report"),
        landing=r"/activity-reports/detail\?uid=ar_[0-9a-f]{16}",
        refused_status=400,
        reason="Unknown report period",
        kept=None,
    ),
    *(
        Door(
            name=f"{segment}-create",
            address=_fixed(f"/{segment}/create"),
            refused={**_VALID_CREATE[segment], "title": LONG_TITLE},
            valid=_VALID_CREATE[segment],
            form_page=_fixed(f"/{segment}/create"),
            landing=rf"/{segment}/detail\?uid=[a-z]+_[0-9a-f]{{16}}",
            refused_status=400,
            reason="at most 200 characters"
            if segment != EntityType.PRINCIPLE.plural_slug()
            else "at most 100 characters",
            kept=f'value="{LONG_TITLE}"',
        )
        for segment in SEGMENTS
    ),
    *(
        Door(
            name=f"{segment}-edit",
            address=_edit_address(segment),
            refused={"title": LONG_TITLE},
            valid={"title": f"{MARK} {segment} retitled"},
            form_page=_edit_address(segment),
            landing=rf"/{segment}/detail\?uid=[a-z]+_[0-9a-f]{{16}}",
            refused_status=400,
            reason="at most 200 characters"
            if segment != EntityType.PRINCIPLE.plural_slug()
            else "at most 100 characters",
            kept=f'value="{LONG_TITLE}"',
        )
        for segment in SEGMENTS
    ),
)
BY_NAME = {door.name: door for door in DOORS}


def _door_name(door: Door) -> str:
    return door.name


every_door = pytest.mark.parametrize("door", DOORS, ids=_door_name)


async def _stored(client: httpx.AsyncClient, segment: str, title: str) -> str:
    """One entity of the client's learner, created at the domain's API door."""
    fields = {k: v for k, v in _VALID_CREATE[segment].items() if k != "title"}
    return await create(client, segment, title, **fields)


@contextmanager
def no_provider(app: FastHTMLApp) -> Iterator[None]:
    """The two doors that would ask a provider answer as the CORE tier does.

    At the FULL tier a valid vision is sent to the LLM for its themes and a period
    report is written by the chat port. What this file reads is what a door answers a
    POST with, which is the same either way, so for its span the vision service has no
    LLM and the report generator no chat port, whatever tier the app was composed at.
    """
    services = app.state.services
    vision, generator = services.lifepath.vision, services.progress_report_generator
    composed = vision.llm_service, generator.chat_port
    vision.llm_service, generator.chat_port = None, None
    try:
        yield
    finally:
        vision.llm_service, generator.chat_port = composed


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def world(skuel_app: FastHTMLApp) -> AsyncIterator[World]:
    async with (
        signed_in_client(skuel_app, OTHER, OTHER_MARK) as other,
        signed_in_client(skuel_app, CALLER, MARK) as client,
    ):
        await seed_published_learning_path(
            skuel_app.state.services.neo4j_driver, LEARNING_PATH, f"{MARK} patient teaching"
        )
        owned = {s: await _stored(client, s, f"{MARK} stored {s}") for s in SEGMENTS}
        foreign = {s: await _stored(other, s, f"{OTHER_MARK} stored {s}") for s in SEGMENTS}
        with no_provider(skuel_app):
            yield World(client=client, owned=owned, foreign=foreign)


async def _send(
    client: httpx.AsyncClient, address: str, body: Mapping[str, str], *, htmx: bool
) -> httpx.Response:
    """The form's fields as the page posts them (multipart, its ``enctype``)."""
    return await client.post(
        address,
        files=[(name, (None, value)) for name, value in body.items()],
        headers={"HX-Request": "true"} if htmx else {},
        follow_redirects=False,
    )


def _is_no_document(response: httpx.Response) -> None:
    assert "<html" not in response.text.lower(), response.text[:200]
    assert "<body" not in response.text.lower(), response.text[:200]


# ============================================================================
# The fifteen doors are the app's
# ============================================================================


async def test_the_table_is_the_fifteen_doors() -> None:
    assert len(DOORS) == 15
    assert len(SEGMENTS) == 6


# ============================================================================
# A refusal
# ============================================================================


@every_door
async def test_a_refusal_sent_by_htmx_is_a_fragment_with_the_reason_and_the_text(
    world: World, door: Door
) -> None:
    response = await _send(world.client, door.address(world), door.refused, htmx=True)

    assert response.status_code == door.refused_status, response.text[:300]
    assert response.headers[REFUSAL_HEADER] == REFUSAL_RENDERED
    _is_no_document(response)
    assert door.reason in response.text
    if door.kept is not None:
        assert door.kept in response.text


@every_door
async def test_a_refusal_sent_without_htmx_is_a_303_with_no_body(world: World, door: Door) -> None:
    response = await _send(world.client, door.address(world), door.refused, htmx=False)

    assert response.status_code == 303, response.text[:300]
    assert response.headers["location"] == door.form_page(world)
    assert response.text == ""


@every_door
async def test_the_page_a_refusal_goes_back_to_holds_nothing_that_was_typed(
    world: World, door: Door
) -> None:
    """The form's page is a GET the learner's session answers: the form, started again
    (the recommendations send a learner with no saved vision on to the vision form)."""
    await _send(world.client, door.address(world), door.refused, htmx=False)
    page = await world.client.get(door.form_page(world), follow_redirects=True)

    assert page.status_code == 200, page.text[:300]
    assert TYPED not in page.text
    assert door.reason not in page.text


# ============================================================================
# A write
# ============================================================================


@every_door
async def test_a_write_sent_by_htmx_is_redirected_to_where_it_lands(
    world: World, door: Door
) -> None:
    response = await _send(world.client, door.address(world), door.valid, htmx=True)

    assert response.status_code == 200, response.text[:300]
    assert re.fullmatch(door.landing, response.headers["HX-Redirect"]), response.headers
    assert response.text == ""
    landed = await world.client.get(response.headers["HX-Redirect"])
    assert landed.status_code == 200, landed.text[:300]


@every_door
async def test_a_write_sent_without_htmx_is_a_303_to_where_it_lands(
    world: World, door: Door
) -> None:
    # A period's report waits out a cooldown: the plain sender asks for another period.
    body = {"time_period": MONTH} if door.name == "report" else door.valid
    response = await _send(world.client, door.address(world), body, htmx=False)

    assert response.status_code == 303, response.text[:300]
    assert re.fullmatch(door.landing, response.headers["location"]), response.headers
    assert response.text == ""


async def test_a_report_the_cooldown_refuses_is_the_prompt_with_its_reason(world: World) -> None:
    """A period whose report was just generated: asking again is refused by its rule."""
    door = BY_NAME["report"]
    body = {"time_period": LAST_WEEK}
    generated = await _send(world.client, door.address(world), body, htmx=True)
    by_htmx = await _send(world.client, door.address(world), body, htmx=True)
    plain = await _send(world.client, door.address(world), body, htmx=False)

    assert "HX-Redirect" in generated.headers, generated.text[:300]
    assert by_htmx.status_code == 422, by_htmx.text[:300]
    assert by_htmx.headers[REFUSAL_HEADER] == REFUSAL_RENDERED
    _is_no_document(by_htmx)
    assert "Please wait before generating another." in by_htmx.text
    assert f'data-report-period="{LAST_WEEK}"' in by_htmx.text
    assert 'hx-post="/activity-reports/for"' in by_htmx.text
    assert (plain.status_code, plain.headers["location"], plain.text) == (
        303,
        "/submit-activity-report",
        "",
    )


async def test_a_choice_stored_and_then_refused_leaves_no_earlier_path_on_screen(
    world: World, skuel_app: FastHTMLApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A designation is stored before its alignment is calculated. When that later
    step is refused, the answer replaces the recommendations block with the reason
    and the way back, and the page read again names the path that was chosen."""
    services = skuel_app.state.services
    await seed_published_learning_path(services.neo4j_driver, SECOND_PATH, SECOND_PATH_TITLE)
    await _send(world.client, "/lifepath/vision", BY_NAME["vision"].valid, htmx=True)

    async def alignment_refused(_context: object) -> Result[object]:
        return Result.fail(Errors.database("calculate_alignment", "the graph is away"))

    monkeypatch.setattr(services.lifepath.alignment, "calculate_alignment", alignment_refused)
    refused = await _send(
        world.client, "/lifepath/designate", {"life_path_uid": SECOND_PATH}, htmx=True
    )
    page = await world.client.get("/lifepath/vision/recommendations")

    assert refused.status_code == 503, refused.text[:300]
    assert refused.headers[REFUSAL_HEADER] == REFUSAL_RENDERED
    _is_no_document(refused)
    assert "Could not set your Life Path" in refused.text
    assert 'href="/lifepath/vision/recommendations"' in refused.text
    assert "<form" not in refused.text and "Your current path" not in refused.text
    current = page.text.split("Your current path", 1)[1].split("Recommended Learning Paths", 1)[0]
    assert SECOND_PATH_TITLE in current


# ============================================================================
# Another learner's uid on edit
# ============================================================================


@pytest.mark.parametrize("segment", SEGMENTS)
async def test_another_learners_uid_on_edit_is_not_found_and_no_page(
    world: World, segment: str
) -> None:
    address = f"/{segment}/edit?uid={world.foreign[segment]}"
    body = {"title": f"{TYPED} over another's"}

    by_htmx = await _send(world.client, address, body, htmx=True)
    plain = await _send(world.client, address, body, htmx=False)
    page = await world.client.get(address)

    assert by_htmx.status_code == 404, by_htmx.text[:300]
    assert by_htmx.headers[REFUSAL_HEADER] == REFUSAL_RENDERED
    _is_no_document(by_htmx)
    assert f'id="{ACTIVITY_FORM_BLOCK_ID}"' in by_htmx.text
    assert "<form" not in by_htmx.text
    assert OTHER_MARK not in by_htmx.text and TYPED not in by_htmx.text
    assert (plain.status_code, plain.headers["location"], plain.text) == (303, address, "")
    # The edit page answers the foreign uid as it does any uid that is not the learner's.
    assert page.status_code == 404
    assert OTHER_MARK not in page.text


# ============================================================================
# No session, no token
# ============================================================================


@every_door
@pytest.mark.parametrize("htmx", [True, False], ids=["htmx", "no-htmx"])
async def test_no_session_is_401_and_no_document(world: World, door: Door, htmx: bool) -> None:
    async with world.without_session() as nobody:
        response = await _send(nobody, door.address(world), door.refused, htmx=htmx)

    assert response.status_code == 401, response.text[:300]
    _is_no_document(response)
    assert TYPED not in response.text


@every_door
@pytest.mark.parametrize("htmx", [True, False], ids=["htmx", "no-htmx"])
async def test_no_token_is_403_and_no_document(world: World, door: Door, htmx: bool) -> None:
    async with world.without_token() as untokened:
        response = await _send(untokened, door.address(world), door.refused, htmx=htmx)

    assert response.status_code == 403, response.text[:300]
    _is_no_document(response)
    assert TYPED not in response.text
