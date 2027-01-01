# Result[T] Patterns Reference

Comprehensive code examples for SKUEL's Result[T] error handling pattern.

## Service Method Patterns

### Complete CRUD Service Example

```python
from core.utils.result_simplified import Errors, Result

class TasksCoreService(BaseService[BackendOperations[Task], Task]):

    async def create_task(
        self, request: TaskCreateRequest, user_uid: UserUID
    ) -> Result[Task]:
        """Create a task with full validation."""
        # 1. Input validation
        if not user_uid:
            return Result.fail(
                Errors.validation("user_uid is required", field="user_uid")
            )

        if not request.title or len(request.title.strip()) == 0:
            return Result.fail(
                Errors.validation("Title cannot be empty", field="title")
            )

        # 2. Business rule validation
        existing = await self.backend.find_by(
            title=request.title, user_uid=user_uid
        )
        if existing.is_ok and existing.value:
            return Result.fail(
                Errors.business(
                    rule="task_title_unique",
                    message=f"Task '{request.title}' already exists",
                    title=request.title
                )
            )

        # 3. Create entity
        task = Task(
            uid=UIDGenerator.generate_random_uid("task"),
            title=request.title,
            description=request.description,
            priority=request.priority,
            user_uid=user_uid,
        )

        # 4. Persist
        result = await self.backend.create(task)
        if result.is_error:
            return result  # Propagate database error

        return Result.ok(task)

    async def get_task(self, uid: str, user_uid: UserUID) -> Result[Task]:
        """Get task with ownership verification."""
        # Ownership check returns entity or NOT_FOUND
        return await self.verify_ownership(uid, user_uid)

    async def delete_task(self, uid: str, user_uid: UserUID) -> Result[bool]:
        """Delete task with ownership check."""
        ownership = await self.verify_ownership(uid, user_uid)
        if ownership.is_error:
            return Result.fail(ownership)  # Result[Task] → Result[bool]

        return await self.backend.delete(uid)
```

An owner-checked update belongs to the facade (`core/services/tasks_service.py`), whose
`update_task` also writes the edges the intent names; core writes node properties alone:

```python
class TasksService(BaseService["TasksOperations", Task, TaskUpdateIntent]):

    async def update_for_user(
        self, uid: str, updates: TaskUpdateIntent, user_uid: UserUID
    ) -> Result[Task]:
        """Update task with ownership check."""
        ownership = await self.verify_ownership(uid, user_uid)
        if ownership.is_error:
            return ownership
        return await self.update_task(uid, updates)
```

### Search Service Example

```python
class TasksSearchService(BaseService[BackendOperations[Task], Task]):

    async def search(
        self, query: str, user_uid: UserUID, limit: int = 20
    ) -> Result[list[Task]]:
        """Search tasks by text query."""
        if not query or len(query.strip()) < 2:
            return Result.fail(
                Errors.validation(
                    "Search query must be at least 2 characters",
                    field="query"
                )
            )

        return await self.backend.text_search(
            query=query,
            fields=["title", "description"],
            user_uid=user_uid,
            limit=limit
        )

    async def get_by_status(
        self, status: EntityStatus, user_uid: UserUID
    ) -> Result[list[Task]]:
        """Get tasks by status."""
        result = await self.backend.find_by(
            status=status.value,
            user_uid=user_uid
        )

        if result.is_error:
            return result

        return Result.ok(result.value or [])

    async def intelligent_search(
        self, query: str, user_uid: UserUID
    ) -> Result[tuple[list[Task], ParsedQuery]]:
        """NLP-based search with automatic filter extraction."""
        # Parse query for keywords
        parsed = self._parse_query(query)

        # Build filters from parsed keywords
        filters = {}
        if parsed.priority:
            filters["priority"] = parsed.priority.value
        if parsed.status:
            filters["status"] = parsed.status.value

        # Execute search
        result = await self.backend.find_by(
            **filters,
            text_query=parsed.text_query,
            user_uid=user_uid
        )

        if result.is_error:
            return result

        return Result.ok((result.value or [], parsed))
```

### Intelligence Service Example

```python
class TasksIntelligenceService:

    async def get_recommendations(
        self, user_uid: UserUID
    ) -> Result[list[TaskRecommendation]]:
        """Get AI-powered task recommendations."""
        # 1. Get user's current tasks
        tasks_result = await self.tasks_service.get_user_tasks(user_uid)
        if tasks_result.is_error:
            return Result.fail(tasks_result)

        # 2. Get user context
        context_result = await self.context_service.build(user_uid)
        if context_result.is_error:
            return Result.fail(context_result)

        # 3. Call LLM for recommendations
        try:
            llm_result = await self.llm_service.generate_recommendations(
                tasks=tasks_result.value,
                context=context_result.value
            )
        except LLM_EXCEPTIONS as e:  # core/utils/exception_types.py
            return Result.fail(
                Errors.integration(
                    service="OpenAI",
                    message=f"Failed to generate recommendations: {e}"
                )
            )

        return Result.ok(llm_result)
```

