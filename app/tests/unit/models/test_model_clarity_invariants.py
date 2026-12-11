"""Invariants the model layer is held to: DTO equality, Subsystem mapping, LLMDefaults, Entity registration, FieldStorage roles, kw_only and visibility defaults."""

from __future__ import annotations

import ast
import dataclasses
import html
import importlib
import importlib.util
import inspect
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

import pytest
from fasthtml.common import to_xml

from adapters.external.llm.dsl_bridge_factory import create_llm_dsl_bridge
from adapters.persistence.neo4j.neo4j_mapper import to_neo4j_node, to_neo4j_patch
from core.config.unified_config import AskesisConfig
from core.constants import LLMDefaults
from core.models import entity_types
from core.models.curriculum import Curriculum
from core.models.entity import Entity
from core.models.entity_dto import EntityDTO
from core.models.enums import Domain, EntityType, NeoLabel, Subsystem, entity_enums
from core.models.enums.metadata_enums import Visibility
from core.models.event.event import Event
from core.models.exercises.exercise import Exercise
from core.models.exercises.exercise_dto import ExerciseDTO
from core.models.exercises.revised_exercise import RevisedExercise
from core.models.exercises.revised_exercise_dto import RevisedExerciseDTO
from core.models.field_storage import (
    FieldStorage,
    field_storage,
    fields_with_storage,
    non_stored_fields,
)
from core.models.goal.goal_dto import GoalDTO
from core.models.habit.habit import Habit
from core.models.report.activity_report import ActivityReport
from core.models.report.entry_report import EntryReport
from core.models.task.task import Task
from core.models.task.task_dto import TaskDTO
from core.models.type_hints import EntityUID, UserUID
from core.models.user_owned_dto import UserOwnedDTO
from core.models.user_owned_entity import UserOwnedEntity
from core.ports.output_generator_protocols import OutputInstruction
from core.services import chat as chat_pkg
from core.services.chat import model_selection
from core.services.knowledge_grounding_service import GroundingConfig
from core.services.llm_service import LLMConfig
from core.services.prereq_suggestion_service import PrereqSuggestionConfig
from ui.alpine import js_literal
from ui.askesis.chat import render_askesis_shell

APP_ROOT = Path(__file__).resolve().parents[3]


def _model_module_names(models_root: Path, import_root: Path) -> list[str]:
    """The dotted name of every module and package under ``models_root``.

    Read from the files, so a directory that holds no ``__init__.py`` is walked like
    any other. An ``__init__.py`` is named as its package, so a package that holds
    nothing else is imported too.
    """
    names: set[str] = set()
    for path in models_root.rglob("*.py"):
        parts = path.relative_to(import_root).with_suffix("").parts
        names.add(".".join(parts[:-1] if path.name == "__init__.py" else parts))
    return sorted(names)


def _import_every_model_module() -> None:
    """Import all of ``core/models``, so ``__subclasses__()`` is a census of it."""
    for name in _model_module_names(APP_ROOT / "core/models", APP_ROOT):
        importlib.import_module(name)


def test_model_module_names_cover_every_directory_shape(tmp_path: Path) -> None:
    """The census reaches a namespace directory and a package that is only its initializer."""
    models = tmp_path / "pkg" / "models"
    for relative in (
        "top.py",
        "only_init/__init__.py",
        "regular/__init__.py",
        "regular/leaf.py",
        "bare/module.py",
        "bare/deeper/module.py",
    ):
        file = models / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("")

    assert _model_module_names(models, tmp_path) == [
        "pkg.models.bare.deeper.module",
        "pkg.models.bare.module",
        "pkg.models.only_init",
        "pkg.models.regular",
        "pkg.models.regular.leaf",
        "pkg.models.top",
    ]

    # The real tree has the namespace shape: ``core/models/graph`` holds no initializer.
    real = _model_module_names(APP_ROOT / "core/models", APP_ROOT)
    assert not (APP_ROOT / "core/models/graph/__init__.py").exists()
    assert any(name.startswith("core.models.graph.") for name in real)


