"""The notice a search page shows when it could not search every kind it asked.

A search over several kinds answers the kinds it could search and names the ones
whose search failed (``SearchResponse.failed_domains``). The page says so above
what it found: the shared warning banner, announced politely (``role="status"``)
because a search re-renders on every keystroke while an outage lasts. Each page
names the kinds as it already names them, and gives the notice an id a test can
read; the notice sits inside the region the next search replaces.

When a kind failed and the others found nothing, the page's empty line is
``NOTHING_FOUND_IN_SEARCHED_KINDS``, not advice to change the search.

See: /docs/architecture/SEARCH_ARCHITECTURE.md (a search over several kinds)
"""

from collections.abc import Mapping, Sequence

from fasthtml.common import FT, Div

from ui.patterns.error_banner import render_error_banner

NOTHING_FOUND_IN_SEARCHED_KINDS = "Nothing found in the kinds that could be searched."


def name_kinds(kinds: Sequence[str], names: Mapping[str, str]) -> str:
    """'Tasks', 'Tasks and Goals', 'Tasks, Goals and Habits' from canonical kind values.

    A kind the page has no name for is spoken as its value, title-cased.
    """
    spoken = [names.get(kind, kind.replace("_", " ").title()) for kind in kinds]
    if len(spoken) == 1:
        return spoken[0]
    return ", ".join(spoken[:-1]) + " and " + spoken[-1]


def unsearched_sentence(kinds: Sequence[str], names: Mapping[str, str]) -> str:
    """The notice's sentence: '<Kinds> could not be searched just now.'"""
    return f"{name_kinds(kinds, names)} could not be searched just now."


def render_unsearched_notice(
    kinds: Sequence[str], names: Mapping[str, str], *, notice_id: str, cls: str = ""
) -> FT:
    """The polite warning banner naming the kinds a search could not search."""
    return Div(
        render_error_banner(unsearched_sentence(kinds, names), severity="warning", polite=True),
        id=notice_id,
        cls=cls,
    )
