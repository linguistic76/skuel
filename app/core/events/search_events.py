"""
Search Domain Events
====================

Events published by SearchRouter for search behavior logging.

``SearchExecuted`` fires from SearchRouter's external entry points only
(faceted / intelligent / advanced), for a search that searched every kind it asked:
a failed search, or one that names a failed kind (``failed_domains``), fires none.

Subscribers:
- SearchEventRecorder (persists :SearchEvent nodes for discovery analytics —
  content-gap analysis now, clustering/temporal/CTR once 1000+ events exist;
  see /docs/roadmap/DISCOVERY_ANALYTICS_ROADMAP.md)
"""

from dataclasses import dataclass
from typing import ClassVar

from core.events.base import BaseEvent
from core.models.type_hints import UserUID


@dataclass(frozen=True)
class SearchExecuted(BaseEvent):
    """
    Published when a search runs through a SearchRouter external entry point.

    One event per external search that searched every kind it asked — a failed
    search, or one naming a failed kind, publishes none, so the gap report does not
    read an outage as missing content. Internal fan-out (intelligent_search's
    per-domain faceted_search calls, cross-domain sweeps) never publishes.
    Empty/whitespace-only queries are not published: filter-only searches
    carry no gap signal, and /search/results short-circuits them anyway.

    Subscribers:
    - SearchEventRecorder (persist :SearchEvent for discovery analytics)
    """

    query_text: str
    user_uid: UserUID | None
    entry_point: str  # "faceted" | "intelligent" | "advanced"
    result_count: int
    zero_results: bool
    semantic_boost: bool = False
    domains: tuple[str, ...] = ()  # requested domain scope; () = cross-domain sweep
    filters_json: str = "{}"  # json.dumps of active property filters

    event_type: ClassVar[str] = "search.executed"