def _model_subclasses_declared_in(
    source: str, module_name: str, model_classes: frozenset[type]
) -> list[str]:
    """Names of the classes in ``source`` that have a model class among their bases.

    A base is followed through the module's own imports to the object it names, so a
    class that only shares a model's name (``asyncio.Task``) is not one, and a model
    imported under another name is. A name bound through a module that is not loaded
    resolves to nothing.
    """
    tree = ast.parse(source)
    package = module_name.rpartition(".")[0]
    bound: dict[str, object] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            origin = node.module or ""
            if node.level:
                origin = importlib.util.resolve_name("." * node.level + origin, package)
            origin_module = sys.modules.get(origin)
            for alias in node.names:
                target = getattr(origin_module, alias.name, None)
                if target is None:
                    target = sys.modules.get(f"{origin}.{alias.name}")
                if target is not None:
                    bound[alias.asname or alias.name] = target
        elif isinstance(node, ast.Import):
            for alias in node.names:
                # ``import a.b`` binds ``a``; ``import a.b as c`` binds ``c`` to ``a.b``.
                name = alias.name if alias.asname else alias.name.partition(".")[0]
                if name in sys.modules:
                    bound[alias.asname or name] = sys.modules[name]

    def named_by(expr: ast.expr) -> object:
        if isinstance(expr, ast.Name):
            return bound.get(expr.id)
        if isinstance(expr, ast.Attribute):
            return getattr(named_by(expr.value), expr.attr, None)
        if isinstance(expr, ast.Subscript):
            return named_by(expr.value)
        return None

    declared: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            bases = [named_by(base) for base in node.bases]
            if any(isinstance(base, type) and base in model_classes for base in bases):
                declared.append(node.name)
    return declared


def test_model_subclass_scan_follows_imports_not_spellings() -> None:
    """A base counts as a model by the object its import names, never by its name."""
    importlib.import_module("asyncio")
    models = frozenset({Entity, Task})

    def scan(source: str, module_name: str = "core.services.sample") -> list[str]:
        return _model_subclasses_declared_in(source, module_name, models)

    assert scan("import asyncio\n\nclass Worker(asyncio.Task):\n    pass\n") == []
    assert scan("from asyncio import Task\n\nclass Worker(Task):\n    pass\n") == []
    assert scan("class Task:\n    pass\n\nclass Worker(Task):\n    pass\n") == []
    assert scan(
        "from core.models.entity import Entity as Base\n\nclass Stray(Base):\n    pass\n"
    ) == ["Stray"]
    assert scan(
        "import core.models.task.task as task_module\n\nclass Stray(task_module.Task):\n    pass\n"
    ) == ["Stray"]
    assert scan("import core.models.entity\n\nclass Stray(core.models.entity.Entity): ...\n") == [
        "Stray"
    ]
    assert scan(
        "from .entity import Entity\n\nclass Stray(Entity):\n    pass\n", "core.models.sample"
    ) == ["Stray"]


def test_entity_and_dto_classes_are_defined_only_under_core_models() -> None:
    """The model censuses import ``core/models``; no model class is declared anywhere else.

    Read statically from every other production module, so a module nothing imports
    is read too: a class there with a model class among its bases would be a model
    the import walk never loads.
    """
    _import_every_model_module()
    model_classes = frozenset(
        cls
        for root in (Entity, EntityDTO)
        for cls in (root, *_all_subclasses(root))
        if cls.__module__.startswith("core.models")
    )
    strays: list[str] = []
    for tree_name in ("core", "adapters", "ui", "services_bootstrap"):
        for path in sorted((APP_ROOT / tree_name).rglob("*.py")):
            if path.is_relative_to(APP_ROOT / "core/models"):
                continue
            source = path.read_text()
            if "class " not in source:
                continue
            parts = path.relative_to(APP_ROOT).with_suffix("").parts
            module_name = ".".join(parts[:-1] if path.name == "__init__.py" else parts)
            strays.extend(
                f"{path.relative_to(APP_ROOT)}: {name}"
                for name in _model_subclasses_declared_in(source, module_name, model_classes)
            )
    assert strays == [], f"model classes declared outside core/models: {strays}"


