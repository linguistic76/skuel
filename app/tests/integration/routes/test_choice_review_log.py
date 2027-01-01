"""A choice's review log: its door, its page section, and every other writer of the node.

A review is attention paid to a choice on a date: the instant it was added and the note
kept of it. The log is ``Choice.reviews``, one property on the choice's node, and one
door adds to it:

    POST /api/choices/{uid}/reviews    a note (JSON or the page's form), dated now

Held here against the bootstrapped app's own graph:

- the door appends and changes nothing else on the node but ``updated_at``; a choice
  takes a review in any state; the note is stored trimmed, a line break one character;
- a note the door cannot keep, a full log, another learner's choice, a missing token
  and a signed-out caller are each refused, and a refusal leaves the node as it was;
- **the append is decided by the write.** Two reviews added at once are both kept, in
  every round; the same pair written the old way (read, append, write the list back)
  loses one, which is what shows the rounds could have caught it. Two adds at the last
  place of a full log leave exactly one more review;
- no other door of the app that writes the choice's node changes the log, and a body
  naming ``reviews`` at the create or update door writes none;
- the note goes into no event, log line, response to another request, or refusal;
- the page lists the log newest first under "Reviews", after "Principles", the note as
  text, and its form drives its own ``hx-post``.

The vault's three doors are held to the same node by
``tests/integration/test_personal_vault_doors.py``; the request, the page section and
the storage by ``tests/unit/services/activity/test_choice_review_log.py``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio
from structlog.testing import capture_logs

from adapters.inbound.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, mint_token
from adapters.persistence.neo4j.neo4j_mapper import undeclared_keys, unreadable_fields
from core.constants import ChoiceReviewLimits
from core.events import ChoiceUpdated
from core.models.choice.choice import Choice
from core.models.choice.choice_option import ChoiceOption
from core.models.choice.choice_review import ChoiceReview
from core.models.enums.entity_enums import EntityStatus
from core.models.pathways.path_step import PathStep
from core.models.relationship_names import RelationshipName
from core.models.templates.choice_template import ChoiceTemplate
from core.services.analytics.period import local_day
from core.utils.logging import SKUELLogConfig
from core.utils.timestamp_helpers import now_utc
from core.utils.zone_context import default_zone
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import (
    create,
    published,
    signed_in_client,
    write_edge,
)
from tests.integration._app_boot import NEEDS_THE_APP

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

    from neo4j import AsyncDriver

    from adapters.inbound.fasthtml_types import FastHTMLApp

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    NEEDS_THE_APP,
]

MARK = "zzzchoicereview"
OTHER_MARK = "zzzchoicereviewother"
CALLER = seed_user_uid(MARK)
OTHER = seed_user_uid(OTHER_MARK)
HTMX = {"HX-Request": "true"}
MARKER = "ZQXJ-the-note-nobody-else-reads"
LIMIT = ChoiceReviewLimits.NOTE_MAX_LENGTH
CAP = ChoiceReviewLimits.MAX_PER_CHOICE
RACE_ROUNDS = 25


@dataclass(frozen=True)
class Env:
    client: httpx.AsyncClient
    other: httpx.AsyncClient
    services: Any  # boundary: the composed Services container
    driver: AsyncDriver


@pytest_asyncio.fixture(loop_scope="session", scope="module")
async def env(skuel_app: FastHTMLApp) -> AsyncIterator[Env]:
    driver: AsyncDriver = skuel_app.state.services.neo4j_driver
    async with (
        signed_in_client(skuel_app, CALLER, MARK) as client,
        signed_in_client(skuel_app, OTHER, OTHER_MARK) as other,
    ):
        yield Env(client=client, other=other, services=skuel_app.state.services, driver=driver)


# ---------------------------------------------------------------------------
# Seeds and reads
# ---------------------------------------------------------------------------


async def _choice(env: Env, title: str, **fields: Any) -> str:  # boundary: JSON body fields
    return await create(env.client, "choices", f"{MARK} {title}", **fields)


async def _node(env: Env, uid: str) -> dict[str, Any]:  # boundary: raw node properties
    async with env.driver.session() as session:
        record = await (
            await session.run("MATCH (c:Choice {uid: $uid}) RETURN properties(c) AS p", uid=uid)
        ).single()
    assert record is not None, uid
    return dict(record["p"])


async def _stored(env: Env, uid: str) -> list[dict[str, str]]:
    """The log as the node holds it: one JSON string of ``{reviewed_at, note}`` rows.
    A choice no review was added to holds the empty list it was born with."""
    raw = (await _node(env, uid)).get("reviews")
    if raw == []:
        return []
    assert isinstance(raw, str), f"the log is stored as one JSON string, got {raw!r}"
    rows = json.loads(raw)
    assert isinstance(rows, list)
    assert all(set(row) == {"reviewed_at", "note"} for row in rows), rows
    return rows


async def _notes(env: Env, uid: str) -> list[str]:
    return [row["note"] for row in await _stored(env, uid)]


async def _hold(env: Env, uid: str, count: int) -> None:
    """Give the choice a log of ``count`` reviews, a minute apart, in the stored form."""
    start = datetime(2026, 11, 1, 9, 0)
    rows = [
        {"reviewed_at": (start + timedelta(minutes=n)).isoformat(), "note": f"held {n}"}
        for n in range(count)
    ]
    async with env.driver.session() as session:
        await session.run(
            "MATCH (c:Choice {uid: $uid}) SET c.reviews = $reviews",
            uid=uid,
            reviews=json.dumps(rows),
        )
    assert len(await _stored(env, uid)) == count


def _without(node: dict[str, Any], *keys: str) -> dict[str, Any]:  # boundary: raw properties
    return {key: value for key, value in node.items() if key not in keys}


async def _add(
    client: httpx.AsyncClient, uid: str, note: object, *, htmx: bool = False
) -> httpx.Response:
    return await client.post(
        f"/api/choices/{uid}/reviews", json={"note": note}, headers=HTMX if htmx else {}
    )


def _refusal(response: httpx.Response, uid: str) -> str:
    """A refusal as a client reads it, less the uid it was asked about and its time."""
    body = response.json()
    body.pop("timestamp", None)
    return json.dumps(body, sort_keys=True).replace(uid, "<uid>")


async def _page(env: Env, uid: str) -> str:
    page = await env.client.get(f"/choices/detail/content?uid={uid}", headers=HTMX)
    assert page.status_code == 200, page.text[:300]
    return page.text


def _section(html: str, uid: str) -> str:
    """The Reviews section of a detail view: from its own id to the timing grid or tags."""
    start = html.index(f'id="choice-reviews-{uid}"')
    end = html.index("</form>", start)
    return html[start:end]


def _rows(html: str) -> list[tuple[str, str]]:
    return re.findall(
        r'<li data-choice-review="1"[^>]*>\s*<p[^>]*>([^<]*)</p>\s*<p[^>]*>(.*?)</p>\s*</li>',
        html,
        flags=re.DOTALL,
    )


# ---------------------------------------------------------------------------
# The door appends
# ---------------------------------------------------------------------------


async def test_a_review_is_appended_dated_now_and_nothing_else_on_the_node_changes(
    env: Env,
) -> None:
    uid = await _choice(env, "first look")
    before = await _node(env, uid)
    assert before["reviews"] == [], "the premise: a choice is born with an empty log"
    asked_at = now_utc()

    added = await _add(env.client, uid, "  \n looked at it again \n")

    assert added.status_code == 200, added.text
    after = await _node(env, uid)
    assert _without(after, "reviews", "updated_at") == _without(before, "reviews", "updated_at")
    assert after["updated_at"] > before["updated_at"]
    (row,) = await _stored(env, uid)
    assert row["note"] == "looked at it again"
    stamped = datetime.fromisoformat(row["reviewed_at"])
    assert stamped.utcoffset() == timedelta(0), row["reviewed_at"]
    assert asked_at <= stamped <= now_utc()


async def test_the_answer_to_a_json_client_is_the_choice_with_its_log(env: Env) -> None:
    uid = await _choice(env, "json answer")

    added = await _add(env.client, uid, "one look")

    assert added.status_code == 200, added.text
    body = added.json()
    assert body["uid"] == uid
    assert [review["note"] for review in body["reviews"]] == ["one look"]


async def test_reviews_are_kept_in_the_order_added(env: Env) -> None:
    uid = await _choice(env, "order")

    for note in ("first", "second", "third"):
        assert (await _add(env.client, uid, note)).status_code == 200

    rows = await _stored(env, uid)
    assert [row["note"] for row in rows] == ["first", "second", "third"]
    assert [row["reviewed_at"] for row in rows] == sorted(row["reviewed_at"] for row in rows)


async def test_the_page_form_posts_a_note_with_its_line_breaks(env: Env) -> None:
    """A form posts url-encoded and each line break as two characters."""
    uid = await _choice(env, "form")

    added = await env.client.post(
        f"/api/choices/{uid}/reviews", data={"note": "line one\r\nline two"}, headers=HTMX
    )

    assert added.status_code == 200, added.text[:300]
    assert await _notes(env, uid) == ["line one\nline two"]
    assert _rows(_section(added.text, uid))[0][1] == "line one\nline two"


@pytest.mark.parametrize("state", ["decided", "closed", "archived", "cancelled"])
async def test_a_choice_takes_a_review_in_any_state(env: Env, state: str) -> None:
    uid = await _choice(env, f"state {state}", options=[{"title": "One"}, {"title": "Two"}])
    if state in ("decided", "closed"):
        option = json.loads((await _node(env, uid))["options"])[0]["uid"]
        decided = await env.client.post(
            f"/api/choices/{uid}/decide", json={"selected_option_uid": option}
        )
        assert decided.status_code == 200, decided.text
    if state != "decided":
        word = {"closed": "completed"}.get(state, state)
        moved = await env.client.post(f"/api/choices/{uid}/status", data={"status": word})
        assert moved.status_code == 200, moved.text[:300]
    before = await _node(env, uid)

    added = await _add(env.client, uid, f"looked while {state}")

    assert added.status_code == 200, added.text
    after = await _node(env, uid)
    assert await _notes(env, uid) == [f"looked while {state}"]
    assert after["status"] == before["status"]
    assert _without(after, "reviews", "updated_at") == _without(before, "reviews", "updated_at")


@pytest.mark.parametrize("character", ["x", "é", "🌊"], ids=["ascii", "two-byte", "four-byte"])
@pytest.mark.parametrize("encoding", ["json", "form"])
async def test_the_longest_note_is_kept_whole(env: Env, character: str, encoding: str) -> None:
    uid = await _choice(env, f"longest {encoding} {len(character.encode())}")
    note = character * LIMIT

    if encoding == "json":
        added = await _add(env.client, uid, note)
    else:
        added = await env.client.post(
            f"/api/choices/{uid}/reviews", data={"note": note}, headers=HTMX
        )

    assert added.status_code == 200, added.text[:300]
    assert await _notes(env, uid) == [note]
    assert _rows(_section(await _page(env, uid), uid)) and note in await _page(env, uid)


# ---------------------------------------------------------------------------
# The door refuses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        b"{}",
        b'{"note": ""}',
        b'{"note": "   \\n\\t "}',
        b'{"note": null}',
        b'{"note": 5}',
        b'{"note": ["a note"]}',
        json.dumps({"note": MARKER + "x" * LIMIT}).encode(),
        json.dumps({"note": f"{MARKER} before\x00after"}).encode(),
        b'{"note": "' + MARKER.encode() + b' before\\ud800after"}',
        b"not json",
    ],
    ids=[
        "no-note",
        "empty",
        "blank",
        "null",
        "a-number",
        "a-list",
        "too-long",
        "nul",
        "lone-surrogate",
        "not-json",
    ],
)
async def test_a_note_the_door_cannot_keep_is_a_400_and_nothing_is_written(
    env: Env, body: bytes
) -> None:
    uid = await _choice(env, f"refused {abs(hash(body)) % 10**8}")
    assert (await _add(env.client, uid, "held before")).status_code == 200
    before = await _node(env, uid)

    refused = await env.client.post(
        f"/api/choices/{uid}/reviews", content=body, headers={"Content-Type": "application/json"}
    )

    assert refused.status_code == 400, refused.text[:300]
    assert MARKER not in refused.text
    assert await _node(env, uid) == before


@pytest.mark.parametrize(
    "form",
    [{}, {"note": ""}, {"note": "  \r\n "}, {"note": "x" * (LIMIT + 1)}, {"note": "a\x00b"}],
    ids=["no-note", "empty", "blank", "too-long", "nul"],
)
async def test_the_page_form_is_refused_alike(env: Env, form: dict[str, str]) -> None:
    uid = await _choice(env, f"form refused {len(form.get('note', '-'))}")
    before = await _node(env, uid)

    refused = await env.client.post(f"/api/choices/{uid}/reviews", data=form, headers=HTMX)

    assert refused.status_code == 400, refused.text[:300]
    assert await _node(env, uid) == before


async def test_a_full_log_refuses_one_more_and_says_so(env: Env) -> None:
    uid = await _choice(env, "full")
    await _hold(env, uid, CAP - 1)
    assert (await _add(env.client, uid, "the last place")).status_code == 200
    before = await _node(env, uid)
    assert len(await _stored(env, uid)) == CAP

    for htmx in (False, True):
        refused = await _add(env.client, uid, MARKER, htmx=htmx)

        assert refused.status_code == 400, refused.text[:300]
        assert f"holds {CAP} reviews" in refused.text
        assert MARKER not in refused.text
    assert await _node(env, uid) == before


async def test_the_door_answers_not_found_for_a_choice_that_is_not_the_callers(env: Env) -> None:
    """Another learner's choice and a uid that names nothing are refused alike."""
    theirs = await create(env.other, "choices", f"{OTHER_MARK} theirs")
    missing = "choice_0000000000000000"
    before = await _node(env, theirs)

    not_owned = await _add(env.client, theirs, MARKER)
    not_there = await _add(env.client, missing, MARKER)

    assert not_owned.status_code == 404, not_owned.text
    assert not_there.status_code == 404, not_there.text
    assert _refusal(not_owned, theirs) == _refusal(not_there, missing)
    assert MARKER not in not_owned.text
    assert await _node(env, theirs) == before
    # the same refusal whatever the body holds: ownership is asked first
    unread = await env.client.post(f"/api/choices/{theirs}/reviews", json={"note": ""})
    assert unread.status_code == 404, unread.text


