"""Declaration-only ``Any`` class attributes in ``core/services/``.

A class-body annotation with no value declares an attribute other code assigns: the host
a mixin is composed into, the constructor of a dataclass. Declared ``Any``, no read of the
attribute is checked. The census reads the syntax tree of every module under
``core/services/`` for that shape, ``x: Any`` and ``x: Any | None``, and holds it to the
sites ``STILL_ANY`` names: the facade mixins, the dataclass fields and the relationship
service's mixins. The domain analytics mixins inherit ``BaseAnalyticsService[Ops, Model]``;
neither they nor the shared ``_CoreIntelligenceMixin`` declares ``Any``.

A site leaves ``STILL_ANY`` when it is typed; a new site is a failure.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[3]
CORE_SERVICES = APP / "core" / "services"

STILL_ANY = frozenset(
    {
        "core/services/activity_domain_config.py::ActivityDomainConfig.relationship_config",
        "core/services/activity_domain_config.py::CommonSubServices.event_handler",
        "core/services/activity_domain_config.py::CommonSubServices.knowledge_intelligence",
        "core/services/activity_domain_config.py::CommonSubServices.learning",
        "core/services/choices/_option_management_mixin.py::_OptionManagementMixin.core",
        "core/services/choices/choices_types.py::ChoiceImpactAnalysis.choice",
        "core/services/choices/choices_types.py::DecisionIntelligence.choice",
        "core/services/curriculum_domain_config.py::CurriculumCommonSubServices.core",
        "core/services/curriculum_domain_config.py::CurriculumCommonSubServices.search",
        "core/services/events/_orchestration_mixin.py::_OrchestrationMixin.event_bus",
        "core/services/events/_orchestration_mixin.py::_OrchestrationMixin.get_event",
        "core/services/events/_orchestration_mixin.py::_OrchestrationMixin.logger",
        "core/services/events/_orchestration_mixin.py::_OrchestrationMixin.relationships",
        "core/services/events/_scheduling_mixin.py::_SchedulingMixin.get_event",
        "core/services/events/_scheduling_mixin.py::_SchedulingMixin.logger",
        "core/services/events/_scheduling_mixin.py::_SchedulingMixin.search",
        "core/services/goals/_orchestration_mixin.py::_OrchestrationMixin.logger",
        "core/services/goals/_orchestration_mixin.py::_OrchestrationMixin.relationships",
        "core/services/habits/_completion_mixin.py::_CompletionMixin.completions",
        "core/services/habits/_completion_mixin.py::_CompletionMixin.core",
        "core/services/habits/_completion_mixin.py::_CompletionMixin.logger",
        "core/services/habits/_enrichment_mixin.py::_EnrichmentMixin.intelligence",
        "core/services/habits/_enrichment_mixin.py::_EnrichmentMixin.relationships",
        "core/services/habits/_orchestration_mixin.py::_OrchestrationMixin.core",
        "core/services/habits/_orchestration_mixin.py::_OrchestrationMixin.logger",
        "core/services/habits/_orchestration_mixin.py::_OrchestrationMixin.relationships",
        "core/services/principles/_embodiment_mixin.py::_EmbodimentMixin.logger",
        "core/services/principles/_embodiment_mixin.py::_EmbodimentMixin.relationships",
        "core/services/principles/_enrichment_mixin.py::_EnrichmentMixin.alignment",
        "core/services/principles/_enrichment_mixin.py::_EnrichmentMixin.core",
        "core/services/principles/_enrichment_mixin.py::_EnrichmentMixin.intelligence",
        "core/services/principles/_enrichment_mixin.py::_EnrichmentMixin.logger",
        "core/services/principles/_enrichment_mixin.py::_EnrichmentMixin.search",
        "core/services/principles/_gravity_mixin.py::_GravityMixin.logger",
        "core/services/principles/_gravity_mixin.py::_GravityMixin.relationships",
        "core/services/relationships/_batch_operations_mixin.py::BatchOperationsMixin.logger",
        "core/services/relationships/_intelligence_mixin.py::IntelligenceMixin._domain",
        "core/services/relationships/_intelligence_mixin.py::IntelligenceMixin.graph_intel",
        "core/services/relationships/_intelligence_mixin.py::IntelligenceMixin.logger",
        "core/services/relationships/_intelligence_mixin.py::IntelligenceMixin.semantic_helper",
        "core/services/relationships/_ordered_relationships_mixin.py::OrderedRelationshipsMixin.logger",
        "core/services/tasks/_orchestration_mixin.py::_OrchestrationMixin.get_task",
        "core/services/tasks/_orchestration_mixin.py::_OrchestrationMixin.relationships",
        "core/services/user_stats_types.py::ProfileHubData.context",
        "core/services/user_stats_types.py::ProfileHubData.user",
    }
)


def _is_any(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "Any") or (
        isinstance(node, ast.Attribute) and node.attr == "Any"
    )


def _declares_any(annotation: ast.expr) -> bool:
    """``Any``, or ``Any`` joined with ``None``, in either order."""
    if _is_any(annotation):
        return True
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        sides = (annotation.left, annotation.right)
        return any(_is_any(side) for side in sides) and any(
            isinstance(side, ast.Constant) and side.value is None for side in sides
        )
    return False


def declaration_only_any(source: str, path: str) -> set[str]:
    """``path::Class.attribute`` for each class-body declaration of ``Any`` with no value."""
    sites: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ClassDef):
            continue
        for statement in node.body:
            if (
                isinstance(statement, ast.AnnAssign)
                and statement.value is None
                and isinstance(statement.target, ast.Name)
                and _declares_any(statement.annotation)
            ):
                sites.add(f"{path}::{node.name}.{statement.target.id}")
    return sites


def census(root: Path = CORE_SERVICES) -> set[str]:
    sites: set[str] = set()
    for module in sorted(root.rglob("*.py")):
        sites |= declaration_only_any(module.read_text(), module.relative_to(APP).as_posix())
    return sites


def problems(found: set[str], allowed: frozenset[str]) -> list[str]:
    """A site the census finds that is not named, and a named site it no longer finds."""
    return [f"declares Any, not named in STILL_ANY: {site}" for site in sorted(found - allowed)] + [
        f"named in STILL_ANY, no longer declares Any (delete the entry): {site}"
        for site in sorted(allowed - found)
    ]


def test_core_services_declares_any_only_at_the_named_sites() -> None:
    assert problems(census(), STILL_ANY) == []


# ---------------------------------------------------------------------------
# Controls: each shape the census reads and each it leaves alone
# ---------------------------------------------------------------------------

_DECLARATIONS = """
import typing
from typing import Any

