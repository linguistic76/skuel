"""
Ingestion Preparer - Entity Data Preparation
=============================================

Handles UID generation, content extraction, default injection, and
relationship data flattening. One synchronous path serves both ingest doors
(single-file and batch).

Ingestion never embeds inline (ADR-074): embedding generation is event-driven
— the post-persist step in UnifiedIngestionService publishes
``*EmbeddingRequested`` events for the entity types whose
``ENTITY_CONFIGS.embeddable`` flag is set, and the background worker embeds
asynchronously.

Extracted from unified_ingestion_service.py for separation of concerns.
"""

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from core.ingestion.ingestion_types import RelationshipConfig
from core.models.enum_field_registry import ENUM_FIELD_TYPES
from core.models.enums.entity_enums import EntityType, NonEntityDomain
from core.models.templates.offset_helpers import (
    TEMPLATE_OFFSET_FIELDS,
    authored_offset_to_jsonable,
)
from core.models.type_hints import TypeConverter, UserUID
from core.utils.logging import get_logger
from core.utils.timestamp_helpers import local_day_bounds, now_utc
from core.utils.uid_grammar import authored_uid_problem, slugify
from core.utils.zone_context import current_zone

from .config import ENTITY_CONFIGS
from .moc_links import extract_moc_link_suffixes

logger = get_logger("skuel.ingestion.preparer")

# How much of a link value that is no text its warning shows.
_TARGET_TEXT_LENGTH = 80


def yaml_value_kind(value: object) -> str:
    """Plain-English kind name for a YAML-parsed value in authoring refusals."""
    if value is None:
        return "an empty value"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, int | float):
        return "a number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, dict):
        return "a mapping"
    return f"a {type(value).__name__}"


def _pop_mapping_section(
    entity_data: dict[str, Any],  # boundary: prepared frontmatter dict
    section: str,
) -> dict[object, object]:
    """Pop an optional mapping section (connections, contains, recommends); refuse non-empty non-mappings."""
    raw = entity_data.pop(section, None)
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"'{section}' must be a mapping (key: value), not {yaml_value_kind(raw)}")
    return raw


def _link_targets_as_text(
    entity_data: dict[str, Any],
    relationship_config: dict[str, RelationshipConfig] | None,
) -> None:
    """Make every link key hold texts, and raise ValueError on a colon-spelled one.

    Every registered relationship field (``uses_kus``, ``resource_uids``,
    ``connections.requires``, ``organizes``, …) is read after this as uids, which are
    texts. A value YAML reads as something else becomes its text (``_as_authored``): it
    names no node, so the check of targets warns of it in its author's words, and the
    file's other links are drawn. An empty key and an empty list are no link, and stay as
    they are. An ordered key's one text becomes a list of one: the statement that draws
    its links writes each one's place in the list.

    A colon-spelled target is refused: authored = stored, so every target is authored in
    the stored dot form, and the edge MERGE of any other matches nothing. Only a value
    that was a text is read for a colon: a map or a time of day is not that spelling.
    """
    for field_name, link in (relationship_config or {}).items():
        value = entity_data.get(field_name)
        if value is None or value == "":
            continue
        # ``object``, not ``Any``: each element is narrowed with isinstance
        # below, so nothing here needs to opt out of type checking.
        targets: list[object] = value if isinstance(value, list) else [value]
        for target in targets:
            if isinstance(target, str) and ":" in target:
                raise ValueError(
                    f"Relationship target '{target}' in '{field_name}' uses the "
                    f"retired colon spelling — author the stored dot form "
                    f"('{target.replace(':', '.')}')"
                )
        if not isinstance(value, str) or "order_property" in link:
            entity_data[field_name] = [
                target if isinstance(target, str) else _as_authored(target) for target in targets
            ]


def _as_authored(target: object) -> str:
    """A link target that is no text, as text and near to what its author typed: YAML
    reads an Obsidian link without quotes, ``[[ku.a]]``, as a list in a list."""
    text = str(target)
    if isinstance(target, list):
        text = f"[[{text.replace("'", '').strip('[]')}]]"
    return text[:_TARGET_TEXT_LENGTH]


