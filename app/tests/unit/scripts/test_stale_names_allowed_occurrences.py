"""Audit ``stale_names.py``'s occurrence-level exemption: what does it keep invisible?

The whole-file suppressor (``SKIP_FILES``) has its own audit in
``test_stale_names_suppression.py``. This file audits ``ALLOWED_OCCURRENCES``.

``ALLOWED_OCCURRENCES`` exempts a COUNTED set of hits for one identifier on one line TEXT,
in one otherwise-scanned doc: ``{path: {line text: {identifier: Allow(why, hits)}}}``. The
text is the doc's line with its indentation and trailing space stripped, so a line inserted
or deleted elsewhere in the doc moves nothing, and an edit to the allowed line itself
orphans its entry. ``hits`` counts every match of the identifier on every line of the doc
with that text: two identical lines are two mentions, and a third is reported.

What the key must hold, each through the scan's own entry points (``main()`` and the audit
below) over a small doc tree, each beside a control showing the hit is real:

  1. Inserting or deleting a line elsewhere in a doc changes no verdict.
  2. A new mention of an allowed identifier on another line is reported.
  3. An extra hit on an allowed line is reported.
  4. An entry that matches nothing is a finding.

A coarser key — the identifier alone in a file — would let a second, genuinely stale
mention ride along under the first one's grant while the audit stayed green; that is the
identity-scoping trap the suppression audit was built to catch.

The discipline is the same one the suppression audit encodes and SKUEL026 encodes for
lint suppressions: **an exemption that suppresses nothing is a finding**. A dead allow
entry is not harmless — it is a rubber stamp that will silently swallow the first real
stale name written with the same text, so the audit fails on it and forces a human to
re-justify or delete it.
"""

from __future__ import annotations

import ast
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

# scripts/ has no __init__.py — add it to sys.path for import (matches test_lint_skuel.py
# and test_stale_names_suppression.py).
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "health"))

import stale_names as sn  # type: ignore[import-not-found]

# A tracked rename, as in test_stale_names.py.
TRACKED = "KuType"

DOC = "docs/record.md"
ALLOWED_LINE = f"The record names `{TRACKED}`, the name it retired."


def _scan_target_strs() -> set[str]:
    """ROOT-relative forward-slash paths the scanner actually looks at."""
    return {str(p.relative_to(sn.ROOT)) for p in sn.get_scan_targets()}


def _raw_counts(path: Path) -> Counter[tuple[str, str]]:
    """How many times the scanner raw-matches each (line text, identifier) in ``path``.

    Kept as counts, not a set: a line can name one identifier more than once (two
    inline-code spans), several lines can share one text, and the count over all of them
    is exactly what the allowlist must pin.
    """
    texts = sn._line_texts(path)
    return Counter(
        (texts[lineno - 1], old) for lineno, old, _replacement, _kind in sn.scan_file(path)
    )


def _dead_allow_entries() -> list[str]:
    """Every ALLOWED_OCCURRENCES entry whose count does not match reality, with why.

    An entry is dead / mis-scoped when:
      * the file is not a live scan target (moved, or itself excluded/skipped), so the
        allow can never fire; or
      * the audited count does not equal the raw hit count on the lines with that text —
        the line was edited, the entry was mis-typed, or the number of mentions changed.
        Under AND over both count: allowing 2 where 1 exists is a standing over-grant that
        will swallow the next hit; allowing 1 where 2 exist leaves one reported (good) but
        means the entry is not describing reality (fix the count).
    """
    targets = _scan_target_strs()
    dead: list[str] = []
    for rel_path, lines in sn.ALLOWED_OCCURRENCES.items():
        if rel_path not in targets:
            dead.append(f"{rel_path}: not a live scan target — allow can never fire")
            continue
        raw = _raw_counts(sn.ROOT / rel_path)
        dead.extend(
            f"{rel_path}: {identifier!r} allows {allow.hits} but raw-matches "
            f"{raw[(text, identifier)]} on the lines reading {text!r} — the line was "
            "edited (re-key it) or the count is wrong"
            for text, identifiers in lines.items()
            for identifier, allow in identifiers.items()
            if raw[(text, identifier)] != allow.hits
        )
    return dead


# ── ALLOWED_OCCURRENCES: real-data audit ─────────────────────────────────────


