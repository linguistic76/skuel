"""The search result card's context badges say what the search produced, and nothing more.

``graph_aware_faceted_search`` lists each neighbour under a context name as
``{"<name>_uid": ..., "<name>_title": ...}``. The card (``_render_graph_context`` in
``ui/search/components.py``) reads three names — ``prerequisites``, ``enables``,
``supporting_goals`` — and names their neighbours by ``<name>_title``. Each count reads
"1 <noun>" or "N <noun>s". The prerequisites badge states the count, and claims "met" or
"required" only when the context's ``prerequisites_met`` is ``True`` or ``False``; no
search computes it. A value of the wrong type draws as an absent one: a name that is not a
list draws no badge, a neighbour with no text title is "Unknown", and the "viewed" badge
counts views only for an int above 1.

Every badge the box can draw is measured as the browser draws it, over the box's own
``bg-muted``, in the light and the dark theme (``tests/helpers/css_contrast.py``). The goals
badge's ``BadgeT.primary`` is below AA there, held as a strict expected failure.

The last two tests hold what ``docs/architecture/SEARCH_ARCHITECTURE.md`` § UI Badges
says the card reads and which of its names anything generates (the registry, and the two
configs ``tests/unit/services/test_graph_enrichment_census.py`` holds to be the only ones
carrying patterns). The card drawn from a real search's output is
``tests/integration/test_search_card_graph_context.py``.
"""

from __future__ import annotations

import ast
import inspect
import textwrap
from collections.abc import Iterator, Mapping
from typing import Any, NamedTuple

import pytest
from fasthtml.common import to_xml

from core.models.relationship_registry import LABEL_CONFIGS, generate_graph_enrichment
from core.services.exercises.exercise_service import ExerciseService
from core.services.revised_exercises.revised_exercise_service import RevisedExerciseService
from tests.helpers.css_contrast import (
    AA_TEXT,
    APP_ROOT,
    RGB,
    THEMES,
    contrast,
    drawn,
    palette,
    token,
)
from tests.helpers.search_card import ContextBadge, context_box_classes, context_boxes
from ui.feedback import _BADGE_COLORS, BadgeT
from ui.search.components import _render_graph_context

#: The context names the card reads, each a list of neighbours.
CARD_NAMES = frozenset({"prerequisites", "enables", "supporting_goals"})
#: The other keys of a context the card reads: a claim and a learning state.
CARD_FLAGS = frozenset({"prerequisites_met", "learning_state", "view_count"})

#: The badge classes of each variant the prerequisites badge can take.
OUTLINE = "bg-transparent text-foreground border-border"
SUCCESS = "bg-green-100"
WARNING = "bg-yellow-100"
#: The variant of the quiet badges, ``enables`` and "viewed".
SECONDARY = "bg-secondary text-secondary-foreground border-secondary"

#: Each name's badge text for one neighbour and for two.
COUNT_TEXTS = {
    "prerequisites": ("1 prerequisite", "2 prerequisites"),
    "enables": ("→ Unlocks 1 topic", "→ Unlocks 2 topics"),
    "supporting_goals": ("Supports 1 goal", "Supports 2 goals"),
}


def neighbours(name: str, *titles: str | None) -> list[dict[str, str | None]]:
    """Neighbours in the item shape ``graph_aware_faceted_search`` produces."""
    return [
        {f"{name}_uid": f"ps.card.{index}", f"{name}_title": title}
        for index, title in enumerate(titles)
    ]


# boundary: a context's values are lists, counts, a flag and a state word
def badges(context: Mapping[str, Any]) -> list[ContextBadge]:
    """The badges the card draws for ``context``: [] when it draws no box."""
    rendered = _render_graph_context(context)
    if rendered is None:
        return []
    boxes = context_boxes(to_xml(rendered))
    assert len(boxes) == 1, f"one context renders one box, got {boxes}"
    return boxes[0]


