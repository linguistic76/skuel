"""``declares_entity_type`` / ``is_non_entity_note`` — the no-type verdict, once.

The vault sync preview excludes loose untyped notes from its would-ingest
figures by asking the detector's OWN predicate, so this file pins two things:
what the predicate says, and that it agrees with ``detect_entity_type``'s raise
— the verdict the real sync reports as "treated as a non-entity note". A drift
between the two would make preview and sync disagree about the same file.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core.models.enums.entity_enums import EntityType
from core.services.ingestion.detector import (
    authored_uid,
    declares_entity_type,
    detect_entity_type,
    is_non_entity_note,
    read_document,
)

UNDECLARED = [
    {},
    {"title": "just a note"},
    {"type": ""},
    {"type": None},
    {"type": "   "},
    {"moc": False},
    {"moc": "true"},  # the convention is the boolean, not the string
]
DECLARED = [
    {"type": "ku"},
    {"type": "Ku"},
    {"type": "edge"},
    {"type": "knowlege"},  # unknown — a typo the sync must report, not a non-entity note
    {"type": 5},
    {"moc": True},
    {"type": "", "moc": True},
]


class TestDeclaresEntityType:
    @pytest.mark.parametrize("data", UNDECLARED)
    def test_undeclared(self, data: dict) -> None:
        assert declares_entity_type(data) is False

    @pytest.mark.parametrize("data", DECLARED)
    def test_declared(self, data: dict) -> None:
        assert declares_entity_type(data) is True

    @pytest.mark.parametrize("data", UNDECLARED)
    def test_detector_raises_the_non_entity_verdict_exactly_when_undeclared(
        self, data: dict
    ) -> None:
        with pytest.raises(ValueError, match="treated as a non-entity note"):
            detect_entity_type(data, Path("note.md"))

    @pytest.mark.parametrize("data", DECLARED)
    def test_detector_never_calls_a_declared_file_a_non_entity_note(self, data: dict) -> None:
        try:
            detected = detect_entity_type(data, Path("note.md"))
        except ValueError as exc:
            assert "treated as a non-entity note" not in str(exc)
        else:
            assert detected is not None

    def test_moc_without_type_is_a_path_step(self) -> None:
        assert detect_entity_type({"moc": True}, Path("moc.md")) is EntityType.PATH_STEP


class TestIsNonEntityNote:
    @pytest.mark.parametrize(
        ("name", "text"),
        [
            ("bare.md", "# just a note\n\nno frontmatter at all"),
            ("untyped.md", "---\ntitle: draft\ntags: [x]\n---\nbody"),
            ("empty-type.md", "---\ntype:\n---\nhalf-finished opt-in"),
            ("untyped.yaml", "title: something\nnotes: []\n"),
        ],
    )
    def test_true_for_the_files_ingestion_sets_aside(
        self, tmp_path: Path, name: str, text: str
    ) -> None:
        path = tmp_path / name
        path.write_text(text)
        assert is_non_entity_note(path) is True

    @pytest.mark.parametrize(
        ("name", "text"),
        [
            ("ku.md", "---\ntype: ku\nuid: ku.test.one\n---\nbody"),
            ("typo.md", "---\ntype: knowlege\n---\nbody"),  # unknown type: sync reports it
            # A fence that does not parse is an authoring error, not a loose
            # note: parse_markdown fails VALIDATION, so the predicate must say
            # False and let sync report it — otherwise a broken file is filed
            # under "set aside" and its entity goes stale unseen.
            ("broken-frontmatter.md", "---\ntype: [unclosed\n---\nbody"),
            ("broken-block-scalar.md", "---\ncontent: |\n\n- stray\n\n  body\n---\nb"),
            ("moc.md", "---\nmoc: true\n---\n[[a]] [[b]]"),
            ("ku.yaml", "type: Ku\nuid: ku.test.two\ntitle: Two\n"),
            ("edge.yaml", "type: edge\nfrom: ku.a\nto: ku.b\nrelationship: ORGANIZES\n"),
        ],
    )
    def test_false_for_declared_files(self, tmp_path: Path, name: str, text: str) -> None:
        path = tmp_path / name
        path.write_text(text)
        assert is_non_entity_note(path) is False

    @pytest.mark.parametrize(
        ("name", "text"),
        [
            (
                "broken.yaml",
                "type: [unclosed\n",
            ),  # a YAML *file* that fails to parse → sync reports it
            ("list.md", "---\n- a\n- b\n---\nbody"),  # non-mapping frontmatter → validation
            ("empty.yaml", ""),  # empty document → parse error
            ("image.png", "not markdown"),  # unsupported extension → never collected
            # A value YAML cannot construct: the parse refuses the file.
            ("impossible-date.md", "---\ntitle: draft\nreviewed: 2026-02-30\n---\nbody"),
            ("impossible-date.yaml", "title: draft\nreviewed: 2026-02-30\n"),
        ],
    )
    def test_false_for_everything_that_is_not_the_no_type_verdict(
        self, tmp_path: Path, name: str, text: str
    ) -> None:
        """Only the one verdict is set aside; every other outcome stays counted."""
        path = tmp_path / name
        path.write_text(text)
        assert is_non_entity_note(path) is False

    def test_false_for_a_missing_file(self, tmp_path: Path) -> None:
        assert is_non_entity_note(tmp_path / "gone.md") is False

    @pytest.mark.parametrize("suffix", [".md", ".yaml"])
    @pytest.mark.parametrize(
        "value",
        [
            pytest.param("!!bool maybe", id="KeyError"),
            pytest.param("!!timestamp nope", id="AttributeError"),
            pytest.param("!!int ''", id="IndexError"),
            pytest.param("2026-02-30", id="ValueError"),
            pytest.param("[" * 3000 + "]" * 3000, id="RecursionError"),
        ],
    )
    def test_a_document_yaml_cannot_build_is_no_document_and_no_non_entity_note(
        self, tmp_path: Path, value: str, suffix: str
    ) -> None:
        """A file no reader can build is one the sync could not store, never a loose
        note. The ids are the exceptions PyYAML's safe load raises for each value."""
        path = tmp_path / f"draft{suffix}"
        document = f"type: goal\ntitle: draft\nflag: {value}\n"
        path.write_text(f"---\n{document}---\nbody\n" if suffix == ".md" else document)

        assert read_document(path) is None
        assert is_non_entity_note(path) is False


