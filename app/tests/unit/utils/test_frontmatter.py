"""Tests for the shared YAML frontmatter parser (core/utils/frontmatter.py)."""

from __future__ import annotations

import pytest
import yaml

from core.utils.frontmatter import (
    NoteValueError,
    load_note_yaml,
    parse_frontmatter,
    split_frontmatter,
    yaml_error_text,
)
from core.utils.result_simplified import ErrorCategory


def _ok(content: str) -> tuple[dict, str]:
    """Unwrap the success path — parse_frontmatter returns Result now."""
    result = parse_frontmatter(content)
    assert result.is_ok, result.expect_error().display_message
    return result.value


class TestParseFrontmatter:
    def test_frontmatter_with_body(self):
        fm, body = _ok("---\ntitle: t\ntags: [a]\n---\nbody text")
        assert fm == {"title": "t", "tags": ["a"]}
        assert body == "body text"

    def test_frontmatter_only_ending_at_eof(self):
        """Frontmatter-only file with NO trailing newline after the closing fence.

        The natural shape for `action: approve` teacher report files (Codex #650
        P3) — the closing `---` at EOF must still terminate the block.
        """
        fm, body = _ok("---\nsubmission_uid: x\naction: approve\n---")
        assert fm == {"submission_uid": "x", "action": "approve"}
        assert body == ""

    def test_frontmatter_only_with_trailing_newline(self):
        fm, body = _ok("---\nsubmission_uid: x\n---\n")
        assert fm == {"submission_uid": "x"}
        assert body == ""

    def test_no_frontmatter_passes_through(self):
        fm, body = _ok("just body")
        assert fm == {}
        assert body == "just body"

    def test_horizontal_rule_in_body_not_consumed(self):
        fm, body = _ok("---\ntitle: t\n---\nabove\n\n---\n\nbelow")
        assert fm == {"title": "t"}
        assert body == "above\n\n---\n\nbelow"

    def test_a_broken_fence_fails_instead_of_returning_empty(self):
        """The bug this contract removes: a broken fence used to be
        indistinguishable from a plain note, so callers reported a wrong reason
        for it and mutating scripts rewrote over it."""
        result = parse_frontmatter("---\n: [unclosed\n---\nbody")
        assert result.is_error
        assert result.expect_error().category is ErrorCategory.VALIDATION

    @pytest.mark.parametrize(
        "fence", ["- foo\n- bar", "just a sentence", "42", "[]", "false", "0", "''"]
    )
    def test_a_fence_that_is_not_a_mapping_fails(self, fence: str):
        # Every caller reads the frontmatter with ``.get``; a list or a bare
        # value would raise there instead of being reported.
        result = parse_frontmatter(f"---\n{fence}\n---\nbody")
        assert result.is_error
        assert result.expect_error().category is ErrorCategory.VALIDATION

    def test_an_empty_fence_is_no_fields(self):
        # Control for the falsy values above: an empty fence is not refused.
        assert parse_frontmatter("---\n\n---\nbody").value == ({}, "body")

    def test_a_mapping_fence_parses(self):
        # Control: the refusal above is for the shape, not for having a fence.
        assert parse_frontmatter("---\nje_use: exemplar\n---\nbody").value == (
            {"je_use": "exemplar"},
            "body",
        )

    def test_the_failure_names_the_author_s_line_not_yaml_s_offset(self):
        # File line 4 is `- stray`; YAML alone would say 3, never having seen
        # the opening fence.
        result = parse_frontmatter("---\ncontent: |\n\n- stray\n\n  body\n---\nb")
        assert "line 4" in result.expect_error().display_message

    def test_no_fence_is_still_a_plain_note_not_an_error(self):
        result = parse_frontmatter("# just a note\n\nno frontmatter")
        assert result.is_ok
        assert result.value[0] == {}


class TestSplitFrontmatter:
    def test_returns_raw_yaml_text(self):
        raw, body = split_frontmatter("---\ntitle: t\n---\nbody")
        assert raw == "title: t"
        assert body == "body"

    def test_no_frontmatter_returns_none(self):
        raw, body = split_frontmatter("plain content")
        assert raw is None
        assert body == "plain content"


#: One value per kind of exception PyYAML's safe load lets out that is not its own.
UNREADABLE_VALUES = [
    pytest.param("2026-02-30", "'2026-02-30' cannot be read as a date or time", id="no-such-day"),
    pytest.param("2026-13-45", "'2026-13-45' cannot be read as a date or time", id="no-such-month"),
    pytest.param("0000-01-01", "'0000-01-01' cannot be read as a date or time", id="year-0"),
    pytest.param("2026-01-01T00:00:00+99:00", "cannot be read as a date or time", id="time-zone"),
    pytest.param("!!timestamp nope", "'nope' cannot be read as a date or time", id="no-date"),
    pytest.param("!!timestamp {=: 1}", "cannot be read as a date or time", id="a-map-as-a-date"),
    pytest.param("0x_", "'0x_' cannot be read as a whole number", id="hex-of-nothing"),
    pytest.param("!!int ''", "'' cannot be read as a whole number", id="empty-number"),
    pytest.param("9" * 5000, "cannot be read as a whole number", id="number-too-long"),
    pytest.param("0x" + "f" * 5000, "cannot be read as a whole number", id="hex-too-long"),
    pytest.param("1" + ":00" * 3000, "cannot be read as a whole number", id="base-60-too-long"),
    pytest.param("1" + ":00" * 200 + ".5", "cannot be read as a number", id="number-too-large"),
    pytest.param("!!bool maybe", "'maybe' cannot be read as true or false", id="no-bool"),
]


