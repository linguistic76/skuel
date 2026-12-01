"""The search result card's context badges say what the search produced, and nothing more.

``graph_aware_faceted_search`` lists each neighbour under a context name as
``{"<name>_uid": ..., "<name>_title": ...}``. The card (``_render_graph_context`` in
``ui/search/components.py``) reads three names — ``prerequisites``, ``enables``,
``supporting_goals`` — and names their neighbours by ``<name>_title``. Its
prerequisites badge states the count, and claims "met" or "required" only when the
context carries ``prerequisites_met``, which no search computes.

The last two tests hold what ``docs/architecture/SEARCH_ARCHITECTURE.md`` § UI Badges
says the card reads and which of its names anything generates (the registry, and the two
configs ``tests/unit/services/test_graph_enrichment_census.py`` holds to be the only ones
carrying patterns). The card drawn from a real search's output is
``tests/integration/test_search_card_graph_context.py``.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

import pytest
from fasthtml.common import to_xml

from core.models.relationship_registry import LABEL_CONFIGS, generate_graph_enrichment
from core.services.exercises.exercise_service import ExerciseService
from core.services.revised_exercises.revised_exercise_service import RevisedExerciseService
from tests.helpers.search_card import ContextBadge, context_boxes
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
    ("met", "text", "variant"),
    [
        (True, "✓ 2 prerequisites met", SUCCESS),
        (False, "⚠ 2 prerequisites required", WARNING),
    ],
)
def test_a_present_prerequisites_met_keeps_its_claim(met: bool, text: str, variant: str) -> None:
    context = {
        "prerequisites": neighbours("prerequisites", "Breathing", "Posture"),
        "prerequisites_met": met,
    }

    (badge,) = badges(context)

    assert badge.text == text
    assert badge.title == "Breathing, Posture"
    assert variant in badge.classes


def test_the_variants_this_file_reads_are_the_badges_classes() -> None:
    assert _BADGE_COLORS[BadgeT.outline.value] == OUTLINE
    assert _BADGE_COLORS[BadgeT.success.value].startswith(SUCCESS)
    assert _BADGE_COLORS[BadgeT.warning.value].startswith(WARNING)


def test_the_title_names_at_most_three_prerequisites() -> None:
    context = {"prerequisites": neighbours("prerequisites", "A", "B", "C", "D")}

    (badge,) = badges(context)

    assert badge.text == "4 prerequisites"
    assert badge.title == "A, B, C"


@pytest.mark.parametrize("item", [{"prerequisites_title": None}, {}], ids=["null", "absent"])
def test_a_neighbour_with_no_title_is_named_unknown(item: dict[str, None]) -> None:
    context = {"prerequisites": [{"prerequisites_uid": "ps.card.0", **item}]}

    (badge,) = badges(context)

    assert badge.text == "1 prerequisites"
    assert badge.title == "Unknown"


# ---------------------------------------------------------------------------
# The other two names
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


def test_three_names_draw_three_badges_in_order() -> None:
    context = {
        "prerequisites": neighbours("prerequisites", "P"),
        "enables": neighbours("enables", "E"),
        "supporting_goals": neighbours("supporting_goals", "G"),
    }

    assert [(badge.text, badge.title) for badge in badges(context)] == [
        ("1 prerequisites", "P"),
        ("→ Unlocks 1 topics", "E"),
        ("Supports 1 goals", "G"),
    ]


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