def _all_subclasses[T](cls: type[T]) -> list[type[T]]:
    found: list[type[T]] = []
    for sub in cls.__subclasses__():
        found.append(sub)
        found.extend(_all_subclasses(sub))
    return found


def test_all_entity_dto_subclasses_inherit_base_equality() -> None:
    """Every EntityDTO descendant inherits ``EntityDTO.__eq__`` and declares no ``__hash__``.

    A bare ``@dataclass`` on a subclass writes a field-wise ``__eq__`` (and
    ``__hash__ = None``) into the class, so it is reported here too.
    """
    _import_every_model_module()

    subclasses = _all_subclasses(EntityDTO)
    # The walk is a census only if it reached a DTO for every EntityType.
    covered = {
        f.default
        for cls in subclasses
        for f in dataclasses.fields(cls)
        if f.name == "entity_type" and isinstance(f.default, EntityType)
    }
    assert covered == set(EntityType)

    redeclared = [
        f"{cls.__name__}.{name}"
        for cls in subclasses
        for name in ("__eq__", "__hash__")
        if name in cls.__dict__
    ]
    assert redeclared == [], f"EntityDTO subclasses re-declared equality: {redeclared}"
    assert all(cls.__eq__ is EntityDTO.__eq__ for cls in subclasses)


def test_entity_dto_equality_is_uid_based_and_exact_type() -> None:
    """DTO equality compares by UID within the same DTO class symmetrically."""
    task_a = TaskDTO(uid="task_1", title="First")
    task_a_copy = TaskDTO(uid="task_1", title="Renamed")
    task_b = TaskDTO(uid="task_2", title="First")
    goal_same_uid = GoalDTO(uid="task_1", title="First")
    base_same_uid = EntityDTO(uid="task_1", entity_type=EntityType.TASK)
    owned_a = UserOwnedDTO(uid="uo_1", entity_type=EntityType.TASK)
    owned_a_copy = UserOwnedDTO(uid="uo_1", entity_type=EntityType.TASK, title="Other")

    assert task_a == task_a_copy
    assert task_a != task_b
    assert task_a != goal_same_uid
    assert goal_same_uid != task_a
    assert task_a != base_same_uid
    assert base_same_uid != task_a
    assert owned_a == owned_a_copy


def test_every_entity_type_maps_to_a_subsystem() -> None:
    """``EntityType.subsystems()`` is the Member EntityTypes column of SEVEN_SUBSYSTEMS.md.

    The doc's table is the specification: each row's members are the types whose
    ``subsystems()`` hold that row's subsystem, and a type's primary ``subsystem()``
    is the first row that lists it.
    """
    doc = (APP_ROOT / "docs/architecture/SEVEN_SUBSYSTEMS.md").read_text()
    rows = re.findall(r"^\| (\d) \| \*\*([^*|]+)\*\* \|[^|]*\|([^|]*)\|$", doc, flags=re.MULTILINE)
    assert [int(number) for number, _, _ in rows] == list(range(1, len(Subsystem) + 1))

    type_by_class_name = {
        cls.__name__: entity_type for entity_type, cls in entity_types.ENTITY_TYPE_CLASS_MAP.items()
    }
    documented: dict[Subsystem, set[EntityType]] = {}
    for subsystem, (_, row_name, members) in zip(Subsystem, rows, strict=True):
        assert subsystem.value.replace("_", " ") in row_name.lower()
        documented[subsystem] = {
            type_by_class_name[name]
            for name in re.findall(r"`(\w+)`", members)
            if name in type_by_class_name
        }

    assert set().union(*documented.values()) == set(EntityType)
    for subsystem, members in documented.items():
        assert {t for t in EntityType if subsystem in t.subsystems()} == members, subsystem

    for entity_type in EntityType:
        first_row = next(s for s in Subsystem if entity_type in documented[s])
        assert entity_type.subsystem() is first_row
        assert entity_type.subsystem() in entity_type.subsystems()


