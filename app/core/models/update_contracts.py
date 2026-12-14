"""
Update contracts — the typed write-path primitives (ADR-066 Phase 7).
=====================================================================

Two shared halves of every Activity Domain's update intent:

- ``UpdateIntent`` — the base of the six frozen ``*UpdateIntent`` dataclasses. Its one
  ``to_changes()`` emits the set fields and down-casts a ``datetime`` in a field the
  intent declares ``date``.
- ``WhenSet`` — what a ``*UpdateRequest.to_intent()`` uses to carry a field only when
  the caller set it.

Three small primitives parameterize the shared CRUD base over *what an update is
allowed to change*:

- ``SupportsToChanges`` — the structural contract every update value satisfies: it can
  materialize itself into a backend-ready ``dict`` patch via ``to_changes()``. The six
  Activity Domain ``*UpdateIntent`` dataclasses satisfy it; so does ``RawChanges``.
- ``SupportsToIntent`` — the edge-boundary contract a Pydantic ``*UpdateRequest`` satisfies:
  it can build the core ``*UpdateIntent`` via ``to_intent()``. The generic ``CRUDRouteFactory``
  types update schemas against this to build the intent without knowing the concrete type.
- ``RawChanges`` — the bounded **default** for the base's update type parameter ``U``. A
  ``dict`` subclass (so the doors that carry no intent — form templates, groups — pass a
  plain mapping, wrapped once) that *also* satisfies ``SupportsToChanges``. Only
  the six Activity Domains override ``U`` with their intent; the ~53 non-activity
  ``BaseService[Op, T]`` instantiations inherit ``U = RawChanges`` untouched.

Two further value types parameterize *how a status-bearing update is written* (ADR-087):

- ``StatusWriteGuard`` — declarative conditions the **write statement itself** evaluates
  against the status the node holds at write time, under its write-lock.
- ``StatusGuardedOutcome`` — what that write returns: whether it applied, the prior status
  read under the lock, and the resulting entity.

And two for a write whose patch is itself a function of graph state (a recompute):

- ``GuardedWritePlan`` — the patch and guard a planner derived from state it read under
  the node's lock.
- ``GuardedRecompute`` — that plan beside the outcome of writing it.
- ``PlannedWrite`` — the plain plan: a patch and a guard, nothing carried beside them.

See: ADR-066 (Typed Update Intents); ``docs/roadmap/done/update-intents.md`` (Phase 7a);
ADR-087 (Status-Guarded Conditional Writes).
"""

from __future__ import annotations

import types
import typing
from dataclasses import dataclass, field, fields
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from core.models.sentinels import UNSET, Unset

if TYPE_CHECKING:
    from pydantic import BaseModel

    from core.models.type_hints import Neo4jProperties


_DATE_FIELDS: dict[type[UpdateIntent], frozenset[str]] = {}


def _date_field_names(intent_class: type[UpdateIntent]) -> frozenset[str]:
    """The fields ``intent_class`` declares as ``date`` (``date | Unset | None``).

    Read from the class's own annotations, so a date field cannot be left off a hand
    list. A ``datetime`` field is not one: the union holds ``datetime``, not ``date``.
    Read once per class.
    """
    cached = _DATE_FIELDS.get(intent_class)
    if cached is not None:
        return cached
    hints = typing.get_type_hints(intent_class)
    names: set[str] = set()
    for intent_field in fields(intent_class):
        hint = hints[intent_field.name]
        is_union = typing.get_origin(hint) in (typing.Union, types.UnionType)
        members = typing.get_args(hint) if is_union else (hint,)
        if date in members:
            names.add(intent_field.name)
    _DATE_FIELDS[intent_class] = frozenset(names)
    return _DATE_FIELDS[intent_class]


