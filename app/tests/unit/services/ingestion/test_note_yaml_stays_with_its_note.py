"""What is wrong with one note's YAML is that note's refusal, at each reader of a file.

``load_note_yaml`` answers a value or a ``yaml.YAMLError``; these hold the readers over it
to that: the two file parsers and the batch's parse stage report the file at the
``parsing`` stage with its line and reason, and the ``je_pro`` consent gate, which runs
over every file of a scan before any per-file catch, never raises.

A consented ``je_pro`` note holding a value nobody can read is left to the parse stage:
that stage meets the same value in the same text and refuses the file, so it is never
stored, and a note already stored is not taken for one whose consent is withdrawn. A
withdrawal beside such a value is a withdrawal. Where the text says nothing of the consent,
the gate refuses the file itself.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from core.models.type_hints import UserUID
from core.services.ingestion.batch import parse_file_sync
from core.services.ingestion.config import (
    _JE_PRO_GATE_READ_CHARS,
    build_sync_allowlist,
    collect_files_detailed,
    is_ingestible_path,
    je_pro_skip_reason,
)
from core.services.ingestion.parser import parse_markdown, parse_yaml
from core.utils.result_simplified import ErrorCategory

CONSENTED = "type: user_entry\npipeline: knowledge\ntitle: Odd\n"
UNREADABLE = [
    pytest.param("2026-02-30", "'2026-02-30' cannot be read as a date or time", id="date"),
    pytest.param("!!bool maybe", "'maybe' cannot be read as true or false", id="bool"),
    pytest.param("!!timestamp nope", "'nope' cannot be read as a date or time", id="timestamp"),
    pytest.param("!!int ''", "'' cannot be read as a whole number", id="int"),
    pytest.param("1" + ":00" * 200 + ".5", "cannot be read as a number", id="float"),
    pytest.param('"half \\uD83D"', "holds half of a character", id="half-a-character"),
]
SUFFIXES = [".md", ".yaml"]


def _write(path: Path, fields: str, body: str = "Body.\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(fields if path.suffix == ".yaml" else f"---\n{fields}---\n{body}")
    return path


@pytest.mark.parametrize("suffix", SUFFIXES)
@pytest.mark.parametrize(("value", "says"), UNREADABLE)
def test_the_parse_stage_names_the_line_and_the_value(
    tmp_path: Path, value: str, says: str, suffix: str
) -> None:
    path = _write(tmp_path / f"odd{suffix}", f"{CONSENTED}written: {value}\n")
    line = 5 if suffix == ".md" else 4

    parsed = parse_markdown(path) if suffix == ".md" else parse_yaml(path)
    refused = parsed.expect_error()
    _, _, reported = parse_file_sync(path, UserUID("user_0123456789abcdef"))

    assert refused.category is ErrorCategory.VALIDATION
    assert f"at line {line}" in refused.display_message
    assert says in refused.display_message
    assert reported is not None
    assert (reported["stage"], reported["error"]) == ("parsing", refused.display_message)
    assert "file extension" not in reported["suggestion"]


@pytest.mark.parametrize("suffix", SUFFIXES)
def test_the_parse_stage_reports_nesting_too_deep_to_read(tmp_path: Path, suffix: str) -> None:
    deep = "[" * 3000 + "]" * 3000
    path = _write(tmp_path / f"odd{suffix}", f"{CONSENTED}written: {deep}\n")

    _, _, reported = parse_file_sync(path, UserUID("user_0123456789abcdef"))

    assert reported is not None
    assert reported["stage"] == "parsing"
    assert "nests too deeply" in reported["error"]


@pytest.mark.parametrize("suffix", SUFFIXES)
@pytest.mark.parametrize(("value", "says"), UNREADABLE)
def test_the_consent_gate_leaves_a_value_nobody_can_read_to_the_parse(
    tmp_path: Path, value: str, says: str, suffix: str
) -> None:
    """Collected, and refused by the parse with its reason: reported once, stored never."""
    healthy = _write(tmp_path / "knowledge" / "healthy.md", CONSENTED)
    odd = _write(tmp_path / "je_pro" / f"odd{suffix}", f"{CONSENTED}written: {value}\n")

    collected, skips = collect_files_detailed(tmp_path, "*", build_sync_allowlist(tmp_path))
    _, stored, reported = parse_file_sync(odd, UserUID("user_0123456789abcdef"))

    assert sorted(collected) == sorted([healthy, odd])
    assert skips.warnings == ()
    assert stored is None
    assert reported is not None
    assert says in reported["error"]


@pytest.mark.parametrize("suffix", SUFFIXES)
@pytest.mark.parametrize(
    ("consent", "says"),
    [
        pytest.param("title: Odd\n", "no explicit 'pipeline:'", id="never-given"),
        pytest.param("pipeline:\n", "no explicit 'pipeline:'", id="emptied"),
        pytest.param("pipeline: ~\n", "no explicit 'pipeline:'", id="null"),
        pytest.param("pipeline: ''\n", "no explicit 'pipeline:'", id="blank"),
        pytest.param("- pipeline: knowledge\n", "'key: value' fields", id="a-list"),
        pytest.param(f"{CONSENTED}je_use: exemplar\n", "never ingested", id="exemplar"),
        pytest.param(f"{CONSENTED}je_use: Exemplar\n", "never ingested", id="exemplar-cased"),
        pytest.param(f"{CONSENTED}je_use: 2026-02-30\n", "unrecognized 'je_use:", id="garbled"),
        pytest.param(f'{CONSENTED}je_use: "\\uD800"\n', "unrecognized 'je_use:", id="no-text"),
        pytest.param(f"{CONSENTED}je_use: [exemplar]\n", "unrecognized 'je_use:", id="listed"),
        pytest.param(f"{CONSENTED}<<: {{je_use: exemplar}}\n", "never ingested", id="merged"),
        pytest.param(f"{CONSENTED}pipeline: ~\n", "no explicit 'pipeline:'", id="emptied-later"),
    ],
)
@pytest.mark.parametrize(("value", "_says"), UNREADABLE)
def test_a_withdrawal_beside_a_value_nobody_can_read_is_a_withdrawal(
    tmp_path: Path, value: str, _says: str, consent: str, says: str, suffix: str
) -> None:
    line = f"- written: {value}\n" if consent.startswith("-") else f"written: {value}\n"
    odd = _write(tmp_path / "je_pro" / f"odd{suffix}", consent + line)

    reason = je_pro_skip_reason(odd)

    assert reason is not None
    assert says in reason
    assert reason.encode()
    assert not is_ingestible_path(odd, build_sync_allowlist(tmp_path))


@pytest.mark.parametrize("suffix", SUFFIXES)
@pytest.mark.parametrize(
    ("fields", "says"),
    [
        pytest.param(f"{CONSENTED}written: [1\n", "syntax error at line", id="a-broken-line"),
        pytest.param(
            f"{CONSENTED}written: {'[' * 3000}{']' * 3000}\n", "nests too deeply", id="too-deep"
        ),
        pytest.param("- a\n- b\n", "'key: value' fields", id="a-list"),
        pytest.param(
            f"{CONSENTED}written: *Loud*\n", "put quotes around a text", id="a-text-led-by-a-star"
        ),
        pytest.param(f'{CONSENTED}written: "\\UFFFFFFFF"\n', "cannot be read", id="no-character"),
        pytest.param(f"{CONSENTED}a: &a [*a]\n", "write the value out", id="elsewhere"),
        pytest.param(f"{CONSENTED}written: {{{{date}}}}\n", "unhashable key", id="a-template"),
    ],
)
def test_the_consent_gate_skips_any_other_note_it_cannot_read(
    tmp_path: Path, fields: str, says: str, suffix: str
) -> None:
    odd = _write(tmp_path / "je_pro" / f"odd{suffix}", fields)

    collected, skips = collect_files_detailed(tmp_path, "*", build_sync_allowlist(tmp_path))

    assert collected == []
    assert len(skips.warnings) == 1
    assert says in skips.warnings[0]
    assert "consent cannot be read" in skips.warnings[0]
    assert not is_ingestible_path(odd, build_sync_allowlist(tmp_path))


def test_the_consent_gate_admits_no_note_on_a_value_its_window_cut_short(tmp_path: Path) -> None:
    """``0x_1`` cut after ``0x_`` is unreadable to the gate and a number to the parse, which
    would store a note that never consented."""
    head = "title: No consent\nnotes: "
    tail = "\nwritten: 0x_"
    fields = head + "x" * (_JE_PRO_GATE_READ_CHARS - len(head) - len(tail)) + tail
    path = _write(tmp_path / "je_pro" / "long.yaml", f"{fields}1\n")

    assert parse_yaml(path).value["written"] == 1
    reason = je_pro_skip_reason(path)
    assert reason is not None
    assert "consent cannot be read" in reason


def _filling_the_window(opening: str, closing: str) -> str:
    """A consented block with an unreadable value, as long as the gate's window."""
    head = f"{opening}{CONSENTED}written: 2026-02-30\nnotes: "
    return head + "x" * (_JE_PRO_GATE_READ_CHARS - len(head) - len(closing)) + closing