class TestLoadNoteYaml:
    """The one reader of a note's YAML answers a value or a ``yaml.YAMLError``."""

    @pytest.mark.parametrize(("value", "says"), UNREADABLE_VALUES)
    def test_a_value_yaml_cannot_build_is_refused_with_its_line(self, value: str, says: str):
        with pytest.raises(NoteValueError) as refused:
            load_note_yaml(f"title: t\nwritten: {value}\nlast: 1\n")

        told = yaml_error_text(refused.value)
        assert told.startswith("syntax error at line 2, column ")
        assert says in told
        assert len(told) < 200

    @pytest.mark.parametrize("value", ["*x", "[1, *x]", "{a: *x}", "{*x : 1}", "*Important*"])
    def test_a_value_written_elsewhere_is_refused_with_its_line(self, value: str):
        with pytest.raises(NoteValueError) as refused:
            load_note_yaml(f"first: &x [1]\nsecond: {value}\n")

        told = yaml_error_text(refused.value)
        assert told.startswith("syntax error at line 2, column ")
        assert "write the value out where it is used" in told

    @pytest.mark.parametrize("value", [r'"\UFFFFFFFF"', r'"\U00110000"'])
    def test_a_character_that_is_none_is_refused(self, value: str):
        with pytest.raises(NoteValueError):
            load_note_yaml(f"title: {value}\n")

    @pytest.mark.parametrize("line", [r'title: "T\uDC80"', r'tags: [a, "\uD83D"]', r'"\uDC80": 1'])
    def test_half_of_a_character_is_refused_with_its_line(self, line: str):
        with pytest.raises(NoteValueError) as refused:
            load_note_yaml(f"first: 1\n{line}\n")

        told = yaml_error_text(refused.value)
        assert told.startswith("syntax error at line 2, column ")
        assert "holds half of a character" in told
        assert told.isascii()

    def test_nesting_past_what_can_be_read_is_a_yaml_error_of_no_one_value(self):
        # How deep is too deep depends on the stack left where the note is read, so it
        # is never the NoteValueError every reader of the same text meets.
        with pytest.raises(yaml.YAMLError, match="nests too deeply") as refused:
            load_note_yaml("a: " + "[" * 3000 + "]" * 3000)
        assert not isinstance(refused.value, NoteValueError)

    @pytest.mark.parametrize("text", ["a: [1", "a: b: c", "a: {{date}}", "a: !unknown b"])
    def test_a_line_yaml_refuses_stays_pyyaml_s_own_error(self, text: str):
        with pytest.raises(yaml.YAMLError) as refused:
            load_note_yaml(text)
        assert not isinstance(refused.value, NoteValueError)

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "date: 2026-02-28\nat: 2026-02-28 10:11:12.5 +02:00\nz: 2026-02-28T10:11:12Z",
            "a: 1_000\nb: 0x1F\nc: 1:30\nd: 1.5e+3\ne: .inf\nf: yes\ng: ~\nh: 017",
            "a: '2026-02-30'\nb: '*x*'\nc: 2 * 3\nd: \"*x\"\ne: a*b\nf: |\n  *x* and *y",
            "a: &named [1, 2]\nb: {c: [d, {e: f}]}\ng: !!set {h, i}\nj: !!binary aGk=",
            "a: {<<: {b: 1}, c: 2}\nd: !!omap [e: 1]\nf: !!str 5",
            "\n".join(" " * level + "k:" for level in range(200)),
        ],
    )
    def test_every_other_note_reads_as_the_safe_loader_reads_it(self, text: str):
        assert load_note_yaml(text) == yaml.safe_load(text)

    def test_the_safe_loader_itself_is_unchanged(self):
        assert yaml.safe_load("first: &x [1]\nsecond: *x\n") == {"first": [1], "second": [1]}
        with pytest.raises(ValueError, match="day"):
            yaml.safe_load("written: 2026-02-30")

    @pytest.mark.parametrize(("value", "says"), UNREADABLE_VALUES)
    def test_parse_frontmatter_tells_the_author_the_line_and_the_reason(
        self, value: str, says: str
    ):
        result = parse_frontmatter(f"---\ntitle: t\nwritten: {value}\n---\nbody")

        assert result.is_error
        error = result.expect_error()
        assert error.category is ErrorCategory.VALIDATION
        assert "at line 3" in error.display_message
        assert says in error.display_message