class Host:
    plain: Any
    qualified: typing.Any
    optional: Any | None
    reversed_optional: None | Any
"""

_NOT_DECLARATIONS = """
from typing import Any

module_level: Any

class Host:
    with_value: Any = None
    typed: int
    nested: list[Any]
    wider: Any | int

    def method(self) -> None:
        local: Any
"""


def test_control_each_declaration_shape_is_found() -> None:
    assert declaration_only_any(_DECLARATIONS, "control.py") == {
        "control.py::Host.plain",
        "control.py::Host.qualified",
        "control.py::Host.optional",
        "control.py::Host.reversed_optional",
    }


def test_control_other_annotations_are_not_declarations_of_any() -> None:
    assert declaration_only_any(_NOT_DECLARATIONS, "control.py") == set()


def test_control_a_new_site_and_a_stale_entry_both_fail() -> None:
    found = {"core/services/a.py::Host.kept", "core/services/a.py::Host.added"}
    allowed = frozenset({"core/services/a.py::Host.kept", "core/services/a.py::Host.typed"})
    assert problems(found, allowed) == [
        "declares Any, not named in STILL_ANY: core/services/a.py::Host.added",
        "named in STILL_ANY, no longer declares Any (delete the entry): "
        "core/services/a.py::Host.typed",
    ]
