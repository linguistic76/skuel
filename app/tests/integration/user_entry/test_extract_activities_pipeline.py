"""
EXTRACT_ACTIVITIES pipeline integration — ADR-069
==================================================

Drives ``UserEntryProcessingService._run_extract_activities`` against a real
Neo4j container and asserts the graph contracts:

- created entities carry ``(created)-[:EXTRACTED_FROM {extracted_at,
  source_line_hash}]->(entry)`` provenance edges,
- resolved ``@ku()`` references write ``(entry)-[:APPLIES_KNOWLEDGE]->(ku)``; a
  reference in any spelling but ``ku.{ns}.{slug}`` links nothing and is reported,
- ``@link(ku:<uid>)`` — the multi-Ku door — resolves the same way: the id after
  the prefix is the stored uid, so the edge lands with no ``@ku()`` on the line,
- a knowledge link on a bridge line is the user's own: a ``@ku()`` the model
  writes links nothing, while the user's ``@ku()`` in the same entry links,
- the run summary lands in ``entry.metadata["activity_extraction"]``,
- guard 1 (completed-run metadata) makes re-processing a no-op,
- guard 2 (line-hash dedup) makes ``force`` re-runs duplicate-free,
- guard 3 (semantic dedup, R3): a bridge that REWORDS its lines every run —
  the live LLM behavior that caused G8's duplicates — merges into the
  existing entity instead of duplicating,
- a ``@context(ku)`` line creates no Ku — curriculum is authored in the content
  vault (ADR-091 S8) — and the run says so in creation_errors.

Entity creation itself goes through a thin graph-writing stub (the facade
create paths have their own suites); everything from the extractor outward —
parsing, hashing, provenance, edges, metadata — is the real code over real
Neo4j.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
import time_machine

from core.models.enums.pipeline import Pipeline
from core.models.user_entry.user_entry_request import UserEntryCreateRequest
from core.ports.llm_protocols import ChatMessage, LLMCompletion
from core.services.dsl.activity_extractor import ActivityExtractorService
from core.services.dsl.llm_dsl_bridge import LLMDSLBridgeService
from core.services.user_entry.user_entry_processing_service import (
    UserEntryProcessingService,
)
from core.utils.result_simplified import Result
from tests.helpers.seed_uids import seed_user_uid

if TYPE_CHECKING:
    from core.models.user_entry.user_entry import UserEntry
    from core.services.user_service import UserService


class _GraphTasksStub:
    """Create-capable stand-in that writes real ``:Entity:Task`` nodes."""

    def __init__(self, driver: Any) -> None:
        self.driver = driver
        self.created_uids: list[str] = []

    async def create_task(self, request: Any, user_uid: str) -> Result[Any]:
        uid = f"task.extract-it-{uuid4().hex[:8]}"
        async with self.driver.session() as session:
            await session.run(
                """
                CREATE (t:Entity:Task {uid: $uid, title: $title,
                        entity_type: 'task', user_uid: $user_uid,
                        created_at: datetime(), updated_at: datetime()})
                """,
                uid=uid,
                title=request.title,
                user_uid=user_uid,
            )
        self.created_uids.append(uid)
        return Result.ok(SimpleNamespace(uid=uid, title=request.title))


class _GraphHabitsStub:
    """Create-capable stand-in that writes real ``:Entity:Habit`` nodes."""

    def __init__(self, driver: Any) -> None:
        self.driver = driver
        self.created_uids: list[str] = []

    async def create_habit(self, request: Any, user_uid: str) -> Result[Any]:
        uid = f"habit.extract-it-{uuid4().hex[:8]}"
        async with self.driver.session() as session:
            await session.run(
                """
                CREATE (h:Entity:Habit {uid: $uid, title: $title,
                        entity_type: 'habit', user_uid: $user_uid,
                        created_at: datetime(), updated_at: datetime()})
                """,
                uid=uid,
                title=request.title,
                user_uid=user_uid,
            )
        self.created_uids.append(uid)
        return Result.ok(SimpleNamespace(uid=uid, title=request.title))


class _RewordingBridgeStub:
    """Bridge double reproducing the G8 signature: same semantic activity,
    differently-worded DSL line (→ different Guard-2 hash) on every call."""

    def __init__(self) -> None:
        self.calls = 0

    async def transform_with_context(
        self,
        text: str,
        user_uid: str | None = None,
        *,
        reference_date: date | None = None,
        active_goals: list[dict[str, str]] | None = None,
    ) -> Result[Any]:
        self.calls += 1
        return Result.ok(
            SimpleNamespace(activity_lines=[f"Meditate @context(habit) @priority({self.calls})"])
        )


class _FixedChatPort:
    """Chat port double: the model answers with the same text on every call,
    and keeps every prompt it was sent."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.prompts: list[str] = []

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        system_prompt: str | None = None,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 500,
    ) -> Result[LLMCompletion]:
        self.prompts.extend(str(message["content"]) for message in messages)
        return Result.ok(LLMCompletion(text=self.text, model="fixed"))


