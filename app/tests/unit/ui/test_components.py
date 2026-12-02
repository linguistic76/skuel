"""Unit tests for ui.components — the SKUEL-owned Tailwind component layer.

Each test verifies the component produces valid FT output without error.
Class-string content is checked structurally (substring / set membership),
not as exact string equality, so minor whitespace differences don't break tests.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import pytest
from fasthtml.common import Div, to_xml

from ui.components._util import _cls
from ui.components.accordion import Accordion, AccordionItem
from ui.components.button import _BTN_BASE, _BTN_SIZES, Button, ButtonT
from ui.components.card import Card, CardBody, CardFooter, CardHeader, CardTitle
from ui.components.divider import Divider, DividerLine, DividerSplit, DividerT
from ui.components.feedback import Alert, AlertT, Loading
from ui.components.form import (
    Input,
    Label,
    LabelCheckbox,
    LabelInput,
    LabelSelect,
    LabelTextArea,
    Radio,
    Range,
    Select,
    Switch,
    TextArea,
)
from ui.components.icon import Icon
from ui.components.layout import Center, DivCentered, DivFullySpaced
from ui.components.table import (
    Table,
    TableFromDicts,
    TableFromLists,
    TableT,
    Tbody,
    Td,
    Th,
    Thead,
    Tr,
)

# ============================================================================
# _cls utility
# ============================================================================


class TestCls:
    def test_str_only(self) -> None:
        assert _cls("foo bar") == "foo bar"

    def test_two_strings(self) -> None:
        assert _cls("a", "b") == "a b"

    def test_tuple_flattened(self) -> None:
        assert _cls("base", ("x", "y")) == "base x y"

    def test_list_flattened(self) -> None:
        assert _cls(["a", "b"], "c") == "a b c"

    def test_empty_string_skipped(self) -> None:
        assert _cls("a", "", "b") == "a b"

    def test_none_skipped(self) -> None:
        assert _cls("a", None, "b") == "a b"

    def test_all_empty(self) -> None:
        assert _cls("", None, ()) == ""

    def test_strips_trailing_space(self) -> None:
        result = _cls("a ")
        assert result == "a"

    def test_enum_value(self) -> None:
        result = _cls(ButtonT.primary)
        assert "bg-primary" in result

    def test_tuple_of_enums(self) -> None:
        result = _cls((ButtonT.primary, ButtonT.ghost))
        assert "bg-primary" in result
        assert "hover:bg-accent" in result


# ============================================================================
# ButtonT enum
# ============================================================================


class TestButtonT:
    def test_all_variants_non_empty(self) -> None:
        for variant in ButtonT:
            assert str(variant), f"ButtonT.{variant.name} has empty class string"

    def test_primary_contains_bg_primary(self) -> None:
        assert "bg-primary" in ButtonT.primary

    def test_destructive_contains_destructive(self) -> None:
        assert "destructive" in ButtonT.destructive

    def test_ghost_no_background(self) -> None:
        assert "bg-" not in ButtonT.ghost or "hover:bg-" in ButtonT.ghost

    def test_all_variants_are_strings(self) -> None:
        for variant in ButtonT:
            assert isinstance(str(variant), str)

    def test_distinct_style_variants(self) -> None:
        variants = [
            ButtonT.default,
            ButtonT.primary,
            ButtonT.secondary,
            ButtonT.ghost,
            ButtonT.destructive,
            ButtonT.link,
        ]
        unique = set(variants)
        assert len(unique) == len(variants), "ButtonT style variants must be distinct"


# ============================================================================
# Button component
# ============================================================================


class TestButton:
    def test_renders_without_error(self) -> None:
        result = Button("Click me")
        assert result is not None

    def test_base_classes_present(self) -> None:
        xml = to_xml(Button("x"))
        assert "inline-flex" in xml

    def test_default_variant_applied(self) -> None:
        xml = to_xml(Button("x"))
        assert "bg-background" in xml or "border-input" in xml

    def test_primary_variant(self) -> None:
        xml = to_xml(Button("x", cls=ButtonT.primary))
        assert "bg-primary" in xml

    def test_tuple_cls_composition(self) -> None:
        xml = to_xml(Button("x", cls=(ButtonT.primary, "w-full")))
        assert "bg-primary" in xml
        assert "w-full" in xml

    def test_base_always_present(self) -> None:
        for variant in ButtonT:
            xml = to_xml(Button("x", cls=variant))
            assert "inline-flex" in xml, f"Base missing for {variant.name}"

    def test_kwargs_passthrough(self) -> None:
        xml = to_xml(Button("x", id="my-btn", type="submit"))
        assert 'id="my-btn"' in xml
        assert 'type="submit"' in xml

    def test_htmx_attrs_passthrough(self) -> None:
        xml = to_xml(Button("x", **{"hx_post": "/submit"}))
        assert "hx-post" in xml

    def test_custom_cls_added(self) -> None:
        xml = to_xml(Button("x", cls="my-extra-class"))
        assert "my-extra-class" in xml

    def test_default_size_md_applied(self) -> None:
        xml = to_xml(Button("x", cls=ButtonT.primary))
        assert "min-h-9" in xml

    def test_size_sm(self) -> None:
        xml = to_xml(Button("x", size="sm"))
        assert "min-h-8" in xml

    def test_size_lg(self) -> None:
        xml = to_xml(Button("x", size="lg"))
        assert "min-h-11" in xml

    def test_size_kwarg_and_style_cls_coexist(self) -> None:
        xml = to_xml(Button("x", cls=ButtonT.primary, size="sm"))
        assert "bg-primary" in xml
        assert "min-h-8" in xml

    def test_all_sizes_defined(self) -> None:
        for size_name in ("xs", "sm", "md", "lg", "xl"):
            assert size_name in _BTN_SIZES
            assert _BTN_SIZES[size_name]


# A label that wraps must grow its button, not spill out of it: a size names a
# minimum height and never a height. Its padding is the largest half-step at which one
# line of its own text inside a 1px border still fits that minimum, so a one-line
# button keeps its height whether its style draws a border or not. Line heights are
# Tailwind's for each text size; a size with none inherits the body's 16px / 1.5.
_LINE_HEIGHT_PX = {"text-xs": 16, "text-sm": 20, "text-base": 24, None: 24}
_BORDER_PX = 1
_HALF_STEP_PX = 2
_SPACING_PX = 4  # one Tailwind spacing step


def _size_tokens(size: str) -> dict[str, list[str]]:
    """The size's classes grouped by breakpoint prefix ('' for the base)."""
    by_prefix: dict[str, list[str]] = {}
    for token in _BTN_SIZES[size].split():
        prefix, _, utility = token.rpartition(":")
        by_prefix.setdefault(prefix, []).append(utility)
    return by_prefix