def generate_uid(entity_type: EntityType | NonEntityDomain, file_path: Path) -> str:
    """
    The uid a file without a ``uid:`` line takes from its name: ``{uid_prefix}.{file_stem}``.

    Uses uid_prefix from ENTITY_CONFIGS (e.g., "ku" for CURRICULUM, not "curriculum").
    This preserves stable UID formats regardless of enum value changes.

    Args:
        entity_type: EntityType | NonEntityDomain enum value
        file_path: Path to the file

    Returns:
        Generated UID (e.g., "machine-learning.md" → "ku.machine-learning")

    Raises:
        ValueError: when the name does not make a uid in the grammar's authored
            shape (``uid_grammar.authored_uid_problem``) — a content fault the
            author fixes by renaming the file or authoring a ``uid:`` line. A
            ``user_entry`` file is not checked: its door gives it its uid
            (periodic, tracked or minted — ``build_user_entry_request``), so the
            value returned for it here is never written.
    """
    config = ENTITY_CONFIGS.get(entity_type)
    prefix = config.uid_prefix if config else entity_type.value
    uid = f"{prefix}.{file_path.stem}"
    if entity_type is EntityType.USER_ENTRY:
        return uid
    problem = authored_uid_problem(uid, prefix)
    if problem is not None:
        raise ValueError(
            f"the file name gives no valid uid: {problem} — rename the file "
            f"(e.g. '{slugify(file_path.stem) or 'my-note'}{file_path.suffix}') or author a "
            f"'uid:' line (e.g. 'uid: {prefix}.{slugify(file_path.stem) or 'my-note'}')"
        )
    return uid


def canonicalize_template_offsets(
    entity_type: EntityType | NonEntityDomain, entity_data: dict[str, Any]
) -> None:
    """Rewrite authored Activity-Template offsets to their canonical storage dict, in place.

    ``due_offset: {days: 7}`` in frontmatter becomes ``{"days": 7, "hours": 0,
    "minutes": 0}`` — the three-key shape the Neo4j mapper stores for a
    ``RelativeOffset``, which it reads back as the dataclass. The single
    ``json.dumps`` happens once, in the mapper; this only normalizes the value
    it serializes.

    An UNAUTHORABLE value (an int, a list, a mapping with a mistyped key) is
    left verbatim on purpose — ``validate_entity_data`` owns the rejection so
    the author gets one actionable per-file message.
    """
    if not isinstance(entity_type, EntityType):
        return
    for field_name in TEMPLATE_OFFSET_FIELDS.get(entity_type, ()):
        raw = entity_data.get(field_name)
        if raw is None:
            continue
        canonical = authored_offset_to_jsonable(raw)
        if canonical is not None:
            entity_data[field_name] = canonical


def canonicalize_enum_values(entity_data: dict[str, Any]) -> None:
    """
    Canonicalize authored enum values in place — the write-door mirror of the
    read tolerances of ``read_enum_value`` (#513, #536).

    Exact-match property filters (the faceted ``sel_category`` facet) compare
    raw strings, so only canonical member values may reach the graph. For
    every registered enum-valued field, in order:

    - a canonical member value is left untouched;
    - a value whose only problem is casing is lowercased (also how an enum
      WITH a "NONE" member accepts that spelling);
    - a value the enum's own alias-aware boundary parser (``from_string``)
      resolves is rewritten to the parsed member's value — e.g.
      ``status: pending`` → ``draft``; aliases are input-only, the graph
      always stores canonical (ENUM_ARCHITECTURE emission rule);
    - the authored absence marker ``none`` (any casing, on an enum with no
      such member) becomes ``None`` — deliberately-unassigned is VALID (the
      rawness principle, PR #536), and a null map value removes the property
      at the bulk upsert, so a re-sync also cleans a previously-persisted
      ``"none"`` string;
    - anything else falls through to ``validate_entity_data``'s vocabulary
      gate (same registry), which rejects the file — an unsanctioned value
      never reaches the graph.
    """
    for field_name, enum_cls in ENUM_FIELD_TYPES.items():
        value = entity_data.get(field_name)
        if not isinstance(value, str):
            continue
        member_values = {member.value for member in enum_cls}
        if value in member_values:
            continue
        lowered = value.lower()
        if lowered in member_values:
            entity_data[field_name] = lowered
            continue
        # SKUEL011: getattr, not hasattr — only some registered enums define
        # the alias-aware boundary parser (EntityStatus, EntityType, Domain).
        parser = getattr(enum_cls, "from_string", None)
        if callable(parser):
            parsed = parser(value)
            if isinstance(parsed, enum_cls):
                entity_data[field_name] = parsed.value
                continue
        if lowered == "none":
            entity_data[field_name] = None