async def _seed_ku(driver: Any, uid: str) -> str:
    async with driver.session() as session:
        await session.run(
            """
            MERGE (k:Entity:Ku {uid: $uid}) ON CREATE SET k.updated_at = datetime()
            ON CREATE SET k.title = $uid, k.entity_type = 'ku',
                          k.created_at = datetime()
            """,
            uid=uid,
        )
    return uid


async def _create_entry(user_entry_service: Any, user_uid: str, content: str) -> UserEntry:
    request = UserEntryCreateRequest(
        title="Extraction source",
        content=content,
        pipeline=Pipeline.EXTRACT_ACTIVITIES,
    )
    result = await user_entry_service.create_entry(request=request, user_uid=user_uid)
    assert result.is_ok, f"entry create failed: {result.error}"
    entry, _share = result.value
    return entry


async def _register_owner(user_service: UserService, tag: str, zone: str | None = None) -> str:
    """An entry owner as the register door writes one: a bridge run reads the
    owner's zone, so the owner must load as a User (a bare seeded node does not)."""
    created = await user_service.create_user(f"extract_{tag}_{uuid4().hex[:6]}")
    assert created.is_ok, created
    user_uid = created.value.uid
    if zone is not None:
        chosen = await user_service.update_preferences(user_uid, {"timezone": zone})
        assert chosen.is_ok, chosen
    return user_uid


