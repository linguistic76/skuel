"""
The ``skuel_app`` fixture boots the app against a testcontainer of its own.

``bootstrap_skuel()`` takes its Neo4j target from the process environment, and
``tests/conftest.py`` fills that environment from the developer's ``.env`` —
whose ``NEO4J_URI`` is the production AuraDB instance. An app that booted
against it would look, from a test's side, exactly like one that didn't;
only the server's own report tells the two apart.

These tests are that report, kept permanent: the app's driver must reach a
container (the calendar-pinned kernel, never an ``-aura`` one), and it must be
the app fixture's OWN container — a version match alone would also pass
against a self-hosted sandbox on the pinned image.

The app's analytics service has one file writer, staged with no caller, which
writes under its ``report_dir``, by default ``data/reports`` in the working tree.
The last test holds the fixture to a directory outside it, so a test that calls
the writer leaves the tree as it was.

The app is at the CORE tier, where it holds no provider client, unless the run
says ``--live-ai`` (``tests/conftest.py``); one test reads the tier back from the
composed app. A ``--live-ai`` run without ``OPENAI_API_KEY``
(``EnvironmentValidator.REQUIRED_VARS``) skips this file: FULL does not boot.
"""

from pathlib import Path

import pytest

from adapters.inbound.fasthtml_types import FastHTMLApp
from adapters.persistence.neo4j.graph_driver import open_async_driver
from core.config.intelligence_tier import IntelligenceTier
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration._neo4j_pin import NEO4J_SERVER_VERSION, running_kernel_version

pytestmark = NEEDS_THE_APP

_MARKER_UID = "skuel.app-fixture-probe"


@pytest.mark.asyncio
async def test_app_driver_reaches_the_pinned_testcontainer_kernel(skuel_app: FastHTMLApp) -> None:
    """The bootstrapped app's own driver reports the calendar-pinned kernel."""
    version = await running_kernel_version(skuel_app.state.services.neo4j_driver)

    assert version == NEO4J_SERVER_VERSION, (
        f"skuel_app bootstrapped against a Neo4j kernel reporting {version!r}, not the "
        f"pinned testcontainer ({NEO4J_SERVER_VERSION!r}). An '-aura' suffix means the "
        "app read .env's NEO4J_URI — the production graph. The fixture repoints "
        "NEO4J_URI at the container BEFORE settings are built; check that ordering."
    )


@pytest.mark.asyncio
async def test_app_driver_reaches_the_app_fixtures_own_container(
    skuel_app: FastHTMLApp, skuel_app_container
) -> None:
    """A node written straight into the app's container is visible through the app's driver.

    Positive control for the kernel check: same version proves the same
    *release*, this proves the same *database* — the one ``skuel_app_container``
    started, not the shared ``neo4j_container`` and not a sandbox.
    """
    app_driver = skuel_app.state.services.neo4j_driver
    direct = open_async_driver(skuel_app_container.get_connection_url(), auth=None)
    try:
        async with direct.session() as session:
            await session.run("MERGE (:FixtureProbe {uid: $uid})", uid=_MARKER_UID)
        try:
            async with app_driver.session() as session:
                result = await session.run(
                    "MATCH (p:FixtureProbe {uid: $uid}) RETURN count(p) AS n", uid=_MARKER_UID
                )
                record = await result.single()
            assert record is not None and record["n"] == 1, (
                "skuel_app's driver cannot see a node just written into skuel_app_container — "
                "the app bootstrapped against a different graph."
            )
        finally:
            async with direct.session() as session:
                await session.run("MATCH (p:FixtureProbe {uid: $uid}) DELETE p", uid=_MARKER_UID)
    finally:
        await direct.close()


def test_the_app_is_on_the_tier_the_run_asked_for(
    skuel_app: FastHTMLApp, pytestconfig: pytest.Config
) -> None:
    """CORE, or FULL when the command line says ``--live-ai``: the composed app's own answer."""
    asked = IntelligenceTier.FULL if pytestconfig.getoption("--live-ai") else IntelligenceTier.CORE

    assert skuel_app.state.services.intelligence_tier is asked


def test_the_app_s_report_files_are_saved_outside_the_working_tree(skuel_app: FastHTMLApp) -> None:
    """A report a test hands to the writer is saved under the run's temp directory."""
    report_dir = skuel_app.state.services.analytics.report_dir.resolve()

    assert not report_dir.is_relative_to(Path(__file__).resolve().parents[2]), report_dir