@dataclass(frozen=True)
class UpdateIntent:
    """The base of the six Activity Domain ``*UpdateIntent`` dataclasses (ADR-066).

    A subclass declares its updatable fields, each defaulting to ``UNSET``; it writes no
    ``to_changes`` of its own.
    """

    def to_changes(self) -> dict[str, Any]:
        """Return only the explicitly-set fields as a backend-ready patch.

        Fields left ``UNSET`` are omitted (untouched); a field set to ``None`` is
        included (an explicit clear). This is the dict materialized at the single
        ``backend.update`` seam. A ``datetime`` in a field declared ``date`` is
        down-cast to its date, so an update never stores a time in a date field: the
        intent's values reach the write without passing a DTO's ``to_dict``, and a
        stored time makes Cypher's ``date()`` throw on a range read (#766).
        """
        changes = {
            f.name: value for f in fields(self) if (value := getattr(self, f.name)) is not UNSET
        }
        for name in _date_field_names(type(self)):
            value = changes.get(name)
            if isinstance(value, datetime):
                changes[name] = value.date()
        return changes


class WhenSet:
    """Carry a request field into an update intent only if the caller set it.

    ``to_intent()`` builds one from its request and passes every intent field through
    it: ``when_set = WhenSet(self)``, then ``title=when_set("title", self.title)``. A
    field the caller set — ``None`` included, an explicit clear — is carried; any other
    becomes ``UNSET`` and the update leaves it untouched. A name that is no field of the
    request raises, so a misspelled name cannot quietly drop a field from every update.
    """

    def __init__(self, request: BaseModel) -> None:
        self._request_type = type(request)
        self._set_fields = request.model_fields_set

    def __call__[T](self, name: str, value: T) -> T | Unset:
        """``value`` if the caller set field ``name``, else ``UNSET``.

        Generic so the intent fields stay fully typed: the return is
        ``<declared field type> | Unset``, exactly what each intent field expects.
        """
        if name not in self._request_type.model_fields:
            raise KeyError(f"{self._request_type.__name__} has no field {name!r}")
        return value if name in self._set_fields else UNSET


@runtime_checkable
class SupportsToChanges(Protocol):
    """An update value that can materialize itself into a backend-ready patch.

    The single materialization seam in ``CrudOperationsMixin`` calls ``to_changes()``
    exactly once, at the ``backend.update`` boundary.
    """

    def to_changes(self) -> dict[str, Any]:
        """Return the fields to write as a partial ``dict`` patch."""
        ...


@runtime_checkable
class SupportsToIntent(Protocol):
    """A Pydantic edge request that can build its core update intent.

    ``CRUDRouteFactory`` checks an update schema against this protocol to build the
    typed intent generically (``schema.to_intent()``); schemas without it (form
    templates, groups) fall back to a ``RawChanges`` patch.
    """

    def to_intent(self) -> SupportsToChanges:
        """Build the core ``*UpdateIntent`` from this validated request."""
        ...


class RawChanges(dict[str, Any]):
    """A plain update patch — a ``dict`` that satisfies :class:`SupportsToChanges`.

    The bounded **default** for the base ``U`` type parameter, so a service whose update
    door carries no intent (form templates, groups) expresses an update as a dict-shaped
    patch without declaring an intent type. It is a real ``dict`` at runtime, so the backend's
    ``SET n += $changes`` consumes it directly.
    """

    def to_changes(self) -> dict[str, Any]:
        """Return a plain ``dict`` copy of this patch (the materialized changes)."""
        return dict(self)


@dataclass(frozen=True)
class StatusWriteGuard:
    """Conditions a status-bearing write evaluates against the node's *prior* status.

    The caller always knows the TARGET status before the write; only the PRIOR is
    unknown, so every condition here reduces to set-membership of the prior status —
    the backend never needs to know what ``completed`` means. Each set holds canonical
    ``EntityStatus`` **values** (strings), matching how status is stored.

    Evaluated inside the write statement, after the node's write-lock is taken, so two
    concurrent writers cannot both observe the same prior (ADR-087). The default is an
    unconditional write: no refusal, no patches.

    Attributes:
        refuse_if_prior_in: Whole-write gate. When the prior status is in this set the
            node is left byte-identical and the outcome reports ``applied=False`` —
            an outcome, not an error.
        refuse_unless_prior_in: The same gate stated as a **precondition**: an empty set
            demands nothing, a non-empty one refuses every prior outside it. It exists
            because some rules are satisfied by exactly one prior — "a completion stamp
            requires a completed entity" — and enumerating the complement would both miss
            an entity carrying NO status property (a vault file can erase one) and go
            stale the day an ``EntityStatus`` member is added. Guard the precondition,
            not the enumeration.
        patch_if_prior_in: ``(statuses, patch)`` — merge ``patch`` only when the prior
            status IS in ``statuses`` (the reopen clear: ``{stamp_field: None}``, which
            REMOVES the property).
        patch_if_prior_not_in: ``(statuses, patch)`` — merge ``patch`` only when the prior
            status is NOT in ``statuses`` (the completion stamp, so re-posting
            ``completed`` never re-dates).
    """

    refuse_if_prior_in: frozenset[str] = frozenset()
    refuse_unless_prior_in: frozenset[str] = frozenset()
    patch_if_prior_in: tuple[frozenset[str], Neo4jProperties] | None = None
    patch_if_prior_not_in: tuple[frozenset[str], Neo4jProperties] | None = None

    def has_patches(self) -> bool:
        """True when the guard carries at least one conditional patch."""
        return self.patch_if_prior_in is not None or self.patch_if_prior_not_in is not None


