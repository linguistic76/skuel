"""A refused model call is answered as a failure, and Askesis records no turn for it.

A real ``LLMService`` over a real ``UnifiedLLMCaller``; only the provider ports are
scripted (``tests/fixtures/llm_doubles.py``). The refusal is what the Anthropic adapter
returns once the SDK raised its ``AuthenticationError``: an integration failure. The two
branches that ask a model for the answer's text, the guided (Socratic) answer and the
context-aware answer, are held to it through both pipelines: ``answer_user_question`` and
``process_query_with_context``.

A turn is recorded twice — in the in-memory session (the context window of the next
question) and in the graph (``add_conversation_message``) — so each test reads both.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.models.askesis.step_choice import StepChoice
from core.models.query_types import QueryIntent
from core.ports.llm_protocols import LLMCompletion
from core.services.askesis.query_processor import QueryProcessor
from core.services.canon import CanonContext
from core.services.llm_caller import UnifiedLLMCaller
from core.services.llm_service import LLMConfig, LLMProvider, LLMService
from core.utils.result_simplified import ErrorCategory, Errors, Result
from tests.fixtures.llm_doubles import ScriptedChatCaller

USER = "user_refused_call"
SESSION = "session_refused_call"
QUESTION = "What should I practise next?"
CLAUDE = "claude-sonnet-4-6"
ANSWER = "Try naming the feeling before you act on it."
REPHRASE = (
    "I'd like to explore this with you, but I'm having trouble "
    "formulating my response. Could you rephrase your question?"
)

REFUSED: Result[LLMCompletion] = Result.fail(
    Errors.integration(
        service="Anthropic",
        operation="complete",
        message="401 invalid x-api-key (path: /v1/messages, type: authentication_error)",
    )
)


def answered(text: str) -> Result[LLMCompletion]:
    return Result.ok(LLMCompletion(text=text, model=CLAUDE))


class Rig:
    """A processor whose ``slot`` answers ``outcome``; the other provider answers.

    ``answer_user_question`` asks for Claude (the Anthropic slot);
    ``process_query_with_context`` asks for the app default (the OpenAI slot).
    """

    def __init__(
        self, outcome: Result[LLMCompletion], *, guided: bool, slot: str = "anthropic"
    ) -> None:
        other = answered("an answer from the other provider")
        self.claude = ScriptedChatCaller(outcome if slot == "anthropic" else other)
        self.openai = ScriptedChatCaller(outcome if slot == "openai" else other)
        user_context = MagicMock()
        user_context.current_ps_uids = {"ps.refused.step"}
        user_context.enrolled_path_uids = []
        user_context.active_path_steps_rich = []

        intent_classifier = MagicMock()
        intent_classifier.classify_intent = AsyncMock(
            return_value=Result.ok(QueryIntent.EXPLORATORY)
        )
        response_generator = MagicMock()
        response_generator.build_llm_context = MagicMock(return_value="llm context")
        response_generator.generate_actions = MagicMock(return_value=[])
        response_generator.generate_suggested_actions = MagicMock(return_value=[])
        entity_extractor = MagicMock()
        entity_extractor.extract_entities_from_query = MagicMock(return_value={})
        context_retriever = MagicMock()
        context_retriever.retrieve_relevant_context = AsyncMock(return_value={})
        context_retriever.choose_path_step = AsyncMock(return_value=StepChoice())
        context_retriever.get_learning_context = AsyncMock(
            return_value=Result.ok(
                {
                    "knowledge_units": [],
                    "learning_paths": [],
                    "related_tasks": [],
                    "related_goals": [],
                }
            )
        )
        self.user_service = MagicMock()
        self.user_service.get_rich_unified_context = AsyncMock(return_value=Result.ok(user_context))
        self.user_service.add_conversation_message = AsyncMock(return_value=Result.ok(True))

        self.processor = QueryProcessor(
            intent_classifier=intent_classifier,
            response_generator=response_generator,
            entity_extractor=entity_extractor,
            context_retriever=context_retriever,
            user_service=self.user_service,
            llm_service=LLMService(
                config=LLMConfig(provider=LLMProvider.OPENAI, model_name="gpt-4o"),
                caller=UnifiedLLMCaller(openai=self.openai, anthropic=self.claude),
            ),
            zpd_service=MagicMock(),
        )
        if guided:
            self.processor._run_guided_pipeline = AsyncMock(  # type: ignore[method-assign]
                return_value=("guided system prompt", "direct", None, CanonContext.empty(), "")
            )

    async def ask(self) -> Result[dict[str, Any]]:  # boundary: the pipeline's answer payload
        result = await self.processor.answer_user_question(
            USER, QUESTION, session_id=SESSION, model=CLAUDE
        )
        await self.settle()
        return result

    async def settle(self) -> None:
        """Let the fire-and-forget graph writes land before they are read."""
        if self.processor._background_tasks:
            await asyncio.gather(*self.processor._background_tasks)

    def session_turns(self) -> list[tuple[str, str]]:
        session = self.processor.conversation_context.get_or_create_session(SESSION, USER)
        return [(turn.role.value, turn.content) for turn in session.turns]

    def recorded(self) -> list[tuple[str, str]]:
        return [
            (call.args[1], call.args[2])
            for call in self.user_service.add_conversation_message.await_args_list
        ]


def assert_refused(
    result: Result[dict[str, Any]],  # boundary: the pipeline's answer payload
) -> None:
    assert result.is_error, f"a refused call was answered: {result.value!r}"
    error = result.expect_error()
    assert error.category is ErrorCategory.INTEGRATION
    assert error.display_message == "Error communicating with LLM"


@pytest.mark.parametrize("guided", [True, False], ids=["guided", "context-aware"])
async def test_a_refused_call_is_answered_as_a_failure(guided: bool) -> None:
    rig = Rig(REFUSED, guided=guided)

    result = await rig.ask()

    assert len(rig.claude.calls) == 1
    assert rig.openai.calls == []
    assert_refused(result)
    assert rig.recorded() == []
    assert rig.session_turns() == []


@pytest.mark.parametrize("guided", [True, False], ids=["guided", "context-aware"])
async def test_control_an_answered_call_is_answered_and_recorded(guided: bool) -> None:
    rig = Rig(answered(ANSWER), guided=guided)

    result = await rig.ask()

    assert result.is_ok, result
    assert result.value["answer"] == ANSWER
    assert rig.recorded() == [("user", QUESTION), ("assistant", ANSWER)]
    assert rig.session_turns() == [("user", QUESTION), ("assistant", ANSWER)]


async def test_an_empty_completion_still_gets_the_rephrase_text() -> None:
    """An answered call with no text is not a failure: the guided reply asks again."""
    rig = Rig(answered(""), guided=True)

    result = await rig.ask()

    assert result.is_ok, result
    assert result.value["answer"] == REPHRASE
    assert rig.recorded() == [("user", QUESTION), ("assistant", REPHRASE)]


@pytest.mark.parametrize("guided", [True, False], ids=["guided", "context-aware"])
async def test_process_query_with_context_answers_a_refused_call_as_a_failure(
    guided: bool,
) -> None:
    rig = Rig(REFUSED, guided=guided, slot="openai")

    result = await rig.processor.process_query_with_context(USER, QUESTION)

    assert len(rig.openai.calls) == 1
    assert rig.claude.calls == []
    assert result.is_error, f"a refused call was answered: {result.value!r}"
    assert result.expect_error().category is ErrorCategory.INTEGRATION


async def test_control_process_query_with_context_answers_an_answered_call() -> None:
    rig = Rig(answered(ANSWER), guided=True, slot="openai")

    result = await rig.processor.process_query_with_context(USER, QUESTION)

    assert result.is_ok, result
    assert result.value["response"] == ANSWER