# ---------------------------------------------------------------------------
# The prerequisites badge
# ---------------------------------------------------------------------------


def test_with_no_prerequisites_met_the_badge_states_the_count_and_names_each_neighbour() -> None:
    context = {"prerequisites": neighbours("prerequisites", "Breathing", "Posture")}

    (badge,) = badges(context)

    assert badge.text == "2 prerequisites"
    assert badge.title == "Breathing, Posture"
    assert OUTLINE in badge.classes


@pytest.mark.parametrize(
    ("met", "titles", "text", "variant"),
    [
        (True, ("Breathing",), "✓ 1 prerequisite met", SUCCESS),
        (True, ("Breathing", "Posture"), "✓ 2 prerequisites met", SUCCESS),
        (False, ("Breathing",), "⚠ 1 prerequisite required", WARNING),
        (False, ("Breathing", "Posture"), "⚠ 2 prerequisites required", WARNING),
    ],
)
def test_a_boolean_prerequisites_met_keeps_its_claim(
    met: bool, titles: tuple[str, ...], text: str, variant: str
) -> None:
    context = {"prerequisites": neighbours("prerequisites", *titles), "prerequisites_met": met}

    (badge,) = badges(context)

    assert badge.text == text
    assert badge.title == ", ".join(titles)
    assert variant in badge.classes


@pytest.mark.parametrize("met", [None, 0, 1, "", "true", "false"])
# boundary: a value of any type the context may carry under the flag
def test_a_prerequisites_met_that_is_not_a_bool_makes_no_claim(met: Any) -> None:
    context = {
        "prerequisites": neighbours("prerequisites", "Breathing", "Posture"),
        "prerequisites_met": met,
    }

    (badge,) = badges(context)

    assert badge.text == "2 prerequisites"
    assert OUTLINE in badge.classes


def test_the_variants_this_file_reads_are_the_badges_classes() -> None:
    assert _BADGE_COLORS[BadgeT.outline.value] == OUTLINE
    assert _BADGE_COLORS[BadgeT.success.value].startswith(SUCCESS)
    assert _BADGE_COLORS[BadgeT.warning.value].startswith(WARNING)
    assert _BADGE_COLORS[BadgeT.secondary.value] == SECONDARY


def test_the_title_names_at_most_three_prerequisites() -> None:
    context = {"prerequisites": neighbours("prerequisites", "A", "B", "C", "D")}

    (badge,) = badges(context)

    assert badge.text == "4 prerequisites"
    assert badge.title == "A, B, C"


@pytest.mark.parametrize(
    "neighbour",
    [
        {"prerequisites_uid": "ps.card.0", "prerequisites_title": None},
        {"prerequisites_uid": "ps.card.0"},
        {"prerequisites_uid": "ps.card.0", "prerequisites_title": ""},
        {"prerequisites_uid": "ps.card.0", "prerequisites_title": 7},
        {"prerequisites_uid": "ps.card.0", "prerequisites_title": ["Breathing"]},
        "ps.card.0",
        None,
    ],
    ids=["null", "absent", "empty", "a-number", "a-list", "a-bare-uid", "no-neighbour"],
)
# boundary: a neighbour of any shape the context may carry
def test_a_neighbour_with_no_text_title_is_named_unknown(neighbour: Any) -> None:
    (badge,) = badges({"prerequisites": [neighbour, neighbour]})

    assert badge.title == "Unknown, Unknown"
    assert badge.text == "2 prerequisites"


# ---------------------------------------------------------------------------
# The other two names, and every count's number
# ---------------------------------------------------------------------------


def test_the_enables_badge_names_up_to_three_neighbours_by_the_searchs_title() -> None:
    context = {"enables": neighbours("enables", "A", "B", "C", "D")}

    (badge,) = badges(context)

    assert badge.text == "→ Unlocks 4 topics"
    assert badge.title == "A, B, C"