@pytest.mark.integration
class TestExtractActivitiesPipeline:
    @pytest.mark.asyncio
    async def test_full_run_writes_entities_provenance_and_knowledge_edges(
        self, neo4j_driver, user_entry_service, seed_user
    ):
        user_uid = await seed_user(seed_user_uid(f"extract_{uuid4().hex[:6]}"))
        ku_uid = await _seed_ku(neo4j_driver, f"ku.it.extract-{uuid4().hex[:6]}")

        content = (
            "Morning notes.\n\n"
            "- [ ] Call the bank @context(task) @priority(1)\n"
            f"- [ ] Practice decorators @context(task) @ku({ku_uid})\n"
            "- [ ] New concept @context(ku)\n"
        )
        entry = await _create_entry(user_entry_service, user_uid, content)

        tasks_stub = _GraphTasksStub(neo4j_driver)
        dispatcher = UserEntryProcessingService(
            entry_service=user_entry_service,
            activity_extractor=ActivityExtractorService(tasks_service=tasks_stub),
        )

        result = await dispatcher.process(entry)
        assert result.is_ok, f"process failed: {result.error}"
        updated = result.value

        # --- run summary persisted -------------------------------------------
        summary = (updated.metadata or {}).get("activity_extraction")
        assert isinstance(summary, dict), f"summary missing/unparsed: {summary!r}"
        assert summary["status"] == "completed"
        assert summary["tasks_created"] == 2
        # The @context(ku) line creates nothing and says where curriculum is made.
        assert summary["kus_found"] == 1
        assert [e for e in summary["creation_errors"] if e.startswith("KU ")] == [
            "KU 'New concept...': curriculum is authored in the content vault, not from an entry"
        ]
        async with neo4j_driver.session() as session:
            record = await (
                await session.run(
                    "MATCH (k:Ku) WHERE k.title = 'New concept' "
                    "OR (k)-[:EXTRACTED_FROM]->(:UserEntry {uid: $uid}) RETURN count(k) AS n",
                    uid=entry.uid,
                )
            ).single()
        assert record is not None and record["n"] == 0

        # --- EXTRACTED_FROM provenance edges ----------------------------------
        async with neo4j_driver.session() as session:
            res = await session.run(
                """
                MATCH (t:Task)-[r:EXTRACTED_FROM]->(e:UserEntry {uid: $uid})
                RETURN t.uid AS task_uid, r.source_line_hash AS line_hash,
                       r.extracted_at AS extracted_at
                """,
                uid=entry.uid,
            )
            rows = await res.data()
        assert len(rows) == 2
        assert {row["task_uid"] for row in rows} == set(tasks_stub.created_uids)
        for row in rows:
            assert len(row["line_hash"]) == 64
            assert row["extracted_at"] is not None

        # --- APPLIES_KNOWLEDGE edge for the @ku() reference --------------------
        async with neo4j_driver.session() as session:
            res = await session.run(
                """
                MATCH (e:UserEntry {uid: $uid})-[:APPLIES_KNOWLEDGE]->(k:Ku)
                RETURN k.uid AS ku_uid
                """,
                uid=entry.uid,
            )
            ku_rows = await res.data()
        assert [row["ku_uid"] for row in ku_rows] == [ku_uid]

    @pytest.mark.asyncio
    async def test_link_ku_reference_writes_the_knowledge_edge(
        self, neo4j_driver, user_entry_service, seed_user
    ):
        """``@link(ku:<uid>)`` names a stored uid, so the reference resolves:
        the entry gets its APPLIES_KNOWLEDGE edge and the run reports no
        link error — with no ``@ku()`` on the line."""
        user_uid = await seed_user(seed_user_uid(f"link_{uuid4().hex[:6]}"))
        ku_uid = await _seed_ku(neo4j_driver, f"ku.it.link-{uuid4().hex[:6]}")
        content = f"- [ ] Practice decorators @context(task) @link(ku:{ku_uid})\n"
        entry = await _create_entry(user_entry_service, user_uid, content)

        dispatcher = UserEntryProcessingService(
            entry_service=user_entry_service,
            activity_extractor=ActivityExtractorService(
                tasks_service=_GraphTasksStub(neo4j_driver)
            ),
        )
        result = await dispatcher.process(entry)
        assert result.is_ok, f"process failed: {result.error}"
        summary = (result.value.metadata or {}).get("activity_extraction")
        assert isinstance(summary, dict), f"summary missing/unparsed: {summary!r}"
        assert summary.get("link_errors", []) == [], summary.get("link_errors")

        async with neo4j_driver.session() as session:
            res = await session.run(
                """
                MATCH (e:UserEntry {uid: $uid})-[:APPLIES_KNOWLEDGE]->(k:Ku)
                RETURN k.uid AS ku_uid
                """,
                uid=entry.uid,
            )
            ku_rows = await res.data()
        assert [row["ku_uid"] for row in ku_rows] == [ku_uid], (
            "the @link(ku:…) reference must resolve to the stored uid and write the edge"
        )

    @pytest.mark.asyncio
    @pytest.mark.outside_uid_grammar(
        "seeds a Ku at the retired generated spelling to prove @ku() refuses it"
    )
    async def test_a_ku_reference_in_another_spelling_links_nothing_and_says_so(
        self, neo4j_driver, user_entry_service, seed_user
    ):
        """A Ku uid has one spelling, ``ku.{ns}.{slug}`` (ADR-013): ``@ku(ku_…)``
        names no Ku even when a node with that exact uid is in the graph, so the
        entry gains no APPLIES_KNOWLEDGE edge and the run reports the dropped
        reference. The authored reference on the next line still links."""
        user_uid = await seed_user(seed_user_uid(f"kuform_{uuid4().hex[:6]}"))
        token = uuid4().hex[:6]
        generated = await _seed_ku(neo4j_driver, f"ku_generated_{token}")
        authored = await _seed_ku(neo4j_driver, f"ku.it.authored-{token}")
        content = (
            f"- [ ] Old spelling @context(task) @ku({generated})\n"
            f"- [ ] Authored spelling @context(task) @ku({authored})\n"
        )
        entry = await _create_entry(user_entry_service, user_uid, content)

        dispatcher = UserEntryProcessingService(
            entry_service=user_entry_service,
            activity_extractor=ActivityExtractorService(
                tasks_service=_GraphTasksStub(neo4j_driver)
            ),
        )
        result = await dispatcher.process(entry)
        assert result.is_ok, f"process failed: {result.error}"
        summary = (result.value.metadata or {}).get("activity_extraction")
        assert isinstance(summary, dict), f"summary missing/unparsed: {summary!r}"
        assert summary["tasks_created"] == 2
        assert summary["tag_warnings"] == [
            f"'Old spelling': @ku({generated}) is not a knowledge unit uid — "
            "reference dropped (a Ku uid is spelled ku.<namespace>.<slug>)"
        ]

        async with neo4j_driver.session() as session:
            res = await session.run(
                """
                MATCH (e:UserEntry {uid: $uid})-[:APPLIES_KNOWLEDGE]->(k:Ku)
                RETURN k.uid AS ku_uid
                """,
                uid=entry.uid,
            )
            ku_rows = await res.data()
        assert [row["ku_uid"] for row in ku_rows] == [authored]

    @pytest.mark.asyncio
    async def test_a_bridge_ku_links_nothing_while_the_users_ku_links(
        self, neo4j_driver, user_entry_service, user_service
    ):
        """The model has no source for a Ku uid, so a ``@ku()`` on a bridge line
        is dropped before the parser: the line still creates its task, and only
        the reference the user typed reaches APPLIES_KNOWLEDGE."""
        user_uid = await _register_owner(user_service, "bridgeku")
        token = uuid4().hex[:6]
        users_ku = await _seed_ku(neo4j_driver, f"ku.it.users-{token}")
        models_ku = await _seed_ku(neo4j_driver, f"ku.it.models-{token}")
        content = (
            "I want to get better at pandas.\n\n"
            f"- [ ] Practice decorators @context(task) @ku({users_ku})\n"
        )
        entry = await _create_entry(user_entry_service, user_uid, content)

        tasks_stub = _GraphTasksStub(neo4j_driver)
        bridge = LLMDSLBridgeService(
            chat_port=_FixedChatPort(
                f"- @context(task) Work through dataframes @ku({models_ku}) @priority(2)"
            )
        )
        dispatcher = UserEntryProcessingService(
            entry_service=user_entry_service,
            activity_extractor=ActivityExtractorService(tasks_service=tasks_stub),
            dsl_bridge=bridge,
            user_service=user_service,
        )
        result = await dispatcher.process(entry)
        assert result.is_ok, f"process failed: {result.error}"
        summary = (result.value.metadata or {}).get("activity_extraction")
        assert isinstance(summary, dict), f"summary missing/unparsed: {summary!r}"
        assert summary["tasks_created"] == 2, "the bridge line must still create its task"

        async with neo4j_driver.session() as session:
            res = await session.run(
                """
                MATCH (e:UserEntry {uid: $uid})-[:APPLIES_KNOWLEDGE]->(k:Ku)
                RETURN k.uid AS ku_uid
                """,
                uid=entry.uid,
            )
            ku_rows = await res.data()
        assert [row["ku_uid"] for row in ku_rows] == [users_ku]

    @pytest.mark.asyncio
    async def test_a_bridge_resolves_dates_against_the_owners_local_today(
        self, neo4j_driver, user_entry_service, user_service
    ):
        """The bridge is told the day the owner is living, in the owner's chosen
        zone: at 12:00 UTC on 2026-10-16 an owner in Kiritimati (UTC+14) is on
        the 17th, so that is the day "tomorrow" resolves against."""
        user_uid = await _register_owner(user_service, "zone", zone="Pacific/Kiritimati")
        entry = await _create_entry(user_entry_service, user_uid, "Call the bank tomorrow.\n")

        port = _FixedChatPort("- @context(task) Call the bank @when(2026-10-18)")
        dispatcher = UserEntryProcessingService(
            entry_service=user_entry_service,
            activity_extractor=ActivityExtractorService(
                tasks_service=_GraphTasksStub(neo4j_driver)
            ),
            dsl_bridge=LLMDSLBridgeService(chat_port=port),
            user_service=user_service,
        )
        with time_machine.travel(datetime(2026, 10, 16, 12, 0, tzinfo=UTC), tick=False):
            result = await dispatcher.process(entry)

        assert result.is_ok, f"process failed: {result.error}"
        assert len(port.prompts) == 1, "the bridge was not asked"
        reference = port.prompts[0].split("## REFERENCE DATE", 1)[1].split("##", 1)[0]
        assert reference.strip() == "2026-10-17 (Saturday)"

    @pytest.mark.asyncio
    async def test_reprocess_is_noop_and_force_is_duplicate_free(
        self, neo4j_driver, user_entry_service, seed_user
    ):
        user_uid = await seed_user(seed_user_uid(f"extract_{uuid4().hex[:6]}"))
        content = "- [ ] One task @context(task)\n"
        entry = await _create_entry(user_entry_service, user_uid, content)

        tasks_stub = _GraphTasksStub(neo4j_driver)
        dispatcher = UserEntryProcessingService(
            entry_service=user_entry_service,
            activity_extractor=ActivityExtractorService(tasks_service=tasks_stub),
        )

        first = await dispatcher.process(entry)
        assert first.is_ok
        assert len(tasks_stub.created_uids) == 1
        completed_entry = first.value

        # Guard 1: re-process without force → no-op, nothing new created.
        second = await dispatcher.process(completed_entry)
        assert second.is_ok
        assert second.value is completed_entry
        assert len(tasks_stub.created_uids) == 1

        # Guard 2: force re-run → runs again but line-hash dedup skips the line.
        third = await dispatcher.process(completed_entry, force=True)
        assert third.is_ok
        assert len(tasks_stub.created_uids) == 1, "force re-run duplicated entities"
        summary = (third.value.metadata or {}).get("activity_extraction")
        assert isinstance(summary, dict)
        assert summary["lines_skipped_existing"] == 1

        async with neo4j_driver.session() as session:
            res = await session.run(
                """
                MATCH (:Task)-[r:EXTRACTED_FROM]->(e:UserEntry {uid: $uid})
                RETURN count(r) AS edges
                """,
                uid=entry.uid,
            )
            record = await res.single()
        assert record["edges"] == 1

    @pytest.mark.asyncio
    async def test_rewording_bridge_reruns_merge_instead_of_duplicating(
        self, neo4j_driver, user_entry_service, user_service
    ):
        """Guard 3 (R3): twice over one entry, node count stays stable.

        The bridge stub rewords its generated line on every run (different
        Guard-2 hash, same semantic title) — exactly the live G8 signature
        that created "meditate" x3 from one entry.
        """
        user_uid = await _register_owner(user_service, "reword")
        entry = await _create_entry(
            user_entry_service, user_uid, "I want to build a meditation practice.\n"
        )

        habits_stub = _GraphHabitsStub(neo4j_driver)
        bridge_stub = _RewordingBridgeStub()
        dispatcher = UserEntryProcessingService(
            entry_service=user_entry_service,
            activity_extractor=ActivityExtractorService(habits_service=habits_stub),
            dsl_bridge=bridge_stub,
            user_service=user_service,
        )

        first = await dispatcher.process(entry)
        assert first.is_ok, f"first run failed: {first.error}"
        assert len(habits_stub.created_uids) == 1

        # Re-sync: the bridge rewords the line → Guard 2 misses, Guard 3 merges.
        second = await dispatcher.process(first.value, force=True)
        assert second.is_ok, f"second run failed: {second.error}"
        assert bridge_stub.calls == 2, "bridge did not run twice"
        assert len(habits_stub.created_uids) == 1, "re-sync duplicated the habit"

        summary = (second.value.metadata or {}).get("activity_extraction")
        assert isinstance(summary, dict)
        assert summary["habits_created"] == 0
        assert summary["lines_merged_existing"] == 1

        async with neo4j_driver.session() as session:
            res = await session.run(
                """
                MATCH (h:Habit)-[r:EXTRACTED_FROM]->(e:UserEntry {uid: $uid})
                RETURN count(h) AS habits, count(r) AS edges
                """,
                uid=entry.uid,
            )
            record = await res.single()
        assert record["habits"] == 1, "graph grew a duplicate habit"
        assert record["edges"] == 1, "provenance edge duplicated instead of merged"