def _signed_out_client(skuel_app: FastHTMLApp, token: str) -> httpx.AsyncClient:
    """A client with a CSRF token and no session."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=skuel_app),
        base_url="http://test",
        cookies={CSRF_COOKIE_NAME: token},
        headers={CSRF_HEADER_NAME: token},
        timeout=60,
    )


async def test_the_door_is_post_only_csrf_guarded_and_signed_in_only(
    env: Env, skuel_app: FastHTMLApp
) -> None:
    uid = await _choice(env, "guard")
    url = f"/api/choices/{uid}/reviews"
    before = await _node(env, uid)

    assert (await env.client.get(url)).status_code == 405
    assert (await env.client.head(url)).status_code == 405
    no_token = await env.client.post(url, json={"note": "x"}, headers={CSRF_HEADER_NAME: ""})
    assert no_token.status_code == 403, no_token.text[:200]
    token = mint_token()
    async with _signed_out_client(skuel_app, token) as signed_out:
        assert (await signed_out.post(url, json={"note": "x"})).status_code == 401
    assert await _node(env, uid) == before


# ---------------------------------------------------------------------------
# The append is decided by the write
# ---------------------------------------------------------------------------


async def test_two_reviews_added_at_once_are_both_kept_in_every_round(env: Env) -> None:
    lost: list[int] = []
    for round_ in range(RACE_ROUNDS):
        uid = await _choice(env, f"race {round_}")
        await _hold(env, uid, round_ % 3)
        held = await _notes(env, uid)

        one, two = await asyncio.gather(
            _add(env.client, uid, f"one {round_}"), _add(env.client, uid, f"two {round_}")
        )

        assert (one.status_code, two.status_code) == (200, 200), (one.text, two.text)
        notes = await _notes(env, uid)
        assert notes[: len(held)] == held
        if sorted(notes[len(held) :]) != [f"one {round_}", f"two {round_}"]:
            lost.append(round_)
    assert lost == [], f"a review was lost in rounds {lost} of {RACE_ROUNDS}"


async def _add_the_old_way(env: Env, uid: str, note: str) -> None:
    """Read the choice, append to the list read, write the list back: no lock held
    between the read and the write."""
    backend = env.services.choices.core.backend
    choice = (await backend.get(uid)).value
    review = ChoiceReview(reviewed_at=datetime.now(), note=note)
    written = await backend.update(uid, {"reviews": [*choice.reviews, review]})
    assert written.is_ok, written


async def test_the_control_the_same_pair_written_the_old_way_loses_one(env: Env) -> None:
    """What the rounds above can see: the pair, written with no lock from read to
    write, ends with one review where two were added."""
    lost = 0
    for round_ in range(RACE_ROUNDS):
        uid = await _choice(env, f"control {round_}")

        await asyncio.gather(
            _add_the_old_way(env, uid, f"one {round_}"),
            _add_the_old_way(env, uid, f"two {round_}"),
        )

        if len(await _notes(env, uid)) < 2:
            lost += 1
    assert lost > 0, "the control lost nothing, so the rounds above could not have seen a loss"


async def test_two_adds_at_the_last_place_leave_exactly_one_more(env: Env) -> None:
    for round_ in range(RACE_ROUNDS):
        uid = await _choice(env, f"edge {round_}")
        await _hold(env, uid, CAP - 1)

        answers = await asyncio.gather(
            _add(env.client, uid, f"one {round_}"), _add(env.client, uid, f"two {round_}")
        )

        assert sorted(answer.status_code for answer in answers) == [200, 400], round_
        notes = await _notes(env, uid)
        assert len(notes) == CAP, round_
        kept = next(n for n, answer in enumerate(answers) if answer.status_code == 200)
        assert notes[-1] == f"{('one', 'two')[kept]} {round_}"
        refused = answers[1 - kept]
        assert f"holds {CAP} reviews" in refused.text


async def test_a_review_added_while_the_choice_is_decided_keeps_both(env: Env) -> None:
    """Another writer of the node at the same moment: the decision lands and so does
    the review."""
    for round_ in range(5):
        uid = await _choice(env, f"with decide {round_}", options=[{"title": "A"}, {"title": "B"}])
        option = json.loads((await _node(env, uid))["options"])[0]["uid"]

        decide, add = await asyncio.gather(
            env.client.post(f"/api/choices/{uid}/decide", json={"selected_option_uid": option}),
            _add(env.client, uid, f"at the moment of deciding {round_}"),
        )

        assert (decide.status_code, add.status_code) == (200, 200), (decide.text, add.text)
        node = await _node(env, uid)
        assert node["selected_option_uid"] == option
        assert node["status"] == "active"
        assert await _notes(env, uid) == [f"at the moment of deciding {round_}"]


# ---------------------------------------------------------------------------
# Every other writer of the node
# ---------------------------------------------------------------------------


async def test_the_create_door_writes_no_review_whatever_its_body_names(env: Env) -> None:
    uid = await _choice(
        env,
        "born",
        reviews=[{"reviewed_at": "2020-01-01T00:00:00", "note": "from the create body"}],
    )

    assert (await _node(env, uid))["reviews"] == []
    assert (await env.services.choices.get_choice(uid)).value.reviews == ()


@pytest.mark.parametrize(
    ("body", "answer"),
    [
        ({"reviews": []}, 400),
        ({"reviews": None}, 400),
        ({"title": "renamed", "reviews": []}, 200),
        ({"title": "renamed again", "reviews": [{"reviewed_at": "2020-01-01", "note": "x"}]}, 200),
    ],
    ids=["reviews-alone", "reviews-null", "with-a-title", "a-list-of-its-own"],
)
async def test_the_update_door_leaves_the_log_whatever_its_body_names(
    env: Env,
    body: dict[str, Any],  # boundary: a JSON body
    answer: int,
) -> None:
    """The update request holds no ``reviews``: a body naming it alone is a body with
    no update (400), and beside a title the title alone is written."""
    uid = await _choice(env, f"update {len(json.dumps(body))}")
    for note in ("kept one", "kept two"):
        assert (await _add(env.client, uid, note)).status_code == 200
    before = await _node(env, uid)

    title = body.get("title")
    sent = dict(body)
    if title:
        sent["title"] = f"{MARK} {title}"
    updated = await env.client.post(f"/api/choices/update?uid={uid}", json=sent)

    assert updated.status_code == answer, updated.text[:300]
    node = await _node(env, uid)
    assert node["reviews"] == before["reviews"]
    if title:
        assert node["title"] == f"{MARK} {title}"
    else:
        assert node == before


async def test_every_other_door_that_writes_the_node_leaves_the_log(env: Env) -> None:
    """The choice's other doors in turn, each after the log is written: options,
    the decision, its outcome, the status door both ways, the priority door, a field
    edit, a principle link and its removal."""
    uid = await _choice(env, "other doors")
    principle = await create(env.client, "principles", f"{MARK} other doors principle")
    for note in ("before one", "before two"):
        assert (await _add(env.client, uid, note)).status_code == 200
    held = (await _node(env, uid))["reviews"]
    walked: list[str] = []

    async def door(label: str, path: str, **kwargs: Any) -> None:  # boundary: httpx kwargs
        answered = await env.client.post(path, **kwargs)
        assert answered.status_code in (200, 201), (label, answered.text[:300])
        assert (await _node(env, uid))["reviews"] == held, label
        walked.append(label)

    await door("add option", f"/api/choices/{uid}/options", json={"title": "North"})
    await door("add option", f"/api/choices/{uid}/options", json={"title": "South"})
    await door("add option", f"/api/choices/{uid}/options", json={"title": "East"})
    options = json.loads((await _node(env, uid))["options"])
    await door("remove option", f"/api/choices/{uid}/options/{options[2]['uid']}/remove")
    await door("update", f"/api/choices/update?uid={uid}", json={"decision_context": "moving"})
    await door(
        "link principle",
        f"/api/choices/{uid}/principles",
        json={"principle_uid": principle, "relation": "went_against"},
    )
    await door(
        "unlink principle",
        f"/api/choices/{uid}/principles/unlink",
        json={"principle_uid": principle},
    )
    await door(
        "decide", f"/api/choices/{uid}/decide", json={"selected_option_uid": options[0]["uid"]}
    )
    await door(
        "outcome",
        f"/api/choices/{uid}/outcome",
        json={"satisfaction_score": 4, "actual_outcome": "it went well"},
    )
    await door("close", f"/api/choices/{uid}/status", data={"status": "completed"})
    await door("reopen", f"/api/choices/{uid}/status", data={"status": "active"})
    await door("priority", f"/api/choices/{uid}/priority", data={"priority": "high"})
    await door("archive", f"/api/choices/{uid}/status", data={"status": "archived"})

    assert len(walked) == 13
    assert (await _node(env, uid))["priority"] == "high", "the premise: the field door wrote"
    assert await _notes(env, uid) == ["before one", "before two"]


async def test_a_spawned_choice_is_born_with_an_empty_log_and_takes_a_review(env: Env) -> None:
    """A choice a PathStep engagement spawns from a template is written by the create
    statement, as a learner's own is."""
    ps_uid, template_uid = f"ps.{MARK}-step", f"ct.{MARK}-when"
    backends = build_production_backends(env.driver)
    assert (await backends["ps_backend"].create(PathStep(uid=ps_uid, title=f"{MARK} step"))).is_ok
    template = ChoiceTemplate(
        uid=template_uid,
        title=f"{MARK} when will you practise",
        status=EntityStatus.ACTIVE,  # an engagement spawns only ACTIVE templates
        options=(
            ChoiceOption(uid="opt.morning", title="First thing"),
            ChoiceOption(uid="opt.evening", title="Before bed"),
        ),
    )
    assert (await backends["choice_template_backend"].create(template)).is_ok
    await write_edge(env.driver, ps_uid, RelationshipName.HAS_CHOICE_TEMPLATE.value, template_uid)
    engaged = await env.services.ps_engagement.engage_pathstep(CALLER, ps_uid)
    assert engaged.is_ok, engaged.expect_error().message
    async with env.driver.session() as session:
        record = await (
            await session.run(
                "MATCH (c:Choice {user_uid: $user})-[:SPAWNED_FROM]->({uid: $tpl}) "
                "RETURN c.uid AS uid",
                user=CALLER,
                tpl=template_uid,
            )
        ).single()
    assert record is not None
    spawned = str(record["uid"])

    assert (await _node(env, spawned))["reviews"] == []
    assert (await _add(env.client, spawned, "looked at the spawned one")).status_code == 200
    assert await _notes(env, spawned) == ["looked at the spawned one"]


