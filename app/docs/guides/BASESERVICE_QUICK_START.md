---
updated: 2026-12-14
---

# BaseService Quick Start Guide

**Purpose:** Get new developers productive with SKUEL's BaseService architecture in <30 minutes.

**Audience:** Developers new to SKUEL's service layer

**Last Updated:** 2026-04-21

---

## TL;DR - 30 Second Summary

SKUEL uses **BaseService** (6 mixins) + **Facade Pattern** (7-14 sub-services) for all Activity Domains.

**For Production:**
```python
from core.services.tasks_service import TasksService  # Import facade
result = await tasks_service.create_task(request, user_uid)  # Auto-delegates to sub-services
```

**For Testing:**
```python
from core.services.tasks import TasksCoreService  # Import sub-service directly
core = TasksCoreService(backend=mock_backend)
```

**Key Concept:** Facades delegate 50+ methods to specialized sub-services via explicit `async def` methods. You don't need to know which sub-service handles what - just call the facade method.

---

## Architecture Overview (5 Minutes)

### The Big Picture

SKUEL's service layer has **3 levels**:

```
1. BaseService (6 mixins)          ← Foundation layer
   ├─ ConversionHelpersMixin        ← DTO conversion
   ├─ CrudOperationsMixin           ← CRUD + ownership + lifecycle hooks
   ├─ SearchOperationsMixin         ← Search/filtering
   ├─ RelationshipOperationsMixin   ← Graph relationships
   ├─ TimeQueryMixin                ← Date-based queries
   └─ ContextOperationsMixin        ← Graph context

2. Sub-Services (3-11 per domain)  ← Implementation layer
   ├─ CoreService                   ← CRUD operations
   ├─ SearchService                 ← Search/discovery
   ├─ IntelligenceService           ← Analytics
   ├─ RelationshipsService          ← Cross-domain relationships
   └─ Domain-specific services      ← Progress, Scheduling, Planning, etc.

3. Facade (1 per domain)           ← Public API layer
   └─ TasksService                  ← Auto-delegates to sub-services
```

### Key Concepts

**1. BaseService provides 100+ methods via 6 mixins**
- Methods like `create()`, `get()`, `search()`, `verify_ownership()`
- All Activity Domain services extend BaseService

**2. Sub-services specialize in one responsibility**
- CoreService = CRUD
- SearchService = Queries
- IntelligenceService = Analytics

**3. Facades delegate to sub-services via explicit methods**
- Each facade has ~50 explicit `async def` delegation methods
- Call `tasks_service.create_task()` → delegates to `core.create_task()`

**4. DomainConfig configures BaseService behavior**
- Single source of truth for search fields, date fields, ownership, etc.
- Replaces 18 scattered class attributes

---

## Common Tasks (10 Minutes)

### Task 1: Create a new entity

**Question:** "How do I create a Task?"

**Answer:** Use the facade's create method:

```python
from core.services.tasks_service import TasksService
from core.models.task.task_request import TaskCreateRequest

# In production code (route/service)
tasks_service = services.tasks  # Get from DI container
request = TaskCreateRequest(
    title="Learn BaseService",
    description="Read quick start guide",
    priority="high",
)
result = await tasks_service.create_task(request, user_uid="user_5f2c8e1a9b3d7046")

if result.is_ok:
    task = result.value
    print(f"Created task: {task.uid}")
else:
    error = result.expect_error()
    print(f"Failed: {error.message}")
```

**Behind the scenes:**
1. `tasks_service.create_task()` → delegates to `core.create_task()`
2. `core.create_task()` → validates, converts to domain model, calls backend
3. Backend → saves to Neo4j
4. Event published: `TaskCreated`

---

### Task 2: Search for entities

**Question:** "How do I search for Tasks?"

**Answer:** Use the facade's `search` sub-service for text search, and the facade's own
filter methods:

```python
# Text search (user_uid scopes to current user for Activity Domains).
# `tasks_service.search` is the TasksSearchService, not a method.
user_uid = require_authenticated_user(request)
result = await tasks_service.search.search("meditation", limit=10, user_uid=user_uid)

# Filter by status
from core.models.enums.entity_enums import EntityStatus
result = await tasks_service.get_by_status(EntityStatus.ACTIVE, user_uid=user_uid)

# Filter by category
result = await tasks_service.get_by_category("health", user_uid=user_uid)

# Domain-specific query
result = await tasks_service.get_tasks_for_goal("goal.health-2024", user_uid)
```