@pytest.mark.parametrize(
    ("name", "opening", "closing", "after"),
    [
        # A fence to the gate, a line of the frontmatter to the parse.
        pytest.param(
            "cut.md", "---\n", "\n---", "-\nje_use: exemplar\n---\nBody.\n", id="inside-a-line"
        ),
        pytest.param("cut.yaml", "", "\n", "je_use: exemplar\n", id="at-a-line-s-end"),
    ],
)
def test_the_consent_gate_admits_no_note_whose_window_ends_before_the_withdrawal(
    tmp_path: Path, name: str, opening: str, closing: str, after: str
) -> None:
    path = tmp_path / "je_pro" / name
    path.parent.mkdir()
    path.write_text(_filling_the_window(opening, closing) + after)

    assert je_pro_skip_reason(path) is not None


@pytest.mark.parametrize(
    ("name", "opening", "closing", "after"),
    [
        pytest.param("full.md", "---\n", "\n---\n", "", id="md"),
        pytest.param("full.md", "---\n", "\n---\n", "Body.\n", id="md-with-a-body"),
        pytest.param("full.yaml", "", "\n", "", id="yaml"),
    ],
)
def test_a_block_that_fills_the_window_is_read_whole(
    tmp_path: Path, name: str, opening: str, closing: str, after: str
) -> None:
    path = tmp_path / "je_pro" / name
    path.parent.mkdir()
    path.write_text(_filling_the_window(opening, closing) + after)

    assert je_pro_skip_reason(path) is None


