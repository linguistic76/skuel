"""
Generic Neo4j Node Mapper
=========================

A single, generic mapper that handles all Neo4j node↔domain conversions
using Python's type hints and introspection. Eliminates thousands of lines
of repetitive mapping code across all backends.

Key Features:
- Automatic enum conversion (value extraction and reconstruction)
- Plain kinds read as their kind (str, int, float, bool), a value of another kind refused
- A leaf's ``entity_type`` read as its own type, another kind refused
- Date/datetime ISO format handling
- JSON serialization for lists/sets
- Nested object flattening
- Type-safe reconstruction using annotations
"""

import difflib
import inspect
import json
import re
import types
from collections.abc import Iterable, Mapping
from dataclasses import MISSING, Field, dataclass, fields, is_dataclass
from datetime import date, datetime, time
from enum import Enum
from typing import Any, NewType, TypeVar, get_args, get_origin

from core.models.declared_types import field_types, without_none
from core.models.entity import Entity
from core.models.enums.entity_enums import EntityType
from core.models.field_storage import (
    FieldStorage,
    field_storage,
    is_stamped_at_create,
    non_stored_fields,
)
from core.models.node_state import EMBEDDING_OWNED_PROPERTIES, node_state
from core.models.type_hints import Neo4jProperties
from core.utils.exception_types import DATA_CONVERSION_EXCEPTIONS, UnreadableValueError
from core.utils.logging import get_logger
from core.utils.neo4j_temporal import (
    convert_neo4j_date,
    convert_neo4j_datetime,
    convert_neo4j_time,
    is_neo4j_date,
    is_neo4j_datetime,
    is_neo4j_time,
)
from core.utils.timestamp_helpers import as_utc
from core.utils.type_converters import read_enum_value

T = TypeVar("T")

logger = get_logger(__name__)

#: The whole numbers a property holds: Neo4j's integer is 64 bits, and the driver sends no other.
_LEAST_INTEGER, _GREATEST_INTEGER = -(2**63), 2**63 - 1


class UnreadableStoredValueError(UnreadableValueError):
    """A stored property its field's declared type cannot read, or a required one the node lacks.

    ``from_neo4j_node`` raises it rather than build a model that holds a value of
    another type or misses a field: a read meeting one fails, and no reader is handed the raw value,
    a default, or ``None`` for a field that requires a value. A backend read answers
    it as a failed ``Result``. The stored-value census (``./dev stored-value-census``)
    names every one the graph holds. ``from_neo4j_node`` logs each at ERROR.
    """

    logged_where_raised = True

    def describe(self) -> str:
        return (
            f"{self.entity_class} {self.uid!r}: stored {self.field}={self.value!r:.80} "
            f"is unreadable ({self.reason})"
        )


class UnstorableValueError(UnreadableValueError):
    """A value a write would store that its field's declared type could not read back.

    ``to_neo4j_node`` and ``to_neo4j_patch`` read every property they serialize for a
    field of the class by the read's own rule, and raise this before anything is
    written: neither stores a value that every later read of its node would refuse,
    nor a map or a list of maps that no JSON text holds (``_json_text``).
    A backend write answers it as a failed ``Result``; the vault door refuses the
    file that holds it.
    """

    def describe(self) -> str:
        return (
            f"{self.entity_class} {self.uid!r}: {self.field}={self.value!r:.80} "
            f"cannot be stored: its type cannot read it ({self.reason})"
        )


class UnknownFieldError(UnstorableValueError):
    """A write whose keys name no field of the class its node is read as.

    ``to_neo4j_patch`` refuses the whole patch, and ``to_neo4j_node`` the whole model,
    before anything is written, as each refuses a value its field cannot read: stored,
    such a key is a property no read of the node reads. ``field`` and ``value`` are the first such key and its value; ``unknown``
    holds every one, and ``suggestions`` each one's nearest field names, for the
    author's message.
    """

    def __init__(
        self,
        entity_class: type,
        uid: object,
        unknown: Mapping[str, Any],  # boundary: the patch's own values, of any type
    ) -> None:
        self.unknown = dict(unknown)
        self.suggestions = {key: nearest_field_names(key, entity_class) for key in self.unknown}
        first = next(iter(self.unknown))
        named = ", ".join(_unknown_key_phrase(key, self.suggestions[key]) for key in self.unknown)
        super().__init__(
            entity_class,
            uid,
            first,
            self.unknown[first],
            f"{entity_class.__name__} has no field {named}",
        )

    def describe(self) -> str:
        return f"{self.entity_class} {self.uid!r}: cannot be stored: {self.reason}"


def _unknown_key_phrase(key: str, suggestions: tuple[str, ...]) -> str:
    if not suggestions:
        return f"'{key}'"
    return f"'{key}' (did you mean " + " or ".join(f"'{name}'" for name in suggestions) + "?)"


