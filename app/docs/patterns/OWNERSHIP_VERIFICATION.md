---
title: Ownership Verification Pattern
updated: '2026-12-02'
category: patterns
related_skills:
- activity-domains
- curriculum-domains
- security
related_docs:
- ../decisions/ADR-085-ownership-read-enforcement-contract.md
- ../decisions/ADR-086-universal-owns-and-attends-attendance.md
---
# Ownership Verification Pattern

## Quick Start

**Skills:** [@activity-domains](../../.claude/skills/activity-domains/SKILL.md), [@curriculum-domains](../../.claude/skills/curriculum-domains/SKILL.md)

For hands-on implementation:
1. Invoke `@activity-domains` for USER_OWNED verification patterns
2. Invoke `@curriculum-domains` for SHARED content patterns
3. See [AUTH_PATTERNS.md](AUTH_PATTERNS.md) for authentication decorators
4. Continue below for complete ownership verification patterns

**Related Documentation:**
- [ROUTE_FACTORIES.md](ROUTE_FACTORIES.md) - ContentScope configuration in route factories

---

## Where Verification Happens

Every route factory that acts on a USER_OWNED entity by uid verifies ownership before it
acts — `CRUDRouteFactory` through `get_for_user` / `update_for_user` / `delete_for_user`,
the lateral factory through the service's `OwnershipVerifier` callback (below), the rest
through `verify_entity_ownership`. A manual route calls `verify_entity_ownership` (API,
`Result[T]`) or `require_owned_entity` (UI, `Response`) itself — both helpers in
`adapters/inbound/route_factories/route_helpers.py` wrap the service's
`verify_ownership(uid, user_uid)`, which a route calls directly when it needs the verified
entity back (§ API Routes, § UI Routes below). A UI refusal the learner sees goes through
`refuse`, so the rendered body carries the status the failure earns (404 not-yours/missing,
the fault's own otherwise). Those are the route-layer
doors, and there is no decorator form; the census is
`grep -rnE "verify_entity_ownership\(|require_owned_entity\(|\.verify_ownership\(" adapters/inbound`.

## Overview

SKUEL implements multi-tenant security through **ownership verification** - ensuring users can only access entities they own. This prevents IDOR (Insecure Direct Object Reference) attacks where an attacker guesses or discovers UIDs belonging to other users.

## Core Principle

> "Return 'not found' for entities the user doesn't own - never reveal that a UID exists."

This design prevents information leakage. An attacker can't determine if a UID exists or if they simply don't have access.

## The Two-Chokepoint Contract (ADR-085)

Reads on behalf of a user pass exactly one of two enforcement chokepoints
([ADR-085](../decisions/ADR-085-ownership-read-enforcement-contract.md)):

1. **The visibility clause** — `build_search_visibility_clause()` composes the audience
   predicate from the domain's `SearchVisibility` declaration. It serves every SearchRouter
   strategy AND audience-aware by-UID reads via
   `UniversalNeo4jBackend.get_visible_to_user(uid, user_uid, visibility)` — THE canonical
   service-to-service by-UID read. Not-found and not-visible are both `Result.ok(None)`,
   preserving this document's 404 semantics below the route layer. Service callers use
   `BaseService.get_visible_to_user(uid, user_uid)`: it passes the domain's OWN
   `read_visibility` declaration (the search declaration unless declared apart — UserEntry
   opens for its audience, `OWNER_OR_AUDIENCE`, while searching owner-only, ADR-088 §5; a
   RevisedExercise searches and opens for its owner or its addressee, `OWNER_OR_ADDRESSEE`,
   ADR-085 §2) to the backend and converts the None into the service-layer NotFound, so a caller can
   never pick a visibility literal at the call site.
2. **`verify_ownership`** — route-mediated access: the route verifies, then acts (the
   patterns in the rest of this document).

Bare `get()` stays unscoped and is legal only as internal mechanics — post-verification,
system reads not made on behalf of a user, or structurally `PUBLIC` domains (ADR-085 §3 has
the precise rules). **Nothing may add a third audience-policy mechanism**: a hand-rolled
audience check is a defect even when its logic is correct. (Self-anchored reads of the
requesting user's own subgraph — the user-context queries — decide no audience question and
are defined precisely in ADR-085 §4.) **A statement that projects the node at the far end
of an edge composes `build_far_node_clause`** (`query/cypher/crud_queries.py`): the node is
the anchor owner's own, or published shared content — another user's node, or a draft, is
left out as if the edge were absent (ADR-085 §4, G12). The ownership edge itself is
universally `(User)-[:OWNS]->(entity)` —
[ADR-086](../decisions/ADR-086-universal-owns-and-attends-attendance.md) ratifies the write
doors and their `user_uid == :OWNS` owner invariant, and specifies the staged `ATTENDS`
attendance design for Events.

## Owner, teacher, addressed to

Three different words, never mixed
([ADR-091](../decisions/ADR-091-one-door-for-curriculum.md) S1):

| Word | Means | Recorded as |
|---|---|---|
| **Owner** | Whose private content it is. Curriculum has no owner. | `(User)-[:OWNS]->(entity)` (ADR-086) |
| **Teacher** | Who reviews work on an exercise | Named in the exercise's vault file: `(Exercise)-[:REVIEWED_BY]->(User)` (ADR-091 S3) |
| **Addressed to** | Which student a revised exercise or a teacher report is for | The student whose submission it answers (a revision's `student_uid`) |

A revised exercise is owned by its teacher and addressed to one student (`student_uid`); a
teacher's report is owned by the student whose work it answers, with the teacher as its author. A
teacher also owns the groups they run (ADR-040), and a group's owning teachers review what is
submitted to the group (ADR-088 §2).

The read side spells "addressed to" once: `SearchVisibility.OWNER_OR_ADDRESSEE`, the owner arm OR
`student_uid = $user_uid` (`build_addressee_fragment`, ADR-085 §2). A revision's search, its
by-UID read (`get_visible_to_user`) and its index reads answer its owner and its addressee and
nobody else; a share link neither grants it nor takes it away. The doors that open one by uid —
`/api/revised-exercises/view`, `/revised-exercises/detail`, the Submit page — read through
`get_visible_to_user`, so absent and not-yours are one 404. A report needs no such member: the
student it is addressed to is its owner.

For exercises this is the code ([ADR-091 § Implementation](../decisions/ADR-091-one-door-for-curriculum.md#implementation),
changes 3 and 4): every exercise is a vault file naming its teacher, a feedback request on it goes
to its `REVIEWED_BY` teacher, and no user owns one.

## Architecture

### Three Layers of Protection

```
┌─────────────────────────────────────────────────────────────────────┐
│  1. AUTHENTICATION (Session Layer)                                   │
│     require_authenticated_user(request) → user_uid                  │
│     Raises 401 if not logged in                                     │
└─────────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────────┐
│  2. OWNERSHIP VERIFICATION (Service Layer)                           │
│     service.verify_ownership(uid, user_uid) → Result[Entity]        │
│     Returns 404 if user doesn't own entity                          │
└─────────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────────┐
│  3. DATA FILTERING (Database Layer)                                  │
│     Entities have user_uid property, queries filter by it           │
└─────────────────────────────────────────────────────────────────────┘
```

## Implementation

### BaseService Methods

```python
# core/services/mixins/crud_operations_mixin.py — CrudOperationsMixin, inherited by BaseService

async def verify_ownership(self, uid: str, user_uid: UserUID) -> Result[T]:
    """Verify entity exists AND belongs to user. Returns entity or NotFound."""

async def get_for_user(self, uid: str, user_uid: UserUID) -> Result[T]:
    """Get entity only if owned by user."""

async def update_for_user(self, uid: str, updates: U, user_uid: UserUID) -> Result[T]:
    """Update entity only if owned by user. `updates` is the domain's typed
    update value (a `TaskUpdateIntent`, or `RawChanges`) — never a bare dict."""

async def delete_for_user(
    self, uid: str, user_uid: UserUID, cascade: bool = False
) -> Result[bool]:
    """Delete entity only if owned by user. The CRUD delete route passes
    cascade=True (G18): every owned entity carries at least the OWNS edge,
    so a non-cascade delete can never succeed from the route."""
```

### CRUDRouteFactory

The factory automatically verifies ownership based on `scope` parameter:

```python
from core.models.enums import ContentScope

# Activity domains (user-owned) - default behavior
crud_factory = CRUDRouteFactory(
    service=tasks_service,
    domain_name="tasks",
    create_schema=TaskCreateRequest,
    update_schema=TaskUpdateRequest,
    scope=ContentScope.USER_OWNED,  # Default - enforces ownership
)

# Curriculum domains (shared) - no ownership verification
# Note: KU/PS/LP are created via ingestion, not CRUD.
# FormTemplate is a shared domain that uses CRUD:
crud_factory = CRUDRouteFactory(
    service=form_template_service,
    domain_name="form-templates",
    create_schema=FormTemplateCreateRequest,
    update_schema=FormTemplateUpdateRequest,
    scope=ContentScope.SHARED,  # Shared content, not user-owned
)
```

### Inline status updates (create_activity_field_api_routes)

Status changes ride the inline field-update factory: ``POST /api/{domain}/{uid}/status``
authenticates, verifies ownership via ``verify_entity_ownership`` (404 for non-owned),
then applies the domain's typed-intent update (``update_task(uid,
TaskUpdateIntent(status=...))``), where status-target validity and completion
stamping are enforced at the service seam.

### UI Routes (require_owned_entity + refuse)

A UI route answers a refusal with a **status the learner can see through**. The helpers in
`adapters/inbound/route_factories/route_helpers.py`:

- `require_owned_entity(service, uid, user_uid, entity_name)` → `(entity, refusal)`. The
  refusal is a **bare** `Response`: 404 when the entity is not the caller's or does not exist
  (indistinguishable by design), the error's own status otherwise (503 for a database
  failure — a backend fault is not an access decision), 503 when the service is unavailable.
  Return it as-is where nothing is rendered on refusal — a mutation only a crafted request
  reaches, or a nested fragment whose parent already refused (`/tasks/subtasks`,
  `/tasks/{uid}/dependencies`).
