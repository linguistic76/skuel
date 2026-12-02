"""Links into the search page.

The search page reads its Type from its address (``GET /search?entity_type=…``), so a page
can open it with a kind already chosen. ``REVISED_EXERCISES_SEARCH_HREF`` opens it on the
revised exercises its reader may read: the ones sent to them and the ones they sent.
"""

from urllib.parse import urlencode

from core.models.enums.entity_enums import EntityType

REVISED_EXERCISES_SEARCH_HREF = "/search?" + urlencode(
    {"entity_type": EntityType.REVISED_EXERCISE.value}
)

__all__ = ["REVISED_EXERCISES_SEARCH_HREF"]