def _canonical_created_at(value: object) -> str | None:
    """Normalize an authored ``created_at`` to one UTC ISO-8601 string.

    Returns ``None`` when the value cannot be canonicalized, leaving the caller
    to keep the authored value verbatim for ``validate_entity_data`` to reject.
    Typed ``object`` rather than ``Any``: the input is genuinely heterogeneous
    (whatever YAML produced) but every branch narrows it with ``isinstance``,
    so nothing here needs to opt out of type checking.

    ``created_at`` persists as a STRING in one spelling: the ``Z`` suffix that
    the ON CREATE stamp (``toString(datetime())``, itself UTC) uses, so an
    authored stamp and a stamped one read alike. Readers order and compare it
    through ``datetime()``, which reads any offset; a string compared as text
    would sort an offset-bearing value by its written digits.

    Accepts what the read boundary accepts (``Neo4jGenericMapper._convert_value``
    → ``datetime.fromisoformat``): a YAML-parsed ``datetime``/``date``, or a
    string ``fromisoformat`` parses. An offset-less value is the author's wall
    clock, read in the current zone — the vault owner's under the sync's zone
    scope, ``SKUEL_TIMEZONE`` for the content vault — and a bare day is that
    day's first instant there. Anything else yields ``None``: the value is kept as
    authored, and the write refuses its file with the read's own reason.

    Raises:
        ValueError: when a parsed date or datetime overflows UTC calendar bounds.
    """
    zone = current_zone()
    try:
        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, date):
            parsed, _ = local_day_bounds(value, zone)
        elif isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError:
                return None
        else:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=zone)
        return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")
    except OverflowError as e:
        shown = value.isoformat() if isinstance(value, date) else str(value)
        raise ValueError(
            f"'created_at' value '{shown}' is out of range — use a valid calendar date"
        ) from e