- `refuse(error, render, entity_name)` → `FtResponse`. The one decision for a rendered
  refusal: NOT_FOUND renders `"<Entity> not found"` at **404**; anything else renders
  `"Could not load <entity>. Please try again."` at the error's own status. `render` builds
  the body from the message — a page (`partial(render_activity_sidebar_error,
  active="tasks", request=request)`) or a fragment slot (`partial(render_slot_error,
  "task-detail-content")`). FastHTML renders a page as a page and a fragment as a fragment;
  the `X-SKUEL-Refusal: rendered` header is the swap opt-in `static/js/skuel.js` reads
  (`htmx:beforeSwap` sets `shouldSwap` for any 4xx/5xx that carries it — a plain-text error
  stays unswapped, as HTMX 1.x defaults).
- `refuse_not_found(body)` / `refuse_unavailable(body, error)` are the two primitives
  `refuse` composes. Call `refuse_not_found` directly only when the refusal *is* the
  not-found decision with no error to branch on (a uid the caller never supplied; an
  audience check that answers `None`).

A page that needs the entity calls the service's `verify_ownership` directly (it returns
`Result[Task]`, so the value is typed) and hands the failure to `refuse`:

```python
@rt("/tasks/edit", methods=["GET"])
async def task_edit_page(request: Request) -> HtmlDocument | FtResponse:
    user_uid = require_authenticated_user(request)
    uid = request.query_params.get("uid", "")
    ...
    owned = await tasks_service.verify_ownership(uid, user_uid)
    if owned.is_error:
        return refuse(
            owned.expect_error(),
            partial(render_activity_sidebar_error, active="tasks", request=request),
            "Task",
        )
    task = owned.value
```

