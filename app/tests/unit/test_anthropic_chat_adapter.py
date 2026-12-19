"""
Unit tests for AnthropicChatAdapter (W1 chat-completion boundary).

Every request goes through the real ``anthropic`` SDK to an
``httpx2.MockTransport`` that answers with the Messages API's JSON, so these
tests read the request the SDK puts on the wire and the response it parses into
its own types (``TextBlock``, ``ToolUseBlock``). No network, and no real key.

The request is pinned to what the provider decides by API version:
``anthropic-version`` is ``2026-10-21`` (what the 2.x SDK sends), the key goes
in ``Authorization: Bearer``, and the body carries no ``temperature``,
``top_p`` or ``top_k``, which that version refuses on every model. CI runs no
request to the provider, so these pins are how it sees the wire: an SDK release
that changes them turns this file red, and the PR that takes it makes the one
real call ADR-067 § 4 asks for.
"""

import asyncio
import json
from collections.abc import Callable
from unittest.mock import AsyncMock

import httpx2
import pytest

from adapters.external.llm import AnthropicChatAdapter
from core.ports.llm_protocols import ToolSpec

API_VERSION = "2026-10-21"
SAMPLING_PARAMETERS = {"temperature", "top_p", "top_k"}
_KEY = "test-key"

Respond = Callable[[httpx2.Request], httpx2.Response]

_TEXT = {"type": "text", "text": "hello"}
_TOOL_USE = {
    "type": "tool_use",
    "id": "toolu_test",
    "name": "count_goals_achieved",
    "input": {"period": "last_quarter"},
}


def _message(*content: dict[str, object]) -> Respond:
    """Answer every request with a Messages API reply holding ``content``."""
    body = {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-4-6",
        "content": list(content),
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 9, "output_tokens": 2},
    }

    def respond(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=body)

    return respond


