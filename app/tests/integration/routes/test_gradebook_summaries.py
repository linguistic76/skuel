"""The GradeBook summary read — one line per exchange, one query (arc 2 C1+C2).

Pins the ``get_student_exchange_summaries`` contract:

- One summary row per root exercise the student has turn-ins against, keyed
  by the turn-in snapshot (``turn_in_exercise_uid`` — every turn-in carries
  it, a resubmit against a revision included). A deleted exercise keeps its
  line: ``exercise_removed`` and the snapshot title (Submit & Share arc R12);
  a live exercise's current title outranks a stale snapshot.
- Latest-entry pick is by ``created_at`` — a later resubmit (no edge revision)
  outranks an earlier numbered direct turn-in.
- Status derivation: ``revision_requested`` on the latest entry wins even
  when that entry has a report; otherwise report-on-latest-entry →
  feedback_received; otherwise waiting.
- Received feedback is identified by its outcome: a report with no
  ``assessment_outcome`` (a journal reflection) never counts anywhere, and
  the ``visibility`` property decides nothing (ADR-088).
- Another student's entries/reports on the SAME exercise never leak.
- ``other_feedback`` carries received reports outside any exchange (report on
  an entry with no snapshot, or on no entry at all), newest first — never a
  report on a turn-in whose exercise was deleted (R13).
- Lines come back newest-activity-first (entry vs report stamps, naive=UTC).

Run against a real Neo4j: entry ``created_at`` is seeded as ISO STRINGS (the
mapper's storage form) while report stamps are native datetimes — the exact
mixed-type emission the query's ``toString()`` boundary exists for.
"""

from __future__ import annotations

import pytest

from core.models.enums.pipeline import ExchangeStatus
from core.services.report.report_relationship_service import ReportRelationshipService
from tests.helpers.production_backends import build_production_backends
from tests.helpers.seed_uids import seed_user_uid

STUDENT = seed_user_uid("sum_student")
OTHER = seed_user_uid("sum_other")
TEACHER = seed_user_uid("sum_teacher")  # wrote the revision

EX_A = "ex.sum-a"  # one waiting turn-in
EX_B = "ex.sum-b"  # feedback received (+ excluded outcome-less reflection)
EX_C = "ex.sum-c"  # revision requested (report exists but revision wins)
EX_D = "ex.sum-d"  # resubmit via revised edge only → waiting again
EX_GONE = "ex.sum-gone"  # deleted exercise: snapshot only, no node
EX_E = "ex.sum-e"  # post-feedback revision, already shared → no nudge
EX_F = "ex.sum-f"  # the stamp trap: the prior's report is NEWER than the latest entry


@pytest.fixture
def service(neo4j_driver) -> ReportRelationshipService:
    """Real service over a real user_entry backend."""
    return ReportRelationshipService(
        backend=build_production_backends(neo4j_driver)["user_entry_backend"]
    )