def nearest_field_names(key: str, entity_class: type) -> tuple[str, ...]:
    """The fields of ``entity_class`` an author most likely meant by ``key``, nearest first.

    A key the class maps to the key its author means names that key alone
    (``SUGGESTED_KEYS``: ``habit_uids`` on a PathStep → ``habit_template_uids``). Else a
    field that ends in ``_{key}`` comes first (``category`` → ``habit_category``),
    one whose leading word is a word of the class's name ahead of the rest
    (``source`` on a Principle → ``principle_source`` before ``original_source``); at
    most two. With none, the one field spelled closest (``titel`` → ``title``), or
    nothing.
    """
    for cls in entity_class.__mro__:
        suggested = vars(cls).get("SUGGESTED_KEYS", {}).get(key)
        if suggested is not None:
            return (suggested,)
    names = [spec.field.name for spec in _field_specs(entity_class)]
    class_words = {word.lower() for word in re.findall(r"[A-Z][a-z]*", entity_class.__name__)}

    def own_word_first(name: str) -> tuple[bool, str]:
        return (name.split("_", 1)[0] not in class_words, name)

    suffixed = sorted((name for name in names if name.endswith(f"_{key}")), key=own_word_first)
    if suffixed:
        return tuple(suffixed[:2])
    return tuple(difflib.get_close_matches(key, names, n=1, cutoff=0.8))