def _server_error(_request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(
        500, json={"type": "error", "error": {"type": "api_error", "message": "boom"}}
    )


def _refused_connection(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ConnectError("connection refused", request=request)


@pytest.fixture(autouse=True)
def _no_sdk_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The SDK client reads its base URL and extra headers from the environment
    when it is built, and ``tests/conftest.py`` loads the developer's ``.env``:
    without these two, the request is the one the adapter alone decides."""
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    monkeypatch.delenv("ANTHROPIC_CUSTOM_HEADERS", raising=False)


def _adapter(respond: Respond) -> tuple[AnthropicChatAdapter, list[httpx2.Request]]:
    """An adapter whose SDK client sends to ``respond``, and the list of what it sent.

    ``max_retries=0`` makes the SDK send each request once, so the list counts
    the adapter's own attempts.
    """
    sent: list[httpx2.Request] = []

    def transport(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return respond(request)

    adapter = AnthropicChatAdapter(api_key=_KEY)
    adapter._client = adapter._client.with_options(
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(transport)),
    )
    return adapter, sent


def _body(request: httpx2.Request) -> dict[str, object]:
    body: dict[str, object] = json.loads(request.content)
    return body


def _tool_spec() -> ToolSpec:
    return ToolSpec(
        name="count_goals_achieved",
        description="count achieved goals",
        input_schema={"type": "object", "properties": {"period": {"type": "string"}}},
    )


def test_fail_fast_without_api_key():
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        AnthropicChatAdapter(api_key="")


@pytest.mark.asyncio
async def test_request_names_the_api_version():
    adapter, sent = _adapter(_message(_TEXT))

    result = await adapter.complete([{"role": "user", "content": "hi"}])

    assert result.is_ok
    assert len(sent) == 1
    request = sent[0]
    assert request.method == "POST"
    assert request.url.path == "/v1/messages"
    assert request.headers["anthropic-version"] == API_VERSION


@pytest.mark.asyncio
async def test_request_sends_the_key_as_a_bearer_token():
    adapter, sent = _adapter(_message(_TEXT))

    await adapter.complete([{"role": "user", "content": "hi"}])

    assert sent[0].headers["authorization"] == f"Bearer {_KEY}"
    assert "x-api-key" not in sent[0].headers


@pytest.mark.asyncio
async def test_complete_places_the_system_prompt_and_sends_no_sampling_parameters():
    """The system prompt is a top-level field, not a message. The port's
    ``temperature`` is not sent: the API version refuses it on every model."""
    adapter, sent = _adapter(_message(_TEXT))

    result = await adapter.complete(
        [{"role": "user", "content": "hi"}],
        system_prompt="Be terse.",
        model="claude-opus-4-7",
        temperature=0.2,
        max_tokens=64,
    )

    assert result.is_ok
    body = _body(sent[0])
    assert body["model"] == "claude-opus-4-7"
    assert body["max_tokens"] == 64
    assert body["system"] == "Be terse."
    assert body["messages"] == [{"role": "user", "content": "hi"}]
    assert not body.keys() & SAMPLING_PARAMETERS


@pytest.mark.asyncio
async def test_complete_reads_the_text_of_the_first_block():
    adapter, _sent = _adapter(_message(_TEXT))

    result = await adapter.complete([{"role": "user", "content": "hi"}])

    assert result.is_ok
    assert result.value.text == "hello"
    assert result.value.model == "claude-sonnet-4-6"  # the adapter's default
    assert result.value.usage is None


@pytest.mark.asyncio
async def test_a_first_block_that_is_not_text_yields_empty_text():
    adapter, _sent = _adapter(_message(_TOOL_USE, _TEXT))

    result = await adapter.complete([{"role": "user", "content": "hi"}])

    assert result.is_ok
    assert result.value.text == ""


@pytest.mark.asyncio
async def test_an_error_status_is_an_anthropic_exception(monkeypatch):
    """The SDK's error for a status is in ``ANTHROPIC_EXCEPTIONS``: the adapter's
    retry takes only those, so three attempts reach the transport (one would mean
    the error fell through to the safety net). ``asyncio.sleep`` is patched so the
    backoff does not slow the test."""
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    adapter, sent = _adapter(_server_error)

    result = await adapter.complete([{"role": "user", "content": "hi"}])

    assert result.is_error
    assert "anthropic" in str(result.expect_error()).lower()
    assert len(sent) == 3


@pytest.mark.asyncio
async def test_a_refused_connection_is_an_anthropic_exception(monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    adapter, sent = _adapter(_refused_connection)

    result = await adapter.complete([{"role": "user", "content": "hi"}])

    assert result.is_error
    assert len(sent) == 3


# ============================================================================
# select_tool — native tool selection (Askesis tool-selection first slice)
# ============================================================================


@pytest.mark.asyncio
async def test_select_tool_sends_flat_tool_specs_and_auto_choice():
    """The request carries the flat Anthropic tool shape and ``tool_choice``
    auto, which keeps "no tool fits" expressible (the only decline the model can
    make), and no sampling parameters."""
    adapter, sent = _adapter(_message(_TOOL_USE))

    result = await adapter.select_tool(
        "how many goals last quarter?", [_tool_spec()], system_prompt="pick carefully"
    )

    assert result.is_ok
    assert result.value.tool_name == "count_goals_achieved"
    assert result.value.arguments == {"period": "last_quarter"}
    body = _body(sent[0])
    assert body["tools"] == [
        {
            "name": "count_goals_achieved",
            "description": "count achieved goals",
            "input_schema": {"type": "object", "properties": {"period": {"type": "string"}}},
        }
    ]
    assert body["tool_choice"] == {"type": "auto"}
    assert body["system"] == "pick carefully"
    assert body["messages"] == [{"role": "user", "content": "how many goals last quarter?"}]
    assert not body.keys() & SAMPLING_PARAMETERS


@pytest.mark.asyncio
async def test_select_tool_text_only_reply_is_a_none_selection():
    """A text-only reply means the model declined every tool: a normal outcome
    (``ToolSelection(tool_name=None)``), never an error."""
    adapter, _sent = _adapter(_message({"type": "text", "text": "no tool"}))

    result = await adapter.select_tool("what is stoicism?", [_tool_spec()])

    assert result.is_ok
    assert result.value.tool_name is None
    assert result.value.arguments == {}


@pytest.mark.asyncio
async def test_select_tool_sdk_error_is_a_typed_failure(monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    adapter, sent = _adapter(_server_error)

    result = await adapter.select_tool("how many?", [_tool_spec()])

    assert result.is_error
    assert len(sent) == 3