def test_a_long_body_does_not_change_the_verdict_on_an_unreadable_value(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "je_pro" / "long.md",
        f"{CONSENTED}written: 2026-02-30\n",
        body="y" * (_JE_PRO_GATE_READ_CHARS + 1024),
    )

    assert je_pro_skip_reason(path) is None
    assert parse_markdown(path).is_error


@pytest.mark.parametrize("suffix", SUFFIXES)
def test_a_note_of_values_written_elsewhere_is_refused(tmp_path: Path, suffix: str) -> None:
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x]"]
    lines += [f"a{n}: &a{n} [{', '.join([f'*a{n - 1}'] * 8)}]" for n in range(1, 10)]
    path = _write(
        tmp_path / "je_pro" / f"odd{suffix}",
        "\n".join([CONSENTED + lines[0], *lines[1:], "last: *a9"]) + "\n",
    )
    script = (
        "import resource, sys\n"
        "from pathlib import Path\n"
        "from core.services.ingestion.config import je_pro_skip_reason\n"
        "from core.services.ingestion.detector import read_document\n"
        "used = int(Path('/proc/self/statm').read_text().split()[0]) * resource.getpagesize()\n"
        "resource.setrlimit(resource.RLIMIT_AS, (used + 2**28, used + 2**28))\n"
        "path = Path(sys.argv[1])\n"
        "print(je_pro_skip_reason(path), read_document(path))\n"
    )

    ran = subprocess.run(
        [sys.executable, "-c", script, str(path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        cwd=Path(__file__).parents[4],
    )

    assert ran.returncode == 0, ran.stderr[-300:]
    assert "write the value out where it is used" in ran.stdout
    assert ran.stdout.strip().endswith(" None")