@pytest.mark.parametrize("size", sorted(_BTN_SIZES))
def test_a_button_size_fixes_no_height(size: str) -> None:
    fixed = [
        t for t in _BTN_SIZES[size].split() if t.rpartition(":")[2].startswith(("h-", "max-h-"))
    ]
    assert not fixed, f"size {size!r} fixes a height {fixed}: a wrapped label spills out"


@pytest.mark.parametrize("size", sorted(_BTN_SIZES))
def test_one_line_of_a_sizes_text_fits_its_minimum_height(size: str) -> None:
    by_prefix = _size_tokens(size)
    text = next((u for u in by_prefix[""] if u in _LINE_HEIGHT_PX), None)
    for prefix, utilities in by_prefix.items():
        if prefix and not any(u.startswith(("min-h-", "py-")) for u in utilities):
            continue
        min_h = [u for u in utilities if u.startswith("min-h-")]
        py = [u for u in utilities if u.startswith("py-")]
        assert len(min_h) == 1 and len(py) == 1, f"{size} {prefix or 'base'}: {utilities}"
        min_h_px = float(min_h[0].removeprefix("min-h-")) * _SPACING_PX
        py_px = float(py[0].removeprefix("py-")) * _SPACING_PX
        one_line = 2 * py_px + _LINE_HEIGHT_PX[text] + 2 * _BORDER_PX
        assert one_line <= min_h_px < one_line + 2 * _HALF_STEP_PX, (size, prefix, min_h, py, text)


