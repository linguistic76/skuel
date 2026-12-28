"""A refused model call at the Askesis doors: answered as a failure, recorded nowhere.

``POST /askesis/api/submit`` puts the error's ``display_message`` in the reply bubble;
``GET /api/askesis/ask`` answers the boundary's integration status (502) with the same
sentence in its toast. Neither records the exchange: the graph holds no
``ConversationMessage`` for the question. The control is the same doors answering.

The doors, the pipeline, ``LLMService``, ``UnifiedLLMCaller`` and the Anthropic adapter
are the composed app's own. The provider is a stand-in: the caller's two slots hold
adapters built here on a stand-in key, whose SDK clients point at a closed local port and
send through an in-process transport, and the embeddings client is the same. The refusal
is the Messages API's own 401 envelope, so the SDK raises its own ``AuthenticationError``
and the adapter answers what it answers on a dead key. Before any request the test
asserts the pipeline holds the clients built here, each on the stand-in key and port, and
for its whole run the real HTTP transports refuse to send: no request can leave the process.

The intent is pinned to EXPLORATORY: the classifier reads embedding similarity, and over
stand-in vectors it would pick a branch by chance. Which answer branch runs is the
learner's own state: a step in progress is the guided branch, a topic scope the
context-aware one.

FULL tier (Askesis exists only there), hence ``NEEDS_LIVE_AI`` and a run with ``--live-ai``;
the key is what the FULL-tier boot requires, and no request in this file uses it.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
import pytest_asyncio
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

from adapters.external.llm import AnthropicChatAdapter, OpenAIChatAdapter
from adapters.inbound.fasthtml_types import FastHTMLApp
from adapters.inbound.rate_limit import reset_buckets_for_testing
from core.models.query_types import QueryIntent
from core.utils.result_simplified import Result
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import signed_in_client, sync_vault, touch_forward, wipe
from tests.integration._app_boot import NEEDS_LIVE_AI

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_LIVE_AI]

JsonBody = dict[str, Any]  # boundary: a provider's JSON envelope, heterogeneous by nature

MARK = "zzzrefusedcall"
LEARNER = seed_user_uid(MARK)
STEP = f"ps.{MARK}.step"
QUESTION = f"{MARK} what should I practise next?"
CLAUDE = "claude-sonnet-4-6"
ANSWER = "Try naming the feeling before you act on it."
REFUSAL_SENTENCE = "Error communicating with LLM"

STAND_IN_KEY = "sk-stand-in-not-a-key"
CLOSED_PORT = "http://127.0.0.1:9"

ANTHROPIC_401 = {
    "type": "error",
    "error": {"type": "authentication_error", "message": "invalid x-api-key"},
    "request_id": "req_stand_in_401",
}


def _message(text: str) -> JsonBody:
    return {
        "id": "msg_stand_in",
        "type": "message",
        "role": "assistant",
        "model": CLAUDE,
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }


@dataclass
class StandIn:
    """An in-process provider: answers ``status`` + ``body``, records every request."""

    status: int = 200
    body: JsonBody = field(default_factory=dict)
    requests: list[httpx2.Request] = field(default_factory=list)

    def answer(self, status: int, body: JsonBody) -> None:
        self.status, self.body = status, body
        self.requests.clear()

    def _respond(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(self.status, json=self.body)

    def client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.MockTransport(self._respond))


def _openai_answer(text: str) -> JsonBody:
    return {
        "id": "chatcmpl-stand-in",
        "object": "chat.completion",
        "created": 0,
        "model": "gpt-4o",
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def _embedding(dimension: int) -> JsonBody:
    vector = [((i * 31) % 97) / 97.0 for i in range(dimension)]
    return {
        "object": "list",
        "data": [{"object": "embedding", "index": 0, "embedding": vector}],
        "model": "text-embedding-3-small",
        "usage": {"prompt_tokens": 1, "total_tokens": 1},
    }


@dataclass
class Providers:
    claude: StandIn
    openai: StandIn
    embeddings: StandIn


def _refuse_to_send(*_args: object, **_kwargs: object) -> object:
    raise AssertionError("a request reached a real HTTP transport")


@pytest.fixture
def no_request_leaves(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The real HTTP transports refuse to send; the stand-ins' mock transport is not one."""
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", _refuse_to_send)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _refuse_to_send)
    yield