---

## Route Handler Patterns

### Standard CRUD Routes

```python
from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.boundary import boundary_handler
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.form_helpers import parse_body
from core.models.task.task import Task
from core.models.task.task_request import TaskCreateRequest, TaskUpdateRequest
from core.utils.result_simplified import Result


def create_task_routes(rt, services):

    @rt("/api/tasks", methods=["POST"])
    @csrf_protected
    @boundary_handler(success_status=201)
    async def create_task(request: Request) -> Result[Task]:
        user_uid = require_authenticated_user(request)
        parsed = await parse_body(request, TaskCreateRequest)  # a malformed body → 400
        if parsed.is_error:
            return Result.fail(parsed)
        return await services.tasks.create_task(parsed.value, user_uid)

    @rt("/api/tasks/{uid}")
    @boundary_handler()
    async def get_task(request: Request, uid: str) -> Result[Task]:
        user_uid = require_authenticated_user(request)
        return await services.tasks.get_for_user(uid, user_uid)  # another user's → 404

    @rt("/api/tasks/{uid}/update", methods=["POST"])
    @csrf_protected
    @boundary_handler()
    async def update_task(request: Request, uid: str) -> Result[Task]:
        user_uid = require_authenticated_user(request)
        parsed = await parse_body(request, TaskUpdateRequest)
        if parsed.is_error:
            return Result.fail(parsed)
        return await services.tasks.update_for_user(uid, parsed.value.to_intent(), user_uid)

    @rt("/api/tasks/{uid}/delete", methods=["POST"])
    @csrf_protected
    @boundary_handler()
    async def delete_task(request: Request, uid: str) -> Result[bool]:
        user_uid = require_authenticated_user(request)
        return await services.tasks.delete_for_user(uid, user_uid)
```

The `*_for_user` doors check ownership before they read or write, so a uid the caller
does not own answers "not found" (`/docs/patterns/OWNERSHIP_VERIFICATION.md`). `get_task`, `update_task`
and `delete_task` on the facade take no `user_uid`: they are the unchecked doors, for a
caller that has verified the owner already.

### Search Routes

```python
@rt("/api/tasks/search")
@boundary_handler()
async def search_tasks(request):
    user_uid = require_authenticated_user(request)
    query = request.query_params.get("q", "")
    limit = parse_int_param_strict(
        request.query_params.get("limit"), "limit", 1, default=20, cap=100
    )
    if limit.is_error:
        return Result.fail(limit)  # malformed or below 1 → 400; above 100 → 100
    return await services.tasks.search.search(query, limit=limit.value, user_uid=user_uid)
```

### Bulk Operation Routes

A bulk write is one ownership-verified door per uid, so another user's uid is refused
alone and the rest still go — as `POST /api/{domain}/bulk-delete` does for goals, habits,
events, choices and principles (`adapters/inbound/hierarchy_route_factory.py`):

```python
from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.boundary import boundary_handler
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.form_helpers import read_json_body
from core.utils.result_simplified import Errors, Result


@rt("/api/tasks/bulk-delete", methods=["POST"])
@csrf_protected
@boundary_handler()
async def bulk_delete_tasks(request: Request) -> Result[dict[str, int | list[str]]]:
    user_uid = require_authenticated_user(request)
    data = await read_json_body(request)
    uids = data.get("uids", [])

    if not uids:
        return Result.fail(
            Errors.validation("No task UIDs provided", field="uids")
        )

    deleted, refused = 0, []
    for uid in uids:
        result = await services.tasks.delete_for_user(uid, user_uid)
        if result.is_error:
            refused.append(uid)
        else:
            deleted += 1
    return Result.ok({"deleted_count": deleted, "refused": refused})
```

---

## Errors Factory by Category

### VALIDATION (400)

```python
# Single field - format issue
Result.fail(Errors.validation(
    message="Invalid email format",
    field="email",
    value="not-an-email",
    user_message="Please enter a valid email address"
))

# Single field - required
Result.fail(Errors.validation(
    message="Title is required",
    field="title"
))

# Single field - length constraint
Result.fail(Errors.validation(
    message="Title must be between 3 and 200 characters",
    field="title",
    value="ab"
))
```

### NOT_FOUND (404)

```python
# Resource not found
Result.fail(Errors.not_found(
    resource="Task",
    identifier="task-12345"
))

# With the internal diagnosis (details only, never sent to a client)
Result.fail(Errors.not_found(
    resource="User",
    identifier=email,
    reason="looked up by email"
))
```

### FORBIDDEN (403)