def prepare_entity_data(
    entity_type: EntityType | NonEntityDomain,
    data: dict[str, Any],
    body: str | None,
    file_path: Path,
    default_user_uid: UserUID,
    *,
    owner_is_authoritative: bool = False,
    file_uid: str | None = None,
) -> dict[str, Any]:
    """
    Prepare parsed file data for persistence — the one path for both ingest doors.

    Handles:
    - UID generation/normalization
    - Content extraction (body for MD)
    - Default value injection
    - Relationship data flattening
    - Timestamp injection

    Args:
        entity_type: EntityType | NonEntityDomain enum value
        data: Parsed frontmatter/YAML data
        body: Body content (for markdown) or None
        file_path: Source file path
        default_user_uid: Default user UID for multi-tenant entities
        owner_is_authoritative: When True (descriptor-governed ingestion), the
            vault-resolved owner overrides any file-supplied ``user_uid`` — and,
            for a Group, any file-supplied ``owner_uid``.
        file_uid: The uid a file with no ``uid:`` line takes, when its vault gives
            files their own identity (a personal vault — ``vault_policy.personal_file_uid``).
            ``None`` derives ``{prefix}.{file stem}``. An authored ``uid:`` always wins.

    Returns:
        Prepared entity data dict

    Raises:
        ValueError: If entity type is unknown
    """
    config = ENTITY_CONFIGS.get(entity_type)
    if not config:
        raise ValueError(f"Unknown entity type: {entity_type.value}")

    # Start with data copy
    entity_data = dict(data)

    # Remove YAML-only metadata fields. ``created_at`` is deliberately NOT here:
    # an authored creation date is content, not sync bookkeeping, and stripping it
    # made it unauthorable. ``updated_at`` IS stripped — it always means "when this
    # sync ran", which the write layer stamps.
    for field in ("version", "type", "updated_at"):
        entity_data.pop(field, None)

    # Inject entity_type property for Entity-labeled nodes.
    # The YAML "type" field was just stripped; entity_type must be set as a node
    # property so queries filtering by n.entity_type find ingested nodes the same
    # way they find nodes created via the CRUD path (where Entity.entity_type is
    # serialized automatically). NonEntityDomain types (Finance/Expense) don't carry
    # entity_type — they have no :Entity base label.
    if isinstance(entity_type, EntityType):
        entity_data["entity_type"] = entity_type.value

    # Handle UID. An empty ``uid:`` line (YAML → None or "") must NOT silently
    # fall back to a generated UID — the author started declaring an identity;
    # guessing one behind their back invites split identities on the fix-up
    # sync. Fail with the reason instead (the batch door classifies this as
    # ignored-with-reason, not a sync error). Non-string values (``uid: 5``)
    # are stringified. Authored = stored (dot form; the colon input alias was
    # deleted 2026-08-14 — a colon uid now fails prefix validation loudly).
    if "uid" in entity_data:
        raw_uid = entity_data["uid"]
        if raw_uid is None or not str(raw_uid).strip():
            raise ValueError(
                "'uid:' field is present but empty — fill it in "
                "(e.g. 'uid: ku.my-concept') or remove the line to auto-generate "
                "from the filename"
            )
        entity_data["uid"] = str(raw_uid)
    else:
        entity_data["uid"] = file_uid or generate_uid(entity_type, file_path)

    # Handle content for markdown files (type-safe check).
    # Only set body content if it's non-empty — an empty body means all content
    # is in the frontmatter (e.g. content: | in the YAML), and overwriting with ""
    # would erase the frontmatter-provided content before chunking.
    if body and config.extracts_body_content:
        entity_data["content"] = body

    # MOC edge pass (parse half): ``moc: true`` on ANY ingestible file turns
    # its body links into ordered ORGANIZES edges post-persist. The switch is read
    # here and goes no further (it names no field of any node); the extracted
    # suffixes ride the transient ``_moc_links`` key, which both ingest doors pop
    # before node persistence, and whose presence marks a MOC file downstream.
    # An empty body yields [] so an emptied MOC still drops its stale edges.
    entity_data.pop("moc", None)
    if data.get("moc") is True:
        entity_data["_moc_links"] = extract_moc_link_suffixes(body)

    # Singular → plural consolidation
    for singular_field, plural_field in config.uid_singular_to_plural_fields:
        single_uid = entity_data.pop(singular_field, None)
        if not single_uid:
            continue
        if plural_field in entity_data:
            existing = entity_data[plural_field]
            if not isinstance(existing, list):
                raise ValueError(
                    f"'{plural_field}' must be a list of UIDs when combined with "
                    f"'{singular_field}', not {yaml_value_kind(existing)} — "
                    f"write a YAML list or remove '{plural_field}'"
                )
            if single_uid not in existing:
                entity_data[plural_field] = [single_uid, *existing]
        else:
            entity_data[plural_field] = [single_uid]

    name_field = config.primary_name_field
    alt_field = "name" if name_field == "title" else "title"
    if alt_field in entity_data and name_field not in entity_data:
        entity_data[name_field] = entity_data.pop(alt_field)
    if name_field not in entity_data:
        entity_data[name_field] = file_path.stem.replace("-", " ").title()

    # Apply default values
    if config.default_values:
        for key, value in config.default_values.items():
            if key not in entity_data:
                entity_data[key] = value

    # Canonicalize authored enum values ("plain English in, working code out")
    canonicalize_enum_values(entity_data)

    # Activity Templates: authored RelativeOffset maps → their storage shape.
    canonicalize_template_offsets(entity_type, entity_data)

    # Stamp the owner for multi-tenant entity types. When ``owner_is_authoritative``
    # (descriptor-governed ingestion), the vault-resolved owner WINS over any
    # file-supplied ``user_uid`` — otherwise a personal-vault file could claim
    # ``user_uid: someone_else`` and spoof ownership, bypassing the
    # surface-independent model. When not governed (tests / minimal composes), the
    # legacy default-only behavior stands (explicit ``user_uid`` preserved). Route
    # through to_user_uid so a non-canonical owner can never be persisted — the
    # validator rejects bad explicit values earlier; this is the storage-side
    # last line of defense.
    if config.requires_user_uid:
        raw_user_uid = (
            default_user_uid
            if owner_is_authoritative
            else entity_data.get("user_uid", default_user_uid)
        )
        entity_data["user_uid"] = TypeConverter.to_user_uid(str(raw_user_uid))

    if config.owner_uid_from_user_uid:
        # Governed: the vault's resolved owner (stamped as ``user_uid`` above) is
        # the owner, whatever ``owner_uid:`` the file names — the same rule that
        # keeps a file from claiming ``user_uid:``. Ungoverned: the file's own.
        authored_owner = entity_data.pop("owner_uid", None)
        stamped_owner = entity_data.pop("user_uid", None)
        owner_uid = stamped_owner if owner_is_authoritative else authored_owner or stamped_owner
        if owner_uid:
            entity_data["owner_uid"] = owner_uid

    # Flatten relationship data for the bulk-upsert backend
    # Format: "connections.requires" -> flat key in metadata
    # Target UIDs are authored in stored (dot) form — no rewrite.
    # ``no``, ``0`` and ``{}`` under a link key are carried on: the check of targets
    # warns of them.
    link_keys = config.relationship_config or {}
    connections = _pop_mapping_section(entity_data, "connections")
    for rel_key, rel_value in connections.items():
        field_name = f"connections.{rel_key}"
        if rel_value or (field_name in link_keys and rel_value not in (None, [], "")):
            entity_data[field_name] = rel_value

    # Flatten contains/recommends for organizing KUs
    contains = _pop_mapping_section(entity_data, "contains")
    for rel_key, rel_value in contains.items():
        if rel_value:
            entity_data[f"contains.{rel_key}"] = rel_value

    recommends = _pop_mapping_section(entity_data, "recommends")
    for rel_key, rel_value in recommends.items():
        if rel_value:
            entity_data[f"recommends.{rel_key}"] = rel_value

    # After the connections flatten, so that dotted rel-config keys are populated. The
    # ValueError of a colon-spelled target classifies as ignored-with-reason
    # ("preparation" is a content-fault stage).
    _link_targets_as_text(entity_data, config.relationship_config)

    # Add timestamps. ``created_at`` is stamped ONLY by the write layer's
    # ``ON CREATE`` branch — stamping "now" here put it inside ``props``, so the
    # upsert's ``ON MATCH SET n += props`` overwrote the real creation date on
    # every re-sync (one ``--force`` run reset the whole corpus). An AUTHORED
    # created_at survives from frontmatter and deliberately wins.
    #
    # Two authored shapes must never reach ``props`` as-is (Codex #1005):
    #
    # 1. A BLANK ``created_at:`` — PyYAML yields None, and Neo4j deletes a
    #    property assigned null, so ``ON MATCH SET n += props`` would REMOVE the
    #    stored creation date. That is the very loss this change exists to stop,
    #    so a blank key means "omitted", not "write null".
    # 2. An OFFSET-BEARING value — as text, ``2026-03-29T01:00:00+02:00`` sorts
    #    after ``2026-03-29T00:30:00Z`` though it is the earlier instant.
    #    Canonicalize to one UTC representation, using the ``Z`` suffix that
    #    the ON CREATE stamp (``toString(datetime())``, UTC) also emits, so
    #    every ingested created_at has one spelling.
    #
    # An unparseable value is left verbatim on purpose: the write reads it by the
    # read's own rule and refuses the file, against this field.
    if "created_at" in entity_data:
        if entity_data["created_at"] is None:
            del entity_data["created_at"]
        else:
            canonical = _canonical_created_at(entity_data["created_at"])
            if canonical is not None:
                entity_data["created_at"] = canonical

    entity_data["updated_at"] = now_utc().isoformat()

    return entity_data