@dataclass(frozen=True)
class StatusGuardedOutcome[T]:
    """What a status-guarded write returns — the prior status IS the contract.

    Services derive every transition verdict (completion, reopen) from
    :attr:`prior_status` using the same pure helpers in ``core.services.completion_stamp``
    that a pre-read once fed, so the verdict is exact under concurrency instead of
    reflecting a status some other writer has already moved.

    Attributes:
        applied: ``False`` when the guard refused the write (prior in
            ``refuse_if_prior_in``, or outside a non-empty ``refuse_unless_prior_in``);
            the node is untouched. An outcome, not an error — a not-found entity is the
            error. A service whose guard carries a refuse condition owes the caller a
            message, so it converts this into one (``ChoicesCoreService.update_choice``,
            the five Activity stamping chokepoints).
        prior_status: The status the node held at write time, read under its
            write-lock. ``None`` when the property was absent.
        entity: The post-write node when applied; the unchanged node when refused.
    """

    applied: bool
    prior_status: str | None
    entity: T


class GuardedWritePlan(Protocol):
    """A status-guarded write a recompute derived from state read under the node's lock.

    The planner behind ``_CrudMixin._recompute_with_status_guard`` returns one of these, or
    ``None`` when the state it read needs no write. The concrete plan is the caller's own
    type, so it can carry whatever the caller derived beside the write (old and new
    figures, the verdict inputs) and get it back on :class:`GuardedRecompute`.
    """

    @property
    # boundary: pre-serialization patch — NOT Neo4jProperties: a progress plan carries
    # ``progress_history`` as a list of entry dicts, which the write serializes to JSON
    # (``to_neo4j_patch``), exactly as ``update_with_status_guard``'s ``updates`` does.
    def updates(self) -> dict[str, Any]:
        """The unconditional partial patch (pre-serialization, as ``update_with_status_guard`` takes)."""
        ...

    @property
    def guard(self) -> StatusWriteGuard:
        """The prior-status conditions the write evaluates."""
        ...


@dataclass(frozen=True)
class PlannedWrite:
    """A ``GuardedWritePlan`` that carries nothing beside its write.

    The plan a locked rewrite (``CrudOperations.rewrite_under_lock``) returns when its
    caller needs only the outcome: a patch derived from the entity as locked, and the
    guard to evaluate. A patch that names no status takes the default guard, which
    makes the write exactly ``update`` under the lock.
    """

    # boundary: pre-serialization patch — a list field (a choice's options, a
    # principle's expressions) is JSON-encoded at the write (``to_neo4j_patch``).
    updates: dict[str, Any]
    guard: StatusWriteGuard = field(default_factory=StatusWriteGuard)


@dataclass(frozen=True)
class GuardedRecompute[T, P]:
    """A recompute's plan and the outcome of writing it, both decided under one lock.

    Attributes:
        plan: What the planner derived from the entity and the state it read.
        outcome: The status-guarded write of ``plan`` — ``prior_status`` is the status the
            planner saw, because the lock was held from the read through the write.
    """

    plan: P
    outcome: StatusGuardedOutcome[T]


__all__ = [
    "GuardedRecompute",
    "GuardedWritePlan",
    "PlannedWrite",
    "RawChanges",
    "StatusGuardedOutcome",
    "StatusWriteGuard",
    "SupportsToChanges",
    "SupportsToIntent",
    "UpdateIntent",
    "WhenSet",
]
