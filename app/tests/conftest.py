"""
Shared Test Fixtures for SKUEL
==============================

Root conftest: loads ``.env``, names the run's intelligence tier, and re-exports the
embedding mocks for every test tier.

No app or database fixture lives here. The app fixture (``skuel_app``) is in
``tests/integration/conftest.py``: it bootstraps the whole app, which needs a
graph, and the only graphs a test may touch are integration testcontainers —
never the graph ``.env``'s ``NEO4J_URI`` names, which is the production AuraDB
instance.

``load_dotenv()`` runs here for everything else ``.env`` carries into the
process — the credential-backend selector, vault paths — so an integration test
sees the same non-database configuration the developer runs the app with. It does
not override a variable that is already set. The run names three itself, so they
never differ by machine: ``SKUEL_DEFAULT_USER_UID`` and ``SKUEL_CONTENT_VAULT_OWNER``
(``tests/helpers/ingestion_owner.py``), and ``INTELLIGENCE_TIER``.

The tier is CORE, where the composed app holds no provider client, or FULL when the
command line says ``--live-ai`` (TESTING.md, The Test App's Tier).

The process clock is pinned to UTC before anything else runs, as every entry
point pins it (``core/utils/process_clock.py``): the graph driver factory refuses
an unpinned process. A test of the unpinned behaviour forces a zone for its own
block (``forced_zone``, ``laptop_zone``), which restores the pin when it exits.

``laptop_zone`` is the one clock fixture shared by every tier (opt-in, never
autouse): see its docstring.
"""

from core.utils.process_clock import pin_process_clock_to_utc

pin_process_clock_to_utc()

# Load .env before any other imports (required for integration tests)
from dotenv import load_dotenv  # noqa: E402

load_dotenv()

# The run names its ingestion owner — no account stands in for an unnamed one, and
# a developer's .env would otherwise make the owner differ by machine. Set before
# any fixture builds a config that reads it.
import os  # noqa: E402

from core.config.intelligence_tier import IntelligenceTier  # noqa: E402
from tests.helpers.ingestion_owner import INGESTION_TEST_OWNER  # noqa: E402
from tests.helpers.run_clock import hold_run_clock  # noqa: E402

os.environ["SKUEL_DEFAULT_USER_UID"] = INGESTION_TEST_OWNER
os.environ["SKUEL_CONTENT_VAULT_OWNER"] = INGESTION_TEST_OWNER

# The run names its tier: CORE, or FULL when its command line says --live-ai
# (pytest_configure, below). Assigned, not defaulted: a shell opened under app/
# already exports .env, so a tier found in the environment does not say that this
# run asked for it.
os.environ["INTELLIGENCE_TIER"] = IntelligenceTier.CORE

from collections.abc import Iterator  # noqa: E402

import pytest  # noqa: E402

# ============================================================================
# THE RUN'S TIER
# ============================================================================


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live-ai",
        action="store_true",
        help="compose the test app at the FULL tier, with the machine's provider keys, and run "
        "the live-AI tests: paid provider calls (first read TESTING.md, The Test App's Tier)",
    )


def pytest_configure(config: pytest.Config) -> None:
    """Put the run at the FULL tier when it asked, before any test is collected."""
    if config.getoption("--live-ai"):
        os.environ["INTELLIGENCE_TIER"] = IntelligenceTier.FULL


# ============================================================================
# EMBEDDING & VECTOR SEARCH FIXTURES
# ============================================================================
# Import fixtures from embedding_fixtures module to make them available
# for all tests without explicit imports
from tests.fixtures.embedding_fixtures import (  # noqa: E402
    mock_embedding_vector,
    mock_embeddings_service,
    mock_embeddings_unavailable,
    mock_vector_search_service,
    mock_vector_search_unavailable,
    services_with_embeddings,
)

# ============================================================================
# CLOCK FIXTURES — the laptop's case, and a run that crosses midnight
# ============================================================================


@pytest.fixture
def laptop_zone(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The laptop's case: a user on the app default zone, America/Vancouver.

    ``SKUEL_TIMEZONE`` is removed, so the default is ``DEFAULT_TIMEZONE``; the
    process stays pinned to UTC, as the app's is. A stamp written at a moment on
    the laptop's wall clock is stored as that moment's UTC digits
    (``tests/helpers/laptop_clock.py``). A test whose expectations are a
    Vancouver user's opts in: ``pytestmark = pytest.mark.usefixtures("laptop_zone")``.
    """
    monkeypatch.delenv("SKUEL_TIMEZONE", raising=False)
    yield


@pytest.fixture(scope="module")
def held_run_clock() -> Iterator[None]:
    """A module stays on the run's day across midnight (``tests/helpers/run_clock.py``)."""
    with hold_run_clock():
        yield


# Explicitly expose fixtures for pytest discovery
__all__ = [
    "laptop_zone",
    "mock_embedding_vector",
    "mock_embeddings_service",
    "mock_embeddings_unavailable",
    "mock_vector_search_service",
    "mock_vector_search_unavailable",
    "services_with_embeddings",
]