def test_removed_dead_vocabulary_stays_absent() -> None:
    """Deleted dead aliases and enum members do not reappear."""
    for dead_alias in ("SubmissionEntity", "JournalEntity", "KuEntity"):
        assert dead_alias not in entity_types.__dict__
    assert "is_journal" not in EntityType.__dict__
    assert "JOURNALS" not in Domain.__members__
    assert "REPORT_PROJECT" not in NeoLabel.__members__


def test_domain_and_service_defaults_use_llm_defaults() -> None:
    """Models and configs default to centralized LLMDefaults constants."""
    assert Exercise(uid="ex.test.one", title="Ex").model == LLMDefaults.EXERCISE_MODEL
    assert ExerciseDTO(uid="ex.test.one").model == LLMDefaults.EXERCISE_MODEL
    assert (
        RevisedExercise(uid="re_1", title="Rev", user_uid="user_t").model
        == LLMDefaults.EXERCISE_MODEL
    )
    assert RevisedExerciseDTO(uid="re_1").model == LLMDefaults.EXERCISE_MODEL
    assert OutputInstruction(prompt_text="x").model == LLMDefaults.LIGHTWEIGHT_MODEL
    assert LLMConfig().model_name == LLMDefaults.LIGHTWEIGHT_MODEL
    assert GroundingConfig().judge_model == LLMDefaults.LIGHTWEIGHT_MODEL
    assert PrereqSuggestionConfig().judge_model == LLMDefaults.LIGHTWEIGHT_MODEL
    assert AskesisConfig().llm_model == LLMDefaults.CHAT_MODEL
    assert (
        inspect.signature(create_llm_dsl_bridge).parameters["model"].default
        == LLMDefaults.LIGHTWEIGHT_MODEL
    )
    shell_html = html.unescape(to_xml(render_askesis_shell()))
    assert f"|| {js_literal(LLMDefaults.CHAT_MODEL)}" in shell_html
    assert f"selectedModel = {js_literal(LLMDefaults.CHAT_MODEL)};" in shell_html


# Where a default model id may be spelled out: the constants, the provider routing
# table, the picker catalog, and a provider adapter's own no-model fallback.
_MODEL_ID_HOMES = frozenset(
    {
        "core/constants.py",
        "core/services/llm_caller.py",
        "core/services/chat/model_selection.py",
        "adapters/external/llm/anthropic_adapter.py",
    }
)


def test_default_model_ids_are_spelled_only_in_their_homes() -> None:
    """No string literal outside ``_MODEL_ID_HOMES`` equals an ``LLMDefaults`` value."""
    default_ids = {value for name, value in vars(LLMDefaults).items() if name.isupper()}

    spelled_in: dict[str, list[int]] = {}
    for tree_name in ("core", "adapters", "ui", "services_bootstrap"):
        for path in sorted((APP_ROOT / tree_name).rglob("*.py")):
            source = path.read_text()
            if not any(model_id in source for model_id in default_ids):
                continue
            lines = [
                node.lineno
                for node in ast.walk(ast.parse(source))
                if isinstance(node, ast.Constant) and node.value in default_ids
            ]
            if lines:
                spelled_in[path.relative_to(APP_ROOT).as_posix()] = lines

    strays = {rel: lines for rel, lines in spelled_in.items() if rel not in _MODEL_ID_HOMES}
    assert strays == {}, f"reference LLMDefaults instead of a raw model id: {strays}"
    assert set(spelled_in) == _MODEL_ID_HOMES, "a listed home spells no default model id"


