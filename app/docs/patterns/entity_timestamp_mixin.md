---
title: EntityTimestampMixin - Timestamp Property-Dict Helper
updated: 2027-01-01
category: patterns
related_skills: []
related_docs: []
---

# EntityTimestampMixin — Timestamp Property-Dict Helper

*Last updated: 2027-01-02*

## Overview

`EntityTimestampMixin` provides one static helper, the timestamp property dict a
raw-dict update spreads into what it writes.

**Location:** `/core/services/entity_timestamp_mixin.py`

## Method

| Method | Purpose | Returns |
|--------|---------|---------|
| `update_properties()` | Timestamp dict for Neo4j updates | `{"updated_at": iso}` — `now_utc()`, stored with `+00:00` |

There is one clock, aware UTC
([ADR-089](../decisions/ADR-089-instants-utc-days-in-a-zone.md)); a page shows the stamp in the
user's zone.

## Usage

```python
from core.services.entity_timestamp_mixin import EntityTimestampMixin

class TranscriptionService(EntityTimestampMixin):

    async def mark_processing(self, uid: str) -> Result[None]:
        # Spread into the backend update dict
        return await self.backend.update(uid, {"status": "processing", **self.update_properties()})
```

`update_properties()` sits on the `backend.update` side of the ADR-066 boundary —
it produces a raw property dict, not a typed `*UpdateIntent`.  Mark with
`# raw-write: timestamp bump` when mixing with other property updates to make
the intent explicit.

## Services Using EntityTimestampMixin

| Service | File | Usage |
|---------|------|-------|
| `TranscriptionService` | `transcription/transcription_service.py` | `update_properties()` for status updates |

## See Also

- Implementation: `/core/services/entity_timestamp_mixin.py`
- Timestamp helpers: `/core/utils/timestamp_helpers.py`