def test_the_goals_badge_names_every_goal_by_the_searchs_title() -> None:
    context = {"supporting_goals": neighbours("supporting_goals", "A", "B", "C", "D")}

    (badge,) = badges(context)

    assert badge.text == "Supports 4 goals"
    assert badge.title == "A, B, C, D"


@pytest.mark.parametrize("name", sorted(CARD_NAMES))
@pytest.mark.parametrize("count", [1, 2])
def test_one_neighbour_reads_singular_and_more_read_plural(name: str, count: int) -> None:
    titles = ("A", "B")[:count]

    (badge,) = badges({name: neighbours(name, *titles)})

    assert badge.text == COUNT_TEXTS[name][count - 1]


def test_three_names_draw_three_badges_in_order() -> None:
    context = {
        "prerequisites": neighbours("prerequisites", "P"),
        "enables": neighbours("enables", "E"),
        "supporting_goals": neighbours("supporting_goals", "G"),
    }

    assert [(badge.text, badge.title) for badge in badges(context)] == [
        ("1 prerequisite", "P"),
        ("→ Unlocks 1 topic", "E"),
        ("Supports 1 goal", "G"),
    ]


# ---------------------------------------------------------------------------
# The learning badge
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("view_count", "text"),
    [
        ({}, "👁️ Viewed"),
        ({"view_count": None}, "👁️ Viewed"),
        ({"view_count": 0}, "👁️ Viewed"),
        ({"view_count": 1}, "👁️ Viewed"),
        ({"view_count": 2}, "👁️ Viewed (2x)"),
        ({"view_count": "3"}, "👁️ Viewed"),
        ({"view_count": True}, "👁️ Viewed"),
    ],
    ids=["absent", "null", "zero", "one", "two", "a-string", "a-bool"],
)
# boundary: a value of any type the context may carry under the count
def test_the_viewed_badge_counts_views_only_for_an_int_above_one(
    view_count: dict[str, Any], text: str
) -> None:
    (badge,) = badges({"learning_state": "viewed", **view_count})

    assert badge.text == text


# ---------------------------------------------------------------------------
# Nothing to draw
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "context",
    [
        {"prerequisites": [], "prerequisites_count": 0},
        {"prerequisites_count": 0, "prerequisites_met": True},
        {"submissions": neighbours("submissions", "An answer"), "submissions_count": 1},
    ],
    ids=["present-and-empty", "absent", "a-name-the-card-does-not-read"],
)
# boundary: a context's values are neighbour lists, counts and a flag
def test_no_neighbour_under_a_name_the_card_reads_draws_no_box(context: dict[str, Any]) -> None:
    assert _render_graph_context(context) is None


@pytest.mark.parametrize("name", sorted(CARD_NAMES))
@pytest.mark.parametrize(
    "value",
    [None, 3, "Breathing", {"prerequisites_title": "Breathing"}],
    ids=["null", "a-number", "a-string", "a-mapping"],
)
# boundary: a value of any type the context may carry under a name
def test_a_name_whose_value_is_not_a_list_draws_no_badge(name: str, value: Any) -> None:
    """The box still draws, for the learning badge beside it: only the name draws nothing."""
    assert [badge.text for badge in badges({name: value, "learning_state": "mastered"})] == [
        "✅ Mastered"
    ]


# ---------------------------------------------------------------------------
# Contrast: every badge the box can draw, as drawn over the box
# ---------------------------------------------------------------------------


# boundary: a context's values are neighbour lists, a flag, a state word and a count
class _Drawn(NamedTuple):
    """One badge the box can draw: the context that draws it, the variant it takes, and the
    ``Badge(...)`` call that draws it (the prerequisites call draws three variants)."""

    context: dict[str, Any]
    variant: BadgeT
    call: str


