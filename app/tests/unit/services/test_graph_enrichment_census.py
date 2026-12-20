"""Exactly two configs carry faceted-search enrichment patterns, and the search reads the config.

``graph_aware_faceted_search`` reads each pattern's one-hop neighbours into every
record's ``neighbours``. The neighbours have no ownership or publication wall
(``docs/roadmap/activity-links-registered-residuals.md`` § 7), so which configs carry
patterns is a decision: Exercise and RevisedExercise, with exactly the patterns pinned
here. A third config carrying any — written in a ``DomainConfig``, a factory, or a
``replace`` — fails this census until it is decided.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from core.models.ku.ku import Ku
from core.models.search_request import SearchRequest
from core.ports.query_types import FacetedRecord
from core.services.base_service import BaseService
from core.services.choices.choices_search_service import ChoicesSearchService
from core.services.events.events_search_service import EventsSearchService
from core.services.exercises.exercise_service import ExerciseService
from core.services.goals.goals_search_service import GoalsSearchService
from core.services.habits.habits_search_service import HabitsSearchService
from core.services.ku.ku_search_service import KuSearchService
from core.services.lp.lp_search_service import LpSearchService
from core.services.principles.principles_search_service import PrinciplesSearchService
from core.services.ps.ps_search_service import PsSearchService
from core.services.revised_exercises.revised_exercise_service import RevisedExerciseService
from core.services.tasks.tasks_search_service import TasksSearchService
from core.services.user_entry.user_entry_service import UserEntryService
from core.utils.result_simplified import Result

APP = Path(__file__).resolve().parents[3]
CORE = APP / "core"

#: The calls that build a config.
CONFIG_BUILDERS = frozenset(
    {"DomainConfig", "create_activity_domain_config", "create_curriculum_domain_config", "replace"}
)

EXERCISE_PATTERNS = (
    ("REQUIRES_KNOWLEDGE", "Entity", "required_knowledge"),
    ("FULFILLS_EXERCISE", "Entity", "submissions", "incoming"),
)
REVISED_EXERCISE_PATTERNS = (
    ("RESPONDS_TO_REPORT", "Entity", "responds_to_feedback"),
    ("REVISES_EXERCISE", "Entity", "revises_exercise"),
    ("FULFILLS_EXERCISE|FULFILLS_REVISED_EXERCISE", "Entity", "submissions", "incoming"),
)

#: The search service each of SearchRouter's graph-aware domains resolves to.
# boundary: twelve services, twelve backend protocols and models
GRAPH_AWARE_SERVICES: tuple[type[BaseService[Any, Any]], ...] = (
    TasksSearchService,
    GoalsSearchService,
    HabitsSearchService,
    EventsSearchService,
    ChoicesSearchService,
    PrinciplesSearchService,
    KuSearchService,
    PsSearchService,
    LpSearchService,
    ExerciseService,
    RevisedExerciseService,
    UserEntryService,
)


def pattern_writers(source: str, path: str) -> set[str]:
    """``path::Class`` (or ``path::<module>``) for each config build that names patterns."""
    found: set[str] = set()

    def visit(node: ast.AST, owner: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                visit(child, child.name)
                continue
            if isinstance(child, ast.Call):
                func = child.func
                name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
                if name in CONFIG_BUILDERS and any(
                    keyword.arg == "graph_enrichment_patterns" for keyword in child.keywords
                ):
                    found.add(f"{path}::{owner}")
            visit(child, owner)

    visit(ast.parse(source), "<module>")
    return found


def census(root: Path = CORE) -> set[str]:
    found: set[str] = set()
    for module in sorted(root.rglob("*.py")):
        found |= pattern_writers(module.read_text(), module.relative_to(APP).as_posix())
    return found


def test_exactly_exercise_and_revised_exercise_write_patterns() -> None:
    assert sorted(census()) == [
        "core/services/exercises/exercise_service.py::ExerciseService",
        "core/services/revised_exercises/revised_exercise_service.py::RevisedExerciseService",
    ]


@pytest.mark.parametrize("service", GRAPH_AWARE_SERVICES, ids=lambda cls: cls.__name__)
def test_each_graph_aware_config_carries_its_decided_patterns(
    service: type[BaseService[Any, Any]],
) -> None:
    expected = {
        ExerciseService: EXERCISE_PATTERNS,
        RevisedExerciseService: REVISED_EXERCISE_PATTERNS,
    }.get(service, ())

    config = service._get_config_cls()
    assert config is not None
    assert config.graph_enrichment_patterns == expected


class _RecordingBackend:
    def __init__(self) -> None:
        self.patterns: tuple[tuple[str, ...], ...] | None = None

    def __bool__(self) -> bool:
        return True

    # boundary: stands in for faceted_search_raw's keyword surface
    async def faceted_search_raw(
        self, *_args: Any, **kwargs: Any
    ) -> Result[list[FacetedRecord[Ku]]]:
        """One row, holding a neighbour list under each pattern's name, as the backend reads."""
        self.patterns = kwargs["graph_enrichment_patterns"]
        return Result.ok(
            [
                FacetedRecord(
                    entity=Ku(uid="ku.census.row", title="Row"),
                    neighbours={pattern[2]: () for pattern in self.patterns or ()},
                    row_facts=None,
                )
            ]
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("service", GRAPH_AWARE_SERVICES, ids=lambda cls: cls.__name__)
async def test_the_faceted_search_passes_the_configs_patterns(
    service: type[BaseService[Any, Any]],
) -> None:
    backend = _RecordingBackend()
    instance = service.__new__(service)
    BaseService.__init__(instance, backend)
    config = service._get_config_cls()
    assert config is not None
    patterns = config.graph_enrichment_patterns

    result = await instance.graph_aware_faceted_search(
        SearchRequest(query_text="x"), "user_00000000000000aa"
    )

    assert backend.patterns is patterns
    (hit,) = result.value
    assert set(hit.graph_context) == {pattern[2] for pattern in patterns}


# ---------------------------------------------------------------------------
# Control
# ---------------------------------------------------------------------------


def test_the_census_sees_every_builder_and_ignores_other_calls() -> None:
    source = """
class A:
    _config = DomainConfig(model_class=Y, graph_enrichment_patterns=(p,))

class B:
    _config = create_curriculum_domain_config(Y, graph_enrichment_patterns=(p,))

C = dataclasses.replace(base, graph_enrichment_patterns=(p,))

class D:
    async def search(self):
        await self.backend.faceted_search_raw(graph_enrichment_patterns=self.patterns)
"""
    assert pattern_writers(source, "x.py") == {"x.py::A", "x.py::B", "x.py::<module>"}
