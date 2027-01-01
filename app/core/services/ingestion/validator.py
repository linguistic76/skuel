"""
Ingestion Validator - Validation Pipeline
==========================================

Complete validation sub-system for ingestion operations.
Provides pre-preparation and post-preparation validation,
plus dry-run capabilities for previewing ingestion.

Extracted from unified_ingestion_service.py for separation of concerns.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

    from core.ports.ingestion_protocols import IngestionWriteOperations

from core.models.enum_field_registry import ENUM_FIELD_TYPES
from core.models.enums.entity_enums import Domain, EntityType, NonEntityDomain
from core.models.enums.neo_labels import NeoLabel
from core.models.enums.user_entry_enums import ExerciseScope
from core.models.relationship_names import RelationshipName
from core.models.templates.offset_helpers import (
    OFFSET_KEYS,
    TEMPLATE_OFFSET_FIELDS,
    authored_offset_to_jsonable,
)
from core.models.type_hints import UserUID
from core.models.validation_rules import ONLINE_URL_REQUIRED
from core.services.completion_stamp import validate_status_target
from core.services.ps_engagement._spawn_orchestrator import copied_text_caps
from core.utils.exception_types import DATA_CONVERSION_EXCEPTIONS, NEO4J_EXCEPTIONS
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result
from core.utils.uid_grammar import authored_uid_problem, is_generated_uid, slugify

from .config import (
    DEFAULT_MAX_CONCURRENT_PARSING,
    ENTITY_CONFIGS,
    EntityIngestionConfig,
    collect_files,
)
from .detector import detect_entity_type, detect_format
from .parser import parse_markdown, parse_yaml
from .preparer import prepare_entity_data, yaml_value_kind
from .types import DirectoryValidationResult, RelationshipValidationResult, ValidationResult
from .vault_policy import app_written_field_refusal, principle_under_both_keys_refusal

logger = get_logger("skuel.services.ingestion.validator")


def _by_count_desc(item: tuple[str, int]) -> int:
    """Sort key for (uid, count) tuples - descending by count."""
    return -item[1]


def validate_uid_format(
    entity_type: EntityType | NonEntityDomain,
    data: dict[str, Any],
    file_path: Path,
) -> Result[None]:
    """
    Validate an explicit ``uid:`` against the uid grammar's authored shape.

    The uid must be lowercase ``[a-z0-9._-]`` in the shape ``{prefix}.{slug}`` or
    ``{prefix}.{ns}.{slug}``, with the prefix of its entity type
    (``uid_grammar.authored_uid_problem``). Every type is checked, ``user_entry``
    included. A file with no ``uid:`` passes here; the uid its file name gives is
    checked where it is made (``preparer.generate_uid``).

    Args:
        entity_type: EntityType | NonEntityDomain enum value
        data: Parsed frontmatter/YAML data (before preparation)
        file_path: Source file path (for error context)

    Returns:
        Result[None] - Ok if valid or no explicit uid, Fail naming the broken rule
    """
    raw_uid = data.get("uid")
    if raw_uid is None:
        return Result.ok(None)

    raw_uid = str(raw_uid).strip()
    if not raw_uid:
        return Result.ok(None)

    config: EntityIngestionConfig | None = ENTITY_CONFIGS.get(entity_type)
    if not config:
        return Result.ok(None)

    problem = authored_uid_problem(raw_uid, config.uid_prefix)
    if problem is None:
        return Result.ok(None)
    return Result.fail(
        Errors.validation(
            f"{problem} ({entity_type.value})",
            field="uid",
            user_message=(
                f"File {file_path.name}: {problem}. "
                f"Example: '{config.uid_prefix}.{slugify(file_path.stem) or 'my-note'}'"
            ),
        )
    )


def validate_required_fields(
    entity_type: EntityType | NonEntityDomain,
    data: dict[str, Any],
    file_path: Path,
) -> Result[None]:
    """
    Validate that all required fields are present for the entity type.

    Fail-fast validation ensures clear errors before Neo4j operations.
    Called BEFORE prepare_entity_data.

    Args:
        entity_type: EntityType | NonEntityDomain enum value
        data: Entity data dictionary to validate
        file_path: Source file path (for error context)

    Returns:
        Result[None] - Ok if valid, Fail with validation error if missing fields
    """
    config = ENTITY_CONFIGS.get(entity_type)
    if not config:
        return Result.fail(
            Errors.validation(
                f"Unknown entity type: {entity_type.value}",
                field="type",
                user_message=f"File {file_path.name} has unsupported type '{entity_type.value}'",
            )
        )

    if not config.required_fields:
        return Result.ok(None)

    missing_fields: list[str] = []
    for field in config.required_fields:
        # Check if field exists and has a truthy value
        # Special handling: 'content' can come from body, 'title' can be generated
        if field == "content":
            # Content will be populated from markdown body - skip validation here
            # It's validated after prepare_entity_data
            continue
        if field == "title" or field == "name":
            # Title/name can be auto-generated from filename - skip validation here
            continue

        if field not in data or data[field] is None or data[field] == "":
            missing_fields.append(field)

    if missing_fields:
        fields_str = ", ".join(f"'{f}'" for f in missing_fields)
        return Result.fail(
            Errors.validation(
                f"Missing required fields: {fields_str}",
                field=missing_fields[0],  # Primary field for error
                user_message=(
                    f"File {file_path.name} ({entity_type.value}) is missing required fields: {fields_str}. "
                    f"Please add these fields to the frontmatter or YAML content."
                ),
            )
        )

    return Result.ok(None)


def validate_entity_data(
    entity_type: EntityType | NonEntityDomain,
    entity_data: dict[str, Any],
    file_path: Path,
) -> Result[None]:
    """
    Validate prepared entity data: app-written fields, a choice's two principle keys,
    enum vocabulary, status legality, door policy, required fields.

    Called AFTER prepare_entity_data — defaults are applied, auto-generated
    fields are present, and ``canonicalize_enum_values`` has already resolved
    everything the read boundary sanctions: casing, each enum's own
    ``from_string`` aliases (``status: pending`` → ``draft``), and the
    authored ``none`` absence marker (→ ``None``, skipped here as absent).

    The vocabulary gate rejects in EVERY vault, unlike the per-vault posture
    for dangling MOC links: a dangling link is a plan that resolves when its
    target is authored, while a non-member enum value never becomes valid —
    persisted, it hides from every exact-match filter until a data migration
    (the 2026-08 event_type cleanup). The 2026-07-23 severity ruling already
    classifies it as a content fault (reported ignored-with-reason by the
    vault-sync doors, never a sync error). Every other value a node's read would
    refuse — an unparseable ``created_at`` or ``due_date``, a ``tags`` that is not a
    list — is refused at the write, by the read's own rule (``to_neo4j_patch``), and
    reported against its file the same way. USER_ENTRY files are
    exempt from the gate: their ADR-054 door owns their frontmatter with
    alias-aware parsers ("in process" → active) and fails loudly on genuine
    garbage — a literal gate here would reject on the batch path what
    single-file UserEntry ingestion accepts.

    Membership is not legality: ``status: completed`` is a real ``EntityStatus``
    and still meaningless on a Principle. The per-type legality rule lives with
    the status-guarded write (ADR-087) and the bulk vault upsert bypasses that
    write entirely, so this door asks the same question pre-persist via
    :func:`core.services.completion_stamp.validate_status_target`.

    Args:
        entity_type: EntityType | NonEntityDomain enum value
        entity_data: Prepared entity data (after defaults applied)
        file_path: Source file path (for error context)

    Returns:
        Result[None] - Ok if valid, Fail with validation error if missing
    """
    # A field an app door alone writes is no line of a file (``vault_policy``): the
    # node write merges the keys a file names, so the file would replace what the
    # door wrote. Nor does a choice file name one principle under both of its keys.
    refusal = app_written_field_refusal(
        entity_type, entity_data
    ) or principle_under_both_keys_refusal(entity_type, entity_data)
    if refusal is not None:
        field_name, reason = refusal
        return Result.fail(
            Errors.validation(
                reason,
                field=field_name,
                user_message=f"File {file_path.name} ({entity_type.value}): {reason}.",
            )
        )

    # Category gate. ``domain`` is the category of an entity: a subject area. A
    # system domain (knowledge, tasks, ...) is a member of the enum and no
    # category, so this gate reads ``domain`` before the vocabulary gate does and
    # answers any other word with the list a category may come from, as the Goal
    # and Choice requests do (``Category``).
    authored_domain = entity_data.get("domain")
    if entity_type is not EntityType.USER_ENTRY and authored_domain is not None:
        allowed = [member.value for member in Domain.subject_areas()]
        if not isinstance(authored_domain, str) or authored_domain not in allowed:
            listed = ", ".join(allowed)
            return Result.fail(
                Errors.validation(
                    f"'domain' is a category, one of: {listed}; got {authored_domain!r}",
                    field="domain",
                    user_message=(
                        f"File {file_path.name} ({entity_type.value}): 'domain' is a category, "
                        f"one of: {listed}; got {authored_domain!r}. "
                        "Use a listed value, or write 'domain: none' for no category."
                    ),
                )
            )

    # Vocabulary gate — generic over the registry, so every field the casing
    # pass canonicalizes is also membership-checked (None = absent, skipped;
    # a present non-string is a non-member by definition). USER_ENTRY is
    # exempt, mirroring the batch door's UID-format carve-out: its ADR-054
    # branch validates its own frontmatter with ALIAS-AWARE parsers
    # (``_parse_status`` maps "in process" → active and fails loudly on
    # garbage), so a literal gate here would reject documented spellings on
    # the batch path that single-file UserEntry ingestion accepts —
    # splitting the doors (Codex #1003).
    if entity_type is not EntityType.USER_ENTRY:
        violations: list[str] = []
        violating_fields: list[str] = []
        for field_name, enum_cls in ENUM_FIELD_TYPES.items():
            value = entity_data.get(field_name)
            if value is None:
                continue
            member_values = {member.value for member in enum_cls}
            if isinstance(value, str) and value in member_values:
                continue
            violations.append(
                f"'{field_name}' must be one of: {', '.join(sorted(member_values))}; got {value!r}"
            )
            violating_fields.append(field_name)
        if violations:
            details = "; ".join(violations)
            return Result.fail(
                Errors.validation(
                    f"Non-member enum value(s): {details}",
                    field=violating_fields[0],
                    user_message=(
                        f"File {file_path.name} ({entity_type.value}): {details}. "
                        "Casing is normalized automatically — these values are outside the "
                        "field's vocabulary. Edit the file to use a listed value."
                    ),
                )
            )

    # Status-legality gate. The vocabulary gate above proves ``status`` names a
    # real ``EntityStatus`` member; it cannot know that COMPLETED is meaningless
    # for a Principle (``EntityType.PRINCIPLE.valid_statuses()`` is ACTIVE /
    # PAUSED / ARCHIVED). The Activity update chokepoints enforce that per-type
    # legality at the write (ADR-087), and the bulk vault upsert does not go
    # through them — so the file door enforces it here, pre-persist, by calling
    # the SAME check rather than keeping a second copy of the rule. That check
    # reads only the ``status`` key, so handing it the prepared entity data asks
    # exactly the legality question and nothing else. ``NonEntityDomain`` types have
    # no ``valid_statuses()`` and are skipped rather than crashed on; USER_ENTRY
    # stays exempt for the reason given above.
    #
    # ``None`` is ABSENCE, not a value, exactly as the vocabulary gate reads it:
    # the authored ``none`` marker and an empty ``status:`` line both prepare to
    # a present key holding ``None``, and the entity reader supplies the type
    # default for a status that was never stored. Handing that key to a check
    # that tests membership of the key would refuse a file both gates admit.
    authored_status = entity_data.get("status")
    if (
        authored_status is not None
        and isinstance(entity_type, EntityType)
        and entity_type is not EntityType.USER_ENTRY
    ):
        status_legality = validate_status_target(entity_type, entity_data)
        if status_legality.is_error:
            detail = status_legality.expect_error().message
            return Result.fail(
                Errors.validation(
                    detail,
                    field="status",
                    user_message=(
                        f"File {file_path.name} ({entity_type.value}): {detail}. "
                        "Edit the file to use a status this entity type has."
                    ),
                )
            )

    # Activity-Template offset gate. ``prepare_entity_data`` rewrote every
    # AUTHORABLE offset to its canonical dict and left the rest verbatim, so a
    # value that still does not parse here is one an author must fix. Gated for
    # the same reason as ``created_at`` above and with a worse failure if it is
    # not: the Neo4j mapper serializes any mapping, so a mistyped
    # ``due_offset: {day: 7}`` persists happily and the reader rebuilds it as a
    # zero offset — the template spawns an instance due TODAY, and the write
    # that stored it reported success.
    offset_fields = (
        TEMPLATE_OFFSET_FIELDS.get(entity_type, ()) if isinstance(entity_type, EntityType) else ()
    )
    for offset_field in offset_fields:
        authored_offset = entity_data.get(offset_field)
        if authored_offset is None or authored_offset_to_jsonable(authored_offset) is not None:
            continue
        return Result.fail(
            Errors.validation(
                f"Unparseable '{offset_field}': {authored_offset!r}",
                field=offset_field,
                user_message=(
                    f"File {file_path.name} ({entity_type.value}): '{offset_field}' must be a "
                    f"mapping of whole numbers keyed by {', '.join(sorted(OFFSET_KEYS))} "
                    f"(e.g. {offset_field}: {{days: 7}}); got {authored_offset!r}. "
                    "Fix or remove the line — omitting it leaves the offset unset."
                ),
            )
        )

    # An online event needs a URL. A vault Event file is written past the Events
    # service, and a template's spawn builds its Event directly; both pass by
    # ``EventCreateRequest``, which holds this rule for an in-app create, so this
    # door holds it for both files.
    if entity_type in (EntityType.EVENT, EntityType.EVENT_TEMPLATE) and (
        entity_data.get("is_online") and not entity_data.get("meeting_url")
    ):
        return Result.fail(
            Errors.validation(
                f"{ONLINE_URL_REQUIRED}: 'meeting_url' is missing or empty",
                field="meeting_url",
                user_message=(
                    f"File {file_path.name} ({entity_type.value}): 'meeting_url' is required "
                    "when 'is_online' is true. Add the URL, or set 'is_online: false'."
                ),
            )
        )
    # Activity-Template copy caps. A template is authored only in the content
    # vault (ADR-091 S8), and its spawn copies text onto the instance past the
    # create request a user's own create passes, so each copied text field must
    # fit that request's cap (``copied_text_caps``, derived from the models).
    if isinstance(entity_type, EntityType) and entity_type.is_activity_template():
        over_cap = [
            (name, len(value), cap)
            for name, cap in copied_text_caps(entity_type).items()
            if isinstance(value := entity_data.get(name), str) and len(value) > cap
        ]
        if over_cap:
            details = "; ".join(
                f"'{name}' is {length} characters; its cap is {cap}"
                for name, length, cap in over_cap
            )
            return Result.fail(
                Errors.validation(
                    f"Text over the spawned instance's cap: {details}",
                    field=over_cap[0][0],
                    user_message=(
                        f"File {file_path.name} ({entity_type.value}): {details}. "
                        "A spawned instance copies this text, so shorten it to fit."
                    ),
                )
            )

    # An exercise is curriculum, owned by no user (ADR-091 S2, S4): CURRICULUM is
    # the one scope, and the vault refuses any other value rather than store a
    # scope no reader understands.
    if entity_type is EntityType.EXERCISE:
        scope = entity_data.get("scope")
        if scope != ExerciseScope.CURRICULUM.value:
            return Result.fail(
                Errors.validation(
                    f"Ingested exercises must have scope 'curriculum', got '{scope}'",
                    field="scope",
                    user_message=(
                        f"File {file_path.name}: exercise scope '{scope}' does not exist. "
                        "Every exercise is shared curriculum content — use "
                        "'scope: curriculum' (or omit the field)."
                    ),
                )
            )

    config = ENTITY_CONFIGS.get(entity_type)
    if not config or not config.required_fields:
        return Result.ok(None)

    missing_fields: list[str] = []
    for field in config.required_fields:
        value = entity_data.get(field)
        if value is None or (isinstance(value, str) and value.strip() == ""):
            missing_fields.append(field)

    if missing_fields:
        fields_str = ", ".join(f"'{f}'" for f in missing_fields)
        return Result.fail(
            Errors.validation(
                f"Entity missing required fields after preparation: {fields_str}",
                field=missing_fields[0],
                user_message=(
                    f"File {file_path.name} ({entity_type.value}) could not provide required fields: {fields_str}. "
                    f"For 'content', ensure the markdown body is not empty. "
                    f"For 'title'/'name', add it to frontmatter or ensure filename is valid."
                ),
            )
        )

    return Result.ok(None)


async def validate_file(  # skuel-lint: disable=SKUEL029 -- public validation API: awaited via UnifiedIngestionService.validate_file delegation + tests; sibling validate_directory is async
    file_path: Path,
    default_user_uid: UserUID,
    max_file_size_bytes: int | None = None,
) -> Result[ValidationResult]:
    """
    Validate a file without persisting to Neo4j (dry-run mode).

    Performs all parsing, type detection, and validation that would occur
    during ingestion, but stops before writing to the database. Use this
    to preview what would be ingested and catch errors early.

    Args:
        file_path: Path to file to validate
        default_user_uid: Default user UID for multi-tenant entities
        max_file_size_bytes: Maximum file size (optional, uses default if None)

    Returns:
        Result[ValidationResult] with validation details and prepared data preview
    """
    errors: list[str] = []
    warnings: list[str] = []

    try:
        if not file_path.exists():
            return Result.ok(
                ValidationResult(
                    valid=False,
                    file_path=str(file_path),
                    entity_type="unknown",
                    uid="",
                    errors=[f"File not found: {file_path}"],
                )
            )

        # Detect format
        try:
            file_format = detect_format(file_path)
        except ValueError as e:
            return Result.ok(
                ValidationResult(
                    valid=False,
                    file_path=str(file_path),
                    entity_type="unknown",
                    uid="",
                    errors=[str(e)],
                )
            )

        # Parse file
        if file_format == "markdown":
            if max_file_size_bytes:
                parse_result = parse_markdown(file_path, max_file_size_bytes)
            else:
                parse_result = parse_markdown(file_path)
            if parse_result.is_error:
                return Result.ok(
                    ValidationResult(
                        valid=False,
                        file_path=str(file_path),
                        entity_type="unknown",
                        uid="",
                        format=file_format,
                        errors=[str(parse_result.expect_error())],
                    )
                )
            data, body = parse_result.value
        else:  # yaml
            if max_file_size_bytes:
                yaml_result = parse_yaml(file_path, max_file_size_bytes)
            else:
                yaml_result = parse_yaml(file_path)
            if yaml_result.is_error:
                return Result.ok(
                    ValidationResult(
                        valid=False,
                        file_path=str(file_path),
                        entity_type="unknown",
                        uid="",
                        format=file_format,
                        errors=[str(yaml_result.expect_error())],
                    )
                )
            data = yaml_result.value
            body = None

        # Detect entity type
        try:
            entity_type = detect_entity_type(data, file_path)
        except ValueError as e:
            return Result.ok(
                ValidationResult(
                    valid=False,
                    file_path=str(file_path),
                    entity_type="unknown",
                    uid="",
                    format=file_format,
                    errors=[str(e)],
                )
            )

        config = ENTITY_CONFIGS.get(entity_type)
        if not config:
            return Result.ok(
                ValidationResult(
                    valid=False,
                    file_path=str(file_path),
                    entity_type=entity_type.value,
                    uid="",
                    format=file_format,
                    errors=[f"Unsupported entity type: {entity_type.value}"],
                )
            )

        # Validate UID format before preparation
        uid_result = validate_uid_format(entity_type, data, file_path)
        if uid_result.is_error:
            errors.append(uid_result.expect_error().display_message)

        # Validate required fields before preparation
        validation_result = validate_required_fields(entity_type, data, file_path)
        if validation_result.is_error:
            errors.append(validation_result.expect_error().display_message)

        # Prepare entity data (even if validation failed, to show what would be created)
        try:
            entity_data = prepare_entity_data(entity_type, data, body, file_path, default_user_uid)
        except DATA_CONVERSION_EXCEPTIONS as e:
            errors.append(f"Failed to prepare entity data: {e}")
            return Result.ok(
                ValidationResult(
                    valid=False,
                    file_path=str(file_path),
                    entity_type=entity_type.value,
                    uid="",
                    format=file_format,
                    errors=errors,
                )
            )

        # Validate entity data after preparation
        validation_result = validate_entity_data(entity_type, entity_data, file_path)
        if validation_result.is_error:
            errors.append(validation_result.expect_error().display_message)

        # Extract relationship targets for preview
        relationship_targets: dict[str, list[str]] = {}
        if config.relationship_config:
            for key in config.relationship_config:
                if key in entity_data:
                    targets = entity_data[key]
                    if isinstance(targets, list):
                        relationship_targets[key] = targets
                    elif isinstance(targets, str):
                        relationship_targets[key] = [targets]

        # Add warnings for potential issues
        if not entity_data.get("title") and not entity_data.get("name"):
            warnings.append("No title or name - will use filename as fallback")

        # Fail-fast: a user-owned entity may omit user_uid (it takes the default owner),
        # but an explicit user_uid must be a user uid (`user_{16 hex}`). A username or a
        # colon/dot form is rejected here rather than silently persisted as an
        # unreachable owner.
        explicit_user_uid = entity_data.get("user_uid")
        if (
            config.requires_user_uid
            and explicit_user_uid is not None
            and not is_generated_uid(str(explicit_user_uid), "user")
        ):
            errors.append(
                f"Non-canonical user_uid '{explicit_user_uid}': a user uid is 'user_' and "
                "16 hex digits (an account's uid, e.g. user_3f9a0c41d2e87b65 — never a "
                "username). Omit user_uid to take the default owner."
            )

        return Result.ok(
            ValidationResult(
                valid=len(errors) == 0,
                file_path=str(file_path),
                entity_type=entity_type.value,
                uid=entity_data.get("uid", ""),
                title=entity_data.get("title") or entity_data.get("name"),
                format=file_format,
                warnings=warnings,
                errors=errors,
                prepared_data=entity_data,
                relationship_targets=relationship_targets,
            )
        )

    except Exception as e:  # safety-net: catch unexpected errors
        logger.error(f"Validation failed for {file_path}: {e}", exc_info=True)
        return Result.ok(
            ValidationResult(
                valid=False,
                file_path=str(file_path),
                entity_type="unknown",
                uid="",
                errors=[f"Unexpected error: {e}"],
            )
        )


async def validate_directory(
    directory: Path,
    default_user_uid: UserUID,
    pattern: str = "*",
    max_concurrent: int = DEFAULT_MAX_CONCURRENT_PARSING,
    max_file_size_bytes: int | None = None,
) -> Result[DirectoryValidationResult]:
    """
    Validate all files in a directory without persisting (dry-run mode).

    Uses PARALLEL validation for faster processing of large directories.

    Args:
        directory: Directory to validate
        default_user_uid: Default user UID for multi-tenant entities
        pattern: Glob pattern for file matching (default: all files)
        max_concurrent: Maximum concurrent validation operations (default: 20)
        max_file_size_bytes: Maximum file size (optional)

    Returns:
        Result[DirectoryValidationResult] with validation results for all files
    """
    start_time = datetime.now()

    if not directory.exists():
        return Result.fail(Errors.not_found("Directory", directory))

    # Collect files using shared logic from batch module
    all_files = collect_files(directory, pattern)

    if not all_files:
        return Result.ok(
            DirectoryValidationResult(
                total_files=0,
                valid_files=0,
                invalid_files=0,
                results=[],
                duration_seconds=0.0,
            )
        )

    logger.info(
        f"Validating {len(all_files)} files from {directory} (max_concurrent={max_concurrent})"
    )

    # PARALLEL VALIDATION: Process all files concurrently with semaphore limiting
    semaphore = asyncio.Semaphore(max_concurrent)

    async def validate_with_semaphore(file_path: Path) -> ValidationResult:
        async with semaphore:
            result = await validate_file(file_path, default_user_uid, max_file_size_bytes)
            if result.is_ok:
                return result.value
            else:
                return ValidationResult(
                    valid=False,
                    file_path=str(file_path),
                    entity_type="unknown",
                    uid="",
                    errors=[str(result.expect_error())],
                )

    validation_tasks = [validate_with_semaphore(fp) for fp in all_files]
    results: list[ValidationResult] = await asyncio.gather(*validation_tasks)

    valid_count = sum(1 for r in results if r.valid)
    invalid_count = len(results) - valid_count

    duration = (datetime.now() - start_time).total_seconds()

    return Result.ok(
        DirectoryValidationResult(
            total_files=len(all_files),
            valid_files=valid_count,
            invalid_files=invalid_count,
            results=results,
            duration_seconds=duration,
        )
    )


async def validate_relationship_targets(
    entities: list[dict[str, Any]],
    relationship_config: dict[str, Any],
    write_backend: IngestionWriteOperations,
    known_uids_by_label: dict[str, set[str]] | None = None,
) -> Result[RelationshipValidationResult]:
    """
    Validate that every relationship target resolves — either it already exists
    in Neo4j, or it is another entity being ingested in THIS same sync.

    Call this before ingestion to catch genuinely-missing targets early (typos,
    cross-vault references). A target that points at a same-sync sibling is NOT
    missing: the two-phase ingest persists ALL nodes before ANY relationships, so
    a same-sync forward reference resolves on this pass. Pass
    ``known_uids_by_label`` (the payload's own UIDs, grouped by the labels each
    node will carry) so the pre-check stays truthful and never false-alarms on
    that ordering.

    The payload check is **label-scoped**, mirroring both the existing-graph
    query (``find_existing_uids_for_label``) and the Phase-2 relationship Cypher,
    which does ``MATCH (target:{target_label} {uid})``. A same-sync UID counts
    only under the label Phase 2 will actually match — so a mis-labelled
    reference (e.g. ``uses_kus: [ps.some-step]`` targeting a same-sync PathStep,
    label ``Ku``) still warns instead of silently dropping the edge.

    Args:
        entities: List of prepared entity dicts (with connections.* keys)
        relationship_config: Relationship configuration from ENTITY_CONFIGS
        write_backend: Ingestion write backend (existence Cypher lives below the
            boundary, ADR-044)
        known_uids_by_label: For each Neo4j label, the UIDs of same-sync entities
            that will carry it (each node lands under its domain label AND the
            base ``Entity`` label). A target is valid before it hits the graph
            only if it appears under the relationship's ``target_label``.
            ``None`` = validate against the graph only (legacy behaviour).

    Returns:
        Result[RelationshipValidationResult] with validation details

    Example:
        result = await validate_relationship_targets(
            entities=[{"uid": "ku.test", "connections.requires": ["ku.prereq"]}],
            relationship_config=ENTITY_CONFIGS[EntityType.PATH_STEP].relationship_config,
            write_backend=write_backend,
            known_uids_by_label={"Ku": {"ku.test", "ku.prereq"}, "Entity": {"ku.test", "ku.prereq"}},
        )
        if not result.value.valid:
            logger.warning(f"Missing targets: {result.value.missing_uids}")
    """
    validation = RelationshipValidationResult(valid=True)

    if not relationship_config or not entities:
        return Result.ok(validation)

    # Collect all referenced UIDs by their target label
    uids_by_label: dict[str, set[str]] = {}

    # Track which entity references which UIDs (for error reporting)
    references: list[tuple[str, str, str]] = []  # (source_uid, target_uid, target_label)

    for entity in entities:
        source_uid = entity.get("uid", "unknown")

        for field_name, config in relationship_config.items():
            targets = entity.get(field_name, [])
            if not targets:
                continue

            # Ensure targets is a list
            if isinstance(targets, str):
                targets = [targets]

            target_label = config.get("target_label", "Unknown")

            for target_uid in targets:
                validation.total_references += 1

                if target_label not in uids_by_label:
                    uids_by_label[target_label] = set()
                uids_by_label[target_label].add(target_uid)

                references.append((source_uid, target_uid, target_label))

    if not uids_by_label:
        return Result.ok(validation)

    # Query Neo4j to find which UIDs exist. The label is derived from
    # ENTITY_CONFIGS (trusted); the existence Cypher lives in the write backend
    # below the boundary (ADR-044).
    existing_uids: set[str] = set()

    try:
        for label, uids in uids_by_label.items():
            existing_uids.update(
                await write_backend.find_existing_uids_for_label(NeoLabel(label), list(uids))
            )

    except NEO4J_EXCEPTIONS as e:
        logger.error(f"Failed to validate relationship targets: {e}")
        return Result.fail(
            Errors.database(
                operation="validate_relationship_targets",
                message=f"Failed to validate relationship targets: {e}",
            )
        )

    # Check each reference against the graph AND this sync's own payload — a
    # same-sync sibling counts as present because all nodes persist before any
    # relationship (two-phase ingest), so the forward reference resolves. The
    # payload check is label-scoped to match Phase-2's MATCH (target:{label}):
    # a same-sync UID validates only under the label the edge Cypher will look
    # for, so a mis-labelled reference still warns.
    payload_by_label = known_uids_by_label or {}
    empty: set[str] = set()
    for source_uid, target_uid, target_label in references:
        same_sync_targets = payload_by_label.get(target_label, empty)
        if target_uid in existing_uids or target_uid in same_sync_targets:
            validation.valid_references += 1
        else:
            validation.add_missing(source_uid, target_uid)
            validation.valid = False

    # Generate warnings for frequently referenced missing UIDs
    if validation.missing_uids:
        uid_counts: dict[str, int] = {}
        for targets in validation.missing_by_entity.values():
            for target in targets:
                uid_counts[target] = uid_counts.get(target, 0) + 1

        for uid, count in sorted(uid_counts.items(), key=_by_count_desc):
            if count > 1:
                validation.warnings.append(
                    f"'{uid}' referenced by {count} entities but does not exist"
                )

    return Result.ok(validation)


_VALID_POLARITIES = {-1, 0, 1}
_VALID_TEMPORALITIES = {"minutes", "hours", "days", "chronic"}
# "inferred-approved" = machine-suggested edge an admin approved: the
# /admin/prereq-suggestions queue renders the YAML with this stamp, and the
# admin copies it into the vault
_VALID_SOURCES = {"self_observation", "research", "teacher", "clinical", "inferred-approved"}


def validate_edge_data(data: dict[str, Any]) -> Result[None]:
    """
    Validate that edge data has all required fields and valid values.

    Required: from, to, relationship
    Optional: confidence (0.0-1.0), polarity (-1/0/1),
              temporality (minutes/hours/days/chronic),
              source (self_observation/research/teacher/clinical/inferred-approved)

    Args:
        data: Parsed edge YAML data

    Returns:
        Result[None] - Ok if valid, Fail with validation error
    """
    errors: list[str] = []

    # Required fields. Colon-spelled endpoints are rejected here: no node uid
    # holds a colon, so a colon endpoint would reach the edge writer and report
    # a confusing "not found" instead of naming the authoring mistake.
    for endpoint_field in ("from", "to"):
        endpoint = data.get(endpoint_field)
        if endpoint is None or endpoint == "":
            errors.append(f"Missing required field: '{endpoint_field}'")
        elif not isinstance(endpoint, str):
            errors.append(
                f"'{endpoint_field}' must be text (an entity UID), not {yaml_value_kind(endpoint)}"
            )
        elif ":" in endpoint:
            errors.append(
                f"'{endpoint_field}: {endpoint}' uses the retired colon spelling "
                f"— author the stored dot form"
            )
    relationship = data.get("relationship")
    if relationship is None or relationship == "":
        errors.append("Missing required field: 'relationship'")
    elif not isinstance(relationship, str):
        errors.append(
            f"'relationship' must be text (a relationship name), not {yaml_value_kind(relationship)}"
        )
    elif not RelationshipName.is_valid(relationship):
        errors.append(f"Unknown relationship type: '{relationship}'")
    elif RelationshipName(relationship).is_access_relationship():
        # Who owns, sees or belongs to something is written by the door that
        # grants it, never by an Edge file (ADR-070 Decision 11). The edge writer
        # also binds both ends to :Entity, so no :User or :Group end is reached
        # by any type; this refuses the access types between two entities too.
        errors.append(
            f"'{relationship}' cannot be authored in an Edge file — ownership, "
            "sharing and membership are written by the door that grants them"
        )

    # Optional field validation
    confidence = data.get("confidence")
    if confidence is not None:
        try:
            conf_val = float(confidence)
            if not 0.0 <= conf_val <= 1.0:
                errors.append(f"confidence must be 0.0-1.0, got {conf_val}")
        except TypeError, ValueError:
            errors.append(f"confidence must be a number, got '{confidence}'")

    polarity = data.get("polarity")
    if polarity is not None:
        try:
            pol_val = int(polarity)
            if pol_val not in _VALID_POLARITIES:
                errors.append(f"polarity must be -1, 0, or 1, got {pol_val}")
        except TypeError, ValueError:
            errors.append(f"polarity must be an integer, got '{polarity}'")

    temporality = data.get("temporality")
    if temporality is not None:
        if not isinstance(temporality, str):
            errors.append(
                f"'temporality' must be text (one of {', '.join(sorted(_VALID_TEMPORALITIES))}), "
                f"not {yaml_value_kind(temporality)}"
            )
        elif temporality not in _VALID_TEMPORALITIES:
            errors.append(
                f"temporality must be one of {sorted(_VALID_TEMPORALITIES)}, got '{temporality}'"
            )

    source = data.get("source")
    if source is not None:
        if not isinstance(source, str):
            errors.append(
                f"'source' must be text (one of {', '.join(sorted(_VALID_SOURCES))}), "
                f"not {yaml_value_kind(source)}"
            )
        elif source not in _VALID_SOURCES:
            errors.append(f"source must be one of {sorted(_VALID_SOURCES)}, got '{source}'")

    if errors:
        return Result.fail(
            Errors.validation(
                "; ".join(errors),
                field="edge",
                user_message=f"Edge validation failed: {'; '.join(errors)}",
            )
        )

    return Result.ok(None)


__all__ = [
    "validate_directory",
    "validate_edge_data",
    "validate_entity_data",
    "validate_file",
    "validate_relationship_targets",
    "validate_required_fields",
    "validate_uid_format",
]