@pytest.fixture
def providers(skuel_app: FastHTMLApp, no_request_leaves: None) -> Iterator[Providers]:
    """The caller's slots and the embeddings client on stand-ins; the app's own put back."""
    services = skuel_app.state.services
    caller = services.askesis.llm_service.caller
    embedding_client = services.embeddings_service._embedding_client
    kept = (caller.anthropic, caller.openai, embedding_client._client)

    stand_ins = Providers(
        claude=StandIn(200, _message(ANSWER)),
        openai=StandIn(200, _openai_answer("an answer from the other provider")),
        embeddings=StandIn(200, _embedding(embedding_client.dimension)),
    )
    claude = AnthropicChatAdapter(api_key=STAND_IN_KEY)
    claude._client = AsyncAnthropic(
        api_key=STAND_IN_KEY, base_url=CLOSED_PORT, http_client=stand_ins.claude.client()
    )
    openai = OpenAIChatAdapter(api_key=STAND_IN_KEY)
    openai._client = AsyncOpenAI(
        api_key=STAND_IN_KEY, base_url=f"{CLOSED_PORT}/v1", http_client=stand_ins.openai.client()
    )
    caller.anthropic, caller.openai = claude, openai
    embedding_client._client = AsyncOpenAI(
        api_key=STAND_IN_KEY,
        base_url=f"{CLOSED_PORT}/v1",
        http_client=stand_ins.embeddings.client(),
    )
    try:
        # Every client a door reaches holds the stand-in key and points nowhere.
        assert services.askesis.query_processor.llm_service.caller is caller
        assert services.askesis.query_processor.intent_classifier.embeddings_service is (
            services.embeddings_service
        )
        for client in (caller.anthropic._client, caller.openai._client, embedding_client._client):
            assert client.api_key == STAND_IN_KEY
            assert str(client.base_url).startswith(CLOSED_PORT)
        yield stand_ins
    finally:
        caller.anthropic, caller.openai, embedding_client._client = kept


@pytest.fixture
def exploratory(skuel_app: FastHTMLApp, monkeypatch: pytest.MonkeyPatch) -> None:
    classifier = skuel_app.state.services.askesis.query_processor.intent_classifier

    async def classify_intent(_question: str) -> Result[QueryIntent]:
        return Result.ok(QueryIntent.EXPLORATORY)

    monkeypatch.setattr(classifier, "classify_intent", classify_intent)