```python
# A signed-in caller without the permission. An entity that is not theirs is NOT_FOUND
Result.fail(Errors.forbidden(
    action="publish form",
    reason="Only an admin may publish a form",
    required_role="ADMIN"
))
```

### BUSINESS (422)

```python
# Uniqueness constraint (multi-entity)
Result.fail(Errors.business(
    rule="journal_uniqueness",
    message="Journal with this title already exists on this date",
    title=title,
    date=date
))

# State transition violation
Result.fail(Errors.business(
    rule="task_completion",
    message="Cannot complete task with incomplete dependencies",
    task_uid=uid,
    pending_dependencies=pending
))

# Capacity constraint
Result.fail(Errors.business(
    rule="daily_task_limit",
    message="Maximum 50 tasks per day reached",
    current_count=50,
    limit=50
))
```

### DATABASE (503)

```python
# Connection failure
Result.fail(Errors.database(
    operation="create_user",
    message="Connection to Neo4j timed out after 30s"
))

# Query execution error
Result.fail(Errors.database(
    operation="find_tasks",
    message="Query execution failed",
    query="MATCH (t:Task) WHERE t.user_uid = $uid RETURN t",
    error_code="Neo.ClientError.Statement.SyntaxError"
))

# Constraint violation (from DB)
Result.fail(Errors.database(
    operation="create_user",
    message="Unique constraint violation on email",
    constraint="user_email_unique"
))
```

### INTEGRATION (502)

```python
# API rate limit
Result.fail(Errors.integration(
    service="OpenAI",
    message="Rate limit exceeded, retry after 60 seconds",
    status_code=429,
    retry_after=60
))

# Service unavailable
Result.fail(Errors.integration(
    service="Deepgram",
    message="Transcription service temporarily unavailable",
    status_code=503
))

# Timeout
Result.fail(Errors.integration(
    service="ElevenLabs",
    message="TTS request timed out after 30 seconds",
    timeout=30
))

# Invalid response
Result.fail(Errors.integration(
    service="GitHub",
    message="Unexpected response format from API",
    expected="JSON array",
    received="null"
))
```

### SYSTEM (500)

```python
# Unexpected exception
try:
    # ... operation
except Exception as e:
    return Result.fail(Errors.system(
        message="Unexpected error during task processing",
        exception=e  # Captures stack trace
    ))

# Configuration error
Result.fail(Errors.system(
    message="Required environment variable OPENAI_API_KEY not set"
))

# Internal invariant violation
Result.fail(Errors.system(
    message="Internal error: task state inconsistent",
    expected_state=EntityStatus.ACTIVE,
    actual_state=task.status
))
```

---

## Functional Composition Examples

### Chaining Operations

```python
async def get_task_with_relationships(
    self, uid: str, user_uid: UserUID
) -> Result[TaskWithContext]:
    # Chain multiple Result-returning operations
    task_result = await self.get_task(uid, user_uid)

    if task_result.is_error:
        return task_result

    task = task_result.value

    # Get related entities
    deps_result = await self.get_dependencies(uid)
    if deps_result.is_error:
        # Continue with empty deps rather than fail
        deps = []
    else:
        deps = deps_result.value

    goals_result = await self.get_related_goals(uid)
    goals = goals_result.or_else([])  # Default to empty list

    return Result.ok(TaskWithContext(
        task=task,
        dependencies=deps,
        related_goals=goals
    ))
```

### Using .map() and .and_then()

```python
# .map() for value transformation (returns plain value)
user_result = await get_user(uid)
email_result = user_result.map(lambda u: u.email)

# .and_then() for chaining Result operations
async def process_task(uid: str) -> Result[ProcessedTask]:
    return (
        await Result.ok(uid)
        .aflat_map(self.get_task)           # Result[Task]
        .aflat_map(self.validate_task)       # Result[Task]
        .aflat_map(self.process_task)        # Result[ProcessedTask]
    )
```

### Error Transformation

```python
# Add context to errors as they propagate
result = await backend.create(entity)
result = result.map_error(lambda e: ErrorContext(
    category=e.category,
    message=e.message,
    code=e.code,
    severity=e.severity,
    details={**e.details, "operation": "create_task", "user_uid": user_uid}
))
```

---

## Testing Patterns

### Unit Test Setup

The four tests below share this setup: put them in one module with it, under `tests/unit/`
(`asyncio_mode = "auto"` in `pyproject.toml` runs an `async def` test without a marker).

