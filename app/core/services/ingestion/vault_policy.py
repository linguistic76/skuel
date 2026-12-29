"""
Vault Policy — what a vault file may write, by the kind of vault it lives in
=============================================================================

Each vault holds one side of SKUEL and refuses the other's files (ADR-070
Decision 11, ADR-091):

- **The content vault** is curriculum's one door and no learner's vault. It
  ingests the curriculum types, the curated resources, Edge files and Group files
  (``CONTENT_VAULT_TYPES``). A type a person owns — an Activity, a note, a life
  path — is refused, and its reason says where the file belongs.
- **A personal vault** belongs to one user. It ingests the six Activity types, the
  user's ``life_path`` and ``user_entry`` notes (journals, fulfilled assignments,
  knowledge notes) (``PERSONAL_VAULT_TYPES``). An Edge file, a Group file and every
  curriculum type belong to the content vault and are refused.
- **No vault** syncs a record the app writes as a learner works
  (``APP_RECORDED_TYPES``).

- **No file** authors a field an app door alone writes (``APP_WRITTEN_FIELDS``): a
  choice's ``reviews`` are added on the choice's page, each dated when it is added.
  A file that names one is refused whole, so a sync never replaces what the door
  wrote.
- **No choice file** names one principle under both ``connections.informing_principles``
  and ``connections.went_against``: a choice holds one of the two links to a principle,
  and the file would not say which.

A refused file is reported as ignored-with-reason and writes nothing — never
half-written. A personal vault narrows two things more:

- **Whose identity it has.** A personal file never authors a ``uid:`` line — uids
  share one namespace across every user and the curriculum, so two learners
  writing ``uid: task.morning-run`` would collide; a file that has one is refused,
  and the reason tells its author to remove the line. A personal Activity or
  life-path file has its own uid (``task_{16 hex}``, the API's shape) —
  derived from its owner and path, so the first sync and any re-sync agree whether
  or not a tracker row landed — and keeps it through its tracker row, so a rename
  keeps the entity and two users with the same filename hold two entities. An
  authored ``{prefix}.{ns}.{slug}`` belongs to the content vault, which also keeps
  ``{prefix}.{file stem}`` for a file without one. ``user_entry`` has its own
  path-keyed identity (``UnifiedIngestionService._resolve_prior_user_entry_uid``).
- **What it may link.** A personal file's frontmatter targets are its owner's or
  unowned published content — the link-edge guard's rule (``partition_link_edges``), applied
  before the node lands so no foreign uid reaches a property either. A refused
  target is reported exactly as a missing one.

Two rules hold for every vault and live where the write is: the node upsert never
changes a node's owner (``bulk_upsert_backend.build_node_upsert_template``), and an
Edge file joins two entities (``IngestionWriteBackend.ingest_edge``).

See: /docs/decisions/ADR-070-bidirectional-vault-bridge.md,
     /docs/decisions/ADR-091-one-door-for-curriculum.md,
     /docs/decisions/ADR-085-ownership-read-enforcement-contract.md
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from core.models.enums.entity_enums import ContentOrigin, EntityType, NonEntityDomain
from core.services.mixins.link_edge_guard import LinkEdge, partition_link_edges
from core.services.vault.vault_descriptor import VaultKind
from core.utils.result_simplified import Result
from core.utils.uid_grammar import UidVerdict, classify, hashed_uid

from .config import ENTITY_CONFIGS

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from core.ingestion.ingestion_types import RelationshipConfig, UnstorableValue
    from core.ports.ingestion_protocols import IngestionWriteOperations

    from .ingestion_tracker import IngestionTracker

# The six Activity types plus the user's own life path and notes — derived from the
# enum's activity trait, so a seventh Activity type is personal by construction.
PERSONAL_VAULT_TYPES: Final[frozenset[EntityType]] = frozenset(
    {member for member in EntityType if member.is_activity()}
    | {EntityType.USER_ENTRY, EntityType.LIFE_PATH}
)

# The personal types a uid-less file mints its own identity for. ``user_entry`` is
# not one: its notes already take a path-keyed identity through their own door.
MINTED_IDENTITY_TYPES: Final[frozenset[EntityType]] = PERSONAL_VAULT_TYPES - {EntityType.USER_ENTRY}

_PERSONAL_TYPE_NAMES: Final = ", ".join(sorted(member.value for member in PERSONAL_VAULT_TYPES))

# What the content vault ingests besides Edge files: every file-ingestible curriculum
# and curated type, and Group files.
_CONTENT_VAULT_ORIGINS: Final = frozenset({ContentOrigin.CURRICULUM, ContentOrigin.CURATED})
CONTENT_VAULT_TYPES: Final[frozenset[EntityType | NonEntityDomain]] = frozenset(
    member
    for member in ENTITY_CONFIGS
    if member is NonEntityDomain.GROUP
    or (isinstance(member, EntityType) and member.content_origin() in _CONTENT_VAULT_ORIGINS)
)

# Records the app writes as a learner works — no vault syncs one.
APP_RECORDED_TYPES: Final[frozenset[EntityType]] = frozenset({EntityType.INTERACTION})


def _app_recorded_reason(entity_type: EntityType) -> str:
    return (
        f"'type: {entity_type.value}' is recorded by the app as a learner works — no vault syncs it"
    )


# A field an app door alone writes, by type, with where its values are added. A node
# write merges the keys its file names, so a file naming one would replace the stored
# value with its own.
APP_WRITTEN_FIELDS: Final[dict[EntityType, dict[str, str]]] = {
    EntityType.CHOICE: {"reviews": "a choice's reviews are added on the choice's page"},
}


def app_written_field_refusal(
    entity_type: EntityType | NonEntityDomain,
    # boundary: one prepared vault file's fields
    entity_data: Mapping[str, Any],
) -> tuple[str, str] | None:
    """The first field of the file that only an app door writes, with why the file is
    refused; ``None`` when it names none.

    The key alone refuses the file, whatever it holds: an empty ``reviews:`` line
    would clear the log as surely as a list would replace it.
    """
    if not isinstance(entity_type, EntityType):
        return None
    for field, where in APP_WRITTEN_FIELDS.get(entity_type, {}).items():
        if field in entity_data:
            return field, f"'{field}' is not a line a file can hold: {where}. Remove the line"
    return None


def principle_under_both_keys_refusal(
    entity_type: EntityType | NonEntityDomain,
    # boundary: one prepared vault file's fields
    entity_data: Mapping[str, Any],
) -> tuple[str, str] | None:
    """The field and the reason a choice file is refused for naming one principle both as
    informing the choice and as gone against; ``None`` when it names none so.

    A choice holds at most one of the two links to a principle
    (``RelationshipName.replaces_reverse``). Written, such a file would leave whichever
    link the statement merges last, and say nothing. A target that is no uid names no
    principle, so one under both keys is warned of as any other is.
    """
    if entity_type is not EntityType.CHOICE:
        return None
    informing = set(_targets(entity_data.get("connections.informing_principles")))
    for principle in _targets(entity_data.get("connections.went_against")):
        if principle in informing and classify(principle) is UidVerdict.FITS:
            return (
                "connections.went_against",
                f"'{principle}' is under both 'connections.informing_principles' and "
                "'connections.went_against': a principle informed this choice or the choice "
                "went against it, not both. Remove it from one",
            )
    return None


def content_vault_refusal(entity_type: EntityType | NonEntityDomain | None) -> str | None:
    """Why the content vault refuses this file, or ``None`` when it ingests it.

    ``entity_type`` is ``None`` for an Edge file, which the content vault ingests. The
    content vault is curriculum's one door and no learner's vault (ADR-091): every
    personal type is refused with where it belongs, and so is a record the app writes.
    """
    if not isinstance(entity_type, EntityType):
        return None
    if entity_type in APP_RECORDED_TYPES:
        return _app_recorded_reason(entity_type)
    if entity_type is EntityType.USER_ENTRY:
        return (
            "a note belongs in its author's personal vault — to keep it here as a plain "
            "note the sync sets aside, remove its 'type:' line"
        )
    if entity_type is EntityType.LIFE_PATH:
        return "a life path belongs in its owner's personal vault"
    if entity_type.is_activity():
        return (
            f"'type: {entity_type.value}' is a learner's own and belongs in a personal "
            "vault — the practice a step asks of its learners is a "
            f"'type: {entity_type.template_type().value}' file"
        )
    return None


def personal_vault_refusal(
    entity_type: EntityType | NonEntityDomain | None,
    data: Mapping[str, Any],  # boundary: parsed YAML frontmatter — heterogeneous by authoring
) -> str | None:
    """Why a personal vault refuses this file, or ``None`` when it ingests it.

    ``entity_type`` is ``None`` for an Edge file. ``data`` is the file's parsed
    frontmatter — read for a ``uid:`` line, which no personal file may author, and
    to name a typeless ``moc: true`` map, which the detector types as a PathStep, so
    its author learns how to keep it personal.
    """
    if entity_type is None:
        return (
            "Edge files are synced from the content vault only — link your own "
            "entities with a 'connections:' line in a file's frontmatter"
        )
    if entity_type in PERSONAL_VAULT_TYPES:
        if "uid" in data:
            return (
                "a personal file never sets its own uid — remove the 'uid:' line; its "
                "identity comes from you and the file's place in your vault"
            )
        return None
    if isinstance(entity_type, EntityType) and entity_type in APP_RECORDED_TYPES:
        return _app_recorded_reason(entity_type)
    if entity_type is NonEntityDomain.GROUP:
        return "Group files are synced from the content vault only"
    if entity_type is EntityType.PATH_STEP and not data.get("type") and data.get("moc") is True:
        return (
            "a 'moc: true' file with no type is a PathStep, which is curriculum — "
            "for a personal map add 'type: user_entry' and 'pipeline: knowledge'"
        )
    if entity_type in CONTENT_VAULT_TYPES:
        return (
            f"'type: {entity_type.value}' is synced from the content vault only — a "
            f"personal vault syncs {_PERSONAL_TYPE_NAMES} files"
        )
    # A type no vault syncs: the ingest reports it as unsupported.
    return None


def vault_refusal(
    kind: VaultKind | None,
    entity_type: EntityType | NonEntityDomain | None,
    data: Mapping[str, Any],  # boundary: parsed YAML frontmatter — heterogeneous by authoring
) -> str | None:
    """Why the vault of ``kind`` refuses this file, or ``None``.

    The one verdict every door gives — the directory door's parse stage, the
    single-file door, and the sync preview, which runs that parse stage. ``kind`` is
    ``None`` when no vault governs the path (a minimal compose, a script outside
    every root): nothing is refused by kind there, as nothing is attributed by kind
    there either.
    """
    if kind is VaultKind.PERSONAL:
        return personal_vault_refusal(entity_type, data)
    if kind is VaultKind.CONTENT:
        return content_vault_refusal(entity_type)
    return None


def uid_in_use_reason(uid: str) -> str:
    """The refusal for a file whose uid names a node this vault cannot write.

    One sentence for every vault and every case — it never says whose node it is.
    """
    return (
        f"uid '{uid}' is already in use by an entity this vault does not own — author a "
        "different 'uid:' (a content-vault file), or remove the line"
    )


def unstorable_value_reason(value: UnstorableValue) -> str:
    """The refusal for a file holding a value its field's type cannot read.

    Nothing of the file was written: stored, the value would fail every read of
    its node, and every list that holds it — or, for a key that names no field, it
    would be a property nothing reads, and for a value no JSON answer can send, every
    answer that sends its node would fail.
    """
    if value.names_no_field:
        return f"{value.reason} — rename or remove each such line"
    if value.no_answer_sends:
        return (
            f"'{value.field}' holds {value.value!r:.80}, which no answer can send "
            f"({value.reason}) — fix or remove the line"
        )
    return (
        f"'{value.field}' holds {value.value!r:.80}, which that field cannot read "
        f"({value.reason}) — fix or remove the line"
    )


def missing_target_warning(source_uid: str, target_uid: str) -> str:
    """The warning for a frontmatter target that draws no edge.

    The same words whether the target names nothing, the wrong kind of entity, or
    another user's entity — so the warning never confirms that a uid exists.
    """
    return f"{source_uid}: relationship target '{target_uid}' does not exist — edge not created"


# ---------------------------------------------------------------------------
# Per-file identity
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrackedIdentity:
    """A file's tracker row uid, and what that uid names in the graph now.

    ``labels`` is empty when the uid names no node; ``owners`` is every owner the
    node has, in any of the three spellings.
    """

    uid: str
    labels: frozenset[str]
    owners: frozenset[str]


async def read_tracked_identities(
    tracker: IngestionTracker,
    reader: IngestionWriteOperations,
    files: Sequence[Path],
) -> Result[dict[str, TrackedIdentity]]:
    """The tracker's identity for each file, keyed by canonical path.

    A file with no row is absent. Fails closed: a failed read would otherwise mint
    a fresh uid for every file and duplicate each one's entity.
    """
    rows = await tracker.get_ingestion_metadata(list(files))
    if rows.is_error:
        return Result.fail(rows)
    uids = sorted({str(row.entity_uid) for row in rows.value.values()})
    if not uids:
        return Result.ok({})
    labels = await reader.get_node_labels_batch(uids)
    if labels.is_error:
        return Result.fail(labels)
    owners = await reader.get_owner_uids_batch(uids)
    if owners.is_error:
        return Result.fail(owners)
    return Result.ok(
        {
            path: TrackedIdentity(
                uid=str(row.entity_uid),
                labels=frozenset(labels.value.get(str(row.entity_uid), ())),
                owners=frozenset(owners.value.get(str(row.entity_uid), ())),
            )
            for path, row in rows.value.items()
        }
    )


def keeps_tracked_uid(entity_type: EntityType, owner_uid: str, tracked: TrackedIdentity) -> bool:
    """Whether a uid-less personal file of ``entity_type`` takes the uid its row tracks.

    Only while that uid still names a node of this type owned by this vault's owner
    alone. ``personal_file_uid`` decides a file's uid by it, and the move pre-pass's
    title pass pairs only a gone row whose uid it would keep, so a re-pointed row is
    never one the parse then refuses.
    """
    return ENTITY_CONFIGS[
        entity_type
    ].entity_label in tracked.labels and tracked.owners == frozenset({owner_uid})


def _derived_uid(prefix: str, owner_uid: str, canonical_path: str, step: int) -> str:
    """The ``step``-th uid a file at ``canonical_path`` may derive (0 is its own)."""
    if step == 0:
        return hashed_uid(prefix, owner_uid, canonical_path)
    return hashed_uid(prefix, owner_uid, canonical_path, str(step))


def personal_file_uid(
    entity_type: EntityType,
    file_path: Path,
    owner_uid: str,
    tracked: TrackedIdentity | None,
    *,
    held_elsewhere: frozenset[str] = frozenset(),
) -> str:
    """The uid a uid-less personal file takes: its tracked one, or its own derived one.

    The tracked uid is kept while ``keeps_tracked_uid`` holds — that is what carries an
    entity across a rename. Anything else — no row, a row from when the file was
    another type, an Edge file's identity, a node deleted in the app, a node someone
    else holds — gives the file the first uid of its path's sequence that another
    path's row does not hold: ``hashed_uid(prefix, owner, path)``, then
    ``hashed_uid(prefix, owner, path, "1")``, ``"2"``, … (``held_elsewhere``, read by
    ``read_uids_held_elsewhere``). A move keeps the uid its old path gave, so a new
    file at that path skips the moved file's uid instead of taking its entity. Two
    owners never derive the same uid.

    Derived, not random: a file whose row is lost derives its uid again — the same
    one when the file has not moved and took the first uid of its path's sequence,
    or a later one while the uids before it are still held elsewhere. A moved file
    whose row is lost is made again under its new path's uid, and the earlier node
    stays until it is removed.
    """
    if tracked is not None and keeps_tracked_uid(entity_type, owner_uid, tracked):
        return tracked.uid
    prefix = ENTITY_CONFIGS[entity_type].uid_prefix
    canonical = str(file_path.resolve())
    step = 0
    while (uid := _derived_uid(prefix, owner_uid, canonical, step)) in held_elsewhere:
        step += 1
    return uid


async def read_uids_held_elsewhere(
    tracker: IngestionTracker,
    files: Sequence[Path],
    owner_uid: str,
    identities: Mapping[str, TrackedIdentity],
) -> Result[frozenset[str]]:
    """The uids of each file's path sequence that a row at another path holds.

    The file's type is not known before its parse, so for each file and each type
    that mints its identity whose uid the parse would derive for it (every type for a
    file with no row; for a file with a row, every type its row is not kept for,
    ``keeps_tracked_uid``), the uids of its path's sequence are read until one no row
    at another path holds. A row at the file's own path is never "elsewhere", so a
    file whose node was deleted in the app is not moved past the uid its own row
    holds. A row at another path holding one is a moved file's, whose uid its old
    path gave; ``personal_file_uid`` skips them. Fails closed, as
    ``read_tracked_identities`` does.
    """
    pending: dict[str, tuple[str, str, int]] = {}
    for canonical in sorted({str(f.resolve()) for f in files}):
        tracked = identities.get(canonical)
        for entity_type in MINTED_IDENTITY_TYPES:
            if tracked is not None and keeps_tracked_uid(entity_type, owner_uid, tracked):
                continue
            prefix = ENTITY_CONFIGS[entity_type].uid_prefix
            pending[_derived_uid(prefix, owner_uid, canonical, 0)] = (prefix, canonical, 0)
    held: set[str] = set()
    while pending:
        holders = await tracker.tracked_uid_paths(sorted(pending))
        if holders.is_error:
            return Result.fail(holders)
        elsewhere = {
            uid
            for uid, (_, canonical, _) in pending.items()
            if holders.value.get(uid, frozenset()) - {canonical}
        }
        held |= elsewhere
        pending = {
            _derived_uid(prefix, owner_uid, canonical, step + 1): (prefix, canonical, step + 1)
            for uid, (prefix, canonical, step) in pending.items()
            if uid in elsewhere
        }
    return Result.ok(frozenset(held))


# ---------------------------------------------------------------------------
# Frontmatter targets
# ---------------------------------------------------------------------------


def _targets(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(target) for target in value if target]
    return []


@dataclass(frozen=True)
class _TargetSite:
    entity: dict[str, Any]  # boundary: a prepared ingestion row — heterogeneous file fields
    field_name: str
    target_uid: str


async def admit_frontmatter_targets(
    reader: IngestionWriteOperations,
    *,
    # boundary: prepared ingestion rows — heterogeneous file fields, edited in place
    entities: Sequence[tuple[dict[str, Any], Mapping[str, RelationshipConfig]]],
    owner_uid: str,
    pending_labels: Mapping[str, Sequence[str]],
) -> Result[list[str]]:
    """Drop every frontmatter target ``owner_uid`` may not link; return the warnings.

    Each entity is paired with its relationship config. A target is kept when the
    link-edge guard admits it: it names an entity of the field's kind that is the
    owner's, or nobody's and published. ``pending_labels`` names the uids this same
    sync is about to create (their nodes land after this check). Refused targets are removed
    from the entity in place, BEFORE its node and edges are written, so no foreign
    uid reaches an edge. Each refusal is warned in the words a missing target is.

    Fails with the read's error; the caller writes nothing on a failure.
    """
    candidates: list[LinkEdge] = []
    sites: dict[int, _TargetSite] = {}
    for entity, rel_config in entities:
        source_uid = str(entity["uid"])
        for field_name, rel_info in rel_config.items():
            for target_uid in _targets(entity.get(field_name)):
                rel_type = str(rel_info["rel_type"])
                edge = (
                    (target_uid, source_uid, rel_type, None)
                    if rel_info.get("direction") == "incoming"
                    else (source_uid, target_uid, rel_type, None)
                )
                candidate = LinkEdge(
                    edge=edge,
                    other_uid=target_uid,
                    allowed_labels=frozenset({str(rel_info["target_label"])}),
                )
                sites[id(candidate)] = _TargetSite(entity, field_name, target_uid)
                candidates.append(candidate)
    if not candidates:
        return Result.ok([])

    partition = await partition_link_edges(
        reader, candidates=candidates, owner_uid=owner_uid, pending_labels=pending_labels
    )
    if partition.is_error:
        return Result.fail(partition)

    warnings: list[str] = []
    for candidate, _reason in partition.value.refused:
        site = sites[id(candidate)]
        remaining = [t for t in _targets(site.entity.get(site.field_name)) if t != site.target_uid]
        site.entity[site.field_name] = remaining
        warnings.append(missing_target_warning(str(site.entity["uid"]), site.target_uid))
    return Result.ok(warnings)


__all__ = [
    "APP_RECORDED_TYPES",
    "CONTENT_VAULT_TYPES",
    "MINTED_IDENTITY_TYPES",
    "PERSONAL_VAULT_TYPES",
    "TrackedIdentity",
    "admit_frontmatter_targets",
    "content_vault_refusal",
    "keeps_tracked_uid",
    "missing_target_warning",
    "personal_file_uid",
    "personal_vault_refusal",
    "read_tracked_identities",
    "read_uids_held_elsewhere",
    "uid_in_use_reason",
    "vault_refusal",
]
