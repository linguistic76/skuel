"""
The life-path card's Momentum: mastering knowledge never lowers it
===================================================================

``LifePathIntelligenceMixin._calculate_momentum_score`` is the Momentum of the Insights
card "Am I living toward my life path?" (hub method 7). It reads four factors:

    habits      the share of the active habits on a streak of 3 or more; only for a
                learner with an active habit
    workload    0.75 with no load, 0.25 at capacity or over it; every learner has it
    at risk     1.0 less 0.2 for each habit needing reinforcement, never below 0; only
                for a learner with such a habit
    learning    0.2 for each recently mastered Ku, never above 1.0

and answers the average of the first three, or the average of all four when that is the
larger: the learning factor counts when it is at or above the average of the others and is
left out otherwise.

Every expected number is worked by hand from the seed beside it.
"""

from __future__ import annotations

from itertools import pairwise, product

import pytest

from core.models.context_types import LifePathAlignment
from core.services.user.intelligence.life_path_intelligence import LifePathIntelligenceMixin
from core.services.user.unified_user_context import RichUserContext


class _Mixin(LifePathIntelligenceMixin):
    """The mixin alone, for calls on one context."""


def _learner(
    *,
    streaks: tuple[int, ...] = (),
    load: float = 0.0,
    at_risk: int = 0,
    mastered: int = 0,
) -> _Mixin:
    """A learner with one active habit per streak, a workload score, ``at_risk`` habits
    needing reinforcement and ``mastered`` recently mastered Kus."""
    habits = [f"habit_{n}" for n in range(len(streaks))]
    mixin = _Mixin()
    mixin.context = RichUserContext(
        user_uid="user_momentum",
        active_habit_uids=habits,
        habit_streaks=dict(zip(habits, streaks, strict=True)),
        current_workload_score=load,
        at_risk_habits=[f"habit_{n}" for n in range(at_risk)],
        recently_mastered_uids={f"ku.momentum.k{n}" for n in range(mastered)},
    )
    return mixin


def _momentum(
    *,
    streaks: tuple[int, ...] = (),
    load: float = 0.0,
    at_risk: int = 0,
    mastered: int = 0,
) -> float:
    learner = _learner(streaks=streaks, load=load, at_risk=at_risk, mastered=mastered)
    return learner._calculate_momentum_score()


# --------------------------------------------------------------------------------------
# the table
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mastered", "expected"),
    [
        # no habit and no load: the others are the workload factor alone, 0.75
        (0, 0.75),
        (1, 0.75),  # 0.2 is under 0.75: left out
        (2, 0.75),  # 0.4
        (3, 0.75),  # 0.6
        (4, (0.75 + 0.8) / 2),  # 0.8 is above 0.75: 0.775
        (5, (0.75 + 1.0) / 2),  # 0.875
        (6, (0.75 + 1.0) / 2),  # the factor stops at 1.0
    ],
)
def test_no_habit_and_no_load(mastered: int, expected: float) -> None:
    assert _momentum(mastered=mastered) == pytest.approx(expected)


def test_one_ku_raises_a_low_average() -> None:
    """Two habits, neither on a streak (0.0), at capacity (0.25): the others average
    0.125, and one Ku's 0.2 is above it."""
    none = _momentum(streaks=(0, 0), load=1.0)
    one = _momentum(streaks=(0, 0), load=1.0, mastered=1)

    assert none == pytest.approx((0.0 + 0.25) / 2)
    assert one == pytest.approx((0.0 + 0.25 + 0.2) / 3)
    assert one > none


def test_a_factor_at_the_average_exactly_leaves_it_where_it_is() -> None:
    """A workload score of 0.7 is a workload factor of 0.4; two Kus are 0.4. Averaged in
    or left out, the score is 0.4."""
    workload_factor = (1.0 - 0.7) * 0.5 + 0.25
    assert workload_factor == 2 * 0.2

    assert _momentum(load=0.7, mastered=2) == pytest.approx(0.4)
    assert _momentum(load=0.7) == pytest.approx(0.4)