def test_allowed_files_are_live_scan_targets() -> None:
    """An allow keyed on a file the scanner never reads suppresses nothing.

    Covers the moved-file case (the file was renamed) and the double-exempt case (the
    file is already in SKIP_FILES, so the per-occurrence entry is redundant).
    """
    targets = _scan_target_strs()
    stray = [rel for rel in sn.ALLOWED_OCCURRENCES if rel not in targets]
    assert stray == [], (
        f"ALLOWED_OCCURRENCES keys are not live scan targets: {stray}. Either the file "
        "moved (fix the key) or it is already covered by SKIP_FILES (drop the redundant "
        "per-occurrence entry)."
    )


def test_every_allowed_entry_anchors_a_real_hit() -> None:
    """Positive control, per (file, line text, identifier) — no dead anchors (SKUEL026)."""
    dead = _dead_allow_entries()
    assert dead == [], (
        "ALLOWED_OCCURRENCES has entries that hide nothing — a rubber stamp that will "
        f"swallow the first real stale name written with the same text: {dead}. The "
        "allowed line was likely edited (re-key it: `--verbose` prints the entry for the "
        "reported hit) or the entry is mistyped; fix or delete it."
    )


def test_every_allowed_entry_carries_a_rationale() -> None:
    """Each exemption sits under a stated justification — no blank grants."""
    blank = [
        f"{rel_path}: {text!r} {identifier}"
        for rel_path, lines in sn.ALLOWED_OCCURRENCES.items()
        for text, identifiers in lines.items()
        for identifier, allow in identifiers.items()
        if not allow.why.strip()
    ]
    assert blank == [], f"ALLOWED_OCCURRENCES entries with an empty rationale: {blank}"


def test_every_allowed_count_is_at_least_one() -> None:
    """A grant that covers zero hits is meaningless — count must be a positive integer."""
    bad = [
        f"{rel_path}: {text!r} {identifier} hits={allow.hits}"
        for rel_path, lines in sn.ALLOWED_OCCURRENCES.items()
        for text, identifiers in lines.items()
        for identifier, allow in identifiers.items()
        if allow.hits < 1
    ]
    assert bad == [], f"ALLOWED_OCCURRENCES entries with a non-positive count: {bad}"


def test_allow_count_defaults_to_one() -> None:
    """The common single-mention case needs no explicit count."""
    assert sn.Allow("why").hits == 1
    assert sn.Allow("why", hits=2).hits == 2


# ── The key's guarantees, through the scan's own entry points over a doc tree ──

_VERBOSE_HIT = re.compile(r"^\s+\[(?:renamed|deleted)\] (.+?):(\d+)  (.+)$")


@pytest.fixture
def doc_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scratch ROOT whose ``docs/`` is the scanner's only target, with an empty allowlist."""
    (tmp_path / "docs").mkdir()
    monkeypatch.setattr(sn, "ROOT", tmp_path)
    monkeypatch.setattr(sn, "SCAN_DIRS", [tmp_path / "docs"])
    monkeypatch.setattr(sn, "SKIP_FILES", set())
    monkeypatch.setattr(sn, "ALLOWED_OCCURRENCES", {})
    monkeypatch.setattr(sys, "argv", ["stale_names.py", "--verbose"])
    return tmp_path


def _write(root: Path, *lines: str) -> None:
    (root / DOC).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _allow(monkeypatch: pytest.MonkeyPatch, lines: dict[str, dict[str, sn.Allow]]) -> None:
    monkeypatch.setattr(sn, "ALLOWED_OCCURRENCES", {DOC: lines})


def _reported(capsys: pytest.CaptureFixture[str]) -> tuple[int, Counter[tuple[str, int, str]]]:
    """Run the scanner's ``main()`` and read back its exit code and every hit it reports."""
    capsys.readouterr()
    code = sn.main()
    hits: Counter[tuple[str, int, str]] = Counter()
    for line in capsys.readouterr().out.splitlines():
        if match := _VERBOSE_HIT.match(line):
            hits[(match.group(1), int(match.group(2)), match.group(3))] += 1
    return code, hits