@pytest.fixture
async def seeded(clean_neo4j, neo4j_driver) -> None:
    """Four exchanges for STUDENT + non-lineage reports + a parallel student.

    Entry ``created_at`` values are ISO strings (mapper storage form);
    report/revision stamps are native datetimes at fixed instants so the
    newest-activity ordering is deterministic: C (05:30Z) > A (04:00) >
    D (03:00) > B (02:00Z) > GONE (07-31 01:00Z). Every turn-in carries the
    snapshot the writer stamps; B's snapshot title is deliberately stale
    (the live title wins while the node exists); GONE has no Exercise node
    at all — the exchange whose exercise was deleted.
    """
    async with neo4j_driver.session() as session:
        await session.run(
            """
            MERGE (s:User {uid: $student}) ON CREATE SET s.title = $student
            MERGE (o:User {uid: $other}) ON CREATE SET o.title = $other
            CREATE (exa:Entity:Exercise {uid: $ex_a, entity_type: 'exercise',
                title: 'Alpha', status: 'active', created_at: datetime(), updated_at: datetime()})
            CREATE (exb:Entity:Exercise {uid: $ex_b, entity_type: 'exercise',
                title: 'Bravo', status: 'active', created_at: datetime(), updated_at: datetime()})
            CREATE (exc:Entity:Exercise {uid: $ex_c, entity_type: 'exercise',
                title: 'Charlie', status: 'active', created_at: datetime(), updated_at: datetime()})
            CREATE (exd:Entity:Exercise {uid: $ex_d, entity_type: 'exercise',
                title: 'Delta', status: 'active', created_at: datetime(), updated_at: datetime()})

            // A: one waiting turn-in
            CREATE (a1:Entity:UserEntry {uid: 'ue.sum-a1', entity_type: 'user_entry',
                title: 'A turn-in', status: 'submitted',
                turn_in_exercise_uid: $ex_a, turn_in_exercise_title: 'Alpha',
                created_at: '2026-08-01T04:00:00.000000', user_uid: s.uid, updated_at: datetime()})
            MERGE (s)-[:OWNS]->(a1)
            MERGE (a1)-[:FULFILLS_EXERCISE {revision: 1}]->(exa)

            // B: feedback received; the outcome-less reflection must count nowhere.
            // The feedback carries visibility 'private' and the reflection 'public':
            // the OUTCOME decides, the property never does (ADR-088).
            CREATE (b1:Entity:UserEntry {uid: 'ue.sum-b1', entity_type: 'user_entry',
                title: 'B turn-in', status: 'completed',
                turn_in_exercise_uid: $ex_b, turn_in_exercise_title: 'Bravo (as submitted)',
                created_at: '2026-08-01T01:00:00.000000', user_uid: s.uid, updated_at: datetime()})
            CREATE (rb:Entity:EntryReport {uid: 'er.sum-rb', entity_type: 'entry_report',
                title: 'B feedback', status: 'completed', visibility: 'private',
                processor_type: 'human', assessment_outcome: 'approved',
                created_at: datetime('2026-08-01T02:00:00Z'), user_uid: s.uid, updated_at: datetime()})
            CREATE (rbp:Entity:EntryReport {uid: 'er.sum-rbp', entity_type: 'entry_report',
                title: 'B private reflection', status: 'completed', visibility: 'public',
                processor_type: 'llm',
                created_at: datetime('2026-08-01T02:30:00Z'), user_uid: s.uid, updated_at: datetime()})
            MERGE (s)-[:OWNS]->(b1)
            MERGE (s)-[:OWNS]->(rb)
            MERGE (s)-[:OWNS]->(rbp)
            MERGE (b1)-[:FULFILLS_EXERCISE {revision: 1}]->(exb)
            MERGE (rb)-[:REPORT_FOR]->(b1)
            MERGE (rbp)-[:REPORT_FOR]->(b1)

            // C: revision requested on the latest entry — wins over its report
            CREATE (c1:Entity:UserEntry {uid: 'ue.sum-c1', entity_type: 'user_entry',
                title: 'C turn-in', status: 'revision_requested',
                turn_in_exercise_uid: $ex_c, turn_in_exercise_title: 'Charlie',
                created_at: '2026-08-01T05:00:00.000000', user_uid: s.uid, updated_at: datetime()})
            CREATE (rc:Entity:EntryReport {uid: 'er.sum-rc', entity_type: 'entry_report',
                title: 'C revision request', status: 'completed', visibility: 'private',
                processor_type: 'human', assessment_outcome: 'needs_revision',
                created_at: datetime('2026-08-01T05:30:00Z'), user_uid: s.uid, updated_at: datetime()})
            MERGE (s)-[:OWNS]->(c1)
            MERGE (s)-[:OWNS]->(rc)
            MERGE (c1)-[:FULFILLS_EXERCISE {revision: 1}]->(exc)
            MERGE (rc)-[:REPORT_FOR]->(c1)

            // D: resubmit via the revised edge ONLY — waiting again
            CREATE (d1:Entity:UserEntry {uid: 'ue.sum-d1', entity_type: 'user_entry',
                title: 'D turn-in', status: 'revision_requested', user_uid: $student,
                turn_in_exercise_uid: $ex_d, turn_in_exercise_title: 'Delta',
                created_at: '2026-08-01T00:00:00.000000', updated_at: datetime()})
            CREATE (rd:Entity:EntryReport {uid: 'er.sum-rd', entity_type: 'entry_report',
                title: 'D revision request', status: 'completed', visibility: 'private',
                processor_type: 'human', assessment_outcome: 'needs_revision',
                created_at: datetime('2026-08-01T00:30:00Z'), user_uid: s.uid, updated_at: datetime()})
            CREATE (red:Entity:RevisedExercise {uid: 're.sum-red',
                entity_type: 'revised_exercise', title: 'D try again', status: 'active',
                revision_number: 2, created_at: datetime('2026-08-01T00:45:00Z'),
                user_uid: $teacher, updated_at: datetime()})
            CREATE (d2:Entity:UserEntry {uid: 'ue.sum-d2', entity_type: 'user_entry',
                title: 'D resubmit', status: 'submitted', user_uid: $student,
                turn_in_exercise_uid: $ex_d, turn_in_exercise_title: 'Delta',
                created_at: '2026-08-01T03:00:00.000000', updated_at: datetime()})
            MERGE (s)-[:OWNS]->(d1)
            MERGE (s)-[:OWNS]->(rd)
            MERGE (s)-[:OWNS]->(d2)
            MERGE (d1)-[:FULFILLS_EXERCISE {revision: 1}]->(exd)
            MERGE (rd)-[:REPORT_FOR]->(d1)
            MERGE (red)-[:RESPONDS_TO_REPORT]->(rd)
            MERGE (red)-[:REVISES_EXERCISE]->(exd)
            MERGE (d2)-[:FULFILLS_REVISED_EXERCISE]->(red)

            // GONE: the exercise was deleted — snapshot only, no Exercise node,
            // no edge. The exchange survives: one line, the report counted
            // there and NOT in other_feedback (R12, R13).
            CREATE (g1:Entity:UserEntry {uid: 'ue.sum-g1', entity_type: 'user_entry',
                title: 'Gone turn-in', status: 'completed',
                turn_in_exercise_uid: $ex_gone, turn_in_exercise_title: 'Golf',
                created_at: '2026-07-31T00:00:00.000000', user_uid: s.uid, updated_at: datetime()})
            CREATE (rg:Entity:EntryReport {uid: 'er.sum-rg', entity_type: 'entry_report',
                title: 'Gone feedback', status: 'completed', visibility: 'private',
                processor_type: 'human', assessment_outcome: 'approved',
                created_at: datetime('2026-07-31T01:00:00Z'), user_uid: s.uid, updated_at: datetime()})
            MERGE (s)-[:OWNS]->(g1)
            MERGE (s)-[:OWNS]->(rg)
            MERGE (rg)-[:REPORT_FOR]->(g1)

            // Received feedback OUTSIDE any exchange
            CREATE (pe:Entity:UserEntry {uid: 'ue.sum-plain', entity_type: 'user_entry',
                title: 'Plain journal entry', status: 'completed',
                created_at: '2026-07-30T10:00:00.000000', user_uid: s.uid, updated_at: datetime()})
            CREATE (rp:Entity:EntryReport {uid: 'er.sum-plain', entity_type: 'entry_report',
                title: 'Journal response', status: 'completed', visibility: 'private',
                processor_type: 'human', assessment_outcome: 'approved',
                created_at: datetime('2026-07-30T12:00:00Z'), user_uid: s.uid, updated_at: datetime()})
            CREATE (rpp:Entity:EntryReport {uid: 'er.sum-plain-priv',
                entity_type: 'entry_report', title: 'Private journal note',
                status: 'completed', visibility: 'private', processor_type: 'llm',
                created_at: datetime('2026-07-30T13:00:00Z'), user_uid: s.uid, updated_at: datetime()})
            CREATE (rfree:Entity:EntryReport {uid: 'er.sum-free', entity_type: 'entry_report',
                title: 'Detached report', status: 'completed', visibility: 'private',
                processor_type: 'llm', assessment_outcome: 'ai_evaluated',
                created_at: datetime('2026-07-31T12:00:00Z'), user_uid: s.uid, updated_at: datetime()})
            MERGE (s)-[:OWNS]->(pe)
            MERGE (s)-[:OWNS]->(rp)
            MERGE (s)-[:OWNS]->(rpp)
            MERGE (s)-[:OWNS]->(rfree)
            MERGE (rp)-[:REPORT_FOR]->(pe)
            MERGE (rpp)-[:REPORT_FOR]->(pe)

            // E: a post-feedback revision that is ALREADY shared (a group link)
            CREATE (exe:Entity:Exercise {uid: $ex_e, entity_type: 'exercise',
                title: 'Echo', status: 'active', created_at: datetime(), updated_at: datetime()})
            CREATE (ge:Group {uid: 'group.sum-e', name: 'Echo class', is_active: true})
            CREATE (e1:Entity:UserEntry {uid: 'ue.sum-e1', entity_type: 'user_entry',
                title: 'E turn-in', status: 'revision_requested', user_uid: $student,
                turn_in_exercise_uid: $ex_e, turn_in_exercise_title: 'Echo',
                created_at: '2026-07-29T00:00:00.000000', updated_at: datetime()})
            CREATE (re1:Entity:EntryReport {uid: 'er.sum-re', entity_type: 'entry_report',
                title: 'E revision request', status: 'completed', visibility: 'private',
                processor_type: 'human', assessment_outcome: 'needs_revision',
                created_at: datetime('2026-07-29T01:00:00Z'), user_uid: s.uid, updated_at: datetime()})
            CREATE (e2:Entity:UserEntry {uid: 'ue.sum-e2', entity_type: 'user_entry',
                title: 'E resubmit', status: 'submitted', user_uid: $student,
                turn_in_exercise_uid: $ex_e, turn_in_exercise_title: 'Echo',
                created_at: '2026-07-29T02:00:00.000000', updated_at: datetime()})
            MERGE (s)-[:OWNS]->(e1) MERGE (s)-[:OWNS]->(re1) MERGE (s)-[:OWNS]->(e2)
            MERGE (e1)-[:FULFILLS_EXERCISE {revision: 1}]->(exe)
            MERGE (e2)-[:FULFILLS_EXERCISE {revision: 2}]->(exe)
            MERGE (re1)-[:REPORT_FOR]->(e1)
            MERGE (e2)-[:SHARED_WITH_GROUP {shared_at: datetime()}]->(ge)

            // F: the trap — the prior's report is dated AFTER the latest entry
            CREATE (exf:Entity:Exercise {uid: $ex_f, entity_type: 'exercise',
                title: 'Foxtrot', status: 'active', created_at: datetime(), updated_at: datetime()})
            CREATE (f1:Entity:UserEntry {uid: 'ue.sum-f1', entity_type: 'user_entry',
                title: 'F turn-in', status: 'completed', user_uid: $student,
                turn_in_exercise_uid: $ex_f, turn_in_exercise_title: 'Foxtrot',
                created_at: '2026-07-28T00:00:00.000000', updated_at: datetime()})
            CREATE (f2:Entity:UserEntry {uid: 'ue.sum-f2', entity_type: 'user_entry',
                title: 'F second', status: 'submitted', user_uid: $student,
                turn_in_exercise_uid: $ex_f, turn_in_exercise_title: 'Foxtrot',
                created_at: '2026-07-28T01:00:00.000000', updated_at: datetime()})
            CREATE (rf:Entity:EntryReport {uid: 'er.sum-rf', entity_type: 'entry_report',
                title: 'F late report', status: 'completed', visibility: 'private',
                processor_type: 'human', assessment_outcome: 'approved',
                created_at: datetime('2026-07-28T02:00:00Z'), user_uid: s.uid, updated_at: datetime()})
            MERGE (s)-[:OWNS]->(f1) MERGE (s)-[:OWNS]->(f2) MERGE (s)-[:OWNS]->(rf)
            MERGE (f1)-[:FULFILLS_EXERCISE {revision: 1}]->(exf)
            MERGE (f2)-[:FULFILLS_EXERCISE {revision: 2}]->(exf)
            MERGE (rf)-[:REPORT_FOR]->(f1)

            // Parallel student on the same exercise — must never leak
            CREATE (o1:Entity:UserEntry {uid: 'ue.sum-o1', entity_type: 'user_entry',
                title: 'Other turn-in', status: 'completed',
                turn_in_exercise_uid: $ex_a, turn_in_exercise_title: 'Alpha',
                created_at: '2026-08-01T06:00:00.000000', user_uid: o.uid, updated_at: datetime()})
            CREATE (ro:Entity:EntryReport {uid: 'er.sum-ro', entity_type: 'entry_report',
                title: 'Other feedback', status: 'completed', visibility: 'private',
                processor_type: 'human', assessment_outcome: 'approved',
                created_at: datetime('2026-08-01T06:30:00Z'), user_uid: o.uid, updated_at: datetime()})
            MERGE (o)-[:OWNS]->(o1)
            MERGE (o)-[:OWNS]->(ro)
            MERGE (o1)-[:FULFILLS_EXERCISE {revision: 1}]->(exa)
            MERGE (ro)-[:REPORT_FOR]->(o1)
            """,
            student=STUDENT,
            teacher=TEACHER,
            other=OTHER,
            ex_a=EX_A,
            ex_b=EX_B,
            ex_c=EX_C,
            ex_d=EX_D,
            ex_gone=EX_GONE,
            ex_e=EX_E,
            ex_f=EX_F,
        )