def test_leaf_entities_register_via_init_subclass_with_derived_defaults_and_guard() -> None:
    """Every leaf Entity registers once via __init_subclass__, derives its default, and rejects mismatches."""
    registry = entity_types.ENTITY_TYPE_CLASS_MAP
    assert set(registry) == set(EntityType)

    with pytest.raises(TypeError):
        registry[EntityType.TASK] = Entity  # type: ignore[index]

    custom_post_init_classes = {"Exercise", "FormTemplate", "Ku", "PathStep"}
    for entity_type, model_cls in registry.items():
        assert model_cls.ENTITY_TYPE is entity_type

        field_default = next(
            f.default for f in dataclasses.fields(model_cls) if f.name == "entity_type"
        )
        assert field_default is entity_type

        kwargs: dict[str, object] = {
            "uid": EntityUID(f"{entity_type.value}_test"),
            "title": "Test",
        }
        if issubclass(model_cls, UserOwnedEntity):
            kwargs["user_uid"] = UserUID("user_test")

        instance = model_cls(**kwargs)  # type: ignore[arg-type]
        assert instance.entity_type is entity_type

        wrong_type = EntityType.KU if entity_type is not EntityType.KU else EntityType.TASK
        with pytest.raises(ValueError, match="entity_type"):
            model_cls(entity_type=wrong_type, **kwargs)  # type: ignore[arg-type]

        if model_cls.__name__ in custom_post_init_classes:
            assert "__post_init__" in model_cls.__dict__
        else:
            assert "__post_init__" not in model_cls.__dict__, (
                f"{model_cls.__name__} should inherit Entity.__post_init__"
            )


def test_entity_registration_guards_and_subclass_inheritance() -> None:
    """Duplicate or invalid entity_type registration fails fast; plain subclasses inherit cleanly."""
    with pytest.raises(TypeError, match="already registered"):

        @dataclass(frozen=True, kw_only=True)
        class DuplicateTask(UserOwnedEntity, entity_type=EntityType.TASK):
            pass

    assert entity_types.ENTITY_TYPE_CLASS_MAP[EntityType.TASK] is Task

    with pytest.raises(TypeError, match="EntityType member"):

        @dataclass(frozen=True, kw_only=True)
        class BadTypeEntity(Entity, entity_type="task"):  # type: ignore[arg-type]
            pass

    # Competing body-level entity_type field (or annotation) is rejected before registration.
    saved_task = Entity._entity_registry.pop(EntityType.TASK)
    try:
        with pytest.raises(TypeError, match="in its class body"):

            @dataclass(frozen=True, kw_only=True)
            class ConflictingBodyValue(UserOwnedEntity, entity_type=EntityType.TASK):
                entity_type: EntityType = field(default=EntityType.KU, kw_only=True)

        assert EntityType.TASK not in Entity._entity_registry

        with pytest.raises(TypeError, match="in its class body"):

            @dataclass(frozen=True, kw_only=True)
            class ConflictingBodyAnnotation(UserOwnedEntity, entity_type=EntityType.TASK):
                entity_type: EntityType

        assert EntityType.TASK not in Entity._entity_registry
    finally:
        Entity._entity_registry[EntityType.TASK] = saved_task

    # A body that declares it with no header keyword is refused all the same, under an
    # intermediate and under a registered leaf.
    with pytest.raises(TypeError, match="in its class body"):

        @dataclass(frozen=True, kw_only=True)
        class BodyOnlyField(UserOwnedEntity):
            entity_type: EntityType = field(default=EntityType.TASK, kw_only=True)

    with pytest.raises(TypeError, match="in its class body"):

        @dataclass(frozen=True, kw_only=True)
        class BodyOnlyAttribute(Task):
            entity_type = EntityType.GOAL

    @dataclass(frozen=True, kw_only=True)
    class SubTask(Task):
        note: str = ""

    assert entity_types.ENTITY_TYPE_CLASS_MAP[EntityType.TASK] is Task
    sub = SubTask(uid=EntityUID("task_sub"), title="Sub", user_uid=UserUID("user_1"))
    assert sub.entity_type is EntityType.TASK
    with pytest.raises(ValueError, match="entity_type"):
        SubTask(
            uid=EntityUID("task_sub"),
            title="Sub",
            user_uid=UserUID("user_1"),
            entity_type=EntityType.KU,
        )