**Behind the scenes:**
- `search()` → delegates to `search.search()`
- Uses `DomainConfig.search_fields` to determine which fields to search
- `user_uid` injects `WHERE n.user_uid = $user_uid` to prevent cross-user data leakage
- Returns list of domain models (not DTOs)

---

### Task 3: Update an entity

**Question:** "How do I update a Task?"

**Answer:** Build a typed `TaskUpdateIntent` and pass it to the facade (ADR-066 — updates
are never raw dicts):

```python
from core.models.task import TaskUpdateIntent

result = await tasks_service.update_task(
    "task.learn-baseservice",
    TaskUpdateIntent(priority="urgent", status="in_progress"),
)
```

Only the fields you set are written; a field left at the default `UNSET` is untouched,
while setting one to `None` is an explicit clear.

**With ownership verification:**
```python
# Ensures user owns the task before updating
result = await tasks_service.update_for_user(
    "task.learn-baseservice",
    TaskUpdateIntent(priority="urgent"),
    user_uid="user_5f2c8e1a9b3d7046",
)
# Returns 404 if user doesn't own the task
```

**From an HTTP handler**, build the intent from the validated request — `TaskUpdateRequest.to_intent()`
carries only the fields the client actually sent (the generic `CRUDRouteFactory` does this for you).

---

### Task 4: Complete an entity

**Question:** "How do I mark a Task as complete?"

**Answer:** Post the status through the one completion door, `update_task`:

```python
result = await tasks_service.update_task(
    "task.learn-baseservice",
    TaskUpdateIntent(status="completed", actual_minutes=30),
)
```

**Cascade behavior:**
1. Updates Task status to COMPLETED
2. Records completion time and quality
3. Updates UserContext statistics
4. Checks and unblocks dependent tasks
5. Publishes TaskCompleted event

---

### Task 5: Query relationships

**Question:** "How do I find a user's Tasks that require a specific KU?"

**Answer:** A Ku is shared content — every learner's tasks point at it — so the read
takes the viewer and returns that user's tasks only:

```python
result = await tasks_service.relationships.find_by_semantic_filter(
    target_uid="ku.graph-databases",
    user_uid=user_uid,
    min_confidence=0.7,
    direction="incoming",
)
```

---

### Task 6: Get analytics

**Question:** "How do I analyze a user's task patterns?"

**Answer:** Use the intelligence service:

```python
# Learning patterns (generic 5-pattern engine — also available for Goals/Habits/Events/Choices/Principles)
patterns_result = await tasks_service.analyze_learning_patterns(
    user_uid="user_5f2c8e1a9b3d7046",
    timeframe_days=30,
)

# Knowledge-aware priorities (Tasks-only — requires task.knowledge_mastery_check field)
priorities_result = await tasks_service.calculate_knowledge_aware_priorities(
    user_uid="user_5f2c8e1a9b3d7046"
)
```

**Behind the scenes:**
- `_productivity_mixin` delegates to `TaskKnowledgeAnalyzer` (`/core/services/tasks/task_knowledge_analyzer.py`)
- `TaskKnowledgeAnalyzer` extends the generic `KnowledgePatternAnalyzer` with Task-specific `MASTERY_VALIDATION` detection
- Routes: `GET /api/tasks/knowledge-patterns`, `GET /api/tasks/knowledge-priorities`
- Pure Cypher analytics (no AI/LLM dependencies)

---

## Decision Trees (5 Minutes)

### Decision 1: Which service should I import?

```
Am I writing production code (routes, services)?
├─ YES → Import the FACADE
│  └─ from core.services.tasks_service import TasksService
│
└─ NO → Am I writing unit tests?
    ├─ YES → Import the SUB-SERVICE directly
    │  └─ from core.services.tasks import TasksCoreService
    │
    └─ NO → Am I implementing a new feature?
        └─ Add method to appropriate sub-service (core/search/intelligence)
```

**Why?**
- **Facade:** Provides complete API, auto-delegation, easier to use
- **Sub-service:** Easier to mock in tests, fine-grained control

---

### Decision 2: Which sub-service handles my operation?