_HEIGHT_CLASS = re.compile(r"^(?:[a-z0-9]+:)*(?:h|min-h|max-h)-")
_COMPONENT_BUTTON_MODULES = {"ui.components", "ui.components.button", "ui.primitives"}
_APP_ROOT = Path(__file__).resolve().parents[3]


def _component_button_calls() -> list[tuple[str, ast.Call]]:
    """Every call of the component ``Button`` / ``ButtonLink`` under ui/ and adapters/,
    under whatever name the module imported it as."""
    calls: list[tuple[str, ast.Call]] = []
    for path in sorted(
        [*(_APP_ROOT / "ui").rglob("*.py"), *(_APP_ROOT / "adapters").rglob("*.py")]
    ):
        tree = ast.parse(path.read_text())
        names = {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module in _COMPONENT_BUTTON_MODULES
            for alias in node.names
            if alias.name in ("Button", "ButtonLink")
        }
        calls.extend(
            (f"{path.relative_to(_APP_ROOT)}:{node.lineno}", node)
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in names
        )
    return calls


def test_no_button_call_names_a_height_in_cls() -> None:
    """The size owns the height; a height in ``cls`` fights it in CSS-file order and,
    where it wins, brings back a fixed box a wrapped label spills out of."""
    calls = _component_button_calls()
    # The walk reaches the call sites: one known ButtonLink and the bulk of the tree.
    assert any(site.startswith("ui/lifepath/dashboard.py:") for site, _ in calls)
    assert len(calls) > 200
    offenders = [
        f"{site} {token}"
        for site, call in calls
        for kw in call.keywords
        if kw.arg == "cls"
        for const in ast.walk(kw.value)
        if isinstance(const, ast.Constant) and isinstance(const.value, str)
        for token in const.value.split()
        if _HEIGHT_CLASS.match(token)
    ]
    assert offenders == []


def test_a_wrapped_button_label_is_centred() -> None:
    assert "text-center" in _BTN_BASE.split()


# ============================================================================
# Card family
# ============================================================================


class TestCard:
    def test_card_renders(self) -> None:
        assert Card("content") is not None

    def test_card_has_rounded_border(self) -> None:
        xml = to_xml(Card("x"))
        assert "rounded-lg" in xml
        assert "border" in xml
        assert "bg-card" in xml

    def test_card_header_renders(self) -> None:
        xml = to_xml(CardHeader("title"))
        assert "p-6" in xml

    def test_card_title_renders(self) -> None:
        xml = to_xml(CardTitle("My Title"))
        assert "font-semibold" in xml

    def test_card_body_renders(self) -> None:
        xml = to_xml(CardBody("body"))
        assert "p-6" in xml

    def test_card_footer_renders(self) -> None:
        xml = to_xml(CardFooter("footer"))
        assert "flex" in xml

    def test_card_nesting(self) -> None:
        result = Card(
            CardHeader(CardTitle("Title")),
            CardBody("Body"),
            CardFooter("Footer"),
        )
        xml = to_xml(result)
        assert "bg-card" in xml
        assert "font-semibold" in xml

    def test_card_cls_merged(self) -> None:
        xml = to_xml(Card("x", cls="extra-cls"))
        assert "extra-cls" in xml
        assert "rounded-lg" in xml

    def test_card_kwargs_passthrough(self) -> None:
        xml = to_xml(Card("x", id="card-1"))
        assert 'id="card-1"' in xml


# ============================================================================
# Icon
# ============================================================================


