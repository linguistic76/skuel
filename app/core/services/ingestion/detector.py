"""
Ingestion Detector - Format and Type Detection
===============================================

Classification logic for file formats and domain types.
Maps file extensions and content to EntityType/NonEntityDomain enums.

Extracted from unified_ingestion_service.py for separation of concerns.
"""

from pathlib import Path
from typing import Any

from core.models.enums.entity_enums import EntityType, NonEntityDomain
from core.utils.uid_grammar import UidVerdict, classify

from .parser import parse_markdown, parse_yaml

# ADR-054 retired ``ExerciseSubmission`` / ``JeInput`` / ``JeOutput`` in favour
# of a single ``UserEntry`` type discriminated by ``pipeline``. Legacy YAMLs
# carrying these type strings are rejected with a clear error rather than
# silently routed (which previously stamped ``pipeline=NONE`` because the
# inference code was never written). One Path Forward — no compat shims.
_LEGACY_USER_ENTRY_ALIASES: frozenset[str] = frozenset(
    {"je_input", "je_output", "exercise_submission"}
)

# ADR-052 Phase 5 demolished the native expense module: EXPENSE left NeoLabel and
# :Expense stopped being a writable label. The ingestion mapping outlived it by a
# quarter, so `type: expense` files kept minting constraint-less :Expense nodes
# nothing reads. Rejected explicitly rather than dropped from TYPE_MAPPING —
# NonEntityDomain.from_string("finance") would otherwise resolve it right back.
_RETIRED_FINANCE_ALIASES: frozenset[str] = frozenset({"expense", "finance"})

# ============================================================================
# TYPE MAPPING
# ============================================================================

# Map YAML type values to EntityType/NonEntityDomain (handles aliases)
TYPE_MAPPING: dict[str, EntityType | NonEntityDomain] = {
    # PathStep (curriculum content — "lesson" is a backward-compat alias)
    "lesson": EntityType.PATH_STEP,
    # Atomic Ku (knowledge unit)
    "ku": EntityType.KU,
    # Exercises
    "exercise": EntityType.EXERCISE,
    # Curated reference content (books, talks, films — descriptor metadata;
    # raw texts stay walled on disk, see Arc D ruling 2026-07-03)
    "resource": EntityType.RESOURCE,
    # Activity domains, each by its value
    **{entity_type.value: entity_type for entity_type in EntityType.activity_types()},
    # Curriculum domains
    "lp": EntityType.LEARNING_PATH,
    "learningpath": EntityType.LEARNING_PATH,
    "ps": EntityType.PATH_STEP,
    "pathstep": EntityType.PATH_STEP,
    "learningstep": EntityType.PATH_STEP,
    # Groups (teacher-student class management)
    "group": NonEntityDomain.GROUP,
    # User-authored content (ADR-054: UserEntry is the unified domain).
    # YAMLs must declare ``type: user_entry`` + an explicit ``pipeline:``.
    # No backward-compat aliases — per SKUEL's One Path Forward principle,
    # legacy ``je_input`` / ``je_output`` / ``exercise_submission`` strings
    # are rejected with a clear error pointing at ADR-054.
    "user_entry": EntityType.USER_ENTRY,
    # Interaction audit (User Interaction Contract)
    "interaction": EntityType.INTERACTION,
    "ia": EntityType.INTERACTION,  # UID prefix alias
    # Destination
    "lifepath": EntityType.LIFE_PATH,
    # Activity Templates — PS-owned curriculum content that spawns Activity
    # instances on engagement. Vault-authored like every other curriculum type;
    # the PathStep attaches them via ``{domain}_template_uids`` frontmatter.
    "task_template": EntityType.TASK_TEMPLATE,
    "goal_template": EntityType.GOAL_TEMPLATE,
    "habit_template": EntityType.HABIT_TEMPLATE,
    "event_template": EntityType.EVENT_TEMPLATE,
    "choice_template": EntityType.CHOICE_TEMPLATE,
    "principle_template": EntityType.PRINCIPLE_TEMPLATE,
    # The PascalCase class name, lowercased — the spelling the content vault
    # already uses for every other kind (``type: PathStep``, ``type: Ku``,
    # ``type: Habit``). ``EntityType.from_string`` only lowercases and swaps
    # ``-``/space for ``_``, so it resolves ``Task Template`` but NOT
    # ``TaskTemplate``: the six canonical values are the only ingestible ones
    # carrying an internal underscore. Same reason ``pathstep`` and
    # ``learningpath`` are spelled out above.
    "tasktemplate": EntityType.TASK_TEMPLATE,
    "goaltemplate": EntityType.GOAL_TEMPLATE,
    "habittemplate": EntityType.HABIT_TEMPLATE,
    "eventtemplate": EntityType.EVENT_TEMPLATE,
    "choicetemplate": EntityType.CHOICE_TEMPLATE,
    "principletemplate": EntityType.PRINCIPLE_TEMPLATE,
}

