---
title: Standalone Service Pattern
updated: 2026-12-12
category: patterns
related_skills:
- base-analytics-service
related_docs:
- /docs/decisions/ADR-019-transcription-service-standalone.md
---
# Standalone Service Pattern

When to use a standalone service instead of extending `BaseService`.

**Decision context:** See [ADR-019](../decisions/ADR-019-transcription-service-standalone.md) for the transcription service case study.

---
## Related Skills

For implementation guidance, see:
- [@base-analytics-service](../../.claude/skills/base-analytics-service/SKILL.md)

## When to Use Standalone Services

Use a standalone service (no `BaseService` inheritance) when:

1. **Processing pipeline** - The service transforms data (audio → text, file → entity)
2. **Different semantics** - Service doesn't fit CRUD entity pattern
3. **External integration** - Primary job is calling external APIs
4. **LSP violations** - Extending BaseService would require incompatible method signatures

### Service Categories in SKUEL

| Category | Base Class | Characteristics | Examples |
|----------|------------|-----------------|----------|
| **Activity (6)** | BaseService | Direct CRUD, entity creation | Tasks, Goals, Habits, Events, Choices, Principles |
| **Finance Domain (1)** | Standalone facade | Admin-only, 5 sub-services | Finance |
| **Curriculum (3)** | Standalone facades | Knowledge organization | KU, PS, LP |
| **Content/Organization (3)** | Standalone | File upload, AI processing, navigation | Journals, Assignments, MOC |
| **Transcription** | **Standalone** | Audio processing pipeline | TranscriptionService |

---

## Standalone Service Structure

### File Organization

```
core/
├── models/{domain}/
│   └── {domain}.py              # Domain model + Pydantic requests
├── services/{domain}/
│   ├── __init__.py              # Module exports
│   └── {domain}_service.py      # Main service (focused methods)
├── events/
│   └── {domain}_events.py       # Domain events

adapters/
├── external/{provider}/
│   ├── __init__.py              # Protocols + exports
│   └── adapter.py               # Thin API wrapper
├── inbound/
│   └── {domain}_routes.py       # API routes
```

### Example: Transcription Service

```python
class TranscriptionService:
    """Standalone processing service - no BaseService inheritance."""

    def __init__(
        self,
        backend: BackendOperations[Transcription],
        deepgram_adapter: DeepgramAdapter | None,
        event_bus: EventBus | None,
    ):
        self.backend = backend
        self.deepgram = deepgram_adapter
        self.event_bus = event_bus

    # CRUD - focused, minimal
    async def create(self, request: TranscriptionCreateRequest, user_uid: UserUID) -> Result[Transcription]: ...
    async def get(self, uid: str) -> Result[Transcription | None]: ...
    async def delete(self, uid: str) -> Result[bool]: ...
    async def list(self, user_uid: UserUID, status: str | None, limit: int, offset: int) -> Result[list[Transcription]]: ...

    # Processing - the core job
    async def process(self, uid: str, options: ProcessingOptions | None) -> Result[Transcription]: ...
    async def retry(self, uid: str) -> Result[Transcription]: ...

    # Query
    async def search(self, query: str, user_uid: UserUID, limit: int) -> Result[list[Transcription]]: ...
    async def get_by_status(self, status: str, user_uid: UserUID, limit: int) -> Result[list[Transcription]]: ...
```

---

## Key Principles

### 1. Focus on Core Job

Identify the core job and eliminate everything else:

```
TranscriptionService Core Job:
Audio File → Deepgram API → Transcript Text
```

Everything else (journal creation, user notifications) is handled via events.

### 2. Thin External Adapters

Keep external API adapters thin - no business logic:

```python
class DeepgramAdapter:
    """Thin wrapper - API calls only, no business logic."""

    async def transcribe_audio(self, audio: bytes, options: TranscriptionOptions) -> Result[TranscriptionResult]:
        """Call Deepgram API and return raw result."""
        # Direct API call, no business logic; the caller reads the file
        response = await self.client.transcribe(audio, options)
        return Result.ok(TranscriptionResult.from_response(response))
```

### 3. Event-Driven Decoupling

Don't create entities from other domains directly. Publish events instead:

```python
# DON'T - Tight coupling
async def process(self, uid: str) -> Result[Transcription]:
    # ... process audio ...
    # DON'T create journal here
    journal = await self.journal_service.create(...)  # TIGHT COUPLING

# DO - Event-driven
async def process(self, uid: str) -> Result[Transcription]:
    # ... process audio ...
    # Publish event, let downstream services handle it
    await self.event_bus.publish(TranscriptionCompleted(
        transcription_uid=uid,
        user_uid=user_uid,
        transcript_text=result.text,
        # ... other data ...
    ))
```