class TestIcon:
    # Icon() returns an inline-SVG NotStr (a str); production nests it inside FT
    # trees, so assert on str(Icon(...)). See ui/components/icon.py.
    def test_renders_without_error(self) -> None:
        assert Icon("check") is not None

    def test_renders_inline_svg(self) -> None:
        # Server-rendered inline SVG — no lucide data-lucide attribute.
        markup = str(Icon("check"))
        assert "<svg" in markup
        assert "data-lucide" not in markup
        assert "<path" in markup  # check icon geometry

    def test_icon_name_x(self) -> None:
        markup = str(Icon("x"))
        assert "<svg" in markup
        assert "data-lucide" not in markup

    def test_unknown_name_falls_back(self) -> None:
        # Unknown names render the help-circle fallback, never blank / never error.
        markup = str(Icon("definitely-not-an-icon"))
        assert "<svg" in markup
        assert "<path" in markup

    def test_nests_in_ft_tree(self) -> None:
        # The real usage: Icon embedded in an FT element renders unescaped via to_xml.
        xml = to_xml(Div(Icon("check")))
        assert "<svg" in xml
        assert "&lt;svg" not in xml  # not HTML-escaped

    def test_size_emitted(self) -> None:
        # Default size is applied via width/height attributes (not a w-[Npx] class),
        # so a cls width utility can override it without a Tailwind class-order fight.
        markup = str(Icon("check", size=24))
        assert 'width="24"' in markup
        assert 'height="24"' in markup

    def test_cls_width_overrides_default(self) -> None:
        # cls keeps its width util; the default lives only in the attribute.
        markup = str(Icon("check", cls="w-6 h-6"))
        assert "w-6 h-6" in markup
        assert "w-[" not in markup  # no competing arbitrary-value default class

    def test_cls_passthrough(self) -> None:
        assert "text-blue-600" in str(Icon("check", cls="text-blue-600"))

    def test_kwargs_passthrough(self) -> None:
        assert 'id="icon-1"' in str(Icon("check", id="icon-1"))

    def test_different_icons_differ(self) -> None:
        assert str(Icon("check")) != str(Icon("x"))


# ============================================================================
# Alert / AlertT
# ============================================================================


class TestAlertT:
    def test_all_variants_defined(self) -> None:
        assert AlertT.info == "info"
        assert AlertT.success == "success"
        assert AlertT.warning == "warning"
        assert AlertT.error == "error"


class TestAlert:
    def test_renders_without_error(self) -> None:
        assert Alert("message") is not None

    @pytest.mark.parametrize(
        ("variant", "role"),
        [
            (AlertT.error, "alert"),
            (AlertT.warning, "alert"),
            (AlertT.info, "status"),
            (AlertT.success, "status"),
        ],
    )
    def test_role_follows_the_variant(self, variant: AlertT, role: str) -> None:
        xml = to_xml(Alert("x", variant=variant))
        assert f'role="{role}"' in xml
        assert "aria-live" not in xml

    def test_default_info_variant_is_a_status(self) -> None:
        assert 'role="status"' in to_xml(Alert("x"))

    @pytest.mark.parametrize("variant", list(AlertT))
    def test_a_polite_alert_is_a_status_with_its_variants_look(self, variant: AlertT) -> None:
        polite = to_xml(Alert("x", variant=variant, polite=True))
        plain = to_xml(Alert("x", variant=variant))
        assert 'role="status"' in polite
        assert "aria-live" not in polite
        assert polite.replace('role="status"', "") == plain.replace(
            f'role="{"alert" if variant in (AlertT.error, AlertT.warning) else "status"}"', ""
        )

    def test_default_info_variant(self) -> None:
        xml = to_xml(Alert("x"))
        assert "blue" in xml

    def test_success_variant(self) -> None:
        xml = to_xml(Alert("x", variant=AlertT.success))
        assert "green" in xml

    def test_warning_variant(self) -> None:
        xml = to_xml(Alert("x", variant=AlertT.warning))
        assert "yellow" in xml

    def test_error_variant(self) -> None:
        xml = to_xml(Alert("x", variant=AlertT.error))
        assert "red" in xml

    def test_variants_produce_distinct_classes(self) -> None:
        classes = {v: to_xml(Alert("x", variant=v)) for v in AlertT}
        xmls = list(classes.values())
        assert len(set(xmls)) == len(xmls), "Alert variants must produce distinct output"

    def test_cls_merged(self) -> None:
        xml = to_xml(Alert("x", cls="mt-4"))
        assert "mt-4" in xml

    def test_kwargs_passthrough(self) -> None:
        xml = to_xml(Alert("x", id="alert-1"))
        assert 'id="alert-1"' in xml