def test_the_doc_tree_hit_is_real(doc_tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Control for the tests below that write ``ALLOWED_LINE``: unallowed, it is reported."""
    assert TRACKED in sn.RENAMED
    _write(doc_tree, "# Record", "", ALLOWED_LINE, "")
    assert _reported(capsys) == (1, Counter({(DOC, 3, TRACKED): 1}))


def test_inserting_or_deleting_a_line_elsewhere_changes_no_verdict(
    doc_tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Point 1: the entry follows its line wherever the line moves."""
    _allow(monkeypatch, {ALLOWED_LINE: {TRACKED: sn.Allow("why")}})

    _write(doc_tree, "# Record", "", ALLOWED_LINE, "")
    assert _reported(capsys) == (0, Counter())
    assert _dead_allow_entries() == []

    _write(doc_tree, "# Record", "A note added above.", "", "", ALLOWED_LINE, "")
    assert _reported(capsys) == (0, Counter())
    assert _dead_allow_entries() == []
    # Control: it is the entry that holds the moved line, not an absence of the hit.
    _allow(monkeypatch, {})
    assert _reported(capsys) == (1, Counter({(DOC, 5, TRACKED): 1}))
    _allow(monkeypatch, {ALLOWED_LINE: {TRACKED: sn.Allow("why")}})

    _write(doc_tree, "# Record", ALLOWED_LINE)
    assert _reported(capsys) == (0, Counter())
    assert _dead_allow_entries() == []

    # The line indented under a list item is the same line.
    _write(doc_tree, "# Record", "- item", "", f"  {ALLOWED_LINE}  ")
    assert _reported(capsys) == (0, Counter())
    assert _dead_allow_entries() == []


def test_a_new_mention_on_another_line_is_reported(
    doc_tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Point 2: an allowed identifier is allowed on its line, not anywhere in the doc."""
    _allow(monkeypatch, {ALLOWED_LINE: {TRACKED: sn.Allow("why")}})
    _write(doc_tree, "# Record", "", ALLOWED_LINE, "")
    assert _reported(capsys) == (0, Counter())

    _write(doc_tree, "# Record", "", ALLOWED_LINE, "", f"Use `{TRACKED}` here.")
    assert _reported(capsys) == (1, Counter({(DOC, 5, TRACKED): 1}))


def test_a_third_identical_line_is_reported(
    doc_tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Point 2 for identical lines: two identical lines are two mentions, and so is a third."""
    _allow(monkeypatch, {ALLOWED_LINE: {TRACKED: sn.Allow("why", hits=2)}})
    _write(doc_tree, ALLOWED_LINE, "", ALLOWED_LINE)
    assert _reported(capsys) == (0, Counter())
    assert _dead_allow_entries() == []

    _write(doc_tree, ALLOWED_LINE, "", ALLOWED_LINE, "", ALLOWED_LINE)
    code, reported = _reported(capsys)
    assert (code, sum(reported.values())) == (1, 1)
    assert any("allows 2 but raw-matches 3" in problem for problem in _dead_allow_entries())


def test_an_extra_hit_on_an_allowed_line_is_reported(
    doc_tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Point 3: a second mention added to the allowed line, or gained by it, is reported."""
    _allow(monkeypatch, {ALLOWED_LINE: {TRACKED: sn.Allow("why")}})
    _write(doc_tree, "# Record", ALLOWED_LINE)
    assert _reported(capsys) == (0, Counter())

    # A second span written into the line: the line is no longer the one allowed.
    _write(doc_tree, "# Record", f"{ALLOWED_LINE} So does `{TRACKED}`.")
    assert _reported(capsys) == (1, Counter({(DOC, 2, TRACKED): 2}))

    # The same text, moved into a fence, where its bare mention is code too.
    prose = f"`{TRACKED}` and {TRACKED}"
    _allow(monkeypatch, {prose: {TRACKED: sn.Allow("why")}})
    _write(doc_tree, "# Record", prose)
    assert _reported(capsys) == (0, Counter())

    _write(doc_tree, "# Record", "```text", prose, "```")
    assert _reported(capsys) == (1, Counter({(DOC, 3, TRACKED): 1}))


def test_an_entry_that_matches_nothing_is_a_finding(
    doc_tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Point 4: an entry no hit fills fails the audit — and the edited line is reported."""
    _write(doc_tree, "# Record", ALLOWED_LINE)
    _allow(monkeypatch, {ALLOWED_LINE: {TRACKED: sn.Allow("why")}})
    assert _dead_allow_entries() == []

    # A typo fixed on the allowed line orphans its entry, and the hit is reported.
    _write(doc_tree, "# Record", ALLOWED_LINE.replace("record", "Record"))
    assert any(repr(ALLOWED_LINE) in problem for problem in _dead_allow_entries())
    assert _reported(capsys) == (1, Counter({(DOC, 2, TRACKED): 1}))

    _write(doc_tree, "# Record", ALLOWED_LINE)
    # The line, but not that identifier on it.
    _allow(monkeypatch, {ALLOWED_LINE: {"KuStatus": sn.Allow("why")}})
    assert any("'KuStatus' allows 1 but raw-matches 0" in p for p in _dead_allow_entries())
    # Over-count: a standing over-grant.
    _allow(monkeypatch, {ALLOWED_LINE: {TRACKED: sn.Allow("why", hits=2)}})
    assert any("allows 2 but raw-matches 1" in p for p in _dead_allow_entries())
    # A doc that is not a scan target.
    monkeypatch.setattr(
        sn, "ALLOWED_OCCURRENCES", {"docs/gone.md": {ALLOWED_LINE: {TRACKED: sn.Allow("x")}}}
    )
    assert any("docs/gone.md" in problem for problem in _dead_allow_entries())


def _printed_entries(capsys: pytest.CaptureFixture[str]) -> tuple[list[str], dict[str, dict]]:
    """Run ``main()``; return the ``allow as:`` rows it prints, and them read as a table."""
    capsys.readouterr()
    assert sn.main() == 1
    rows = [
        row.strip().removeprefix("allow as: ")
        for row in capsys.readouterr().out.splitlines()
        if "allow as: " in row
    ]
    counts = re.sub(r"Allow\(\.\.\.(?:, hits=(\d+))?\)", lambda m: m.group(1) or "1", "".join(rows))
    table = ast.literal_eval("{" + counts + "}")
    return rows, {
        text: {k: sn.Allow("why", hits=n) for k, n in ids.items()} for text, ids in table.items()
    }


def test_verbose_prints_the_entry_for_a_reported_hit(
    doc_tree: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--verbose`` prints, per line text, the entry that allows every hit reported on it.

    Pasted as printed, the entries leave nothing reported: one entry per text however many
    identifiers it names, each counting its hits on every line with that text.
    """
    quoted = f'  A "quoted" \\ line with `{TRACKED}`  '
    twice = f"`{TRACKED}`, `{TRACKED}` and `KuStatus`"
    _write(doc_tree, "# Record", quoted, twice, "", twice)
    rows, table = _printed_entries(capsys)
    assert rows == [
        f"{quoted.strip()!r}: {{{TRACKED!r}: Allow(...)}},",
        f"{twice!r}: {{'KuStatus': Allow(..., hits=2), {TRACKED!r}: Allow(..., hits=4)}},",
    ]
    _allow(monkeypatch, table)
    assert _reported(capsys) == (0, Counter())

    # A further identical line: the printed entry counts the grant already there.
    _write(doc_tree, "# Record", quoted, twice, "", twice, twice)
    rows, table = _printed_entries(capsys)
    assert rows == [
        f"{twice!r}: {{'KuStatus': Allow(..., hits=3), {TRACKED!r}: Allow(..., hits=6)}},"
    ]
    _allow(monkeypatch, {**sn.ALLOWED_OCCURRENCES[DOC], **table})
    assert _reported(capsys) == (0, Counter())


_GRANTED_PLUS_NEW = f"`{TRACKED}` and `KuStatus`"
_GAINS_A_HIT = f"`{TRACKED}` and {TRACKED}"


@pytest.mark.parametrize(
    ("lines", "granted"),
    [
        pytest.param(
            ["# Record", _GRANTED_PLUS_NEW],
            {_GRANTED_PLUS_NEW: {TRACKED: sn.Allow("why")}},
            id="a-granted-identifier-and-a-new-one-on-one-text",
        ),
        pytest.param(
            ["# Record", "```text", _GAINS_A_HIT, "```"],
            {_GAINS_A_HIT: {TRACKED: sn.Allow("why")}},
            id="an-extra-hit-of-a-granted-identifier",
        ),
        pytest.param(
            ["# Record", ALLOWED_LINE, "", ALLOWED_LINE],
            {},
            id="the-same-text-on-two-lines",
        ),
    ],
)
def test_pasting_the_printed_entry_leaves_nothing_reported(
    doc_tree: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    lines: list[str],
    granted: dict[str, dict[str, sn.Allow]],
) -> None:
    """The paste-back loop HEALTH_CHECKS describes: paste what is printed in place of the
    text's present entry, scan again — nothing reported, and the audit green."""
    _write(doc_tree, *lines)
    _allow(monkeypatch, granted)
    _rows, table = _printed_entries(capsys)  # control: something is reported first
    _allow(monkeypatch, {**granted, **table})
    assert _reported(capsys) == (0, Counter())
    assert _dead_allow_entries() == []