# --------------------------------------------------------------------------------------
# the other factors, each alone, and which of them the learning factor is held against
# --------------------------------------------------------------------------------------


def test_the_habit_factor_is_the_share_on_a_streak_of_three_or_more() -> None:
    # 3 and 7 are streaks, 2 and 0 are not: 2 of 4; no load: (0.5 + 0.75) / 2
    assert _momentum(streaks=(3, 2, 0, 7)) == pytest.approx((0.5 + 0.75) / 2)
    assert _momentum(streaks=(3,)) == pytest.approx((1.0 + 0.75) / 2)
    assert _momentum(streaks=(2,)) == pytest.approx((0.0 + 0.75) / 2)


def test_an_active_habit_with_no_streak_recorded_is_not_on_one() -> None:
    learner = _learner(streaks=(5, 5))
    del learner.context.habit_streaks["habit_1"]

    assert learner._calculate_momentum_score() == pytest.approx((0.5 + 0.75) / 2)


@pytest.mark.parametrize(
    ("load", "factor"),
    [(0.0, 0.75), (0.5, 0.5), (1.0, 0.25), (1.6, 0.25)],
)
def test_the_workload_factor_alone(load: float, factor: float) -> None:
    assert _momentum(load=load) == pytest.approx(factor)


@pytest.mark.parametrize(
    ("at_risk", "factor"),
    [(1, 0.8), (2, 0.6), (5, 0.0), (7, 0.0)],
)
def test_the_at_risk_factor_beside_the_workload_factor(at_risk: int, factor: float) -> None:
    assert _momentum(at_risk=at_risk) == pytest.approx((0.75 + factor) / 2)


def test_with_no_habit_at_risk_there_is_no_at_risk_factor() -> None:
    # were a 1.0 averaged in for "none at risk", this would read (1.0 + 0.75 + 1.0) / 3
    assert _momentum(streaks=(4,)) == pytest.approx((1.0 + 0.75) / 2)


def test_the_learning_factor_is_held_against_the_habit_factor_too() -> None:
    """One habit, not on a streak (0.0), no load (0.75): the others average 0.375, so two
    Kus (0.4) count. Against the workload factor alone they would not."""
    assert _momentum(streaks=(0,), mastered=2) == pytest.approx((0.0 + 0.75 + 0.4) / 3)
    assert _momentum(streaks=(0,), mastered=1) == pytest.approx((0.0 + 0.75) / 2)


def test_the_learning_factor_is_held_against_the_at_risk_factor_too() -> None:
    """Five habits at risk (0.0) beside no load (0.75): the others average 0.375, so two
    Kus (0.4) count. One at risk (0.8) puts the average at 0.775: three Kus (0.6) do not
    count, four (0.8) do."""
    assert _momentum(at_risk=5, mastered=2) == pytest.approx((0.75 + 0.4 + 0.0) / 3)
    assert _momentum(at_risk=1, mastered=3) == pytest.approx((0.75 + 0.8) / 2)
    assert _momentum(at_risk=1, mastered=4) == pytest.approx((0.75 + 0.8 + 0.8) / 3)


def test_all_four_factors() -> None:
    """Two habits, one on a streak (0.5); a load of 0.5 (0.5); one at risk (0.8): the
    others average 0.6. Five Kus (1.0) count: 2.8 / 4."""
    none = _momentum(streaks=(3, 1), load=0.5, at_risk=1)
    five = _momentum(streaks=(3, 1), load=0.5, at_risk=1, mastered=5)

    assert none == pytest.approx((0.5 + 0.5 + 0.8) / 3)
    assert five == pytest.approx((0.5 + 0.5 + 1.0 + 0.8) / 4)


# --------------------------------------------------------------------------------------
# the property, over a grid of the other factors
# --------------------------------------------------------------------------------------

