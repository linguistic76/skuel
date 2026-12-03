"""A revised exercise's state badge — the one table of its words, for every surface that draws it.

The state is the one rule's word (``build_revision_state``: to do, turned in, closed); the
words depend on who reads it — the student it is addressed to, or the teacher who sent it. The
`/search` card (``ui/search/components.py``) and the revision page
(``ui/learning_loop/revised_exercise.py``) both draw it from here, so the card and the page it
opens cannot word a state differently. A closed revision takes the outline variant: the neutral
one is below AA on light.
"""

from fasthtml.common import FT

from core.models.search_request import (
    REVISION_STATE_CLOSED,
    REVISION_STATE_TO_DO,
    REVISION_STATE_TURNED_IN,
)
from ui.feedback import Badge, BadgeT
from ui.layout import Size

#: (read by its teacher, revision state) -> (text, variant)
REVISION_BADGE: dict[tuple[bool, str], tuple[str, BadgeT]] = {
    (False, REVISION_STATE_TO_DO): ("To do", BadgeT.warning),
    (False, REVISION_STATE_TURNED_IN): ("Turned in", BadgeT.success),
    (False, REVISION_STATE_CLOSED): ("Closed: work approved", BadgeT.outline),
    (True, REVISION_STATE_TO_DO): ("Not turned in", BadgeT.warning),
    (True, REVISION_STATE_TURNED_IN): ("Turned in", BadgeT.success),
    (True, REVISION_STATE_CLOSED): ("Closed: you approved", BadgeT.outline),
}


def revision_badge(state: object, *, read_by_teacher: bool, size: Size | None = None) -> FT | None:
    """The badge for ``state`` in its reader's words, carrying ``data-revision-state``; ``None``
    for a value that is not one of the rule's words."""
    words = REVISION_BADGE.get((read_by_teacher, state)) if isinstance(state, str) else None
    if words is None:
        return None
    text, variant = words
    return Badge(text, variant=variant, size=size, data_revision_state=state)
