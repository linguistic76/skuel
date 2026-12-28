"""Whether the app can boot on this run's tier: one read of the credential store, once a session.

A run is at the CORE tier, or at FULL when its command line says ``--live-ai``
(``tests/conftest.py``). A test that takes ``skuel_app`` boots the whole app, and the FULL tier
boots only with ``OPENAI_API_KEY`` (``EnvironmentValidator.REQUIRED_VARS``). A test that boots it
carries ``NEEDS_THE_APP``; a live Askesis test, which needs the FULL tier as well as the key,
carries ``NEEDS_LIVE_AI``. Neither mark reads anything when a module imports it: the
``pytest_collection_modifyitems`` hook below (re-exported by ``tests/integration/conftest.py``)
decides once, after collection, for every selected test that carries one.

- CORE tier: nothing is read. The app boots; ``NEEDS_LIVE_AI`` tests skip.
- FULL tier, the key in the active store or the environment: every marked test runs.
- FULL tier, no key configured, or no keychain on the machine: every marked test skips, with
  the reason its mark names.
- FULL tier, a store that could not be read: the run ends before any test runs, exit 2, naming
  the backend, the key and the error.

A test whose fixtures reach ``skuel_app`` without either mark ends the run the same way, named:
without the mark, a FULL-tier run with no key errors at the app's boot instead of skipping.

The store is read here, not through ``get_credential``: that funnel answers a keychain read that
raised with the same ``None`` as a key never stored, because a keychain read must not crash the
app. ``key_configured`` asks in the funnel's order (the active backend, then the environment
with its placeholder rule) and lets a failed keychain read raise. Two known failures still read as
"not stored" and skip: secretstorage creating an empty default collection when the default alias
is missing, and keyring settling on its no-keychain backend for the whole process when the Secret
Service was unreachable at the process's first keychain call.
"""

import pytest
from keyring.errors import NoKeyringError

from core.config.credential_store import EnvBackend, KeyringBackend, get_active_backend
from core.config.intelligence_tier import IntelligenceTier
from core.errors import ConfigurationError

KEY = "OPENAI_API_KEY"

NEEDS_THE_APP = pytest.mark.needs_the_app
NEEDS_LIVE_AI = pytest.mark.needs_live_ai

APP_CANNOT_BOOT = (
    "--live-ai composes the app at the FULL tier, which cannot bootstrap without OPENAI_API_KEY"
)
NO_LIVE_AI = (
    "Requires --live-ai (paid provider calls: first read TESTING.md, The Test App's Tier) "
    "and OPENAI_API_KEY (env or keychain)"
)

# What each mark skips for when the key is not configured, by mark name.
_REASONS = {NEEDS_THE_APP.name: APP_CANNOT_BOOT, NEEDS_LIVE_AI.name: NO_LIVE_AI}

# The fixture that boots the app; a test whose fixture closure holds it needs a mark.
_THE_APP = "skuel_app"


class CredentialStoreUnreadableError(Exception):
    """The active credential store raised when asked for a key."""


def _unreadable(source: str, key: str, error: Exception) -> CredentialStoreUnreadableError:
    """The refusal for a store that raised: backend, key name and error, never a value."""
    return CredentialStoreUnreadableError(
        f"the credential store could not be read: {source} (SKUEL_CREDENTIAL_BACKEND=keyring) "
        f"raised {type(error).__name__}: {error} reading {key}. The tests that boot the app "
        f"cannot tell whether {key} is configured. Make the keychain readable (unlock it, start "
        f"its daemon), or run with SKUEL_CREDENTIAL_BACKEND=env and the key in the environment, "
        f"or without --live-ai."
    )


def _keychain_holds(key: str) -> bool:
    """Whether the OS keychain holds a value for ``key``; raises when the keychain raised.

    keyring's no-keychain backend raises ``NoKeyringError`` on every read: a machine with no
    keychain stores nothing, so that answers no.
    """
    import keyring

    source = "keyring"
    try:
        store = keyring.get_keyring()
        source = f"{type(store).__module__}.{type(store).__name__}"
        value = store.get_password(KeyringBackend.SERVICE, key)
    except NoKeyringError:
        return False
    except Exception as error:  # safety-net: keychain errors vary widely
        raise _unreadable(source, key, error) from error
    return bool(value)


def key_configured(key: str = KEY) -> bool:
    """Whether ``key`` resolves to a value, as ``get_credential`` resolves it.

    Raises:
        CredentialStoreUnreadableError: the keychain raised, building its backend or reading.
        ConfigurationError: ``SKUEL_CREDENTIAL_BACKEND`` names no backend.
    """
    try:
        backend = get_active_backend()
    except ConfigurationError:
        raise
    except Exception as error:  # safety-net: building it reaches D-Bus
        raise _unreadable("KeyringBackend", key, error) from error
    if isinstance(backend, KeyringBackend):
        if _keychain_holds(key):
            return True
    elif backend.get(key):
        return True
    return bool(EnvBackend().get(key))


def _unmarked_app_tests(items: list[pytest.Item]) -> list[str]:
    """The tests whose fixtures reach the app and that carry neither mark."""
    return [
        item.nodeid
        for item in items
        if isinstance(item, pytest.Function)
        and _THE_APP in item.fixturenames
        and not any(item.get_closest_marker(name) for name in _REASONS)
    ]


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Refuse an unmarked app test; then read the store once and skip what cannot run."""
    unmarked = _unmarked_app_tests(items)
    if unmarked:
        pytest.exit(
            f"{len(unmarked)} test(s) take {_THE_APP} without NEEDS_THE_APP or NEEDS_LIVE_AI "
            f"(tests/integration/_app_boot.py): " + ", ".join(unmarked),
            returncode=pytest.ExitCode.INTERRUPTED,
        )
    marked = {name: [item for item in items if item.get_closest_marker(name)] for name in _REASONS}
    if not any(marked.values()):
        return
    if not IntelligenceTier.from_env().ai_enabled:
        skip_reasons = {NEEDS_LIVE_AI.name: NO_LIVE_AI}
    else:
        try:
            configured = key_configured()
        except (CredentialStoreUnreadableError, ConfigurationError) as error:
            pytest.exit(str(error), returncode=pytest.ExitCode.INTERRUPTED)
        skip_reasons = {} if configured else _REASONS
    for name, reason in skip_reasons.items():
        for item in marked[name]:
            item.add_marker(pytest.mark.skip(reason=reason))