A fragment does the same with its slot — the Activity detail fragment every domain
registers (`adapters/inbound/activity_ui_factory.py`, where `config.get_owned` is the
domain's `verify_ownership`):

```python
@rt(f"/{domain}/detail/content")
async def detail_content_fragment(request: Request) -> FT | FtResponse:
    user_uid = require_authenticated_user(request)
    uid = request.query_params.get("uid", "")
    slot = partial(render_slot_error, f"{singular}-detail-content")
    if not uid:
        return refuse_not_found(slot(f"Missing {singular} UID"))

    owned = await config.get_owned(uid, user_uid)
    if owned.is_error:
        return refuse(owned.expect_error(), slot, singular.capitalize())
    ...
```

A fragment is not exempt. An ownership failure that answers 200 makes an unauthorized
read look successful to clients, caches and monitoring, whatever the body says — and a
backend failure that answers 404 hides a fault as "no such entity". The status code is part
of the contract; the body is what the learner sees, and the header is what lets HTMX show it.

A bare `get()` followed by an inline `entity.user_uid != user_uid` compare, standing in
for the anchor's own verification, is the ad-hoc "is this yours?" check ADR-085 §4 forbids
even when its logic is correct — route the read through `verify_ownership`. One inline
compare is sanctioned because no service verifier expresses its rule (two owner fields,
either of which grants the read) and it already answers 404:
`adapters/inbound/revised_exercises_api.py` (student-or-owner). The AI reviewer's
owner-or-teacher rule is held by the service that writes the report
(`EntryReportService.admit_report`), not the route. Filtering a *related* set
by owner after the anchor was verified is scoping, not a gate — the hierarchy factory does
that deliberately, because the traversal carries no owner predicate. Census:
`grep -rn "user_uid != user_uid\|user_uid == user_uid" adapters/inbound`, read per hit.

### API Routes (verify_entity_ownership helper)

For API routes using `@boundary_handler` that return `Result[T]`, use `verify_entity_ownership`:

```python
from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.route_factories import verify_entity_ownership

@rt("/api/transcriptions/process", methods=["POST"])
@csrf_protected
@boundary_handler()
async def process_transcription(request, uid: str) -> Result[dict[str, Any]]:
    """Process transcription. Requires ownership."""
    user_uid = require_authenticated_user(request)
    ownership_error = await verify_entity_ownership(
        transcription_service, uid, user_uid, "transcription"
    )
    if ownership_error:
        return ownership_error

    # Safe to proceed - user owns this entity
    return await transcription_service.process(uid)
```

The shape to refuse in review is the same handler without the check — a uid taken from
the request and handed straight to the service acts for anyone who can guess it:

```python
@rt("/api/transcriptions/process", methods=["POST"])
async def process_transcription(request, uid: str):
    return await transcription_service.process(uid)  # anyone with the UID can act
```

`verify_entity_ownership` returns an error `Result` on failure (truthiness check) or `None` on success. It logs ownership failures at debug level when a domain name is provided.

**When you need the entity value** (e.g., to return it directly), use the service method:

```python
ownership = await service.verify_ownership(uid, user_uid)
if ownership.is_error:
    return Result.fail(ownership)
return Result.ok(ownership.value.to_dict())  # Uses the returned entity
```

### Standalone Services (Non-BaseService)

Standalone services (e.g. `TranscriptionService`) don't inherit from `BaseService`,
so they implement `verify_ownership()` directly — same logic, same error semantics:

```python
# core/services/transcription/transcription_service.py
async def verify_ownership(self, uid: str, user_uid: UserUID) -> Result[Transcription]:
    if not uid:
        return Result.fail(Errors.validation(message="UID is required", field="uid"))
    if not user_uid:
        return Result.fail(Errors.validation(message="user_uid is required", field="user_uid"))

    result = await self.get(uid)
    if result.is_error:
        return Result.fail(result)
    if not result.value:
        return Result.fail(Errors.not_found("Transcription", uid))
    if result.value.user_uid != user_uid:
        return Result.fail(Errors.not_found("Transcription", uid))
    return Result.ok(result.value)
```

Both refusals pass the same `resource` and `identifier`, which is what makes them
indistinguishable to a client. When logs or tests need to know which branch fired,
add `reason=` (for example `reason="not owned by caller"`). It lands in
`details["reason"]` only and is never sent. A sentence passed as `resource` breaks this
parity; SKUEL037 refuses one. See
[ERROR_HANDLING.md](ERROR_HANDLING.md) § `Errors.not_found`.

See: `/docs/patterns/STANDALONE_SERVICE_PATTERN.md`

### OwnershipVerifier Protocol (Cross-Service Callbacks)

Some cross-domain services need to call `verify_ownership` on *another* domain's service without importing it. The `OwnershipVerifier` protocol (in `core/ports/service_protocols.py`) captures that single method as a narrow structural contract:

```python
@runtime_checkable
class OwnershipVerifier(Protocol):
    async def verify_ownership(
        self, uid: str, user_uid: UserUID
    ) -> "Result[Any]": ...  # boundary: internal callback
```

Every Activity Domain facade satisfies this automatically via `BaseServiceInterface[T]`. Use it when a service or orchestrator needs a typed handle to "something that can verify ownership" without coupling to a specific facade.

**Canonical consumer:** seven of `LateralRelationshipService`'s eight public methods — all but `get_cousins`: `create_lateral_relationship`, `delete_lateral_relationship`, `get_lateral_relationships`, `get_siblings`, `get_blocking_chain`, `get_alternatives_with_comparison`, `get_relationship_graph` — take an `OwnershipVerifier`: the two writers require it (with `user_uid`), the five reads accept `OwnershipVerifier | None = None`. `LateralRelationshipsOrchestrator` stores the 6 Activity Domain services as `dict[str, OwnershipVerifier]` and returns `None` for curriculum domains (ku/ps/lp) which are shared content. With `None`, a lateral read's anchor is held to curriculum (Ku / PathStep / LearningPath by `entity_type`; anything else answers as missing, so a curriculum route never says whether a uid its caller cannot open exists); curriculum has no write route, its lateral edges being authored in the content vault (ADR-091 S8) — see [RELATIONSHIPS_ARCHITECTURE.md § Ownership Coverage](../architecture/RELATIONSHIPS_ARCHITECTURE.md#ownership-coverage).

**Route factories that take another domain's uid:** a route module whose primary service is not the facade of the entity its routes name is handed that facade as an `OwnershipVerifier` and passes it to `verify_entity_ownership`. `adapters/inbound/orchestration_routes.py` is the instance — Goal→Task generation, Habit→Event scheduling, goal analytics and principle alignment all take a goal or habit uid, and each of those four factories refuses to register without the verifier, so a uid-taking route there cannot exist unverified.

This is the *only* acceptable `Result[Any]` in a protocol: `Result[T]` is invariant, each facade returns a different concrete `T`, and callers only branch on `.is_error`. See `docs/patterns/ANY_USAGE_POLICY.md` Phase 4.

### Orchestrator Explicit Ownership Verification

UI Orchestrators that fetch restricted data on behalf of a privileged user (e.g., a teacher fetching a student's submission history) MUST actively verify that the privileged user has the authority to view that specific entity.
Orchestrators enforce this explicitly before delegating to backend or service queries.

**Example: Teacher Orchestrator Security Gate**
```python
async def get_student_ku_detail(self, teacher_uid: str, student_uid: str):
    # 1. Active Security Check (throws 403 on failure)
    auth_check = await self._review.verify_teacher_authority(teacher_uid, student_uid)
    if auth_check.is_error:
         return None # Or gracefully degrade depending on the specific UI intent

    # 2. Safely proceed with querying protected context
    ...
```

### Cross-Domain Services (UnifiedSharingService)

`UnifiedSharingService` is entity-agnostic, backed by `SharingBackend(UniversalNeo4jBackend[Entity])`.
It combines ownership + shareable status in a single Cypher round trip via
`_verify_owned_and_shareable()`. This mirrors the mixin's error semantics — returns
`not_found` for both missing entities and ownership mismatches.

See: `/docs/patterns/SHARING_PATTERNS.md`

## Entity Requirements

Ownership lives in two model shapes, and both are honored by
`verify_ownership` (crud_operations_mixin) and the sharing ownership query
(`SharingBackend.query_ownership_and_status`):

- **User-owned domains** carry a `user_uid` field:

```python
@dataclass(frozen=True)
class Task:
    uid: str
    user_uid: UserUID  # ownership property
    title: str
    # ...
```

- **Owner-bound curriculum** (Exercise) carries `owner_uid` plus the
  canonical `:OWNS` edge — there is no `user_uid` property on those nodes.
  `create()` returns the failure when the edge write fails (ADR-086 door 4), so
  no property-without-edge node is created. Both layers resolve `user_uid` →
  `owner_uid` → `:OWNS` owner (the mixin sees the model properties; the sharing
  query adds the edge fallback) so they always agree — the fallback covers any
  door not yet enumerated. An entity whose ownership field holds no value (a
  vault-authored CURRICULUM exercise, `owner_uid=None`) is owned by nobody:
  `verify_ownership` refuses every claim on it as **not found** — the same
  answer a foreign uid gets, so the refusal classifies nothing — and sharing
  refuses. Only a *type* with neither field (Ku, LP) is a system error: it
  cannot be owner-verified at all.

## Domains by Ownership Type

### User-Owned Domains (scope=ContentScope.USER_OWNED)

| Domain | Entity | Notes |
|--------|--------|-------|
| Tasks | Task | User's work items |
| Goals | Goal | User's objectives |
| Habits | Habit | User's recurring behaviors |
| Events | Event | User's calendar items |
| Choices | Choice | User's decisions |
| Principles | Principle | User's values |
| UserEntry | UserEntry | User's entries — journal, grounded knowledge, exercise turn-ins (ADR-054) |

### Shared Domains (scope=ContentScope.SHARED)

| Domain | Entity | Notes |
|--------|--------|-------|
| KU | Ku | Shared knowledge base |
| PS | PathStep | Shared learning content |
| LP | LearningPath | Shared curricula |

MOC is emergent identity: any Entity with outgoing `ORGANIZES` edges is one. There is
no MapOfContent entity type.

### Teacher-Readable Domains (the Model B gate)

A teacher reading a student's work is neither "owner only" nor "shared with
everyone". Access is carried by the **entity's own feedback request**: the entity
must be `SUBMITTED_TO_GROUP` an active group the requesting teacher `OWNS`, or
`SUBMITTED_TO_TEACHER` that teacher (ADR-088 §2, §9) — one predicate, `asks_teacher`. A `SHARES_WITH` from the teacher is a share, never a review grant:
the two readers — the teacher gate and the audience fragment — are never
crossed (ADR-088 §3).

**Know which link kind each writer produces.** `_share_on_submit` writes
`SUBMITTED_TO_GROUP` for `group_uid` (a feedback request) and `SHARES_WITH` for
`recipient_uids` (a share); the gate reads the first and deliberately not the
second. Whenever a read gate is defined in terms of edges, enumerate the writers
first and name the kind each one means — a gate narrower than its writers is a
silent functional bug, and one wider than them is the vulnerability.

| Domain | Entity | Gate |
|--------|--------|------|
| UserEntry | UserEntry | `_UserEntryAssessmentMixin.get_entry_detail_for_teacher` |
| Forms | FormSubmission | `FormSubmissionService.verify_teacher_access` |

**Sharing a classroom with the author is deliberately not enough.** A student may
belong to several groups (`GroupService.MAX_STUDENT_GROUPS = 4`), so a
student-granularity predicate — "do teacher and student share *some* active
group?" — lets a second teacher read work shared only with the first teacher's
group. Ask about the entity, never about its author.

Two consequences worth stating, because getting either wrong is silent:

1. **The write path owns the audience — and only the caller knows what an
   absent one means.** Because reads are decided by edges, an entity persisted
   without any is readable by nobody but its owner and admins. So a surface
   with no audience controls must resolve a default at write time
   (the `teachers` expansion in `AudienceResolver.validate_references` for UserEntry,
   `FormSubmissionService._share_with_default_audience` for FormSubmission —
   both expand "my teachers" into the submitter's actual student-role groups,
   neither has an implicit "share with everyone" fallback).

   But a surface that *does* offer those controls must not: there, an empty
   audience is the submitter's decision to stay private, and defaulting it
   publishes their answers to a whole classroom. Pass the intent explicitly
   from the route (`submit_form(use_default_audience=...)`) rather than
   inferring it from the absence of a value — one service backs both surfaces,
   and the arguments alone cannot tell "I have no way to say this" from
   "I don't want to".
2. **List and detail must share the gate.** A scoped detail page in front of an
   unscoped list is not a gate — the list hands over the UIDs and a content
   preview. Scope the list in Cypher (see
   `get_submissions_for_template_for_teacher`) rather than filtering after the
   fetch.
3. **A migration must never widen an existing audience.** Backfilling a default
   audience is only safe for entities that have *none*: one that already names
   an audience was scoped deliberately, and adding the owner's other groups
   leaks exactly what the gate exists to prevent. Keep the work list to
   "no share edges at all", and make the write atomic per entity
   (`FormSubmissionBackend.share_with_default_audience`) so a partial failure
   cannot leave a half-audienced entity that the narrow work list then misses.
   Re-check the predicate *inside* the write, or a share landing between
   selection and write gets buried under the default audience.
4. **Absence of an audience is not consent to share.** A record with no share
   edges may have had no *way* to declare one, or may have been kept private on
   purpose — and if no provenance field distinguishes them, that is not
   recoverable from the data. Narrow by what you can actually infer, say plainly
   what residue remains, and make the operator confirm rather than deriving
   intent you do not have.

ADMIN is exempt from both, preserving the documented cross-classroom view.
Refusals return the same not-found a missing entity returns, per this document.

### Admin-Only Domains (role-gated, no ContentScope)

| Domain | Entity | Notes |
|--------|--------|-------|
| Finance | Invoice (`InvoiceDTO`) | Admin-only — `@require_admin` on every `/api/invoices/*` and `/finance/invoices` route, no ownership checks; Firefly III is the ledger (ADR-052) |

### ContentScope Enum

```python
from core.models.enums import ContentScope

class ContentScope(StrEnum):
    USER_OWNED = "user_owned"  # User-specific with ownership checks
    SHARED = "shared"  # Public/shared, no ownership required
```

`scope` is the factory's only ownership switch: `CRUDRouteFactory.verify_ownership` is
derived from it (`scope == ContentScope.USER_OWNED`), never passed.

## Security Benefits

1. **IDOR Prevention**: Users cannot access other users' data by guessing UIDs
2. **Information Hiding**: Attackers can't enumerate valid UIDs
3. **Consistent Behavior**: Same 404 for "doesn't exist" and "not yours"
4. **Defense in Depth**: Multiple verification layers

## Testing Ownership

```python
from core.models.goal.goal import Goal
from core.utils.result_simplified import ErrorCategory
from tests.helpers.seed_uids import seed_user_uid


async def test_ownership_prevents_cross_user_access(goals_service, clean_neo4j, ensure_test_users):
    """User A cannot access User B's goal."""
    alice, bob = seed_user_uid("test"), seed_user_uid("test_integration")
    created = await goals_service.create(Goal(uid="goal.alices", user_uid=alice, title="Alice's Goal"))
    assert created.is_ok

    # User B tries to read it
    result = await goals_service.get_for_user(created.value.uid, bob)

    # NotFound, not Forbidden: an ownership miss answers like a missing uid
    assert result.is_error
    assert result.expect_error().category == ErrorCategory.NOT_FOUND
```

The pinned version of this contract is `tests/unit/test_base_service.py`
(`test_verify_ownership_unauthorized_returns_not_found`, the `owner_uid` fallback cases and
`test_verify_ownership_ownerless_entity_is_not_found` beside it).
`test_foreign_and_missing_are_indistinguishable` pins the stronger property: holding the
UID fixed, a foreign entity and a missing one produce the same status, JSON body and
`X-Toast-Message` header.

## See Also

- `/docs/decisions/ADR-085-ownership-read-enforcement-contract.md` - The two-chokepoint read contract + gap census
- `/docs/decisions/ADR-086-universal-owns-and-attends-attendance.md` - Universal `:OWNS` ratification + `ATTENDS` attendance design
- `/core/services/mixins/crud_operations_mixin.py` - `verify_ownership` and the `*_for_user` methods every `BaseService` inherits
- `/adapters/inbound/route_factories/route_helpers.py` - `verify_entity_ownership` and `require_owned_entity`
- `/adapters/inbound/route_factories/crud_route_factory.py` - Factory implementation
- `/docs/patterns/ERROR_HANDLING.md` - Result[T] pattern
