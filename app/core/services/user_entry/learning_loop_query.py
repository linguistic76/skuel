"""
UserEntry Learning Loop Query Service — ADR-054
===============================================

Read-only queries that traverse the four-phase learning loop graph:

    Exercise → UserEntry → EntryReport → RevisedExercise

PathStep is the curriculum anchor, linked via ``(PathStep)-[:HAS_EXERCISE]->(Exercise)``: the
step page lists the learner's turn-ins on the exercises the step lists, wherever each was
handed in from.

The backing Cypher (in ``UserEntryBackend``) is label-agnostic and works
against ``:Entity`` regardless of subtype; post-ADR-054 the matched rows are
``:UserEntry`` nodes.
"""

from core.constants import QueryLimit
from core.models.enums.learning_enums import AssessmentOutcome
from core.models.type_hints import Neo4jProperties, UserUID
from core.ports.query_types import PathStepSubmissionReport, PathStepSubmissionRow
from core.ports.user_entry_protocols import UserEntryOperations
from core.utils.decorators import with_error_handling
from core.utils.logging import get_logger
from core.utils.neo4j_props import coerce_int
from core.utils.result_simplified import Result

logger = get_logger("skuel.services.user_entry.learning_loop_query")


class LearningLoopQueryService:
    """Read-side queries for the four-phase learning loop."""

    def __init__(
        self,
        user_entry_backend: UserEntryOperations,
    ) -> None:
        self.backend = user_entry_backend
        self.logger = logger

    @with_error_handling("get_submissions_for_path_step")
    async def get_submissions_for_path_step(
        self,
        user_uid: UserUID,
        ps_uid: str,
        per_exercise: int = QueryLimit.SMALL,
        limit: int = QueryLimit.COMPREHENSIVE,
    ) -> Result[list[PathStepSubmissionRow]]:
        """The learner's turn-ins on the step's current exercises, one row per turn-in.

        At most ``per_exercise`` per exercise (its newest), ``limit`` in all, newest first;
        each row carries its reports and says whether it is its exercise's newest turn-in.
        Backend: ``UserEntryBackend.get_entries_for_path_step``.
        """
        result = await self.backend.get_entries_for_path_step(
            user_uid=user_uid,
            ps_uid=ps_uid,
            per_exercise=per_exercise,
            limit=limit,
        )
        if result.is_error:
            return Result.fail(result)
        return Result.ok([_to_submission_row(record) for record in result.value or []])


def _opt_str(value: object) -> str | None:
    return str(value) if value is not None else None


def _to_report(value: object) -> PathStepSubmissionReport:
    if not isinstance(value, dict):
        raise TypeError(f"a report row must be a map, got {type(value).__name__}")
    outcome = value.get("outcome")
    return PathStepSubmissionReport(
        uid=str(value["uid"]),
        outcome=AssessmentOutcome(str(outcome)) if outcome is not None else None,
    )


def _to_submission_row(record: Neo4jProperties) -> PathStepSubmissionRow:
    reports = record.get("reports") or []
    if not isinstance(reports, list):
        raise TypeError(f"reports must be a list, got {type(reports).__name__}")
    return PathStepSubmissionRow(
        uid=str(record["uid"]),
        title=_opt_str(record.get("title")),
        status=_opt_str(record.get("status")),
        created_at=_opt_str(record.get("created_at")),
        revision=coerce_int(record["revision"]) if record.get("revision") is not None else None,
        exercise_uid=str(record["exercise_uid"]),
        exercise_title=_opt_str(record.get("exercise_title")),
        reports=[_to_report(report) for report in reports],
        revision_uid=_opt_str(record.get("revision_uid")),
        is_newest=record.get("is_newest") is True,
        exercise_turn_ins=coerce_int(record.get("exercise_turn_ins")),
    )
