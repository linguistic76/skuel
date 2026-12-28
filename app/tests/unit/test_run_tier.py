"""The run's intelligence tier is CORE, and FULL only when its command line says ``--live-ai``.

``tests/conftest.py`` names the tier. The environment cannot ask for FULL: a shell opened under
``app/`` may already export the developer's ``.env``, so a tier found there says nothing about
this run. Each case starts pytest as its own process, under an environment that says the
opposite of what the command line asks, on the one test here that reads the tier back. No
``.env`` is needed, so the cases hold on a CI runner as on a laptop.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from core.config.intelligence_tier import IntelligenceTier

APP_ROOT = Path(__file__).resolve().parents[2]
NODE = f"{Path(__file__).relative_to(APP_ROOT)}::test_this_run_is_on_the_tier_it_asked_for"
QUIET = ("-rP", "-p", "no:cacheprovider")
SAYS = "the run's tier: "


def _python(*arguments: str, ambient: IntelligenceTier) -> subprocess.CompletedProcess[str]:
    # The outer run's own pytest variables (its worker id, PYTEST_ADDOPTS) are not the inner run's.
    environment = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    return subprocess.run(
        [sys.executable, *arguments],
        cwd=APP_ROOT,
        env={**environment, "INTELLIGENCE_TIER": ambient},
        capture_output=True,
        text=True,
    )


def _tiers_read(run: subprocess.CompletedProcess[str]) -> list[str]:
    return [line.removeprefix(SAYS) for line in run.stdout.splitlines() if line.startswith(SAYS)]


def test_this_run_is_on_the_tier_it_asked_for(pytestconfig: pytest.Config) -> None:
    """True of any run, this one included; the inner runs read what it prints."""
    tier = IntelligenceTier.from_env()
    print(f"{SAYS}{tier}")
    asked = IntelligenceTier.FULL if pytestconfig.getoption("--live-ai") else IntelligenceTier.CORE
    assert tier is asked


@pytest.mark.parametrize("workers", [(), ("-n", "1")], ids=["in-process", "in-a-worker"])
@pytest.mark.parametrize(
    ("asks", "ambient", "tier"),
    [
        pytest.param((), IntelligenceTier.FULL, IntelligenceTier.CORE, id="asks-for-nothing"),
        pytest.param(
            ("--live-ai",), IntelligenceTier.CORE, IntelligenceTier.FULL, id="asks-for-live-ai"
        ),
    ],
)
def test_the_command_line_decides_the_tier_and_the_environment_does_not(
    asks: tuple[str, ...],
    ambient: IntelligenceTier,
    tier: IntelligenceTier,
    workers: tuple[str, ...],
) -> None:
    run = _python("-m", "pytest", NODE, *QUIET, *asks, *workers, ambient=ambient)

    assert run.returncode == pytest.ExitCode.OK, run.stdout + run.stderr
    assert _tiers_read(run) == [tier]


def test_a_second_run_in_the_same_process_asks_for_itself() -> None:
    """The second ``pytest.main`` finds the root conftest imported and the first run's tier set."""
    two_runs = (
        "import pytest\n"
        f"asked = pytest.main(['--live-ai', {NODE!r}, *{QUIET!r}])\n"
        f"raise SystemExit(asked or pytest.main([{NODE!r}, *{QUIET!r}]))\n"
    )

    run = _python("-c", two_runs, ambient=IntelligenceTier.CORE)

    assert run.returncode == pytest.ExitCode.OK, run.stdout + run.stderr
    assert _tiers_read(run) == [IntelligenceTier.FULL, IntelligenceTier.CORE]
