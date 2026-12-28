"""What the app-boot marks do to a run (``tests/integration/_app_boot.py``).

``NEEDS_THE_APP`` and ``NEEDS_LIVE_AI`` read nothing when imported; the hook reads the
credential store once a session, after collection, and only at the FULL tier. Each case runs an
inner session (``pytester``) under the hook, with the store a fake ``keyring`` module that
counts its reads: the developer's keychain is never reached. The reasons are written out here,
word for word, as the runs print them.

The reader is held to ``get_credential`` over the same fake: they agree on every outcome in
``AGREEMENT`` and differ on one, a keychain read that raises, which the app's funnel answers
like a missing key and the reader refuses.
"""

import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from keyring.errors import NoKeyringError

from core.config.credential_store import KeyringBackend, get_credential
from core.config.environment_validator import EnvironmentValidator
from tests.integration._app_boot import KEY, CredentialStoreUnreadableError, key_configured

pytest_plugins = ["pytester"]

APP_REASON = (
    "--live-ai composes the app at the FULL tier, which cannot bootstrap without OPENAI_API_KEY"
)
LIVE_AI_REASON = (
    "Requires --live-ai (paid provider calls: first read TESTING.md, The Test App's Tier) "
    "and OPENAI_API_KEY (env or keychain)"
)
STORED = "sk-stored-in-the-fake-keychain"
ENV_VALUE = "sk-from-the-environment"
PLACEHOLDER = "sk-your-openai-key"


class DBusUnreachableError(Exception):
    """What a keychain read raises when the session bus cannot be reached."""


class FakeKeychain:
    """Stands in for the ``keyring`` package: one keychain, every read counted.

    ``holds`` is the stored value (``None``: nothing stored); ``fails`` is raised by every read
    instead (``NoKeyringError``: no keychain on the machine).
    """

    def __init__(self) -> None:
        self.holds: str | None = None
        self.fails: Exception | None = None
        self.reads = 0
        self.raised = 0
        self.written: dict[str, str] = {}

    def get_keyring(self) -> FakeKeychain:
        return self

    def get_password(self, service: str, key: str) -> str | None:
        self.reads += 1
        if self.fails is not None:
            self.raised += 1
            raise self.fails
        return self.holds if (service, key) == (KeyringBackend.SERVICE, KEY) else None

    def set_password(self, service: str, key: str, value: str) -> None:
        self.written[key] = value