# ---------------------------------------------------------------------------
# The stored log is one a read can read
# ---------------------------------------------------------------------------


async def test_odd_notes_are_stored_readable_and_read_back_as_written(env: Env) -> None:
    uid = await _choice(env, "odd notes")
    notes = [
        'a "quoted" word, a back\\slash and a | pipe',
        "🌊 an emoji and é\n\n\ta tabbed second paragraph",
        "<script>alert(1)</script> & co",
        "- a dash\n# a hash\n---",
        "🌊" * LIMIT,
    ]

    for note in notes:
        assert (await _add(env.client, uid, note)).status_code == 200

    assert await _notes(env, uid) == notes
    node = await _node(env, uid)
    assert unreadable_fields(node, Choice) == []
    assert undeclared_keys(node, Choice) == []
    read = (await env.services.choices.get_choice(uid)).value
    assert [review.note for review in read.reviews] == notes
    owned = (await env.services.choices.get_user_choices(CALLER)).value
    assert [review.note for c in owned if c.uid == uid for review in c.reviews] == notes


# ---------------------------------------------------------------------------
# The note is the learner's own
# ---------------------------------------------------------------------------


@contextmanager
def _everything_logged() -> Iterator[list[str]]:
    """Every log line written while the block runs, structured or not, as text.

    The root logger is opened to DEBUG and the Neo4j driver's loggers are held at the
    level the app pins them to (``SKUELLogConfig.COMPONENT_LOGGERS``): below it the
    driver prints each statement it sends, parameters and all.
    """
    seen: list[str] = []

    class Lines(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(f"{record.getMessage()} {record.__dict__!r}")

    handler = Lines(level=logging.DEBUG)
    root, driver = logging.getLogger(), logging.getLogger("neo4j")
    levels = (root.level, driver.level)
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    driver.setLevel(SKUELLogConfig.COMPONENT_LOGGERS["neo4j"])
    try:
        with capture_logs() as logs:
            yield seen
        seen.extend(repr(line) for line in logs)
    finally:
        root.removeHandler(handler)
        root.setLevel(levels[0])
        driver.setLevel(levels[1])


async def test_the_note_is_in_no_event_log_line_or_refusal(env: Env) -> None:
    uid = await _choice(env, "private")
    full = await _choice(env, "private full")
    await _hold(env, full, CAP)
    theirs = await create(env.other, "choices", f"{OTHER_MARK} private theirs")

    with (
        _everything_logged() as logged,
        published(env.services.event_bus, ChoiceUpdated) as events,
    ):
        added = await _add(env.client, uid, f"{MARKER} kept")
        added_by_form = await env.client.post(
            f"/api/choices/{uid}/reviews", data={"note": f"{MARKER} by form"}, headers=HTMX
        )
        at_the_cap = await _add(env.client, full, f"{MARKER} one too many")
        too_long = await _add(env.client, uid, MARKER + "x" * LIMIT)
        not_owned = await _add(env.client, theirs, f"{MARKER} not mine")
        nul = await _add(env.client, uid, f"{MARKER}\x00")

    assert [
        answer.status_code
        for answer in (added, added_by_form, at_the_cap, too_long, not_owned, nul)
    ] == [200, 200, 400, 400, 404, 400]
    assert len(await _notes(env, uid)) == 2
    # the premise: the instruments saw the writes
    assert [event.choice_uid for event in events] == [uid, uid]
    assert any(uid in line for line in logged), "no log line names the choice written"
    assert len(logged) > 4
    # the note is in none of them
    for event in events:
        assert event.updated_fields == {"reviews": "Added a review"}
        assert MARKER not in repr(event)
    assert [line for line in logged if MARKER in line] == []
    for refused in (at_the_cap, too_long, not_owned, nul):
        assert MARKER not in refused.text
        assert MARKER not in repr(dict(refused.headers))
    # the answers to the learner who wrote it hold it: their own page, their own JSON
    assert MARKER in added.text
    assert MARKER in added_by_form.text
    # and nobody else's page does
    assert MARKER not in (await env.other.get(f"/choices/detail/content?uid={uid}")).text


async def test_adding_a_review_tells_the_cached_context_to_rebuild(env: Env) -> None:
    """``ChoiceUpdated`` is the event the context cache listens for."""
    uid = await _choice(env, "event")

    with published(env.services.event_bus, ChoiceUpdated) as events:
        assert (await _add(env.client, uid, "one look")).status_code == 200
        refused = await _add(env.client, uid, "")

    assert refused.status_code == 400
    assert [(event.choice_uid, event.user_uid) for event in events] == [(uid, CALLER)]


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------


async def test_the_page_shows_the_section_after_principles_with_its_empty_state(env: Env) -> None:
    uid = await _choice(env, "page empty")

    page = await _page(env, uid)

    section = _section(page, uid)
    assert "No review yet." in section
    assert _rows(section) == []
    assert page.count(f'id="choice-reviews-{uid}"') == 1
    described_by = re.search(r'<textarea[^>]*name="note"[^>]*aria-describedby="([^"]+)"', section)
    assert described_by is not None
    assert page.count(f'id="{described_by.group(1)}"') == 1, "one helper line by that id"
    assert page.index(f'id="choice-principles-{uid}"') < page.index(f'id="choice-reviews-{uid}"')
    assert page.index(f'id="choice-reviews-{uid}"') < page.index(">Created<")


async def test_the_form_drives_its_own_post_and_the_log_comes_back_newest_first(env: Env) -> None:
    uid = await _choice(env, "page form")
    page = await _page(env, uid)
    form = re.search(r"<form[^>]*data-choice-add-review[^>]*>", page)
    assert form is not None
    tag = form.group(0)
    post = re.search(r'hx-post="([^"]*)"', tag)
    target = re.search(r'hx-target="([^"]*)"', tag)
    select = re.search(r'hx-select="([^"]*)"', tag)
    assert post is not None and target is not None and select is not None
    assert target.group(1) == select.group(1) == f"#choice-reviews-{uid}"

    swapped = page
    for note in ("first look", "second look", "third look"):
        answered = await env.client.post(post.group(1), data={"note": note}, headers=HTMX)
        assert answered.status_code == 200, answered.text[:300]
        swapped = answered.text

    assert swapped.count(f'id="choice-reviews-{uid}"') == 1, "the answer holds what is selected"
    rows = _rows(_section(swapped, uid))
    assert [note for _day, note in rows] == ["third look", "second look", "first look"]
    zone = default_zone()
    assert [day for day, _note in rows] == [
        str(local_day(datetime.fromisoformat(row["reviewed_at"]), zone))
        for row in reversed(await _stored(env, uid))
    ], "each review's day is its stored instant's day in the reader's zone"
    assert "No review yet." not in _section(swapped, uid)
    assert _rows(_section(await _page(env, uid), uid)) == rows


async def test_a_note_being_typed_outlives_another_control_s_swap_and_not_its_own_post(
    env: Env,
) -> None:
    """htmx keeps an ``hx-preserve`` element by its id across a swap. Another control's
    answer (the whole view) names the box the page holds, so a note being typed stays;
    the review door's own answer names another, so the box comes back empty."""
    uid = await _choice(env, "page draft")

    def box(html: str) -> str:
        tags = re.findall(r'<textarea[^>]*name="note"[^>]*>', html)
        assert len(tags) == 1, tags
        field_id = re.search(r'\bid="([^"]+)"', tags[0])
        assert field_id is not None
        assert 'hx-preserve="true"' in tags[0]
        assert html.count(f'id="{field_id.group(1)}"') == 1
        return field_id.group(1)

    on_the_page = box(await _page(env, uid))

    option = await env.client.post(
        f"/api/choices/{uid}/options", data={"title": "North"}, headers=HTMX
    )
    assert option.status_code == 200, option.text[:300]
    assert f'id="choice-detail-{uid}"' in option.text, "the option door answers the whole view"
    assert box(option.text) == on_the_page

    added = await env.client.post(
        f"/api/choices/{uid}/reviews", data={"note": "looked again"}, headers=HTMX
    )
    assert added.status_code == 200, added.text[:300]
    after_one = box(added.text)
    assert after_one != on_the_page
    assert box(await _page(env, uid)) == after_one

    again = await env.client.post(
        f"/api/choices/{uid}/reviews", data={"note": "and again"}, headers=HTMX
    )
    assert box(again.text) not in {on_the_page, after_one}


async def test_a_note_is_shown_as_text_never_as_markup(env: Env) -> None:
    uid = await _choice(env, "page markup")
    note = '<script>window.reviewRan = 1</script> & <img src=x onerror="alert(1)"> "quoted"'
    assert (await _add(env.client, uid, note)).status_code == 200

    page = await _page(env, uid)

    section = _section(page, uid)
    assert "<script>window.reviewRan" not in page
    assert "<img src=x" not in page
    assert "&lt;script&gt;window.reviewRan = 1&lt;/script&gt; &amp; &lt;img src=x" in section
    assert await _notes(env, uid) == [note], "stored as written; escaped where it is shown"


async def test_earlier_reviews_fold_behind_a_count_and_the_full_log_is_all_there(env: Env) -> None:
    uid = await _choice(env, "page many")
    await _hold(env, uid, CAP)

    page = await _page(env, uid)

    section = _section(page, uid)
    assert f">Show {CAP - 5} earlier reviews</summary>" in section
    notes = [note for _day, note in _rows(section)]
    assert notes == [f"held {n}" for n in range(CAP - 1, -1, -1)]
    before_fold = section.partition("<details")[0]
    assert len(_rows(before_fold)) == 5
