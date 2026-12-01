"""The context badges a search result card draws, read from its rendered HTML.

``_render_graph_context`` (``ui/search/components.py``) draws a result's ``_graph_context``
as a box opening with a "Graph Context:" label, followed by one badge per context it
reads. ``context_boxes(html)`` returns each such box in the page, in order, as the
badges inside it: ``[]`` when no card draws one. ``context_box_classes(html)`` returns
each box's own classes, in the same order.
"""

from html.parser import HTMLParser
from typing import NamedTuple

_VOID_TAGS = frozenset({"area", "br", "col", "embed", "hr", "img", "input", "link", "meta", "wbr"})
_BOX_LABEL = "Graph Context:"
_BADGE_CLASS = "rounded-full"


class ContextBadge(NamedTuple):
    """One badge: its text, its ``title`` attribute (the neighbours it names) and its classes."""

    text: str
    title: str | None
    classes: str


class _ContextBoxParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.depth = 0
        self.open_classes: list[str] = []
        self.box_depth: int | None = None
        self.boxes: list[list[ContextBadge]] = []
        self.box_classes: list[str] = []
        self.badge: dict[str, str] | None = None
        self.badge_title: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _VOID_TAGS:
            return
        self.depth += 1
        attributes = dict(attrs)
        classes = attributes.get("class") or ""
        self.open_classes.append(classes)
        if self.box_depth is not None and tag == "span" and _BADGE_CLASS in classes:
            self.badge = {"text": "", "classes": classes}
            self.badge_title = attributes.get("title")

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS:
            return
        if self.badge is not None and tag == "span":
            self.boxes[-1].append(
                ContextBadge(self.badge["text"].strip(), self.badge_title, self.badge["classes"])
            )
            self.badge = None
        self.depth -= 1
        self.open_classes.pop()
        if self.box_depth is not None and self.depth < self.box_depth:
            self.box_depth = None

    def handle_data(self, data: str) -> None:
        if self.badge is not None:
            self.badge["text"] += data
        elif data.strip() == _BOX_LABEL:
            # The label is a span inside the box: the box is the span's parent.
            self.box_depth = self.depth - 1
            self.boxes.append([])
            self.box_classes.append(self.open_classes[-2])


def context_boxes(html: str) -> list[list[ContextBadge]]:
    """Each "Graph Context" box in ``html``, in order, as the badges it holds."""
    parser = _ContextBoxParser()
    parser.feed(html)
    parser.close()
    return parser.boxes


def context_box_classes(html: str) -> list[str]:
    """The classes of each "Graph Context" box in ``html``, in order."""
    parser = _ContextBoxParser()
    parser.feed(html)
    parser.close()
    return parser.box_classes