def test_every_entity_subclass_declares_a_type_or_is_a_named_intermediate() -> None:
    """No model escapes the header declaration.

    A subclass that passes no ``entity_type`` raises nothing: it registers nothing and
    its instances take the base's Ku default. The registry cannot name such a class, so
    this reads the subclass tree of every module under ``core/models`` instead.
    """
    _import_every_model_module()

    intermediates: set[type[Entity]] = {UserOwnedEntity, Curriculum}
    assert all(cls.ENTITY_TYPE is None for cls in intermediates)
    registered = set(entity_types.ENTITY_TYPE_CLASS_MAP.values())
    first_party = [cls for cls in _all_subclasses(Entity) if cls.__module__.startswith("core.")]
    undeclared = sorted(
        f"{cls.__module__}.{cls.__qualname__}"
        for cls in first_party
        if cls not in registered and cls not in intermediates
    )
    assert undeclared == [], (
        f"Entity subclasses with no entity_type on their class header: {undeclared}"
    )
    assert set(first_party) == registered | intermediates


def test_entity_type_ownership_derives_from_user_owned_entity_hierarchy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """EntityType.is_user_owned and requires_user_uid derive from UserOwnedEntity and fail closed."""
    assert "_SHARED_TYPES" not in entity_enums.__dict__
    for entity_type, model_cls in entity_types.ENTITY_TYPE_CLASS_MAP.items():
        expected_owned = issubclass(model_cls, UserOwnedEntity)
        assert entity_type.is_user_owned() is expected_owned
        assert entity_type.requires_user_uid() is expected_owned

    # A model's base class is the one declaration of ownership, so it is held to the
    # origin tiers, which are declared apart from it: a user owns what users create
    # and the reports on it, and nothing curated or curricular.
    owned_origins = {entity_enums.ContentOrigin.USER_CREATED, entity_enums.ContentOrigin.REPORT}
    for entity_type in EntityType:
        assert entity_type.is_user_owned() is (entity_type.content_origin() in owned_origins), (
            f"{entity_type.name}: ownership and content origin disagree"
        )

    # Missing registration fails closed instead of downgrading ownership to SHARED.
    incomplete = MappingProxyType(
        {k: v for k, v in entity_types.ENTITY_TYPE_CLASS_MAP.items() if k is not EntityType.TASK}
    )
    monkeypatch.setattr(entity_types, "ENTITY_TYPE_CLASS_MAP", incomplete)
    entity_enums._user_owned_types.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="TASK"):
            EntityType.TASK.is_user_owned()
    finally:
        entity_enums._user_owned_types.cache_clear()