STREAKS: tuple[tuple[int, ...], ...] = ((), (0,), (3,), (5, 1), (4, 9, 3), (0, 0, 1, 12))
LOADS = (0.0, 0.2, 0.5, 0.7, 0.9, 1.0, 1.5)
AT_RISK = (0, 1, 2, 3, 4, 5)
MASTERED = tuple(range(9))
GRID = [
    pytest.param(streaks, load, at_risk, id=f"streaks{list(streaks)}-load{load}-risk{at_risk}")
    for streaks, load, at_risk in product(STREAKS, LOADS, AT_RISK)
]


def test_the_grid_is_the_one_meant() -> None:
    assert len(GRID) == 6 * 7 * 6 == 252
    # the learner with nothing yet: no habit, no load, none at risk
    assert ((), 0.0, 0) in [point.values for point in GRID]


@pytest.mark.parametrize(("streaks", "load", "at_risk"), GRID)
def test_one_more_mastered_ku_never_lowers_momentum(
    streaks: tuple[int, ...], load: float, at_risk: int
) -> None:
    scores = [_momentum(streaks=streaks, load=load, at_risk=at_risk, mastered=n) for n in MASTERED]

    for fewer, more in pairwise(scores):
        assert more >= fewer, scores
    assert min(scores) == scores[0], scores
    assert all(0.0 <= score <= 1.0 for score in scores), scores


@pytest.mark.parametrize(("streaks", "load", "at_risk"), GRID)
def test_the_score_is_the_ruling_worked_by_hand(
    streaks: tuple[int, ...], load: float, at_risk: int
) -> None:
    """The others' average first; the learning factor joins it only at or above it."""
    others = [(1.0 - min(1.0, load)) * 0.5 + 0.25]
    if streaks:
        others.append(sum(1 for streak in streaks if streak >= 3) / len(streaks))
    if at_risk:
        others.append(max(0.0, 1.0 - 0.2 * at_risk))
    average = sum(others) / len(others)

    for mastered in MASTERED:
        learning = min(1.0, 0.2 * mastered)
        expected = (sum(others) + learning) / (len(others) + 1) if learning >= average else average
        assert _momentum(
            streaks=streaks, load=load, at_risk=at_risk, mastered=mastered
        ) == pytest.approx(expected), mastered


# --------------------------------------------------------------------------------------
# the reader: hub method 7
# --------------------------------------------------------------------------------------


async def _alignment(mastered: int) -> LifePathAlignment:
    learner = _learner(mastered=mastered)
    learner.context.life_path_uid = "lp.momentum.path"
    result = await learner.calculate_life_path_alignment()
    assert result.is_ok, result
    return result.value


@pytest.mark.asyncio
@pytest.mark.parametrize("mastered", [0, 1, 2, 3])
async def test_a_first_mastered_ku_leaves_the_card_where_it_was(mastered: int) -> None:
    """No habit, no task, no goal, no principle, a life path with no knowledge: knowledge,
    activity and goal score 0, principle the neutral 0.5 (0.15 of the whole), momentum 0.75
    (0.15 of the whole). The whole is 0.075 + 0.1125."""
    alignment = await _alignment(mastered)

    assert alignment.momentum_score == pytest.approx(0.75)
    assert alignment.overall_score == pytest.approx(0.5 * 0.15 + 0.75 * 0.15)
    assert "Positive momentum toward life path goals" in alignment.strengths
    assert "Losing momentum toward life path goals" not in alignment.gaps
    assert "Build consistent habits to maintain momentum" not in alignment.recommendations


@pytest.mark.asyncio
async def test_five_mastered_kus_raise_the_card() -> None:
    alignment = await _alignment(5)

    assert alignment.momentum_score == pytest.approx((0.75 + 1.0) / 2)
    assert alignment.overall_score == pytest.approx(0.5 * 0.15 + 0.875 * 0.15)