# Shown in the missing-type reason. TYPE_MAPPING accepts more spellings
# (aliases like lesson/pathstep/learningpath); this lists one canonical name
# per ingestible kind so the hint stays readable.
_ACCEPTED_TYPES_HINT = (
    "e.g. ku, ps, lp, exercise, resource, user_entry, "
    "task, goal, habit, event, choice, principle, "
    "task_template (and its goal/habit/event/choice/principle siblings), "
    "group, lifepath"
)


def detect_format(file_path: Path) -> str:
    """
    Detect file format from extension.

    Args:
        file_path: Path to file

    Returns:
        Format string: "markdown" or "yaml"

    Raises:
        ValueError: If file extension is not supported
    """
    suffix = file_path.suffix.lower()
    if suffix == ".md":
        return "markdown"
    elif suffix in (".yaml", ".yml"):
        return "yaml"
    else:
        raise ValueError(f"Unsupported file format: {suffix}")


def detect_entity_type(data: dict[str, Any], _file_path: Path) -> EntityType | NonEntityDomain:
    """
    Detect domain type from file content.

    For YAML: Uses explicit 'type' field
    For MD: Uses 'type' field in frontmatter, or defaults based on flags

    Args:
        data: Parsed file data (frontmatter for MD, full content for YAML)
        _file_path: Source file path (unused; error carriers add the path —
            keeping it out of the message avoids "path: filename has no type"
            duplication in per-file reports)

    Returns:
        EntityType or NonEntityDomain enum value (type-safe!)

    Raises:
        ValueError: If domain type cannot be determined (missing/empty 'type:')
    """
    # Check for explicit type field. An empty ``type:`` line parses to None
    # (PyYAML), so ``data.get("type", "")`` returns None, not the default —
    # coerce before string ops. Non-string values (``type: 5``) get the same
    # treatment; ``str()`` keeps the raised message showing what was authored.
    raw_type = data.get("type")
    explicit_type = str(raw_type).lower().strip() if raw_type is not None else ""
    if explicit_type:
        if explicit_type in _LEGACY_USER_ENTRY_ALIASES:
            raise ValueError(
                f"Type '{explicit_type}' was retired by ADR-054. "
                "Use 'type: user_entry' with an explicit 'pipeline:' field "
                "(none | teacher_review | llm_summary)."
            )
        if explicit_type in _RETIRED_FINANCE_ALIASES:
            raise ValueError(
                f"Type '{explicit_type}' was retired by ADR-052 Phase 5 — the native "
                "expense module was demolished and :Expense is no longer a writable "
                "label. Finance lives in the Firefly III sidecar (admin-only), which "
                "is not vault-ingestible."
            )
        if explicit_type in TYPE_MAPPING:
            return TYPE_MAPPING[explicit_type]

        # Try EntityType.from_string() as fallback (handles aliases)
        entity_type = EntityType.from_string(explicit_type)
        if entity_type:
            return entity_type

        # Try NonEntityDomain.from_string() as secondary fallback
        non_entity = NonEntityDomain.from_string(explicit_type)
        if non_entity:
            return non_entity

    # No opt-in at all — a deliberate non-entity note (One Path Forward: no
    # silent defaults). ``declares_entity_type`` is THE predicate: the sync
    # preview reads the same verdict through ``is_non_entity_note`` without
    # raising, so ingest and preview can never disagree on what a loose note
    # is. An empty ``type:`` line is called out separately so the author sees
    # the half-finished opt-in.
    if not declares_entity_type(data):
        field_state = "'type:' field is present but empty" if "type" in data else "no 'type:' field"
        raise ValueError(
            f"{field_state} in frontmatter — treated as a non-entity note. "
            f"To ingest it, add a type ({_ACCEPTED_TYPES_HINT})."
        )

    # Check for MOC flag (markdown convention) — MOC is PathStep
    if data.get("moc") is True:
        return EntityType.PATH_STEP

    # A declared-but-unrecognized type is a typo to fix, not a non-entity
    # note — say so instead of the misleading "no 'type:' field" it used to
    # fall through to.
    raise ValueError(
        f"unknown type '{explicit_type}' — not an ingestible entity type. "
        f"Use an accepted type ({_ACCEPTED_TYPES_HINT})."
    )


