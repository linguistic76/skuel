"""Shared skeleton for get_filtered_context() across all domain facades.

Domains provide callables for domain-specific stats, filters, and sorting.
The helper enforces the common pattern: fetch → stats → filter → sort → return.

See: /docs/roadmap/askesis-intelligence-doors.md § The zoom lens's place in it
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from core.ports.query_types import ListContext
from core.utils.result_simplified import Result

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from core.utils.list_view import ListView


async def build_filtered_context[E](
    fetch_all: Callable[[], Awaitable[Result[list[E]]]],
    compute_stats: Callable[[list[E]], dict[str, int | float]],
    view: ListView[E],
    *,
    group: str,
    sort_by: str,
    facets: Mapping[str, str | None] | None = None,
    compute_metadata: Callable[[list[E]], dict[str, Any]] | None = None,
) -> Result[ListContext]:
    """Build a filtered, sorted entity list with pre-filter stats.

    The stats half is live; the filter-and-sort half is staged. The one caller, the
    daily plan's domain-health read (``_query_domain_stats``), passes no ``sort_by``
    and reads ``stats`` only, so ``entities`` and ``metadata`` have no reader yet.
    They wait for an Askesis tool-selection entry (``core/services/askesis/query_tools.py``)
    that answers a typed per-domain read — "my overdue tasks by due date". Registered
    staged in ``scripts/detect_bloat.py`` (``_ZOOM_LENS_FILTER_HALF``): keep it.

    The list is selected through the domain's ``ListView`` — the declaration its list
    page reads — so a group, a facet or an order named here is the one the page shows.

    Args:
        fetch_all: Async callable that fetches ALL entities (pre-filtering).
        compute_stats: Computes stats dict from the full entity set (before filtering).
        view: The domain's list declaration.
        group: The group to list (``"all"`` for every entity).
        sort_by: The order to list it in.
        facets: Facet name -> value, for the facets that narrow the group; an
            absent value narrows nothing.
        compute_metadata: Optional. Computes domain-specific metadata from the full
            entity set (e.g., tasks' project/assignee lists for UI dropdowns).

    Returns:
        Result[ListContext] with entities, stats, and optional metadata.
    """
    all_result = await fetch_all()
    if all_result.is_error:
        return Result.fail(all_result)
    all_entities = all_result.value

    context: ListContext = {
        "entities": view.select(all_entities, group=group, sort_by=sort_by, facets=facets),
        "stats": compute_stats(all_entities),
    }
    if compute_metadata is not None:
        context["metadata"] = compute_metadata(all_entities)
    return Result.ok(context)