def test_field_storage_roles_live_on_models_and_drive_neo4j_mapper() -> None:
    """Non-stored fields declare FieldStorage on the model, enforced per-class by Neo4j mapper."""
    # Exact role declarations across Task, Event, Habit, EntryReport vs ActivityReport
    assert fields_with_storage(Task, FieldStorage.CREATE_INPUT) == frozenset(
        {"parent_uid", "contributes_to_goal_uids"}
    )
    assert fields_with_storage(Task, FieldStorage.PROJECTION) == frozenset(
        {"contributes_to_goal_uid"}
    )
    assert fields_with_storage(Task, FieldStorage.EDGE_CARRIER) == frozenset(
        {"reinforces_habit_uid"}
    )

    assert fields_with_storage(Event, FieldStorage.CREATE_INPUT) == frozenset(
        {"contributes_to_goal_uids"}
    )
    assert fields_with_storage(Event, FieldStorage.PROJECTION) == frozenset(
        {"contributes_to_goal_uid"}
    )
    assert fields_with_storage(Event, FieldStorage.EDGE_CARRIER) == frozenset(
        {"reinforces_habit_uid"}
    )

    assert fields_with_storage(Habit, FieldStorage.PROJECTION) == frozenset(
        {"success_rate", "supports_goal_uid"}
    )
    assert fields_with_storage(EntryReport, FieldStorage.PROJECTION) == frozenset({"subject_uid"})
    assert non_stored_fields(ActivityReport) == frozenset()

    # Every other Entity class stores all its fields: a declaration anywhere else in
    # the hierarchy is an edit to this census.
    entity_classes: list[type[Entity]] = [
        Entity,
        UserOwnedEntity,
        Curriculum,
        *entity_types.ENTITY_TYPE_CLASS_MAP.values(),
    ]
    assert {cls.__name__ for cls in entity_classes if non_stored_fields(cls)} == {
        "Task",
        "Event",
        "Habit",
        "EntryReport",
    }
    for cls in entity_classes:
        for dc_field in dataclasses.fields(cls):
            role = field_storage(dc_field)
            # A field keeps the role its base declares: a redeclaration without the
            # metadata would store what the base keeps off the node.
            for base in cls.__mro__[1:]:
                inherited = getattr(base, "__dataclass_fields__", {}).get(dc_field.name)
                assert inherited is None or field_storage(inherited) is role, (
                    f"{cls.__name__}.{dc_field.name} is {role}, {base.__name__}'s is "
                    f"{field_storage(inherited)}"
                )
            # No node holds a non-stored field, so a read builds it from its default.
            assert role is FieldStorage.STORED or (
                dc_field.default is not dataclasses.MISSING
                or dc_field.default_factory is not dataclasses.MISSING
            ), f"{cls.__name__}.{dc_field.name} is {role} and has no default"

    # Mapper enforces FieldStorage per class on both whole-model writes and patches
    task = Task(
        uid=EntityUID("task_1"),
        title="T",
        user_uid=UserUID("user_1"),
        parent_uid="task_parent",
        contributes_to_goal_uids=("goal_1",),
        contributes_to_goal_uid="goal_1",
        reinforces_habit_uid="habit_1",
    )
    task_props = to_neo4j_node(task, Task)
    for skipped in non_stored_fields(Task):
        assert skipped not in task_props

    # DTO passed to to_neo4j_node(..., Task) also drops Task's non-stored fields
    task_dto_props = to_neo4j_node(
        TaskDTO(uid="task_1", title="T", user_uid=UserUID("user_1"), parent_uid="task_parent"),
        Task,
    )
    assert "parent_uid" not in task_dto_props

    # Per-class precision: EntryReport.subject_uid skipped, ActivityReport.subject_uid stored
    entry_report = EntryReport(
        uid=EntityUID("er_1"),
        title="Feedback",
        user_uid=UserUID("user_1"),
        subject_uid="ue_1",
    )
    activity_report = ActivityReport(
        uid=EntityUID("ar_1"),
        title="Weekly",
        user_uid=UserUID("user_1"),
        subject_uid="user_1",
    )
    assert "subject_uid" not in to_neo4j_node(entry_report, EntryReport)
    assert to_neo4j_node(activity_report, ActivityReport)["subject_uid"] == "user_1"
    assert to_neo4j_patch({"subject_uid": "ue_1", "title": "Updated"}, EntryReport) == {
        "title": "Updated"
    }
    assert to_neo4j_patch({"subject_uid": "user_1", "title": "Updated"}, ActivityReport) == {
        "subject_uid": "user_1",
        "title": "Updated",
    }

    # Enriched Habit drops both success_rate and supports_goal_uid
    habit = Habit(
        uid=EntityUID("habit_1"),
        title="Meditate",
        user_uid=UserUID("user_1"),
        success_rate=0.9,
        supports_goal_uid="goal_1",
    )
    habit_props = to_neo4j_node(habit, Habit)
    assert "success_rate" not in habit_props
    assert "supports_goal_uid" not in habit_props

    # Invalid storage metadata fails fast
    @dataclass(frozen=True)
    class BadStorageModel:
        x: str = field(default="", metadata={"storage": "derived"})

    with pytest.raises(TypeError, match="FieldStorage"):
        field_storage(dataclasses.fields(BadStorageModel)[0])