# ============================================================================
# Loading
# ============================================================================


class TestLoading:
    def test_renders_without_error(self) -> None:
        assert Loading() is not None

    def test_has_animate_spin(self) -> None:
        xml = to_xml(Loading())
        assert "animate-spin" in xml

    def test_role_status(self) -> None:
        xml = to_xml(Loading())
        assert 'role="status"' in xml

    def test_size_md(self) -> None:
        xml = to_xml(Loading(size="md"))
        assert "w-6" in xml

    def test_size_sm(self) -> None:
        xml = to_xml(Loading(size="sm"))
        assert "w-4" in xml

    def test_size_lg(self) -> None:
        xml = to_xml(Loading(size="lg"))
        assert "w-8" in xml

    def test_cls_merged(self) -> None:
        xml = to_xml(Loading(cls="text-blue-500"))
        assert "text-blue-500" in xml


# ============================================================================
# Divider
# ============================================================================


class TestDivider:
    def test_plain_divider(self) -> None:
        xml = to_xml(Divider())
        assert "border-t" in xml

    def test_divider_with_label(self) -> None:
        xml = to_xml(Divider("OR"))
        assert "OR" in xml
        assert "border-t" in xml

    def test_divider_line(self) -> None:
        xml = to_xml(DividerLine())
        assert "border-t" in xml

    def test_divider_split_is_alias(self) -> None:
        xml_d = to_xml(Divider("or"))
        xml_s = to_xml(DividerSplit("or"))
        assert xml_d == xml_s

    def test_divider_t_default_empty(self) -> None:
        assert str(DividerT.default) == ""


# ============================================================================
# Table family
# ============================================================================


class TestTable:
    def test_table_renders(self) -> None:
        assert Table() is not None

    def test_table_from_lists(self) -> None:
        xml = to_xml(TableFromLists(["Name", "Age"], [["Alice", "30"], ["Bob", "25"]]))
        assert "Name" in xml
        assert "Alice" in xml
        assert "Bob" in xml

    def test_table_from_dicts(self) -> None:
        data = [{"name": "Alice", "age": "30"}, {"name": "Bob", "age": "25"}]
        xml = to_xml(TableFromDicts(data))
        assert "name" in xml.lower()
        assert "Alice" in xml

    def test_table_from_dicts_empty(self) -> None:
        result = TableFromDicts([])
        assert result is not None

    def test_th_has_muted_foreground(self) -> None:
        xml = to_xml(Th("Header"))
        assert "muted-foreground" in xml

    def test_td_has_padding(self) -> None:
        xml = to_xml(Td("cell"))
        assert "p-4" in xml

    def test_tbody_renders(self) -> None:
        assert Tbody() is not None

    def test_thead_renders(self) -> None:
        assert Thead() is not None

    def test_tr_has_border(self) -> None:
        xml = to_xml(Tr("cell"))
        assert "border-b" in xml

    def test_table_t_striped_non_empty(self) -> None:
        assert str(TableT.striped) != ""


# ============================================================================
# Form components
# ============================================================================