class TestExchangeSummaries:
    async def test_one_line_per_exercise_newest_activity_first(self, service, seeded) -> None:
        result = await service.get_student_exchange_summaries(STUDENT)
        assert result.is_ok, f"summary read failed: {result}"
        rows = result.value["exercises"]
        assert [r["exercise_uid"] for r in rows] == [
            EX_C,
            EX_A,
            EX_D,
            EX_B,
            EX_GONE,
            EX_E,
            EX_F,
        ], "lines must order by latest activity (entry vs report stamps, naive=UTC)"
        assert all(not r["exercise_removed"] for r in rows if r["exercise_uid"] != EX_GONE)

    async def test_deleted_exercise_keeps_its_line_from_the_snapshot(self, service, seeded) -> None:
        """R12: the exchange key is the snapshot, so a deleted exercise's
        exchange stays a line — flagged, titled from the snapshot, its
        report counted here (never in Other feedback)."""
        summaries = (await service.get_student_exchange_summaries(STUDENT)).value
        gone = next(r for r in summaries["exercises"] if r["exercise_uid"] == EX_GONE)
        assert gone["exercise_removed"] is True
        assert gone["exercise_title"] == "Golf"
        assert gone["exchange_status"] == ExchangeStatus.FEEDBACK_RECEIVED.value
        assert gone["latest_report_uid"] == "er.sum-rg"
        assert "er.sum-rg" not in {r["uid"] for r in summaries["other_feedback"]}

    async def test_live_title_outranks_a_stale_snapshot(self, service, seeded) -> None:
        rows = (await service.get_student_exchange_summaries(STUDENT)).value["exercises"]
        b = next(r for r in rows if r["exercise_uid"] == EX_B)
        assert b["exercise_title"] == "Bravo"
        assert b["exercise_removed"] is False

    async def test_status_derivation_covers_all_three_states(self, service, seeded) -> None:
        rows = (await service.get_student_exchange_summaries(STUDENT)).value["exercises"]
        by_ex = {r["exercise_uid"]: r for r in rows}
        assert by_ex[EX_A]["exchange_status"] == ExchangeStatus.WAITING.value
        assert by_ex[EX_B]["exchange_status"] == ExchangeStatus.FEEDBACK_RECEIVED.value
        assert by_ex[EX_C]["exchange_status"] == ExchangeStatus.REVISION_REQUESTED.value, (
            "revision_requested wins even though the latest entry has a report"
        )
        assert by_ex[EX_D]["exchange_status"] == ExchangeStatus.WAITING.value, (
            "a resubmit with no report is waiting again"
        )

    async def test_resubmit_via_revised_edge_is_the_latest_entry(self, service, seeded) -> None:
        """created_at picks the resubmit over the numbered direct turn-in."""
        rows = (await service.get_student_exchange_summaries(STUDENT)).value["exercises"]
        d = next(r for r in rows if r["exercise_uid"] == EX_D)
        assert d["latest_entry_uid"] == "ue.sum-d2"
        assert d["entry_count"] == 2
        assert d["report_count"] == 1
        assert d["latest_report_uid"] is None, (
            "the report sits on the superseded entry, not the latest one"
        )

    async def test_the_nudge_facts_ride_on_the_latest_entry(self, service, seeded) -> None:
        """PR 6c (R2): ``latest_entry_revised_after_feedback`` is derived on the
        latest entry through the one review-standing subquery — its prior's
        report older than it (string entry stamp against native report
        stamp) — and ``latest_entry_shared`` whether it carries a share link.
        D: revised, unshared → the nudge. E: revised but shared → no nudge.
        F: the report on the prior is NEWER than the latest entry → not a
        revision. C: a single reviewed entry is not a revision."""
        rows = (await service.get_student_exchange_summaries(STUDENT)).value["exercises"]
        by_ex = {r["exercise_uid"]: r for r in rows}
        assert by_ex[EX_D]["latest_entry_revised_after_feedback"] is True
        assert by_ex[EX_D]["latest_entry_shared"] is False
        assert by_ex[EX_E]["latest_entry_revised_after_feedback"] is True
        assert by_ex[EX_E]["latest_entry_shared"] is True
        assert by_ex[EX_F]["latest_entry_revised_after_feedback"] is False
        assert by_ex[EX_F]["latest_entry_shared"] is False
        assert all(
            by_ex[ex]["latest_entry_revised_after_feedback"] is False
            for ex in (EX_A, EX_B, EX_C, EX_GONE)
        )

    async def test_outcome_less_reports_count_nowhere(self, service, seeded) -> None:
        """The outcome is the discriminator: a 'private' report with an outcome counts,
        a 'shared' report without one does not."""
        rows = (await service.get_student_exchange_summaries(STUDENT)).value["exercises"]
        b = next(r for r in rows if r["exercise_uid"] == EX_B)
        assert b["report_count"] == 1
        assert b["latest_report_uid"] == "er.sum-rb"
        assert b["latest_report_source"] == "human"

    async def test_other_students_work_never_leaks(self, service, seeded) -> None:
        rows = (await service.get_student_exchange_summaries(STUDENT)).value["exercises"]
        a = next(r for r in rows if r["exercise_uid"] == EX_A)
        assert a["entry_count"] == 1
        assert a["report_count"] == 0
        assert a["latest_entry_uid"] == "ue.sum-a1"

    async def test_other_feedback_carries_non_lineage_reports_only(self, service, seeded) -> None:
        other = (await service.get_student_exchange_summaries(STUDENT)).value["other_feedback"]
        assert [r["uid"] for r in other] == ["er.sum-free", "er.sum-plain"], (
            "newest first; exchange reports and outcome-less reports excluded"
        )

    async def test_empty_student_gets_empty_lists_not_an_error(self, service, seeded) -> None:
        result = await service.get_student_exchange_summaries(OTHER)
        assert result.is_ok
        # OTHER has an exchange of their own (their entry on EX_A) but no
        # non-lineage feedback.
        assert [r["exercise_uid"] for r in result.value["exercises"]] == [EX_A]
        assert result.value["other_feedback"] == []
        nobody = await service.get_student_exchange_summaries(seed_user_uid("sum_ghost"))
        assert nobody.is_ok
        assert nobody.value["exercises"] == []
        assert nobody.value["other_feedback"] == []