def test_all_entity_classes_are_frozen_and_kw_only() -> None:
    """Entity, intermediate bases, and all 25 concrete leaves declare frozen=True, kw_only=True."""
    all_entity_classes: list[type[Entity]] = [
        Entity,
        UserOwnedEntity,
        Curriculum,
        *entity_types.ENTITY_TYPE_CLASS_MAP.values(),
    ]
    for cls in all_entity_classes:
        own_params = vars(cls).get("__dataclass_params__")
        assert own_params is not None, f"{cls.__name__} must declare its own @dataclass decorator"
        assert own_params.frozen is True, f"{cls.__name__} must be frozen=True"
        assert own_params.kw_only is True, f"{cls.__name__} must be kw_only=True"
        positional_fields = [f.name for f in dataclasses.fields(cls) if f.init and not f.kw_only]
        assert positional_fields == [], (
            f"{cls.__name__} has non-kw_only init fields: {positional_fields}"
        )


def test_visibility_defaults_are_real_typed_field_defaults() -> None:
    """Shared entities default visibility to PUBLIC; UserOwnedEntity overrides to PRIVATE."""
    entity_vis = next(f.default for f in dataclasses.fields(Entity) if f.name == "visibility")
    owned_vis = next(
        f.default for f in dataclasses.fields(UserOwnedEntity) if f.name == "visibility"
    )
    assert entity_vis is Visibility.PUBLIC
    assert owned_vis is Visibility.PRIVATE
    assert "__post_init__" not in UserOwnedEntity.__dict__

    shared = Entity(uid=EntityUID("ku_1"), title="Shared")
    assert shared.visibility is Visibility.PUBLIC
    task = Task(uid=EntityUID("task_1"), title="Owned", user_uid=UserUID("user_1"))
    assert task.visibility is Visibility.PRIVATE

    # No leaf re-declares the default: a user-owned type is PRIVATE, every other PUBLIC.
    for model_cls in entity_types.ENTITY_TYPE_CLASS_MAP.values():
        expected = (
            Visibility.PRIVATE if issubclass(model_cls, UserOwnedEntity) else Visibility.PUBLIC
        )
        leaf_vis = next(f.default for f in dataclasses.fields(model_cls) if f.name == "visibility")
        assert leaf_vis is expected, (
            f"{model_cls.__name__}.visibility defaults to {leaf_vis!r}, expected {expected!r}"
        )

    # Defensive fallback if an unvalidated dict/DTO passes None at runtime
    shared_none = Entity(uid=EntityUID("ku_2"), title="Shared", visibility=None)  # type: ignore[arg-type]
    assert shared_none.visibility is Visibility.PUBLIC
    task_none = Task(
        uid=EntityUID("task_2"), title="Owned", user_uid=UserUID("user_1"), visibility=None
    )  # type: ignore[arg-type]
    assert task_none.visibility is Visibility.PRIVATE


def test_default_chat_model_alias_removed() -> None:
    """LLMDefaults.CHAT_MODEL is the single public name for the default chat model."""
    assert "DEFAULT_CHAT_MODEL" not in chat_pkg.__dict__
    assert "DEFAULT_CHAT_MODEL" not in model_selection.__dict__
    assert (
        inspect.signature(model_selection.resolve_chat_model).parameters["default"].default
        == LLMDefaults.CHAT_MODEL
    )
