"""``ListView``: one declaration of a list's groups, facets and sort orders.

A word named in code (a tile's group, a facet's name) that the declaration does not
hold is an error; a word that arrives with a request and names nothing narrows
nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from core.utils.list_view import ALL, ListView


@dataclass(frozen=True)
class _Row:
    name: str
    open: bool
    colour: str
    rank: int


def _is_open(row: _Row) -> bool:
    return row.open


def _is_closed(row: _Row) -> bool:
    return not row.open


def _is_red(row: _Row) -> bool:
    return row.colour == "red"


def _has_colour(row: _Row, colour: str) -> bool:
    return row.colour == colour


def _by_rank(row: _Row) -> int:
    return row.rank


def _by_name(row: _Row) -> str:
    return row.name


def _view(**overrides: object) -> ListView[_Row]:
    declared: dict[str, object] = {
        "groups": {"open": _is_open, "closed": _is_closed},
        "facets": {"colour": _has_colour},
        "sorts": {
            "rank": (_by_rank, False),
            "name": (_by_name, False),
            "rank_desc": (_by_rank, True),
        },
        "default_group": "open",
        "default_sort": "rank",
    }
    declared.update(overrides)
    return ListView(**declared)  # type: ignore[arg-type]  # a test builds it from a dict


ROWS = [
    _Row("delta", open=True, colour="red", rank=2),
    _Row("alpha", open=False, colour="red", rank=1),
    _Row("charlie", open=True, colour="blue", rank=2),
    _Row("bravo", open=True, colour="red", rank=0),
]


def _names(rows: list[_Row]) -> list[str]:
    return [row.name for row in rows]


class TestWordsNamedInCode:
    def test_members_are_the_group_in_the_order_given(self) -> None:
        assert _names(_view().members(ROWS, "open")) == ["delta", "charlie", "bravo"]

    def test_count_is_the_size_of_the_group(self) -> None:
        view = _view()

        assert view.count(ROWS, "open") == len(view.members(ROWS, "open")) == 3
        assert view.count(ROWS, "closed") == 1

    def test_count_facet_counts_one_value(self) -> None:
        assert _view().count_facet(ROWS, "colour", "red") == 3

    @pytest.mark.parametrize("word", ["opne", ALL])
    def test_an_undeclared_group_is_an_error(self, word: str) -> None:
        view = _view()

        with pytest.raises(KeyError):
            view.members(ROWS, word)
        with pytest.raises(KeyError):
            view.count(ROWS, word)

    def test_an_undeclared_facet_name_is_an_error(self) -> None:
        view = _view()

        with pytest.raises(KeyError):
            view.count_facet(ROWS, "size", "large")
        with pytest.raises(KeyError):
            view.select(ROWS, facets={"size": "large"})
        with pytest.raises(KeyError):
            view.page_params("size")


class TestWordsFromARequest:
    def test_no_group_asked_for_is_the_default_group(self) -> None:
        assert _names(_view().select(ROWS)) == ["bravo", "delta", "charlie"]

    @pytest.mark.parametrize("word", [ALL, "opne", ""])
    def test_all_or_a_word_naming_no_group_is_every_item(self, word: str) -> None:
        assert len(_view().select(ROWS, group=word)) == len(ROWS)

    @pytest.mark.parametrize("value", [None, ""])
    def test_a_facet_with_no_value_narrows_nothing(self, value: str | None) -> None:
        assert len(_view().select(ROWS, group=ALL, facets={"colour": value})) == len(ROWS)

    def test_all_is_a_facet_value_like_any_other_past_the_page(self) -> None:
        """A row whose colour is literally "all" is found by asking for it; ``"all"``
        means "every value" only in a page's query string."""
        rows = [*ROWS, _Row("echo", open=True, colour=ALL, rank=9)]
        view = _view()

        assert _names(view.select(rows, group=ALL, facets={"colour": ALL})) == ["echo"]
        assert len(view.select_page(rows, {"status": ALL, "colour": ALL})) == len(rows)

    def test_a_facet_narrows_the_group(self) -> None:
        selected = _view().select(ROWS, group="open", facets={"colour": "red"})

        assert _names(selected) == ["bravo", "delta"]

    def test_a_sort_word_naming_no_order_is_the_default_order(self) -> None:
        view = _view()

        assert view.sort(ROWS, "nope") == view.sort(ROWS) == view.sort(ROWS, "rank")

    def test_items_that_tie_keep_the_order_given_in_either_direction(self) -> None:
        view = _view()

        assert _names(view.sort(ROWS, "rank")) == ["bravo", "alpha", "delta", "charlie"]
        assert _names(view.sort(ROWS, "rank_desc")) == ["delta", "charlie", "alpha", "bravo"]

    def test_narrow_is_select_without_the_sort(self) -> None:
        view = _view()

        assert _names(view.narrow(ROWS, group="open")) == ["delta", "charlie", "bravo"]
        assert view.sort(view.narrow(ROWS, group="open"), "name") == view.select(
            ROWS, group="open", sort_by="name"
        )