class TestAuthoredUid:
    """The uid a file names, read as text: one value nobody can read hides no other line."""

    @pytest.mark.parametrize(
        ("document", "uid"),
        [
            pytest.param("type: ku\nuid: ku.a.b\n", "ku.a.b", id="a-sound-file"),
            pytest.param("type: ku\nuid: 'ku.a'\nreviewed: 2026-02-30\n", "ku.a", id="a-bad-date"),
            pytest.param("type: ku\nuid: ku.a\nflag: !!bool maybe\n", "ku.a", id="a-bad-flag"),
            pytest.param("type: kuu\nuid: ku.a\n", "ku.a", id="an-unknown-type"),
            pytest.param("type: ku\nuid: ku.a\ntitle: [open\n", None, id="a-syntax-error"),
            pytest.param("type: ku\nuid: ku.a\nx: " + "[" * 3000, None, id="nested-too-deep"),
            pytest.param("<<: {type: ku, uid: ku.a}\nx: 2026-02-30\n", "ku.a", id="a-merged-map"),
            pytest.param("type: &t ku\nuid: ku.a\nx: *t\n", None, id="a-value-written-elsewhere"),
            pytest.param("type: ku\ntitle: a\n", None, id="no-uid-line"),
            pytest.param("type: ku\nuid:\n", None, id="an-empty-uid"),
            pytest.param("type: ku\nuid: 7\n", None, id="a-number"),
            pytest.param("type: ku\nuid: [ku.a]\n", None, id="a-list"),
            pytest.param("type: ku\nuid: ku:a\n", None, id="outside-the-grammar"),
            pytest.param("type: edge\nuid: ku.a\n", None, id="an-edge-file"),
        ],
    )
    @pytest.mark.parametrize("suffix", [".md", ".yaml"])
    def test_what_a_file_names(
        self, tmp_path: Path, document: str, uid: str | None, suffix: str
    ) -> None:
        path = tmp_path / f"a{suffix}"
        path.write_text(f"---\n{document}\n---\nbody\n" if suffix == ".md" else document)
        assert authored_uid(read_document(path, as_text=True)) == uid