@pytest.fixture
def keychain(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeKeychain:
    """The fake installed as the ``keyring`` module, selected, with no key in the environment."""
    fake = FakeKeychain()
    monkeypatch.setitem(sys.modules, "keyring", fake)
    monkeypatch.setattr(KeyringBackend, "INDEX_PATH", tmp_path / "keyring-index.json")
    monkeypatch.setenv("SKUEL_CREDENTIAL_BACKEND", "keyring")
    monkeypatch.setenv("INTELLIGENCE_TIER", "full")
    monkeypatch.delenv(KEY, raising=False)
    return fake


# ---------------------------------------------------------------------------
# The inner session
# ---------------------------------------------------------------------------

CONFTEST = """
import pytest

from tests.integration._app_boot import pytest_collection_modifyitems


@pytest.fixture
def skuel_app():
    return object()


@pytest.fixture
def through_the_app(skuel_app):
    return skuel_app
"""

INI = """[pytest]
asyncio_default_fixture_loop_scope = function
filterwarnings =
    ignore:'asyncio.iscoroutinefunction' is deprecated:DeprecationWarning:neo4j
markers =
    needs_the_app: boots the app
    needs_live_ai: needs the FULL tier and the key
"""

APP_MODULE = """
from tests.integration._app_boot import NEEDS_THE_APP

pytestmark = NEEDS_THE_APP


def test_boots(skuel_app):
    pass


def test_boots_through_a_fixture(through_the_app):
    pass
"""

LIVE_AI_MODULE = """
from tests.integration._app_boot import NEEDS_LIVE_AI


@NEEDS_LIVE_AI
def test_asks(skuel_app):
    pass
"""

PLAIN_MODULE = """
def test_needs_nothing():
    pass
"""

UNMARKED_MODULE = """
def test_boots_unmarked(through_the_app):
    pass
"""

MARKED_MODULE = """
from tests.integration._app_boot import NEEDS_THE_APP


@NEEDS_THE_APP
def test_boots_marked(through_the_app):
    pass
"""


@pytest.fixture
def run(pytester: pytest.Pytester) -> Callable[..., pytest.RunResult]:
    """Run an inner session over the named modules (by default one per mark) and a plain one."""
    pytester.makeconftest(CONFTEST)
    pytester.makeini(INI)

    def run_modules(**modules: str) -> pytest.RunResult:
        pytester.makepyfile(**(modules or {"test_app": APP_MODULE, "test_live_ai": LIVE_AI_MODULE}))
        pytester.makepyfile(test_plain=PLAIN_MODULE)
        return pytester.runpytest("-p", "no:cacheprovider", "-rs")

    return run_modules


def _skipped_with(result: pytest.RunResult, reason: str) -> int:
    """How many tests the short summary reports skipped with exactly ``reason``."""
    return sum(
        int(line.split("[", 1)[1].split("]", 1)[0])
        for line in result.outlines
        if line.startswith("SKIPPED [") and line.endswith(f": {reason}")
    )


def test_a_stored_key_runs_every_marked_test(run, keychain: FakeKeychain) -> None:
    keychain.holds = STORED
    result = run()
    result.assert_outcomes(passed=4)
    assert keychain.reads == 1
    assert STORED not in result.stdout.str()


def test_no_key_configured_skips_each_mark_with_its_reason(run, keychain: FakeKeychain) -> None:
    result = run()
    result.assert_outcomes(passed=1, skipped=3)
    assert _skipped_with(result, APP_REASON) == 2
    assert _skipped_with(result, LIVE_AI_REASON) == 1
    assert result.ret == pytest.ExitCode.OK
    assert keychain.reads == 1


def test_no_keychain_on_the_machine_skips_as_no_key_does(run, keychain: FakeKeychain) -> None:
    keychain.fails = NoKeyringError("No recommended backend was available.")
    result = run()
    result.assert_outcomes(passed=1, skipped=3)
    assert _skipped_with(result, APP_REASON) == 2
    assert _skipped_with(result, LIVE_AI_REASON) == 1
    assert (keychain.reads, keychain.raised) == (1, 1)


def test_a_key_only_in_the_environment_runs_every_marked_test(
    run, keychain: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(KEY, ENV_VALUE)
    run().assert_outcomes(passed=4)
    assert keychain.reads == 1


def test_a_store_that_cannot_be_read_ends_the_run(run, keychain: FakeKeychain) -> None:
    keychain.fails = DBusUnreachableError("the session bus cannot be reached")
    result = run()
    assert result.ret == pytest.ExitCode.INTERRUPTED
    out = result.stdout.str()
    assert "no tests ran" in out
    assert "the credential store could not be read" in out
    assert f"{FakeKeychain.__module__}.FakeKeychain (SKUEL_CREDENTIAL_BACKEND=keyring)" in out
    assert (
        "raised DBusUnreachableError: the session bus cannot be reached reading OPENAI_API_KEY"
        in out
    )
    assert "SKUEL_CREDENTIAL_BACKEND=env" in out
    assert "or without --live-ai" in out
    assert (keychain.reads, keychain.raised) == (1, 1)


def test_a_store_that_cannot_be_read_ends_the_run_with_the_key_in_the_environment(
    run, keychain: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``get_credential`` would answer with the environment's value; the run still ends."""
    monkeypatch.setenv(KEY, ENV_VALUE)
    keychain.fails = DBusUnreachableError("the session bus cannot be reached")
    result = run()
    assert result.ret == pytest.ExitCode.INTERRUPTED
    assert ENV_VALUE not in result.stdout.str()


def test_a_backend_selector_that_names_no_backend_ends_the_run(
    run, keychain: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SKUEL_CREDENTIAL_BACKEND", "keychain")
    result = run()
    assert result.ret == pytest.ExitCode.INTERRUPTED
    assert "is not a credential backend" in result.stdout.str()
    assert keychain.reads == 0


def test_the_core_tier_reads_nothing_and_skips_only_the_live_ai_tests(
    run, keychain: FakeKeychain, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INTELLIGENCE_TIER", "core")
    keychain.fails = DBusUnreachableError("never reached at CORE")
    result = run()
    result.assert_outcomes(passed=3, skipped=1)
    assert _skipped_with(result, LIVE_AI_REASON) == 1
    assert keychain.reads == 0


def test_one_read_serves_every_marked_test_in_every_module(run, keychain: FakeKeychain) -> None:
    result = run(
        test_app=APP_MODULE,
        test_app_again=APP_MODULE.replace("def test_", "def test_again_"),
        test_live_ai=LIVE_AI_MODULE,
    )
    result.assert_outcomes(passed=1, skipped=5)
    assert keychain.reads == 1


def test_a_run_with_no_marked_test_reads_nothing(run, keychain: FakeKeychain) -> None:
    keychain.fails = DBusUnreachableError("never reached without a marked test")
    run(test_plain_again=PLAIN_MODULE).assert_outcomes(passed=2)
    assert keychain.reads == 0


def test_a_test_that_reaches_the_app_unmarked_ends_the_run(run, keychain: FakeKeychain) -> None:
    keychain.holds = STORED
    result = run(test_app=APP_MODULE, test_unmarked=UNMARKED_MODULE)
    assert result.ret == pytest.ExitCode.INTERRUPTED
    out = result.stdout.str()
    assert "1 test(s) take skuel_app without NEEDS_THE_APP or NEEDS_LIVE_AI" in out
    assert "test_unmarked.py::test_boots_unmarked" in out
    assert keychain.reads == 0


def test_a_marked_test_that_reaches_the_app_passes_the_guard(run, keychain: FakeKeychain) -> None:
    """The control for the case above: the same fixtures, with the mark."""
    keychain.holds = STORED
    run(test_app=APP_MODULE, test_marked=MARKED_MODULE).assert_outcomes(passed=4)


# ---------------------------------------------------------------------------
# The reader agrees with the app's funnel
# ---------------------------------------------------------------------------

AGREEMENT = [
    # (selector, stored, keychain fails with, environment) -> configured
    pytest.param("keyring", STORED, None, None, True, id="stored"),
    pytest.param("keyring", None, None, None, False, id="nothing-stored"),
    pytest.param("keyring", None, NoKeyringError("none"), None, False, id="no-keychain"),
    pytest.param("keyring", None, None, ENV_VALUE, True, id="environment-only"),
    pytest.param("keyring", None, None, PLACEHOLDER, False, id="environment-placeholder"),
    pytest.param("keyring", None, NoKeyringError("none"), ENV_VALUE, True, id="no-keychain-env"),
    pytest.param("keyring", STORED, None, PLACEHOLDER, True, id="stored-env-placeholder"),
    pytest.param("env", None, None, ENV_VALUE, True, id="env-backend-value"),
    pytest.param("env", None, None, None, False, id="env-backend-nothing"),
    pytest.param("env", None, None, PLACEHOLDER, False, id="env-backend-placeholder"),
]


@pytest.mark.parametrize(("selector", "stored", "fails", "environment", "configured"), AGREEMENT)
def test_the_reader_answers_as_get_credential_does(
    keychain: FakeKeychain,
    monkeypatch: pytest.MonkeyPatch,
    selector: str,
    stored: str | None,
    fails: Exception | None,
    environment: str | None,
    configured: bool,
) -> None:
    monkeypatch.setenv("SKUEL_CREDENTIAL_BACKEND", selector)
    keychain.holds, keychain.fails = stored, fails
    if environment is not None:
        monkeypatch.setenv(KEY, environment)
    assert key_configured() is configured
    assert bool(get_credential(KEY)) is configured


@pytest.mark.parametrize("environment", [None, ENV_VALUE], ids=["no-env", "env-value"])
def test_a_read_that_raises_is_refused_where_get_credential_answers(
    keychain: FakeKeychain, monkeypatch: pytest.MonkeyPatch, environment: str | None
) -> None:
    """The one outcome they differ on: the funnel falls back, the reader refuses."""
    keychain.fails = DBusUnreachableError("the session bus cannot be reached")
    if environment is not None:
        monkeypatch.setenv(KEY, environment)
    with pytest.raises(CredentialStoreUnreadableError, match="could not be read"):
        key_configured()
    assert get_credential(KEY) == environment


def test_the_key_is_the_one_credential_the_full_tier_boots_with() -> None:
    """The marks skip for ``OPENAI_API_KEY`` because the FULL boot requires it alone."""
    assert set(EnvironmentValidator.REQUIRED_VARS) == {KEY}


@pytest.fixture(autouse=True)
def _no_real_keychain(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A test here that does not install the fake still cannot reach the developer's keychain."""
    unreachable = FakeKeychain()
    unreachable.fails = AssertionError("a test here reached a keychain it did not fake")
    monkeypatch.setitem(sys.modules, "keyring", unreachable)
    yield