```
What do I want to do?
│
├─ Create/Read/Update/Delete?
│  └─ Use: facade method (delegates to core)
│     Example: tasks_service.create_task()
│
├─ Search or filter?
│  └─ Use: the search sub-service, or a facade filter method
│     Example: tasks_service.search.search("query", user_uid=user_uid)
│
├─ Analyze or get insights?
│  └─ Use: facade intelligence method (delegates to intelligence)
│     Example: tasks_service.generate_task_insights(user_uid)
│
├─ Complete or track progress?
│  └─ Use: facade progress method (delegates to progress)
│     Example: tasks_service.check_prerequisites(uid, context)
│
└─ Create/query relationships?
   └─ Use: facade relationship method (delegates to UnifiedRelationshipService)
      Example: tasks_service.link_task_to_knowledge(task_uid, ku_uid)
```

**Key Insight:** You don't need to know which sub-service handles what - just call the facade method!

---

### Decision 3: How do I find available methods?

```
I need to find a method...
│
├─ I know the operation name (e.g., "create task")
│  └─ Use IDE autocomplete: tasks_service.create_<TAB>
│
├─ I want to see all methods
│  ├─ Read: /docs/reference/BASESERVICE_METHOD_INDEX.md
│  └─ Or: Read facade docstring (has full delegation list)
│
├─ I want to understand a specific sub-service
│  └─ Read: /docs/reference/SUB_SERVICE_CATALOG.md
│
└─ I want to see the big picture
   └─ Read: /docs/architecture/SERVICE_TOPOLOGY.md
```

---

## Common Patterns (5 Minutes)

### Pattern 1: Result[T] Error Handling

All service methods return `Result[T]`:

```python
result = await tasks_service.create_task(request, user_uid)

# Check for errors
if result.is_error:
    error = result.expect_error()
    print(f"Failed: {error.message} ({error.code})")
    return

# Extract value
task = result.value
print(f"Success: {task.uid}")
```

**Key methods:**
- `result.is_ok` - Check for success
- `result.is_error` - Check for failure
- `result.value` - Get successful value
- `result.expect_error()` - Get error object

---

### Pattern 2: Ownership Verification

Activity Domains (Tasks, Goals, Habits, etc.) require ownership checks:

```python
# Verify ownership before retrieving
task_result = await tasks_service.verify_ownership(
    uid="task.learn-baseservice",
    user_uid="user_5f2c8e1a9b3d7046",
)
# Returns Task if owned, NotFound error if not owned

# Or use get_for_user (same as verify_ownership)
task_result = await tasks_service.get_for_user(
    uid="task.learn-baseservice",
    user_uid="user_5f2c8e1a9b3d7046",
)
```

**Why?**
- Multi-tenant security: users can only access their own entities
- Returns 404 for entities they don't own (not 403 - prevents enumeration)

**Curriculum domains (KU, PS, LP) don't need ownership checks** - content is shared.

---

### Pattern 3: Graph Context Retrieval

Get entity with full graph context (neighborhood):

```python
result = await tasks_service.intelligence.get_with_context(
    uid="task.learn-baseservice",
    depth=2,  # How many hops to traverse
)

if result.is_ok:
    task, graph_context = result.value
    print(f"Task: {task.title}")
    print(f"Related KUs: {graph_context.knowledge_units}")
    print(f"Related Goals: {graph_context.goals}")
```

**Depth parameter:**
- `depth=1` - Direct neighbors only
- `depth=2` - Neighbors + their neighbors (default)
- `depth=3+` - Deeper traversal (use sparingly - performance impact)

---

### Pattern 4: Factory Pattern for Sub-Services

When implementing a new facade, use the factory:

```python
from core.services.activity_domain_config import create_common_sub_services

class TasksService(BaseService[TasksOperations, Task]):
    def __init__(self, backend, ...):
        super().__init__(backend, "tasks")

        # Factory builds the common sub-services for every Activity Domain: core, search,
        # relationships, event_handler, learning; intelligence only where the domain's config
        # names a class; knowledge_intelligence passed through. No domain opts out.
        common = create_common_sub_services(
            domain="tasks",
            backend=backend,
            graph_intel=graph_intel,
            activity_knowledge_intelligence=activity_knowledge_intelligence,  # required
            event_bus=event_bus,
            insight_store=insight_store,
        )

        self.core = common.core                        # TasksCoreService
        self.search = common.search                    # TasksSearchService
        self.relationships = common.relationships      # UnifiedRelationshipService
        self.event_handler = common.event_handler      # TaskEventHandlerService
        self.learning = common.learning                # TasksLearningService
        self.knowledge_intelligence = common.knowledge_intelligence  # shared singleton
        # common.intelligence is None here: Tasks' config names no intelligence_class,
        # so the facade builds TasksIntelligenceService itself
```