@pytest_asyncio.fixture(loop_scope="session")
async def learner(skuel_app: FastHTMLApp, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """A member with one step in progress, signed in; the step and their messages wiped after.

    The client's own mark is not a part of the step's uid: a client wipes what carries its
    mark on the way in as well as out.
    """
    driver = skuel_app.state.services.neo4j_driver
    step = tmp_path / f"{STEP}.md"
    step.write_text(f"---\ntype: ps\nuid: {STEP}\ntitle: {MARK} step\n---\nA lesson.\n")
    touch_forward(step)
    await sync_vault(driver, tmp_path)
    reset_buckets_for_testing()
    async with signed_in_client(skuel_app, LEARNER, f"{MARK}-learner") as client:
        async with driver.session() as session:
            await session.run(
                "MATCH (u:User {uid: $uid}) SET u.role = 'member', u.display_name = $uid, "
                "u.email = $uid + '@example.com', u.created_at = datetime(), "
                "u.updated_at = datetime()",
                uid=LEARNER,
            )
        started = await client.post(
            f"/explore/ps/{STEP}/progress", data={"state": "learning", "review": "false"}
        )
        assert started.status_code == 200, started.text
        try:
            yield client
        finally:
            async with driver.session() as session:
                await session.run(
                    "MATCH (:User {uid: $uid})-[:HAS_MESSAGE]->(m:ConversationMessage) "
                    "DETACH DELETE m",
                    uid=LEARNER,
                )
            await wipe(driver, LEARNER, MARK)
            reset_buckets_for_testing()


async def _recorded(skuel_app: FastHTMLApp) -> list[tuple[str, str]]:
    """Every message the graph holds for the question, after the background writes land."""
    services = skuel_app.state.services
    processor = services.askesis.query_processor
    for task in list(processor._background_tasks):
        await task
    async with services.neo4j_driver.session() as session:
        rows = await session.run(
            "MATCH (:User {uid: $uid})-[:HAS_MESSAGE]->(m:ConversationMessage) "
            "WHERE m.content = $question OR m.role = 'assistant' "
            "RETURN m.role AS role, m.content AS content",
            uid=LEARNER,
            question=QUESTION,
        )
        return [(row["role"], row["content"]) async for row in rows]


def _reply_bubble(html: str) -> str:
    """The text of the assistant's reply: the bubble's text block."""
    found = re.findall(
        r'<div class="text-15 leading-\[1\.75\] text-foreground/80">(.*?)</div>', html, re.DOTALL
    )
    assert len(found) == 1, html[:600]
    return found[0].strip()


SUBMIT_FIELDS = {
    "guided": {"message": QUESTION, "model": CLAUDE},
    "context-aware": {"message": QUESTION, "model": CLAUDE, "nous": "body"},
}


@pytest.mark.parametrize("branch", list(SUBMIT_FIELDS))
async def test_the_chat_door_shows_a_refused_call_as_its_error(
    skuel_app: FastHTMLApp,
    providers: Providers,
    exploratory: None,
    learner: httpx.AsyncClient,
    branch: str,
) -> None:
    providers.claude.answer(401, ANTHROPIC_401)

    response = await learner.post("/askesis/api/submit", data=SUBMIT_FIELDS[branch])

    assert providers.claude.requests, "the refusal never reached the provider"
    assert response.status_code == 200
    assert _reply_bubble(response.text) == REFUSAL_SENTENCE
    assert await _recorded(skuel_app) == []


async def test_the_api_door_answers_a_refused_call_with_the_integration_status(
    skuel_app: FastHTMLApp,
    providers: Providers,
    exploratory: None,
    learner: httpx.AsyncClient,
) -> None:
    providers.claude.answer(401, ANTHROPIC_401)

    response = await learner.get("/api/askesis/ask", params={"question": QUESTION, "model": CLAUDE})

    assert providers.claude.requests, "the refusal never reached the provider"
    assert response.status_code == 502, response.text
    assert response.headers["X-Toast-Message"] == REFUSAL_SENTENCE
    assert json.loads(response.text)["category"] == "integration"
    assert await _recorded(skuel_app) == []


@pytest.mark.parametrize("branch", list(SUBMIT_FIELDS))
async def test_control_the_chat_door_shows_and_records_an_answer(
    skuel_app: FastHTMLApp,
    providers: Providers,
    exploratory: None,
    learner: httpx.AsyncClient,
    branch: str,
) -> None:
    providers.claude.answer(200, _message(ANSWER))

    response = await learner.post("/askesis/api/submit", data=SUBMIT_FIELDS[branch])

    assert response.status_code == 200
    assert _reply_bubble(response.text) == ANSWER
    assert sorted(await _recorded(skuel_app)) == [("assistant", ANSWER), ("user", QUESTION)]


async def test_control_the_api_door_answers_and_records_an_answer(
    skuel_app: FastHTMLApp,
    providers: Providers,
    exploratory: None,
    learner: httpx.AsyncClient,
) -> None:
    providers.claude.answer(200, _message(ANSWER))

    response = await learner.get("/api/askesis/ask", params={"question": QUESTION, "model": CLAUDE})

    assert response.status_code == 200, response.text
    assert response.json()["answer"] == ANSWER
    assert sorted(await _recorded(skuel_app)) == [("assistant", ANSWER), ("user", QUESTION)]