class TestThePageQueryString:
    def test_page_params_are_status_then_the_facets_then_sort(self) -> None:
        view = _view()

        assert view.page_params() == (("status", "open"), ("sort_by", "rank"))
        assert view.page_params("colour") == (
            ("status", "open"),
            ("colour", ALL),
            ("sort_by", "rank"),
        )

    def test_select_page_reads_those_parameters(self) -> None:
        view = _view()
        params = {"status": "open", "colour": "red", "sort_by": "name"}

        assert view.select_page(ROWS, params) == view.select(
            ROWS, group="open", sort_by="name", facets={"colour": "red"}
        )

    def test_the_defaults_select_the_default_view(self) -> None:
        view = _view()

        assert view.select_page(ROWS, dict(view.page_params("colour"))) == view.select(ROWS)


class TestADeclarationThatCannotBeRead:
    def test_all_cannot_be_a_group(self) -> None:
        with pytest.raises(ValueError, match="every item"):
            _view(groups={ALL: _is_open}, default_group=ALL)

    def test_the_default_group_is_declared(self) -> None:
        with pytest.raises(ValueError, match="default group"):
            _view(default_group="pending")

    def test_all_is_a_default_group_with_no_declaration(self) -> None:
        assert len(_view(groups={}, default_group=ALL).select(ROWS)) == len(ROWS)

    def test_the_default_sort_is_declared(self) -> None:
        with pytest.raises(ValueError, match="default sort"):
            _view(default_sort="size")

    @pytest.mark.parametrize("name", ["status", "sort_by"])
    def test_a_facet_cannot_take_a_page_parameters_name(self, name: str) -> None:
        with pytest.raises(ValueError, match="page's own parameters"):
            _view(facets={name: _has_colour})


class TestStages:
    def _divided(self) -> ListView[_Row]:
        return _view(stages=("open", "closed"))

    def test_each_item_is_in_one_stage(self) -> None:
        view = self._divided()

        assert [view.stage_of(row) for row in ROWS] == ["open", "closed", "open", "open"]

    def test_an_item_in_no_stage_or_in_two_is_an_error(self) -> None:
        nowhere = _view(groups={"open": _is_open, "red": _is_red}, stages=("red",))
        twice = _view(groups={"open": _is_open, "red": _is_red}, stages=("open", "red"))
        blue_and_closed = _Row("echo", open=False, colour="blue", rank=3)

        with pytest.raises(LookupError):
            nowhere.stage_of(blue_and_closed)
        with pytest.raises(LookupError):
            twice.stage_of(ROWS[0])

    def test_a_stage_is_a_declared_group(self) -> None:
        with pytest.raises(ValueError, match="not declared groups"):
            _view(stages=("open", "archived"))