def declares_entity_type(data: dict[str, Any]) -> bool:
    """Whether parsed frontmatter / a YAML document opts the file in as an entity at all.

    THE no-type predicate, shared by :func:`detect_entity_type` — which raises
    the "no 'type:' field … treated as a non-entity note" verdict exactly when
    this is False — and by the vault sync preview, which excludes such files
    from its would-ingest figures. True when ``type:`` carries a non-empty
    value, recognised or not (a declared-but-unknown type is a typo the author
    wants surfaced, not a non-entity note), or when the markdown ``moc: true``
    convention marks the file a PathStep. An empty ``type:`` line counts as
    undeclared, as the detector treats it.
    """
    raw_type = data.get("type")
    if raw_type is not None and str(raw_type).strip():
        return True
    return data.get("moc") is True


def is_non_entity_note(file_path: Path) -> bool:
    """Whether ingestion would set ``file_path`` aside as a deliberate non-entity note.

    File-level twin of :func:`declares_entity_type`: reads the file the way the
    ingest gate does (markdown frontmatter, or the YAML document) and reports
    the detector's no-type verdict without raising. Everything that is NOT that
    one verdict is False — an unsupported extension, an unreadable, empty or
    oversized file, a document whose frontmatter or YAML does not parse, a
    non-mapping document, any declared type — so a caller that skips
    non-entity notes still counts every file whose sync outcome would be an
    error or an ingest. A file with no frontmatter fence at all is the loose
    note this returns True for; one that authors a fence which does not parse
    is an authoring error both doors now report.
    ``VaultReconciler.preview`` uses it so a vault of loose notes is one
    set-aside count, not hundreds of pending "new" ingests.
    """
    data = read_document(file_path)
    if data is None:
        return False
    return not declares_entity_type(data)


# boundary: a parsed YAML document — heterogeneous by authoring
def read_document(file_path: Path, *, as_text: bool = False) -> dict[str, Any] | None:
    """A file's frontmatter (markdown) or YAML document, read as the ingest gate reads it.

    ``None`` for anything the gate would not read as a mapping: an unsupported
    extension, an unreadable, empty or oversized file, a document that does not
    parse (a value YAML cannot construct, such as an impossible date or
    ``!!bool maybe``, included),
    or one that is not a mapping. The readers that classify a file without
    ingesting it — the non-entity predicate above, the vault-kind refusal the sync
    preview reports — share it, so they read every file alike.

    ``as_text`` leaves each value as the text written, so a file the gate refuses for one
    such value still says what its ``uid:`` line names (:func:`authored_uid`).
    """
    try:
        file_format = detect_format(file_path)
    except ValueError:
        return None
    data: object
    if file_format == "markdown":
        parsed_markdown = parse_markdown(file_path, as_text=as_text)
        if parsed_markdown.is_error:
            return None
        data = parsed_markdown.value[0]
    else:
        parsed_yaml = parse_yaml(file_path, as_text=as_text)
        if parsed_yaml.is_error:
            return None
        data = parsed_yaml.value
    return data if isinstance(data, dict) else None


# boundary: parsed frontmatter / a YAML document
def authored_uid(data: dict[str, Any] | None) -> str | None:
    """The uid an entity file's ``uid:`` line names, whether or not the file can be stored.

    Read by the two passes that act on a file the sync refused: a file linking to that
    uid stays pending, and a gone file with that uid keeps its entity. ``None`` for a
    document that cannot be read, for an Edge file, for one with no such line, and for a
    value no node uid can be (not text, or outside the grammar).
    """
    if data is None or is_edge_type(data):
        return None
    uid = data.get("uid")
    return uid if isinstance(uid, str) and classify(uid) is UidVerdict.FITS else None


def is_edge_type(data: dict[str, Any]) -> bool:
    """Check if parsed YAML data represents a standalone edge (not an entity)."""
    raw_type = data.get("type")
    return raw_type is not None and str(raw_type).lower().strip() == "edge"


__all__ = [
    "TYPE_MAPPING",
    "authored_uid",
    "declares_entity_type",
    "detect_entity_type",
    "detect_format",
    "is_edge_type",
    "is_non_entity_note",
    "read_document",
]