_ONE = ("Breathing",)
_PREREQUISITE = neighbours("prerequisites", *_ONE)
_BOX_BADGES = {
    "mastered": _Drawn({"learning_state": "mastered"}, BadgeT.success, "mastered"),
    "learning": _Drawn({"learning_state": "in_progress"}, BadgeT.info, "learning"),
    "viewed": _Drawn({"learning_state": "viewed", "view_count": 2}, BadgeT.secondary, "viewed"),
    "prerequisites": _Drawn({"prerequisites": _PREREQUISITE}, BadgeT.outline, "prerequisites"),
    "prerequisites-met": _Drawn(
        {"prerequisites": _PREREQUISITE, "prerequisites_met": True}, BadgeT.success, "prerequisites"
    ),
    "prerequisites-required": _Drawn(
        {"prerequisites": _PREREQUISITE, "prerequisites_met": False},
        BadgeT.warning,
        "prerequisites",
    ),
    "enables": _Drawn({"enables": neighbours("enables", *_ONE)}, BadgeT.secondary, "enables"),
    "goals": _Drawn(
        {"supporting_goals": neighbours("supporting_goals", *_ONE)}, BadgeT.primary, "goals"
    ),
}
#: The goals badge's text contrast over the box, by theme, to two places: below AA.
_GOALS_CONTRAST = {":root": 4.13, ".dark": 3.50}
#: ``BadgeT.ghost``'s text contrast over the light box, to two places: below AA.
_GHOST_LIGHT_CONTRAST = 4.34
_BELOW_AA = pytest.mark.xfail(
    strict=True,
    reason=(
        "BadgeT.primary's text is below AA over the box's bg-muted: "
        f"{_GOALS_CONTRAST[':root']:.2f}:1 light, {_GOALS_CONTRAST['.dark']:.2f}:1 dark"
    ),
)
SEARCH_ARCHITECTURE = APP_ROOT / "docs" / "architecture" / "SEARCH_ARCHITECTURE.md"


def _box_surface(box_classes: str, theme: str) -> RGB:
    """The box's background in ``theme``: opaque, so nothing beneath it shows."""
    surface = drawn(box_classes, "bg", theme, (0.0, 0.0, 0.0))
    assert surface == drawn(box_classes, "bg", theme, (1.0, 1.0, 1.0)), "the box is translucent"
    return surface


# boundary: a context's values are neighbour lists, a flag, a state word and a count
def _text_contrast_in_box(context: Mapping[str, Any], theme: str) -> float:
    rendered = _render_graph_context(context)
    assert rendered is not None
    html = to_xml(rendered)
    ((badge,),) = context_boxes(html)
    (box_classes,) = context_box_classes(html)
    background = drawn(badge.classes, "bg", theme, _box_surface(box_classes, theme))
    return contrast(drawn(badge.classes, "text", theme, background), background)


@pytest.mark.parametrize("case", list(_BOX_BADGES))
def test_each_badge_the_box_draws_takes_its_variant(case: str) -> None:
    context, variant, _ = _BOX_BADGES[case]

    (badge,) = badges(context)

    assert _BADGE_COLORS[variant.value] in badge.classes, f"{case} is not {variant}"


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize(
    "case",
    [
        pytest.param(name, marks=_BELOW_AA) if name == "goals" else pytest.param(name)
        for name in _BOX_BADGES
    ],
)
def test_each_badge_the_box_draws_is_measured_against_aa_over_the_box(
    case: str, theme: str
) -> None:
    ratio = _text_contrast_in_box(_BOX_BADGES[case].context, theme)

    assert ratio >= AA_TEXT, f"{case} is {ratio:.2f}:1 in {theme}"