def prepare_edge_data(
    data: dict[str, Any],
    file_path: Path | None = None,
) -> dict[str, Any]:
    """
    Prepare edge data for ingestion into Neo4j.

    Carries from/to UIDs verbatim (authored = stored) and extracts
    evidence properties.

    Args:
        data: Parsed edge YAML data (already validated)
        file_path: Optional source file path for provenance

    Returns:
        Dict with from_uid, to_uid, relationship, and evidence properties
    """
    now = datetime.now().isoformat()

    edge_data: dict[str, Any] = {
        "from_uid": data["from"],
        "to_uid": data["to"],
        "relationship": data["relationship"],
    }

    # Evidence properties (stored on the relationship edge)
    props: dict[str, Any] = {
        "created_at": now,
        "updated_at": now,
    }

    # Optional evidence fields (+ locator: free-string citation anchor on
    # CITES_RESOURCE, e.g. "ch. 4", "pp. 210-214", "12:30", "sailboat metaphor")
    for field in (
        "evidence",
        "confidence",
        "polarity",
        "temporality",
        "source",
        "observed_at",
        "locator",
    ):
        if field in data and data[field] is not None:
            props[field] = data[field]

    if "tags" in data and isinstance(data["tags"], list):
        props["tags"] = data["tags"]

    if file_path:
        props["source_file"] = str(file_path)

    edge_data["properties"] = props
    return edge_data


__all__ = [
    "canonicalize_enum_values",
    "generate_uid",
    "prepare_edge_data",
    "prepare_entity_data",
    "yaml_value_kind",
]