**Eliminates:** ~80 lines of repetitive initialization code

---

## Testing Patterns (5 Minutes)

### Pattern 1: Mock Sub-Services in Tests

```python
import pytest
from unittest.mock import AsyncMock
from core.services.tasks import TasksCoreService
from core.utils.result_simplified import Result
from tests.helpers.seed_uids import seed_user_uid

@pytest.fixture
def mock_backend():
    """Mock backend for testing."""
    backend = AsyncMock()
    backend.create.return_value = Result.ok(task)
    return backend

async def test_create_task(mock_backend):
    """Test task creation."""
    core = TasksCoreService(backend=mock_backend)

    result = await core.create_task(request, user_uid=seed_user_uid("test"))

    assert result.is_ok
    assert result.value.uid == "task.test"
    mock_backend.create.assert_called_once()
```

---

### Pattern 2: Integration Testing with Real Backend

The service runs on its domain backend (`TasksBackend`), taken from the composition root's own
constructor — the `production_backends` fixture is `create_all_backends` over the shared driver, and
`tests/unit/test_production_backend_census.py` fails a test that builds the backend by hand (a
generic `UniversalNeo4jBackend[Task]` has none of the Task-specific reads the service calls). The
owner is a seeded user (`ensure_test_users`), and the uids fit the uid grammar (the integration
census fails a test that writes one outside it).

```python
import pytest_asyncio

from core.models.task.task_request import TaskCreateRequest
from core.models.task.task_update_intent import TaskUpdateIntent
from core.services.tasks import TasksCoreService
from tests.helpers.seed_uids import seed_user_uid

@pytest_asyncio.fixture
async def tasks_core_service(production_backends):
    """Real TasksCoreService with real backend."""
    return TasksCoreService(backend=production_backends["tasks_backend"])


async def test_task_lifecycle(tasks_core_service, clean_neo4j, ensure_test_users):
    """Test full task lifecycle."""
    create_result = await tasks_core_service.create_task(
        TaskCreateRequest(title="Write the report"), seed_user_uid("test")
    )
    task = create_result.value

    update_result = await tasks_core_service.update_task(
        task.uid, TaskUpdateIntent(priority="medium")
    )

    delete_result = await tasks_core_service.delete_task(task.uid)

    assert all(r.is_ok for r in [create_result, update_result, delete_result])
```

---

## FAQ (5 Minutes)

### Q: Why 6 mixins instead of one big BaseService?

**A:** Single Responsibility Principle + Composability

- Each mixin has ONE focused responsibility
- Easier to understand, test, and maintain
- Services can pick which mixins they need (future flexibility)

---

### Q: Why facades with explicit delegation methods?

**A:** Clean Public API + MyPy-native type safety

- Facades expose a single unified API across all sub-services
- Explicit `async def` methods are visible to MyPy without any workarounds
- No dynamic generation, no parallel protocol file to maintain
- Add a method to a sub-service, add one delegation line to the facade — done

---

### Q: When should I access sub-services directly?

**A:** Rarely - only for testing or custom composition

**95% of usage:** Call facade methods (auto-delegates)
**5% of usage:** Direct sub-service access (testing, debugging)

---

### Q: How do I add a new method to a domain?

**A:** Add to appropriate sub-service, then add explicit delegation method to facade

```python
# 1. Add method to sub-service (e.g., TasksCoreService)
async def my_new_method(self, arg: str) -> Result[Task]:
    ...

# 2. Add explicit delegation method in facade (TasksService)
async def my_new_method(self, *args: Any, **kwargs: Any) -> Any:
    return await self.core.my_new_method(*args, **kwargs)

# 3. Use from facade
result = await tasks_service.my_new_method("value")
```

---

### Q: What's the difference between Intelligence and AI services?

**A:** Intelligence = Pure Cypher analytics, AI = LLM-powered features

**IntelligenceService (BaseAnalyticsService):**
- Pure Cypher graph queries
- No AI/LLM dependencies
- App works without it
- Performance metrics, pattern detection

**AIService (BaseAIService) - OPTIONAL:**
- LLM-powered features
- Embeddings, semantic search
- Content generation
- App works without it (fail-fast if missing)

---

### Q: How do I know which DomainConfig to use?

**A:** Use factory functions for common patterns