class TestLabel:
    def test_renders(self) -> None:
        xml = to_xml(Label("Name"))
        assert "Name" in xml

    def test_has_label_base_class(self) -> None:
        xml = to_xml(Label("Name"))
        assert "text-sm" in xml

    def test_fr_attribute(self) -> None:
        xml = to_xml(Label("Name", fr="name-input"))
        assert "name-input" in xml


class TestInput:
    def test_renders(self) -> None:
        assert Input() is not None

    def test_border_present(self) -> None:
        xml = to_xml(Input())
        assert "border" in xml

    def test_error_adds_the_error_border_and_text(self) -> None:
        xml = to_xml(Input(error_text="Required"))
        assert "border-error" in xml
        assert "text-error" in xml

    @pytest.mark.parametrize("field", [Input, TextArea, Select], ids=lambda f: f.__name__)
    def test_a_field_with_an_error_has_one_border_colour(
        self,
        field: Any,  # boundary: fasthtml-elements
    ) -> None:
        """``border-input`` is later in output.css than ``border-error``: a field
        carrying both shows no error border."""
        [errored] = [
            classes.split()
            for classes in re.findall(r'class="([^"]*)"', to_xml(field(name="f", error_text="No")))
            if "border-error" in classes.split()
        ]
        assert "border-input" not in errored
        plain = re.findall(r'class="([^"]*)"', to_xml(field(name="f")))
        assert any("border-input" in classes.split() for classes in plain)

    def test_help_text_rendered(self) -> None:
        xml = to_xml(Input(name="email", help_text="Your email"))
        assert "Your email" in xml

    def test_kwargs_passthrough(self) -> None:
        xml = to_xml(Input(type="email", name="email", placeholder="you@example.com"))
        assert "email" in xml

    def test_cls_merged(self) -> None:
        xml = to_xml(Input(cls="mt-2"))
        assert "mt-2" in xml


class TestTextArea:
    def test_renders(self) -> None:
        assert TextArea() is not None

    def test_has_min_height(self) -> None:
        xml = to_xml(TextArea())
        assert "min-h" in xml

    def test_error_text(self) -> None:
        xml = to_xml(TextArea(name="bio", error_text="Required"))
        assert "text-error" in xml


class TestSelect:
    def test_renders(self) -> None:
        from fasthtml.common import Option

        result = Select(Option("A", value="a"), Option("B", value="b"), name="choice")
        assert result is not None

    def test_native_select_element(self) -> None:
        xml = to_xml(Select(name="x"))
        assert "<select" in xml


class TestLabelInput:
    def test_renders(self) -> None:
        xml = to_xml(LabelInput("Name", name="name"))
        assert "Name" in xml

    def test_label_for_wired(self) -> None:
        xml = to_xml(LabelInput("Email", name="email"))
        assert "email" in xml

    def test_help_text(self) -> None:
        xml = to_xml(LabelInput("Age", name="age", help_text="In years"))
        assert "In years" in xml


class TestLabelTextArea:
    def test_renders(self) -> None:
        xml = to_xml(LabelTextArea("Bio", name="bio"))
        assert "Bio" in xml


class TestLabelSelect:
    def test_renders(self) -> None:
        from fasthtml.common import Option

        xml = to_xml(LabelSelect(Option("A"), label="Choice", name="choice"))
        assert "Choice" in xml


class TestLabelCheckbox:
    def test_renders(self) -> None:
        xml = to_xml(LabelCheckbox("Accept terms", name="accept"))
        assert "Accept terms" in xml

    def test_has_checkbox_type(self) -> None:
        xml = to_xml(LabelCheckbox("Accept", name="accept"))
        assert 'type="checkbox"' in xml


class TestSwitch:
    def test_renders(self) -> None:
        xml = to_xml(Switch(name="dark_mode"))
        assert 'type="checkbox"' in xml

    def test_role_switch(self) -> None:
        xml = to_xml(Switch(name="x"))
        assert 'role="switch"' in xml


class TestRadio:
    def test_renders(self) -> None:
        xml = to_xml(Radio(name="option", value="a"))
        assert 'type="radio"' in xml