def test_the_measured_badges_are_every_badge_call_and_variant_the_box_draws() -> None:
    """The population, read from ``_render_graph_context``'s source: its ``Badge(...)`` calls
    and the ``BadgeT`` variants it names. A new call or variant needs a case of its own."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(_render_graph_context)))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "Badge"
    ]
    named = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "BadgeT"
    }

    assert len(calls) == len({drawn_badge.call for drawn_badge in _BOX_BADGES.values()})
    assert named == {drawn_badge.variant.name for drawn_badge in _BOX_BADGES.values()}


def test_the_instrument_finds_the_ghost_text_below_aa_over_the_light_box() -> None:
    """The run where the instrument must go red: the text ``BadgeT.ghost`` draws."""
    box = token(":root", "muted")
    classes = _BADGE_COLORS[BadgeT.ghost.value]
    background = drawn(classes, "bg", ":root", box)

    ratio = contrast(drawn(classes, "text", ":root", background), background)

    assert ratio < AA_TEXT
    assert round(ratio, 2) == _GHOST_LIGHT_CONTRAST


def test_the_figures_the_doc_states_are_the_measured_ones() -> None:
    goals = {
        theme: round(_text_contrast_in_box(_BOX_BADGES["goals"].context, theme), 2)
        for theme in THEMES
    }
    section = SEARCH_ARCHITECTURE.read_text().split("### UI Badges", 1)[1].split("\n## ", 1)[0]

    assert goals == _GOALS_CONTRAST
    assert f"{goals[':root']:.2f}:1 light and {goals['.dark']:.2f}:1 dark" in section
    assert f"{_GHOST_LIGHT_CONTRAST:.2f}:1 on light muted" in section


def test_the_instrument_takes_the_dark_utility_under_dark_and_the_plain_one_under_light() -> None:
    """In ``Badge``'s order: the size utility (``text-xs``) follows the colours, and is no colour."""
    classes = "text-green-800 dark:text-green-300 text-xs"
    surface = token(":root", "muted")

    assert drawn(classes, "text", ":root", surface) == palette("green-800")
    assert drawn(classes, "text", ".dark", surface) == palette("green-300")


# ---------------------------------------------------------------------------
# What the card reads, and which of its names anything generates
# ---------------------------------------------------------------------------


# boundary: stands in for a context or a neighbour, whose values are heterogeneous
class _Recorder(Mapping[str, Any]):
    """A mapping that logs each key read from it, under its owner's name."""

    # boundary: the recorded mapping's values, as the context or neighbour holds them
    def __init__(self, owner: str, data: dict[str, Any], log: set[tuple[str, str]]) -> None:
        self._owner = owner
        self._data = data
        self._log = log

    # boundary: whatever value the recorded mapping holds under the key
    def __getitem__(self, key: str) -> Any:
        self._log.add((self._owner, key))
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)


def test_the_card_reads_three_names_by_the_searchs_item_shape_and_three_flags() -> None:
    log: set[tuple[str, str]] = set()
    context = _Recorder(
        "context",
        {
            **{
                name: [_Recorder(name, item, log) for item in neighbours(name, "A")]
                for name in CARD_NAMES
            },
            "prerequisites_met": True,
            "learning_state": "viewed",
            "view_count": 2,
        },
        log,
    )

    assert len(badges(context)) == 4

    assert {key for owner, key in log if owner == "context"} == CARD_NAMES | CARD_FLAGS
    assert {(owner, key) for owner, key in log if owner != "context"} == {
        (name, f"{name}_title") for name in CARD_NAMES
    }


def test_of_the_cards_names_only_the_pathstep_registrys_prerequisites_is_generated() -> None:
    generated: dict[str, set[str]] = {}
    for label in LABEL_CONFIGS:
        for pattern in generate_graph_enrichment(label):
            generated.setdefault(pattern[2], set()).add(f"registry {label}")
    for service in (ExerciseService, RevisedExerciseService):
        config = service._get_config_cls()
        assert config is not None
        for hand_written in config.graph_enrichment_patterns:
            generated.setdefault(hand_written[2], set()).add(f"config {service.__name__}")
    written = set(generated) | {f"{name}_count" for name in generated}

    assert {name: generated[name] for name in CARD_NAMES & set(generated)} == {
        "prerequisites": {"registry PathStep"}
    }
    assert CARD_FLAGS & written == set()