```python
# Activity Domains (Tasks, Goals, Habits, Events, Choices, Principles):
# one config per domain, in core/services/<domain>/<domain>_domain_config.py,
# held by the facade and every sub-service (`_config = TASKS_DOMAIN_CONFIG`)
from core.services.domain_config import create_activity_domain_config

TASKS_DOMAIN_CONFIG = create_activity_domain_config(
    dto_class=TaskDTO,
    model_class=Task,
    date_field="due_date",
    completed_statuses=("completed", "cancelled"),
)
# config_lookup_label defaults to model_class.__name__ ("Task") — the
# LABEL_CONFIGS registry key. Pass it explicitly if your model name diverges
# from the registry key. What the domain's Cypher matches is the label its
# backend is built with, not a config field.

# Curriculum Domains (KU, PS, LP)
from core.services.domain_config import create_curriculum_domain_config

_config = create_curriculum_domain_config(
    dto_class=PathStepDTO,
    model_class=PathStep,
    search_fields=("title", "intent", "description"),
)
```

---

## Protocol-Mixin Compliance (2 Minutes)

**Key Achievement:** 100% protocol-mixin alignment with automated verification.

### The Pattern

Each BaseService mixin has a corresponding protocol:
- `ConversionHelpersMixin` → `ConversionOperations`
- `CrudOperationsMixin` → `CrudOperations`
- `SearchOperationsMixin` → `SearchOperations`
- (and 4 more)

### Automated Verification

**TYPE_CHECKING blocks** ensure protocols match implementations:

```python
# All 6 mixins include this verification pattern
if TYPE_CHECKING:
    from core.ports.base_service_interface import ConversionOperations

    # MyPy verifies signatures match - fails at compile time if they don't
    _protocol_check: type[ConversionOperations[Any]] = ConversionHelpersMixin
```

**How It Works:**
- ✅ Zero runtime cost (only runs during MyPy type checking)
- ✅ Automatic verification (29 tests catch all mismatches)
- ✅ Self-maintaining (tests fail immediately if signatures drift)

### Verification Commands

```bash
# Run protocol compliance tests
uv run pytest tests/unit/test_protocol_mixin_compliance.py -v
# Expected: 29 passed

# Verify with MyPy
uv run mypy core/services/mixins/*.py
```

**Result:** No manual synchronization needed - the system enforces correctness automatically.

**See:** `/docs/patterns/protocol_architecture.md` for details

---

## Next Steps

**Congratulations!** You now understand SKUEL's BaseService architecture.

### Recommended Reading Order

1. ✅ **This guide** (you are here)
2. 📖 [Sub-Service Catalog](../reference/SUB_SERVICE_CATALOG.md) - Which service does what
3. 📖 [Method Index](../reference/BASESERVICE_METHOD_INDEX.md) - Complete method listing
4. 📊 [Service Topology](../architecture/SERVICE_TOPOLOGY.md) - Architecture diagrams
5. 📚 [BaseService Source](/core/services/base_service.py) - Implementation details
6. 📚 [Example Facade Source](/core/services/tasks_service.py) - Explicit delegation pattern

### Practice Exercise

**Try this:** Create a Goal, link it to a KU, complete it, and analyze the results.

```python
from datetime import timedelta

from core.models.goal.goal_request import GoalCreateRequest
from core.utils.timestamp_helpers import today_in
from core.utils.zone_context import current_zone

# 1. Create a goal
goal_result = await goals_service.create_goal(
    GoalCreateRequest(title="Learn SKUEL Architecture", target_date=today_in(current_zone()) + timedelta(days=30)),
    user_uid="user_5f2c8e1a9b3d7046",
)
goal = goal_result.value

# 2. Link to knowledge
await goals_service.link_goal_to_knowledge(
    goal_uid=goal.uid,
    knowledge_uid="ku.graph-databases",
    proficiency_required="advanced",
)

# 3. Complete the goal (GoalAchieved is published; its subscribers do the rest)
await goals_service.complete_goal(goal.uid)

# 4. Analyze
dashboard_result = await goals_service.get_goal_progress_dashboard(goal.uid)
print(dashboard_result.value)
```

**Expected time:** 10 minutes

---

## Getting Help

- 📖 **Documentation:** `/docs/` directory
- 💬 **Ask:** Questions in team chat
- 🐛 **Issues:** File in GitHub
- 📝 **CLAUDE.md:** Quick reference for AI-assisted development

**Remember:** The facade handles 95% of use cases. Start there, only dive into sub-services when you need fine-grained control.