class TestRange:
    def test_renders(self) -> None:
        xml = to_xml(Range(name="volume"))
        assert 'type="range"' in xml


# ============================================================================
# Layout components
# ============================================================================


class TestLayoutComponents:
    def test_div_fully_spaced(self) -> None:
        xml = to_xml(DivFullySpaced("a", "b"))
        assert "justify-between" in xml

    def test_div_centered(self) -> None:
        xml = to_xml(DivCentered("content"))
        assert "justify-center" in xml

    def test_center(self) -> None:
        xml = to_xml(Center("content"))
        assert "mx-auto" in xml
        assert "text-center" in xml

    def test_kwargs_passthrough_layout(self) -> None:
        xml = to_xml(DivFullySpaced("a", id="row-1"))
        assert 'id="row-1"' in xml


# ============================================================================
# Accordion
# ============================================================================


class TestAccordion:
    def test_renders(self) -> None:
        assert Accordion() is not None

    def test_has_divide_y(self) -> None:
        xml = to_xml(Accordion())
        assert "divide-y" in xml

    def test_multiple_param_accepted(self) -> None:
        result = Accordion(multiple=True)
        assert result is not None


class TestAccordionItem:
    def test_renders(self) -> None:
        result = AccordionItem("Section title", "Body content")
        assert result is not None

    def test_title_present(self) -> None:
        xml = to_xml(AccordionItem("My Section", "body"))
        assert "My Section" in xml

    def test_body_present(self) -> None:
        xml = to_xml(AccordionItem("Title", "body content here"))
        assert "body content here" in xml

    def test_alpine_x_data(self) -> None:
        xml = to_xml(AccordionItem("T", "b"))
        assert "x-data" in xml
        assert "open" in xml

    def test_closed_by_default(self) -> None:
        xml = to_xml(AccordionItem("T", "b"))
        assert "open: false" in xml

    def test_open_param(self) -> None:
        xml = to_xml(AccordionItem("T", "b", open=True))
        assert "open: true" in xml

    def test_title_cls_applied(self) -> None:
        xml = to_xml(AccordionItem("T", "b", title_cls="text-lg font-semibold"))
        assert "text-lg" in xml
        assert "font-semibold" in xml

    def test_click_handler(self) -> None:
        xml = to_xml(AccordionItem("T", "b"))
        assert "@click" in xml

    def test_x_show_on_body(self) -> None:
        xml = to_xml(AccordionItem("T", "b"))
        assert "x-show" in xml

    def test_accordion_wraps_items(self) -> None:
        xml = to_xml(
            Accordion(
                AccordionItem("Section 1", "Content 1"),
                AccordionItem("Section 2", "Content 2"),
            )
        )
        assert "Section 1" in xml
        assert "Section 2" in xml
        assert "divide-y" in xml


# ============================================================================
# __init__ re-exports
# ============================================================================


class TestPackageExports:
    def test_all_components_importable(self) -> None:
        import ui.components as comp

        expected = [
            "Accordion",
            "AccordionItem",
            "Button",
            "ButtonT",
            "Card",
            "CardBody",
            "CardFooter",
            "CardHeader",
            "CardTitle",
            "Divider",
            "DividerLine",
            "DividerSplit",
            "DividerT",
            "Alert",
            "AlertT",
            "Loading",
            "Input",
            "Label",
            "LabelCheckbox",
            "LabelInput",
            "LabelSelect",
            "LabelTextArea",
            "Radio",
            "Range",
            "Select",
            "Switch",
            "TextArea",
            "Icon",
            "Center",
            "DivCentered",
            "DivFullySpaced",
            "Table",
            "TableFromDicts",
            "TableFromLists",
            "TableT",
            "Tbody",
            "Td",
            "Th",
            "Thead",
            "Tr",
        ]
        for name in expected:
            assert hasattr(comp, name), f"ui.components missing export: {name}"