def unwrap_mapping_proxy(value: Any) -> Any:  # boundary: json-serialization
    """``to_jsonable_python``'s fallback for the types it cannot serialize natively.

    A model holds its ``metadata`` in a read-only ``MappingProxyType`` view
    (``Entity.__post_init__``); this unwraps one to a plain dict, which the serializer
    then serializes in its turn, one level deeper. Every JSON answer serializes with
    it (``jsonable_content``), and so does the vault door's check of what an answer
    could send (``batch_preparer``). Anything else is a genuine type-design problem:
    it raises, and the boundary's safety net logs it.
    """
    if isinstance(value, types.MappingProxyType):
        return dict(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _json_text(
    entity_class: type,
    uid: object,
    name: str,
    value: Any,  # boundary: a map, or a list holding one
) -> str:
    """The JSON text a field's map, list of maps or nested dataclass is stored as.

    Both writers serialize through here. A date or an instant anywhere in ``value`` is
    stored as its ISO text (``_dates_as_text``), the form a top-level one takes, and the
    read turns it back where a nested dataclass declares a date.

    Raises:
        UnstorableValueError: no JSON text holds the value; the reason says what to
            write instead.
    """
    try:
        return json.dumps(_dates_as_text(value))
    except _NoJsonFormError as error:
        shown = _printable(error.held)
        raise UnstorableValueError(entity_class, uid, name, shown, str(error)) from error
    except RecursionError as error:
        reason = "it nests too deeply: write it with fewer levels"
        raise UnstorableValueError(entity_class, uid, name, _printable(value), reason) from error
    except ValueError as error:
        # The one value left to refuse: a whole number past the interpreter's digit limit.
        reason = "a number in it is too long to write: quote it"
        raise UnstorableValueError(entity_class, uid, name, _printable(value), reason) from error


def _printable(value: Any) -> Any:  # boundary: the refused value, of any shape
    """``value``, or words for one no message can print."""
    try:
        repr(value)
    except ValueError, RecursionError:
        return "a value too long to print"
    return value


class _NoJsonFormError(Exception):
    """A value JSON has no form for; ``held`` is that value, not the map around it."""

    def __init__(self, held: object, reason: str) -> None:
        self.held = held
        super().__init__(reason)


def _dates_as_text(
    value: Any,  # boundary: plain nested data of any shape
    inside: frozenset[int] = frozenset(),
) -> Any:  # boundary: the same data, its dates as text
    """``value`` with each date and instant in it, a map's keys included, as its ISO text.

    ``json.dumps`` asks its ``default`` hook about the values it cannot write and never
    about a key, so the dates are turned into text before it runs. Any other kind JSON
    has no form for (a set, binary) is refused, never converted. ``inside`` is the
    identities of the maps and lists ``value`` lies in: one met again within itself is
    refused there, before anything it holds is copied a second time.
    """
    if isinstance(value, date):
        return value.isoformat()
    if value is None or isinstance(value, str | int | float):
        return value
    if not isinstance(value, dict | list | tuple):
        kind = type(value).__name__
        raise _NoJsonFormError(
            value,
            f"{kind} data has no place in it: write text, a number, a date, a list or a map",
        )
    if id(value) in inside:
        raise _NoJsonFormError(value, "it holds itself: write its values out")
    inside = inside | {id(value)}
    if isinstance(value, dict):
        return {
            _dates_as_text(key, inside): _dates_as_text(item, inside) for key, item in value.items()
        }
    return [_dates_as_text(item, inside) for item in value]


def without_embedding_props(props: dict[str, Any]) -> dict[str, Any]:
    """Return ``props`` minus the embedding writer's properties.

    For a payload a caller built (a vault file's frontmatter): a re-sync refreshes
    what the file authors, and under ``SET n += $props`` a null for one of these
    keys would remove the stored vector. The vector and what is stored beside it
    are derived state whose freshness ``verify_fresh_embeddings`` decides from the
    stored hash, never from an entity payload. A model's own serialization holds
    none of these keys. Every other key passes through unchanged, explicit
    ``None`` included: null under ``+=`` is how a cleared field retracts its property.
    """
    return {k: v for k, v in props.items() if k not in EMBEDDING_OWNED_PROPERTIES}


class Neo4jGenericMapper:
    """
    Generic mapper for Neo4j node↔domain conversions.

    Replaces thousands of lines of repetitive mapping code with a single
    implementation that uses type introspection.

    Graph-native: a relationship is a Neo4j edge, never a node property. A field
    a model carries for one (a create-time edge input, a read-time projection)
    declares its role on the model (``core/models/field_storage.py``), and no
    writer serializes it.
    """

    @staticmethod
    def to_node(
        entity: Any,  # boundary: any dataclass instance
        *,
        extra_skip: frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        """
        Convert a dataclass instance to Neo4j node properties.

        Handles:
        - Dataclass fields with type-aware serialization
        - Enum values (extracts .value)
        - Date/datetime to ISO format
        - Lists/sets to JSON strings
        - None values appropriately

        Skips each field its dataclass declares non-stored (``FieldStorage``
        metadata) and each name in ``extra_skip``.

        Serialization only: ``to_neo4j_node`` is the public writer, which also
        refuses a value its field's type cannot read.

        Args:
            entity: Domain entity (a dataclass instance)
            extra_skip: The non-stored fields of the class the node is read as,
                where ``entity`` is an instance of another class

        Returns:
            Dictionary of Neo4j-compatible properties
        """
        if not is_dataclass(entity) or isinstance(entity, type):
            raise TypeError(f"Entity must be a dataclass instance, got {type(entity)}")

        entity_class, uid = type(entity), getattr(entity, "uid", None)
        node_data: dict[str, Any] = {}

        for field in fields(entity):
            # A non-stored field (CREATE_INPUT / PROJECTION / EDGE_CARRIER) is no node property
            if field_storage(field) is not FieldStorage.STORED or field.name in extra_skip:
                continue

            value = getattr(entity, field.name)

            # Unwrap read-only top-level dict views (e.g. Entity.metadata) for serialization
            if isinstance(value, types.MappingProxyType):
                value = dict(value)

            # Keep None as an explicit null. Under ``SET n += $props`` a null
            # REMOVES the property — the channel a cleared field uses to retract
            # on re-sync (``fulfills_exercise_uid``); under
            # ``SET n = $props`` / CREATE it is simply absent. Keys another writer
            # owns are the caller's to drop (``without_embedding_props``).
            if value is None:
                node_data[field.name] = None
                continue

            # Handle different types
            if isinstance(value, Enum):
                # Extract enum value
                node_data[field.name] = value.value
            elif isinstance(value, date | datetime):
                # Convert to ISO format
                node_data[field.name] = value.isoformat()
            elif isinstance(value, list | set | tuple):
                # Convert collections to Neo4j lists
                # Neo4j supports native lists of primitives only
                # Nested collections (list of dicts, tuple of dataclasses) must be JSON-encoded
                if value:
                    # Convert sets/tuples to lists
                    if isinstance(value, set | tuple):
                        value = list(value)

                    # Check if this is a nested collection (contains dicts or dataclasses)
                    has_complex_items = any(
                        isinstance(item, dict | types.MappingProxyType) or is_dataclass(item)
                        for item in value
                    )

                    if has_complex_items:
                        # Nested collection - convert to JSON string
                        # e.g., tuple[dict, ...] or tuple[Milestone, ...]
                        serializable_list = []
                        for item in value:
                            if is_dataclass(item):
                                # Convert dataclass to dict first
                                serializable_list.append(Neo4jGenericMapper.to_node(item))
                            elif isinstance(item, dict | types.MappingProxyType):
                                serializable_list.append(dict(item))
                            else:
                                serializable_list.append(item)
                        node_data[field.name] = _json_text(
                            entity_class, uid, field.name, serializable_list
                        )
                    else:
                        # Simple collection - store as Neo4j list
                        # Convert enum objects to their values
                        processed_value = []
                        for item in value:
                            if isinstance(item, Enum):
                                processed_value.append(item.value)
                            else:
                                processed_value.append(item)

                        # Store as native Python list (Neo4j driver converts to Neo4j list)
                        node_data[field.name] = processed_value
                else:
                    node_data[field.name] = []  # Empty list instead of None
            elif isinstance(value, dict):
                # Convert dicts to JSON strings
                # Neo4j properties must be primitives or arrays - dicts not supported
                if value:
                    node_data[field.name] = _json_text(entity_class, uid, field.name, value)
                else:
                    node_data[field.name] = None
            elif is_dataclass(value):
                # Flatten nested dataclasses (like insights, metadata)
                nested = Neo4jGenericMapper.to_node(value)
                # Store as JSON string
                node_data[field.name] = _json_text(entity_class, uid, field.name, nested)
            else:
                # Store primitive values directly
                node_data[field.name] = value

        return node_data

    @staticmethod
    def _dict_to_node(
        entity: dict[str, Any],  # boundary: raw patch properties
        entity_class: type,
        uid: object,
    ) -> dict[str, Any]:
        """
        Convert a dict of properties to Neo4j node properties.

        A patch (``update``) or a vault file's prepared data. Applies the same
        serialization rules as to_node() for dataclasses; ``to_neo4j_patch`` is
        the public writer, which also refuses a value its field's type cannot read.

        Args:
            entity: Dict of entity properties
            entity_class: The class the node is read as; its non-stored fields are
                left out
            uid: The node's uid, for a refusal's message

        Returns:
            Dictionary of Neo4j-compatible properties
        """
        non_stored = non_stored_fields(entity_class)
        node_data: dict[str, Any] = {}

        for key, value in entity.items():
            # A non-stored field is no node property
            if key in non_stored:
                continue

            # Explicit null, as in to_node(): null-under-``+=`` retracts the property.
            if value is None:
                node_data[key] = None
                continue

            # Handle different types
            if isinstance(value, Enum):
                node_data[key] = value.value
            elif isinstance(value, date | datetime):
                node_data[key] = value.isoformat()
            elif isinstance(value, list | set | tuple):
                if value:
                    if isinstance(value, set | tuple):
                        value = list(value)
                    # Check for complex items
                    has_complex_items = any(
                        isinstance(item, dict) or is_dataclass(item) for item in value
                    )
                    if has_complex_items:
                        serializable_list = []
                        for item in value:
                            if is_dataclass(item):
                                serializable_list.append(Neo4jGenericMapper.to_node(item))
                            elif isinstance(item, dict):
                                serializable_list.append(item)
                            else:
                                serializable_list.append(item)
                        node_data[key] = _json_text(entity_class, uid, key, serializable_list)
                    else:
                        # Simple list - convert enums if present
                        processed_value = []
                        for item in value:
                            if isinstance(item, Enum):
                                processed_value.append(item.value)
                            else:
                                processed_value.append(item)
                        node_data[key] = processed_value
                else:
                    node_data[key] = []
            elif isinstance(value, dict):
                if value:
                    node_data[key] = _json_text(entity_class, uid, key, value)
                else:
                    node_data[key] = None
            elif is_dataclass(value):
                nested = Neo4jGenericMapper.to_node(value)
                node_data[key] = _json_text(entity_class, uid, key, nested)
            else:
                # Store primitive values directly
                node_data[key] = value

        return node_data

    @staticmethod
    def from_node(data: Mapping[str, Any], entity_class: type[T]) -> T:  # boundary: node properties
        """
        Convert Neo4j node data to domain entity.

        Uses type hints to automatically reconstruct:
        - Enum instances from string values (``read_enum_value``)
        - Date/datetime/time from ISO strings or the driver's temporals
        - Lists/tuples/sets/dicts from JSON strings
        - Nested dataclasses

        Every field holds a value of its declared type, or the read fails: a stored
        value the type cannot read raises ``UnreadableStoredValueError``, never a model
        holding the raw value, a default, or ``None`` for a field that requires one.

        Args:
            data: Neo4j node properties
            entity_class: Target domain class (must be a dataclass)

        Returns:
            Instance of entity_class with data populated

        Raises:
            UnreadableStoredValueError: a stored value its field's type cannot read, or a
                field the class requires that the node does not hold.
        """
        kwargs: dict[str, Any] = {  # boundary: one value per field, each its own type
            spec.field.name: _read_node_field(data, entity_class, spec)
            for spec in _field_specs(entity_class)
        }
        return entity_class(**kwargs)

    @staticmethod
    def _convert_value(value: Any, target_type: type, field_name: str) -> Any:
        """
        Convert a single value to its target type.

        Internal method that handles the type-specific conversion logic. Raises
        ``ValueError`` (or the parser's own error) for a value the type cannot
        read; ``from_node`` names the node and field and raises
        ``UnreadableStoredValueError``.

        Args:
            value: The value to convert
            target_type: The target type to convert to
            field_name: Name of the field being converted (for error messages)
        """
        # Handle None
        if value is None:
            return None

        # Get origin for generic types
        origin = get_origin(target_type)

        # Handle Enum types
        if inspect.isclass(target_type) and issubclass(target_type, Enum):
            if isinstance(value, target_type):
                return value
            if isinstance(value, str):
                return read_enum_value(value, target_type, may_be_absent=True)
            raise ValueError(_not_a(value, target_type.__name__))

        # Handle date
        elif target_type is date or (
            inspect.isclass(target_type)
            and issubclass(target_type, date)
            and not issubclass(target_type, datetime)
        ):
            if isinstance(value, str):
                try:
                    # Handle datetime strings for date fields
                    if "T" in value:
                        return datetime.fromisoformat(value).date()
                    return date.fromisoformat(value)
                except ValueError as e:
                    raise ValueError(
                        f"Field '{field_name}': Cannot parse '{value}' as date. "
                        f"Expected ISO format (YYYY-MM-DD)"
                    ) from e
            if is_neo4j_date(value):
                return convert_neo4j_date(value)
            if isinstance(value, date) and not isinstance(value, datetime):
                return value
            raise ValueError(_not_a(value, "date"))

        # Handle datetime
        elif target_type is datetime or (
            inspect.isclass(target_type) and issubclass(target_type, datetime)
        ):
            try:
                if isinstance(value, str):
                    return as_utc(datetime.fromisoformat(value))
                if is_neo4j_datetime(value):
                    return convert_neo4j_datetime(value)
                if isinstance(value, datetime):
                    return as_utc(value)
            except (ValueError, OverflowError) as e:
                # OverflowError: a moment whose UTC reading lies outside the years a
                # datetime holds (``9999-12-31T23:59:59-08:00``)
                raise ValueError(
                    f"Field '{field_name}': Cannot parse '{value}' as datetime. "
                    f"Expected ISO format (YYYY-MM-DDTHH:MM:SS)"
                ) from e
            raise ValueError(_not_a(value, "datetime"))

        # Handle time
        elif target_type is time or (
            inspect.isclass(target_type) and issubclass(target_type, time)
        ):
            if isinstance(value, str):
                try:
                    return time.fromisoformat(value)
                except ValueError as e:
                    raise ValueError(
                        f"Field '{field_name}': Cannot parse '{value}' as time. "
                        f"Expected ISO format (HH:MM:SS)"
                    ) from e
            if is_neo4j_time(value):
                return convert_neo4j_time(value)
            if isinstance(value, time):
                return value
            raise ValueError(_not_a(value, "time"))

        # Handle tuples and lists: a JSON string or a stored list, each item read
        # as the element type (``_read_items``)
        elif origin is tuple or origin is list:
            type_args = get_args(target_type)
            element_type = type_args[0] if type_args else None
            items = _read_items(_sequence_items(value, origin.__name__, field_name), element_type)
            return tuple(items) if origin is tuple else items

        # Handle sets: the same items, each read as the element type
        elif origin is set:
            type_args = get_args(target_type)
            element_type = type_args[0] if type_args else None
            return set(_read_items(_sequence_items(value, "set", field_name), element_type))

        # Handle dicts
        elif origin is dict or target_type is dict:
            if isinstance(value, str):
                # Guard: empty string means empty dict
                if value == "":
                    return {}
                try:
                    parsed = json.loads(value)
                except json.JSONDecodeError as e:
                    raise ValueError(
                        f"Field '{field_name}': Cannot parse JSON string for dict: {e}"
                    ) from e
                if not isinstance(parsed, dict):
                    raise ValueError(_not_a(parsed, "dict", "its JSON holds"))
                return parsed
            if isinstance(value, Mapping):
                return value
            raise ValueError(_not_a(value, "dict"))

        # Handle nested dataclasses
        elif is_dataclass(target_type):
            if isinstance(value, target_type):
                return value
            if isinstance(value, str):
                # Guard: empty string means None for optional nested dataclass
                if value == "":
                    return None
                try:
                    parsed = json.loads(value)
                except json.JSONDecodeError as e:
                    raise ValueError(
                        f"Field '{field_name}': Cannot parse JSON string for nested dataclass {target_type.__name__}: {e}"
                    ) from e
                if not isinstance(parsed, dict):
                    raise ValueError(_not_a(parsed, target_type.__name__, "its JSON holds"))
                return Neo4jGenericMapper.from_node(parsed, target_type)
            if isinstance(value, Mapping):
                return Neo4jGenericMapper.from_node(value, target_type)
            raise ValueError(_not_a(value, target_type.__name__))

        # A plain kind (str, int, float, bool, or a NewType over one) reads only a value
        # of that kind; any other annotation reads the value as stored
        kind = _plain_kind(target_type)
        if kind is not None:
            return _read_plain(value, kind)
        return value


@dataclass(frozen=True)
class _FieldSpec:
    """One dataclass field, its resolved type with ``| None`` unwrapped, and whether ``None`` is allowed.

    ``own_kind`` is the one member the field reads as on this class, or ``None`` for any: a
    leaf's ``entity_type`` reads only the type its class header names (``Entity.ENTITY_TYPE``),
    the one its construction admits.
    """

    field: Field[Any]  # boundary: a dataclass field of any type
    target_type: Any  # boundary: a resolved annotation — a class or a generic alias
    optional: bool
    own_kind: EntityType | None = None


_field_specs_by_class: dict[type, tuple[_FieldSpec, ...]] = {}


def _field_specs(entity_class: type) -> tuple[_FieldSpec, ...]:
    """The fields of ``entity_class``, each with the type the mapper reads it as.

    Kept per class: resolving the type hints costs more than the conversions they
    drive, and every read and write of a node asks for them.
    """
    specs = _field_specs_by_class.get(entity_class)
    if specs is None:
        specs = _field_specs_by_class[entity_class] = _resolve_field_specs(entity_class)
    return specs


def _resolve_field_specs(entity_class: type) -> tuple[_FieldSpec, ...]:
    """Each field with its resolved type (``field_types``, which refuses a class
    whose annotations do not resolve: a field read untyped holds whatever is stored)."""
    if not is_dataclass(entity_class):
        raise ValueError(f"Entity class must be a dataclass, got {entity_class}")
    declared = field_types(entity_class)
    own_type = entity_class.ENTITY_TYPE if issubclass(entity_class, Entity) else None
    return tuple(
        _FieldSpec(
            dataclass_field,
            *without_none(declared[dataclass_field.name]),
            own_kind=own_type if dataclass_field.name == "entity_type" else None,
        )
        for dataclass_field in fields(entity_class)
    )


def _read_node_field(
    data: Mapping[str, Any], entity_class: type, spec: _FieldSpec
) -> Any:  # boundary: node properties in, the field's value out
    """One field of a node as every read takes it; ``UnreadableStoredValueError`` when it cannot.

    An absent field reads as its default, and is refused where it has none, or where
    its default is what a create stamps (``STAMPED_AT_CREATE_META``): the node lacks a
    property its class requires. Neo4j stores no null, so a null on a field with a
    default a read answers is the key's absence. Any other value is read as its type.
    ``from_neo4j_node`` and the stored-value census both read through here.
    """
    name = spec.field.name
    if name not in data or _null_takes_the_default(data, spec):
        if not is_stamped_at_create(spec.field):
            if spec.field.default is not MISSING:
                return spec.field.default
            if spec.field.default_factory is not MISSING:
                return spec.field.default_factory()
        raise UnreadableStoredValueError(
            entity_class, data.get("uid"), name, None, "is absent, and the field requires a value"
        )
    return _read_field(data, entity_class, spec)


def _read_field(
    data: Mapping[str, Any], entity_class: type, spec: _FieldSpec
) -> Any:  # boundary: node properties in, the field's value out
    """One stored field read as its type; ``UnreadableStoredValueError`` when it cannot be."""
    name = spec.field.name
    value = data[name]
    if value is None:
        if spec.optional:
            return None
        raise UnreadableStoredValueError(
            entity_class, data.get("uid"), name, value, "is null, and the field requires a value"
        )
    try:
        converted = Neo4jGenericMapper._convert_value(value, spec.target_type, name)
    except (UnreadableStoredValueError, *DATA_CONVERSION_EXCEPTIONS) as error:
        raise UnreadableStoredValueError(
            entity_class, data.get("uid"), name, value, str(error)
        ) from error
    if converted is None and not spec.optional:
        raise UnreadableStoredValueError(
            entity_class,
            data.get("uid"),
            name,
            value,
            "reads as absent, and the field requires a value",
        )
    if spec.own_kind is not None and converted is not spec.own_kind:
        raise UnreadableStoredValueError(
            entity_class,
            data.get("uid"),
            name,
            value,
            f"names the kind {converted.value!r}, not {spec.own_kind.value!r}",
        )
    return converted


def _null_takes_the_default(data: Mapping[str, Any], spec: _FieldSpec) -> bool:
    """A null on a field that cannot hold one but has a default: read as the key's absence.

    Not on a field stamped at create: its default is no answer for a stored node, so a
    null there is a null the field cannot hold, for a read and for a write alike.
    """
    return (
        data[spec.field.name] is None
        and not spec.optional
        and not is_stamped_at_create(spec.field)
        and (spec.field.default is not MISSING or spec.field.default_factory is not MISSING)
    )


def _not_a(value: object, expected: str, holder: str = "it holds") -> str:
    return f"{holder} {_a(type(value).__name__)}, not {_a(expected)}"


def _a(name: str) -> str:
    return f"an {name}" if name[:1] in "aeioAEIO" else f"a {name}"


_PLAIN_KINDS: dict[type, str] = {
    # The words a refusal names each kind by: a vault author reads them.
    str: "text",
    int: "a whole number",
    float: "a number",
    bool: "true or false",
}


def _plain_kind(annotation: Any) -> type | None:  # boundary: a resolved annotation
    """The plain kind an annotation names (a ``NewType`` read as its supertype), else ``None``."""
    while isinstance(annotation, NewType):
        annotation = annotation.__supertype__
    return annotation if annotation in _PLAIN_KINDS else None


def _read_plain(value: Any, kind: type, holder: str = "it holds") -> Any:  # boundary: one value
    """``value`` as stored when it is of ``kind``; ``ValueError`` otherwise.

    A ``bool`` is neither an ``int`` nor a ``float`` here, though Python's ``bool``
    subclasses ``int``. A ``float`` field reads an ``int`` as the ``int`` it is (the
    numeric tower), and an ``int`` field reads no ``float``, ``15.0`` included.
    """
    if type(value) is kind:
        return value
    if kind is float:
        readable = isinstance(value, int | float) and not isinstance(value, bool)
    elif kind is int:
        readable = isinstance(value, int) and not isinstance(value, bool)
    else:
        readable = isinstance(value, kind)
    if not readable:
        raise ValueError(f"{holder} {_described(value)}, not {_PLAIN_KINDS[kind]}")
    return value


# What a stored value of a plain kind is, in a refusal's words; bool first, since a
# bool is an int to isinstance, and a float named apart from the number a field takes.
_DESCRIBED: tuple[tuple[type, str], ...] = (
    (bool, "true or false"),
    (int, "a whole number"),
    (float, "a decimal number"),
    (str, "text"),
)


def _described(value: object) -> str:
    """What a stored value is, in a refusal's words."""
    for kind, words in _DESCRIBED:
        if isinstance(value, kind):
            return words
    return _a(type(value).__name__)


def _sequence_items(
    value: Any, kind: str, field_name: str
) -> list[Any]:  # boundary: a stored collection's items
    """The items a stored list holds: a JSON string's, a native list's, or a lone value."""
    if isinstance(value, str):
        # Guard: empty string means an empty collection
        if value == "":
            return []
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as e:
            raise ValueError(
                f"Field '{field_name}': Cannot parse JSON string for {kind}: {e}"
            ) from e
        return parsed if isinstance(parsed, list) else [parsed]
    if isinstance(value, list | tuple | set | frozenset):
        return list(value)
    return [value]


def _read_items(
    items: list[Any], element_type: Any
) -> list[Any]:  # boundary: a stored collection's items and their annotation
    """Each item read as the element type (``_read_element``).

    An item that cannot be is named by its place, counted from one: it may lack the uid
    that would name it, and what else it holds (a review's note) is for no log line.
    """
    read = []
    for place, item in enumerate(items, start=1):
        try:
            read.append(_read_element(item, element_type))
        except UnreadableStoredValueError as refusal:
            raise ValueError(f"in item {place}, '{refusal.field}': {refusal.reason}") from refusal
    return read


def _read_element(
    item: Any, element_type: Any
) -> Any:  # boundary: one stored item and its annotation
    """One collection item read as its element type.

    A dataclass or enum element is read as one; a plain kind's item must be of that kind,
    and a ``dict`` element's a mapping. Any other item reads as it is.
    """
    kind = _plain_kind(element_type)
    if kind is not None:
        return _read_plain(item, kind, "an item is")
    if inspect.isclass(element_type) and is_dataclass(element_type):
        if isinstance(item, element_type):
            return item
        if isinstance(item, Mapping):
            return Neo4jGenericMapper.from_node(item, element_type)
        raise ValueError(_not_a(item, element_type.__name__, "an item is"))
    if inspect.isclass(element_type) and issubclass(element_type, Enum):
        if isinstance(item, element_type):
            return item
        if isinstance(item, str):
            return read_enum_value(item, element_type, may_be_absent=False)
        raise ValueError(_not_a(item, element_type.__name__, "an item is"))
    if element_type is dict or get_origin(element_type) is dict:
        if isinstance(item, Mapping):
            return item
        raise ValueError(_not_a(item, "dict", "an item is"))
    return item


def unreadable_fields(
    data: Mapping[str, Any], entity_class: type
) -> list[UnreadableStoredValueError]:  # boundary: node properties
    """Every field of ``data`` that ``from_neo4j_node`` would refuse, read without raising.

    A stored value its field's type cannot read, and a field the class requires that
    the node does not hold. The stored-value census reads each node through this: the
    same field reads as a model build, collected rather than stopped at the first.
    """
    refusals = []
    for spec in _field_specs(entity_class):
        try:
            _read_node_field(data, entity_class, spec)
        except UnreadableStoredValueError as refusal:
            refusals.append(refusal)
    return refusals


def undeclared_keys(data: Mapping[str, Any], entity_class: type) -> list[str]:
    """Every stored property of ``data`` that is neither a field nor node state of ``entity_class``.

    The model's read skips such a property, and no registration names it as node state a
    backend reads (``core/models/node_state.py``): a writer stored a key no read is known
    to read. The stored-value census names each one.
    """
    known = {spec.field.name for spec in _field_specs(entity_class)} | node_state(entity_class)
    return sorted(key for key in data if key not in known)


# ============================================================================
# PUBLIC API
# ============================================================================

_mapper = Neo4jGenericMapper()


def to_neo4j_node(
    entity: object, entity_class: type
) -> dict[str, Any]:  # boundary: serialized node properties
    """
    A model instance's node properties, as a write stores them on a node read as ``entity_class``.

    Every backend's one serializer of a whole model (a create, an upsert).
    ``entity_class`` is the class every read of the node builds — the writing
    backend's. Each property is read back by its field's type there, by the read's own
    rule, before it is returned: a value that every later read of the node would refuse
    raises ``UnstorableValueError``, and a property that names no field of
    ``entity_class`` — a model of another class, whose own fields that read never reads
    — raises ``UnknownFieldError``; nothing is written. An enum value is stored as its
    member's value, and a ``date`` field as its ISO day (``YYYY-MM-DD``). A field
    ``entity_class`` declares non-stored
    (``core/models/field_storage.py``) is left out: it is no node property.

    Example:
        node_props = to_neo4j_node(task, Task)

    Raises:
        UnknownFieldError: a property that names no field of ``entity_class``.
        UnstorableValueError: a value its field's type cannot read.
        TypeError: ``entity`` is not a dataclass instance (a patch is
            ``to_neo4j_patch``).
    """
    if not is_dataclass(entity) or isinstance(entity, type):
        raise TypeError(
            f"to_neo4j_node serializes a model instance, not a {type(entity).__name__}; "
            "a patch is to_neo4j_patch(changes, entity_class)"
        )
    uid = getattr(entity, "uid", None)
    props = _mapper.to_node(entity, extra_skip=non_stored_fields(entity_class))
    field_names = {spec.field.name for spec in _field_specs(entity_class)}
    unknown = {key: value for key, value in props.items() if key not in field_names}
    if unknown:
        raise UnknownFieldError(entity_class, uid, unknown)
    return _stored_form(props, entity_class, uid)


def to_neo4j_patch(
    changes: Mapping[str, Any],  # boundary: a pre-serialization patch, one value per field
    entity_class: type,
    *,
    uid: object = None,
) -> dict[str, Any]:  # boundary: serialized node properties
    """
    A partial update's properties, as a write stores them on a node read as ``entity_class``.

    The patch twin of ``to_neo4j_node``: each key that names a field of
    ``entity_class`` is read back by that field's type before it is returned, so
    a value every later read of the node would refuse raises
    ``UnstorableValueError`` and nothing is written. A ``None`` stays an explicit
    null (under ``SET n += $props`` it removes the property) where the field may
    be absent; on a field that requires a value and has no default it is refused.
    A key that names no field of ``entity_class`` refuses the patch
    (``UnknownFieldError``): stored, it would be a property no read reads.
    A key that names a field ``entity_class`` declares non-stored
    (``core/models/field_storage.py``) is left out of the result.

    Args:
        changes: The patch, in model types (enums, dates, collections, mappings).
        entity_class: The class the node is read as.
        uid: The node's uid, for the refusal's message.

    Raises:
        UnknownFieldError: a key that names no field of ``entity_class``.
        UnstorableValueError: a value its field's type cannot read.
    """
    field_names = {spec.field.name for spec in _field_specs(entity_class)}
    unknown = {key: value for key, value in changes.items() if key not in field_names}
    if unknown:
        raise UnknownFieldError(entity_class, uid, unknown)
    return _stored_form(
        Neo4jGenericMapper._dict_to_node(dict(changes), entity_class, uid), entity_class, uid
    )


def _stored_form(
    props: dict[str, Any],  # boundary: serialized node properties
    entity_class: type,
    uid: object,
) -> dict[str, Any]:  # boundary: serialized node properties
    """``props`` with every field read by the read's rule, or the write refused.

    A field the read would refuse raises ``UnstorableValueError``, logged by the door
    that answers it (a backend write, at ERROR; the vault door reports the file). An
    enum field read from a spelling the rule tolerates (``BASIC``, an
    alias) is stored as its member's value, and a ``date`` field read from a datetime,
    compact ISO text or driver ``Date`` is stored as its ISO day (``YYYY-MM-DD``), so
    a Cypher filter comparing the stored value finds it; every other value is stored as
    serialized. A whole number of more than 64 bits, alone or in a list, is refused too:
    the driver would send none of the write.
    """
    for name, value in props.items():
        held = value if isinstance(value, list | tuple) else (value,)
        if any(
            isinstance(item, int) and not _LEAST_INTEGER <= item <= _GREATEST_INTEGER
            for item in held
        ):
            reason = "a whole number of more than 64 bits has no place in it"
            raise UnstorableValueError(entity_class, uid, name, _printable(value), reason)
    for spec in _field_specs(entity_class):
        name = spec.field.name
        if name not in props or _null_takes_the_default(props, spec):
            continue
        try:
            read = _read_field(props, entity_class, spec)
        except UnreadableStoredValueError as refusal:
            raise UnstorableValueError(
                entity_class, uid, name, props[name], refusal.reason
            ) from refusal
        if isinstance(read, Enum):
            props[name] = read.value
        elif isinstance(read, date) and not isinstance(read, datetime):
            props[name] = read.isoformat()
    return props


def from_neo4j_node[T](data: Neo4jProperties, entity_class: type[T]) -> T:
    """
    Convert Neo4j node data to domain entity — every backend's one node reader.

    Example:
        task = from_neo4j_node(node_data, Task)

    Each refusal is logged at ERROR here, once per read, whatever its caller then
    does with it.

    Raises:
        UnreadableStoredValueError: a stored value its field's type cannot read (a
            leaf's ``entity_type`` naming another kind among them), or a field the class
            requires that the node does not hold.
    """
    try:
        return _mapper.from_node(data, entity_class)
    except UnreadableStoredValueError as refusal:
        log_refusal(refusal)
        raise


def with_create_stamps(
    props: Mapping[str, Any], entity_class: type
) -> dict[str, Any]:  # boundary: node properties
    """``props`` with each stamp a create writes that they lack, set as a create sets it.

    For building a model from properties no node holds yet: a prepared vault file, whose
    upsert stamps ``created_at`` as it creates the node. A stored node is read as it is
    (``from_neo4j_node``), and refused when it lacks one.
    """
    stamped = dict(props)
    for spec in _field_specs(entity_class):
        factory = spec.field.default_factory
        if (
            is_stamped_at_create(spec.field)
            and factory is not MISSING
            and spec.field.name not in stamped
        ):
            stamped[spec.field.name] = factory()
    return stamped


def read_stored_fields(
    data: Neo4jProperties, entity_class: type, names: Iterable[str]
) -> dict[str, Any]:  # boundary: one value per named field, each its own field's type
    """
    The named properties a stored node holds, each read as ``entity_class``'s field.

    For a read that takes a few fields of a node and not its model. Each value is read
    by the rule ``from_neo4j_node`` reads that field by, so a stored value reads the
    same in a row as in a model. Two things differ from a model build:

    - a property the node does not hold has no entry, where a model takes the field's
      default: the caller can tell a status or a stamp that is absent from a default;
    - a field that is not named is not read, so a value only another field's type
      refuses does not stop the read.

    Example:
        stored = read_stored_fields(node_data, Task, ("due_date", "actual_minutes"))
        due_date = stored.get("due_date")

    Each refusal is logged at ERROR here, as ``from_neo4j_node`` logs one.

    Raises:
        UnreadableStoredValueError: a named property holds a value its field's type
            cannot read.
        ValueError: a name ``entity_class`` declares no field for.
    """
    specs = {spec.field.name: spec for spec in _field_specs(entity_class)}
    stored: dict[str, Any] = {}  # boundary: one value per named field
    for name in names:
        spec = specs.get(name)
        if spec is None:
            raise ValueError(f"{entity_class.__name__} declares no field named {name!r}")
        if data.get(name) is None:
            continue
        try:
            stored[name] = _read_field(data, entity_class, spec)
        except UnreadableStoredValueError as refusal:
            log_refusal(refusal)
            raise
    return stored


def log_refusal(refusal: UnreadableStoredValueError) -> None:
    """The ERROR line every read refusal is logged with, once, where it is raised."""
    logger.error(
        "Unreadable stored value",
        entity_class=refusal.entity_class,
        uid=refusal.uid,
        field=refusal.field,
        reason=refusal.reason,
    )
