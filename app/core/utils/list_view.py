"""A list's vocabulary, declared once.

A ``ListView`` names the groups a list divides into (``active``, ``overdue``), the
facets that narrow it (``priority``, ``category``) and the orders it sorts in. Every
reader of the list — the page's tabs, the stat tiles that link to them, a facade's
``get_filtered_context`` — asks the one declaration, so a tile counts exactly the
rows its tab lists and a word means the same thing at every door.

Usage:
    view = TASK_LIST_VIEW
    view.count(tasks, "active")  # the Active tile
    view.select(tasks, group="active", sort_by="priority")  # the Active tab
    view.select(tasks, group="all", facets={"project": "skuel"})

See: /docs/patterns/UI_COMPONENT_PATTERNS.md
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from _typeshed import SupportsRichComparison

ALL = "all"
"""The group word that names no group: every item."""

_PAGE_STATUS_PARAM = "status"
_PAGE_SORT_PARAM = "sort_by"


@dataclass(frozen=True)
class ListView[E]:
    """One list's groups, facets and sort orders.

    Attributes:
        groups: Group word -> whether an item belongs to it. ``"all"`` is not a
            group; it names every item.
        sorts: Sort word -> (sort key, reverse).
        default_group: The group a reader shows when none is asked for.
        default_sort: The order a reader uses when none is asked for, or when the
            word asked for names no order.
        facets: Facet name -> whether an item matches a value of that facet
            (``priority`` -> does this task have priority ``"high"``).
        stages: The groups that divide the whole list — every item belongs to
            exactly one (``stage_of``). Empty when the list declares no division.
    """

    groups: Mapping[str, Callable[[E], bool]]
    sorts: Mapping[str, tuple[Callable[[E], SupportsRichComparison], bool]]
    default_group: str
    default_sort: str
    facets: Mapping[str, Callable[[E, str], bool]] = field(default_factory=dict)
    stages: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if ALL in self.groups:
            raise ValueError(f"{ALL!r} names every item and cannot be declared as a group")
        if self.default_group != ALL and self.default_group not in self.groups:
            raise ValueError(f"default group {self.default_group!r} is not a declared group")
        if self.default_sort not in self.sorts:
            raise ValueError(f"default sort {self.default_sort!r} is not a declared sort")
        reserved = {_PAGE_STATUS_PARAM, _PAGE_SORT_PARAM} & set(self.facets)
        if reserved:
            raise ValueError(f"facet names {sorted(reserved)} are the page's own parameters")
        undeclared = [stage for stage in self.stages if stage not in self.groups]
        if undeclared:
            raise ValueError(f"stages {undeclared} are not declared groups")

    # ------------------------------------------------------------------
    # Code-facing reads: a word that names nothing is a programming error
    # ------------------------------------------------------------------

    def members(self, items: Iterable[E], group: str) -> list[E]:
        """The items in a declared group, in the order given. ``KeyError`` on an
        undeclared word — a tile or a stat names its group in code."""
        belongs = self.groups[group]
        return [item for item in items if belongs(item)]

    def stage_of(self, item: E) -> str:
        """The one stage ``item`` belongs to.

        Raises ``LookupError`` when it belongs to none or to several: the stages
        are declared to divide the list, and an item outside that division would
        be listed under no stage's tab, or counted twice.
        """
        held = [stage for stage in self.stages if self.groups[stage](item)]
        if len(held) != 1:
            raise LookupError(f"{item!r} is in {len(held)} of the stages {self.stages}: {held}")
        return held[0]

    def count(self, items: Iterable[E], group: str) -> int:
        """How many items a declared group holds — what its tab lists."""
        belongs = self.groups[group]
        return sum(1 for item in items if belongs(item))

    def count_facet(self, items: Iterable[E], facet: str, value: str) -> int:
        """How many items match one value of a declared facet."""
        matches = self.facets[facet]
        return sum(1 for item in items if matches(item, value))

    # ------------------------------------------------------------------
    # Request-facing read: a word that names nothing narrows nothing
    # ------------------------------------------------------------------

    def select(
        self,
        items: Iterable[E],
        *,
        group: str | None = None,
        sort_by: str | None = None,
        facets: Mapping[str, str | None] | None = None,
    ) -> list[E]:
        """The items a reader asked for: one group, narrowed by facets, sorted.

        ``group`` absent is the default group; ``"all"``, or a word naming no
        group, is every item. A facet whose value is absent, blank or ``"all"``
        narrows nothing. ``sort_by`` absent, or naming no order, is the default
        order. A facet NAME that is not declared is a ``KeyError``: names come
        from code, values from the request.
        """
        return self.sort(self.narrow(items, group=group, facets=facets), sort_by)

    def narrow(
        self,
        items: Iterable[E],
        *,
        group: str | None = None,
        facets: Mapping[str, str | None] | None = None,
    ) -> list[E]:
        """``select`` without the sort: the group, narrowed by facets, in the order given."""
        word = self.default_group if group is None else group
        belongs = self.groups.get(word)
        selected = list(items) if belongs is None else [item for item in items if belongs(item)]
        for name, value in (facets or {}).items():
            matches = self.facets[name]
            if value:
                selected = [item for item in selected if matches(item, value)]
        return selected

    def sort(self, items: Iterable[E], sort_by: str | None = None) -> list[E]:
        """The items in a declared order — the default one when ``sort_by`` is
        absent or names no order. Items that tie keep the order they came in."""
        key, reverse = self.sorts.get(sort_by or self.default_sort, self.sorts[self.default_sort])
        return sorted(items, key=key, reverse=reverse)

    # ------------------------------------------------------------------
    # The list page's query string
    # ------------------------------------------------------------------

    def page_params(self, *facets: str) -> tuple[tuple[str, str], ...]:
        """The page's query parameters and their defaults, in filter-bar order:
        ``status``, the facets the page offers, ``sort_by``."""
        for name in facets:
            if name not in self.facets:
                raise KeyError(name)
        return (
            (_PAGE_STATUS_PARAM, self.default_group),
            *((name, ALL) for name in facets),
            (_PAGE_SORT_PARAM, self.default_sort),
        )

    def select_page(self, items: Iterable[E], params: Mapping[str, str]) -> list[E]:
        """``select`` from a page's query parameters (``page_params`` names them).

        ``"all"`` is the filter bar's word for "every value of this facet"; here, at
        the page's boundary, it becomes no filter. Past it a facet value is a value:
        a project named "all" is a project.
        """
        facets = {
            name: None if value == ALL else value
            for name, value in params.items()
            if name not in (_PAGE_STATUS_PARAM, _PAGE_SORT_PARAM)
        }
        return self.select(
            items,
            group=params.get(_PAGE_STATUS_PARAM),
            sort_by=params.get(_PAGE_SORT_PARAM),
            facets=facets,
        )


__all__ = ["ALL", "ListView"]