### 4. Standard Backend Protocol

Even standalone services use `BackendOperations[T]`:

```python
# In services_bootstrap/_backends.py — create_all_backends builds every backend
transcription_backend = UniversalNeo4jBackend[Transcription](
    driver, NeoLabel.TRANSCRIPTION, Transcription, prometheus_metrics=prometheus_metrics
)

# In services_bootstrap/_core_services.py — the service reads its entry
transcription_service = TranscriptionService(
    backend=transcription_backend,
    deepgram_adapter=deepgram_adapter,
    event_bus=event_bus,
)
```

---

## Events Pattern

Define domain events for downstream processing:

```python
# core/events/transcription_events.py
from dataclasses import dataclass
from core.events.base_event import BaseEvent

@dataclass(frozen=True)
class TranscriptionCompleted(BaseEvent):
    transcription_uid: str
    user_uid: UserUID
    transcript_text: str
    audio_file_path: str
    confidence_score: float
    duration_seconds: float
    word_count: int

@dataclass(frozen=True)
class TranscriptionFailed(BaseEvent):
    transcription_uid: str
    user_uid: UserUID
    error_message: str
    audio_file_path: str
```

Downstream services subscribe:

```python
# Example: downstream service subscribes to transcription events
event_bus.subscribe(TranscriptionCompleted, downstream_service.on_transcription_completed)
```

---

## Processing Flow

Standard flow for processing services:

```
1. create(request, user_uid)     → Entity (status: PENDING)
2. process(uid, options)         → External API → Entity (status: COMPLETED)
   └── Publishes {Domain}Completed event
3. Downstream services subscribe to event
```

### Status States

```python
class ProcessingStatus(str, Enum):
    PENDING = "pending"       # Created, awaiting processing
    PROCESSING = "processing" # Currently being processed
    COMPLETED = "completed"   # Successfully processed
    FAILED = "failed"         # Processing failed
```

---

## Route Endpoints

The pattern's live instance is `transcription_api.py` — the uid and the status ride as
query parameters, and every per-entity door verifies ownership first (404 on a foreign
uid):

| Method | Endpoint | Service Method | Purpose |
|--------|----------|----------------|---------|
| POST | `POST /api/transcriptions` | create() | Create new entity |
| GET | `GET /api/transcriptions/get?uid=` | get() | Get entity |
| DELETE | `DELETE /api/transcriptions/delete?uid=` | delete() | Delete entity |
| GET | `GET /api/transcriptions` | list() | List the caller's entities |
| POST | `POST /api/transcriptions/process?uid=` | process() | **Trigger processing** |
| POST | `POST /api/transcriptions/retry?uid=` | retry() | Retry failed processing |
| GET | `GET /api/transcriptions/search?q=` | search() | Search the caller's entities by transcript text |
| GET | `GET /api/transcriptions/status?status=` | get_by_status() | Filter by status (`TranscriptionStatus` value) |
| GET | `GET /api/transcriptions/health` | - | Health check (unauthenticated) |

---

## Bootstrap Wiring

```python
# In services_bootstrap/_core_services.py
from core.config.deepgram_config import load_deepgram_config

# 1. Load config and create external adapter
deepgram_config = load_deepgram_config()  # reads config/deepgram.toml
deepgram_adapter = DeepgramAdapter(api_key, config=deepgram_config)

# 2. The backend — a standard UniversalNeo4jBackend[Transcription], built in
#    create_all_backends (services_bootstrap/_backends.py) and passed in
transcription_backend = backends["transcription_backend"]

# 3. Create service
transcription_service = TranscriptionService(
    backend=transcription_backend,
    deepgram_adapter=deepgram_adapter,
    event_bus=event_bus,
)
```

See: [Deepgram Configuration Guide](../configuration/DEEPGRAM_CONFIG.md) for all available options.

---

## Comparison: Standalone vs BaseService

| Aspect | BaseService | Standalone |
|--------|-------------|------------|
| **Use case** | Activity domains, CRUD entities | Processing pipelines, external integrations |
| **Inheritance** | Extends BaseService[B, T] | No inheritance |
| **Methods** | 20+ inherited methods | 6-10 focused methods |
| **Configuration** | Class attributes | Constructor params |
| **Ownership** | Built-in (verify_ownership) | Service-level (e.g. TranscriptionService.verify_ownership) |
| **Search** | Inherited graph-aware search | Manual implementation |
| **Graph enrichment** | Automatic via _config | Manual if needed |

---

## See Also

- **Decision context:** [ADR-019](../decisions/ADR-019-transcription-service-standalone.md) - Transcription simplification
- **Event-driven architecture:** `/docs/patterns/event_driven_architecture.md`
- **BaseService pattern:** `/docs/patterns/CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md`
