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
READS_THE_TIER = "test_this_run_is_on_the_tier_it_asked_for"


def test_this_run_is_on_the_tier_it_asked_for(pytestconfig: pytest.Config) -> None:
    """True of any run, this one included; the inner runs read what it prints."""
    tier = IntelligenceTier.from_env()
    print(f"the run's tier: {tier}")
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
    # The outer run's own pytest variables (its worker id, PYTEST_ADDOPTS) are not the inner run's.
    environment = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    node = f"{Path(__file__).relative_to(APP_ROOT)}::{READS_THE_TIER}"

    run = subprocess.run(
        [sys.executable, "-m", "pytest", node, "-rP", "-p", "no:cacheprovider", *asks, *workers],
        cwd=APP_ROOT,
        env={**environment, "INTELLIGENCE_TIER": ambient},
        capture_output=True,
        text=True,
    )

    assert run.returncode == pytest.ExitCode.OK, run.stdout + run.stderr
    assert f"the run's tier: {tier}" in run.stdout.splitlines()