```python
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from core.models.task.task import Task
from core.models.task.task_request import TaskCreateRequest
from core.models.type_hints import UserUID
from core.ports.curriculum_protocols import PsIntelligenceBackendOperations
from core.ports.domain_protocols import TasksOperations
from core.services.ps.ps_prerequisite_gate import PREREQUISITES_UNMET_RULE, PsPrerequisiteGate
from core.services.tasks.tasks_core_service import TasksCoreService
from core.utils.result_simplified import ErrorCategory, Errors, Result

USER_UID = UserUID("user_0123456789abcdef")


async def _stored(task: Task) -> Result[Task]:
    """Hand back the task the backend was given, as the real one returns the node it wrote."""
    return Result.ok(task)


@pytest.fixture
def mock_backend():
    backend = Mock(spec=TasksOperations)
    backend.create = AsyncMock(side_effect=_stored)
    return backend


@pytest.fixture
def service(mock_backend):
    return TasksCoreService(backend=mock_backend)
```

### Unit Test - Success Case

```python
async def test_create_task_success(service, mock_backend):
    result = await service.create_task(TaskCreateRequest(title="Test Task"), USER_UID)

    assert result.is_ok
    assert result.value.title == "Test Task"
    assert result.value.user_uid == USER_UID
    mock_backend.create.assert_awaited_once()
```

### Unit Test - Validation Error

```python
async def test_create_task_without_an_owner(service, mock_backend):
    result = await service.create_task(TaskCreateRequest(title="Test Task"), UserUID(""))

    assert result.is_error
    error = result.expect_error()
    assert error.category == ErrorCategory.VALIDATION
    assert error.details["field"] == "user_uid"
    mock_backend.create.assert_not_awaited()  # refused before the backend


def test_an_empty_title_never_reaches_the_service():
    # The request model refuses it at the boundary; the route answers 400
    with pytest.raises(ValidationError):
        TaskCreateRequest(title="")
```

### Unit Test - Business Rule Violation

A BUSINESS refusal is a rule the domain states. Task creation has none; the path-step
prerequisite gate is one. It refuses a learner a step whose prerequisites they have not mastered:

```python
async def test_a_step_with_an_unmastered_prerequisite_is_refused():
    backend = Mock(spec=PsIntelligenceBackendOperations)
    backend.is_published_step = AsyncMock(return_value=Result.ok(True))
    backend.fetch_prerequisite_statuses = AsyncMock(
        return_value=Result.ok(
            [
                {
                    "uid": "ps.python.functions",
                    "title": "Functions",
                    "domain": "curriculum",
                    "entity_type": "path_step",
                    "distance": 1,
                    "completed": False,
                }
            ]
        )
    )

    result = await PsPrerequisiteGate(backend).admit(USER_UID, "ps.python.decorators")

    assert result.is_error
    error = result.expect_error()
    assert error.category == ErrorCategory.BUSINESS
    assert error.details["rule"] == PREREQUISITES_UNMET_RULE
    assert error.details["unmet_uids"] == ["ps.python.functions"]
```

### Unit Test - Database Error Propagation

```python
async def test_create_task_database_error(service, mock_backend):
    mock_backend.create = AsyncMock(
        return_value=Result.fail(Errors.database("create", "Connection timeout"))
    )

    result = await service.create_task(TaskCreateRequest(title="Test Task"), USER_UID)

    assert result.is_error
    assert result.expect_error().category == ErrorCategory.DATABASE
```

### Integration Test

```python
from core.models.task.task_request import TaskCreateRequest, TaskUpdateRequest
from core.utils.result_simplified import ErrorCategory


async def test_task_lifecycle(services, test_user):
    # Create
    create_result = await services.tasks.create_task(
        TaskCreateRequest(title="Integration Test"),
        test_user.uid
    )
    assert create_result.is_ok
    task = create_result.value

    # Read
    get_result = await services.tasks.get_for_user(task.uid, test_user.uid)
    assert get_result.is_ok
    assert get_result.value.title == "Integration Test"

    # Update
    update_result = await services.tasks.update_for_user(
        task.uid,
        TaskUpdateRequest(title="Updated Title").to_intent(),
        test_user.uid
    )
    assert update_result.is_ok
    assert update_result.value.title == "Updated Title"

    # Delete
    delete_result = await services.tasks.delete_for_user(task.uid, test_user.uid)
    assert delete_result.is_ok

    # Verify deleted
    verify_result = await services.tasks.get_for_user(task.uid, test_user.uid)
    assert verify_result.is_error
    assert verify_result.error.category == ErrorCategory.NOT_FOUND
```
---

## Backend Decorator Pattern

### @safe_backend_operation

```python
# core/utils/error_boundary.py — applied on backend methods, e.g. _crud_mixin.py
from core.utils.error_boundary import safe_backend_operation

@safe_backend_operation("get")
async def get(self, uid: str) -> Result[T | None]:
    ...
```

The decorator guarantees the method returns a `Result`: a `NEO4J_EXCEPTIONS` error becomes
`Result.fail(Errors.database(operation=<name>, ...))`, any other exception
`Result.fail(Errors.system(...))` (its `# safety-net:` arm), and a non-`Result` return value
is wrapped in `Result.ok(...)`.
