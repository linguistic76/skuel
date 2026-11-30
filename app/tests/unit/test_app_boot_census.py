"""No test module decides on its own whether the app can boot on this run's tier.

A test that boots the app carries ``NEEDS_THE_APP`` or ``NEEDS_LIVE_AI``
(``tests/integration/_app_boot.py``): its hook reads the credential store once a session,
after collection, and ends the run when the store cannot be read. A module that computes the
condition itself reads the store when it is imported, through ``get_credential``, which answers
a keychain read that raised with the same ``None`` as a key never stored: that module skips
while the run passes. This census reads the source of every module under ``tests/`` and fails
on one that spells the condition in any of these shapes:

- an expression joining a tier read and a credential read with ``and`` / ``or`` — inside a
  ``pytestmark`` list, a single ``pytestmark``, a named marker, or an ``if`` in a function body;
- the same through names bound to either read (``_tier = IntelligenceTier.from_env()``,
  ``_has_key = bool(get_credential(...))``, then ``not _has_key or not _tier.ai_enabled``);
- an ``if`` that tests one read and holds the other in its body.

A tier read is ``.ai_enabled``, ``IntelligenceTier.from_env()``, or the environment's
``INTELLIGENCE_TIER``; a credential read is ``get_credential(...)``, the reader
``key_configured(...)``, or the environment's value of a catalog credential
(``CREDENTIAL_CATALOG``). Nothing here reads the store.
"""

import ast
from pathlib import Path

from core.config.credential_store import CREDENTIAL_CATALOG

TESTS = Path(__file__).resolve().parents[1]
APP_ROOT = TESTS.parent

# The one module that decides, for every test that carries one of its marks.
DECIDES = "tests/integration/_app_boot.py"

_ENV_READERS = {"getenv", "get"}


def _env_name(node: ast.AST) -> str | None:
    """The name an ``os.getenv("X")`` / ``os.environ.get("X")`` / ``os.environ["X"]`` reads."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        target = node.func
        from_env = target.attr == "getenv" or (
            target.attr in _ENV_READERS
            and isinstance(target.value, ast.Attribute)
            and target.value.attr == "environ"
        )
        if from_env and node.args and isinstance(node.args[0], ast.Constant):
            value = node.args[0].value
            return value if isinstance(value, str) else None
    if (
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "environ"
        and isinstance(node.slice, ast.Constant)
        and isinstance(node.slice.value, str)
    ):
        return node.slice.value
    return None


def _called(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _is_tier_read(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute) and node.attr == "ai_enabled":
        return True
    if _called(node) == "from_env" and isinstance(node, ast.Call):
        func = node.func
        return isinstance(func, ast.Attribute) and (
            isinstance(func.value, ast.Name) and func.value.id == "IntelligenceTier"
        )
    return _env_name(node) == "INTELLIGENCE_TIER"


def _is_key_read(node: ast.AST) -> bool:
    return _called(node) in {"get_credential", "key_configured"} or (
        _env_name(node) in CREDENTIAL_CATALOG
    )


class _Reads:
    """Which names in a module hold a tier read or a credential read (bound anywhere in it)."""

    def __init__(self, tree: ast.Module) -> None:
        self.tier: set[str] = set()
        self.key: set[str] = set()
        bindings = [
            (target.id, node.value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
            if isinstance(target, ast.Name)
        ]
        changed = True
        while changed:
            changed = False
            for name, value in bindings:
                if name not in self.tier and self.reads_tier(value):
                    self.tier.add(name)
                    changed = True
                if name not in self.key and self.reads_key(value):
                    self.key.add(name)
                    changed = True

    def reads_tier(self, node: ast.AST) -> bool:
        return any(
            _is_tier_read(n) or (isinstance(n, ast.Name) and n.id in self.tier)
            for n in ast.walk(node)
        )

    def reads_key(self, node: ast.AST) -> bool:
        return any(
            _is_key_read(n) or (isinstance(n, ast.Name) and n.id in self.key)
            for n in ast.walk(node)
        )


def spellings(source: str) -> list[int]:
    """The lines of ``source`` that spell the condition, in any shape the module docstring names."""
    tree = ast.parse(source)
    reads = _Reads(tree)
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.BoolOp) and reads.reads_tier(node) and reads.reads_key(node):
            lines.add(node.lineno)
        if isinstance(node, (ast.If, ast.While)):
            held: list[ast.AST] = [*node.body, *node.orelse]
        elif isinstance(node, ast.IfExp):
            held = [node.body, node.orelse]
        else:
            continue
        tier_held = any(reads.reads_tier(branch) for branch in held)
        key_held = any(reads.reads_key(branch) for branch in held)
        if (reads.reads_tier(node.test) and key_held) or (reads.reads_key(node.test) and tier_held):
            lines.add(node.lineno)
    return sorted(lines)


def modules(root: Path) -> list[Path]:
    """Every module the census reads under ``root``."""
    return sorted(root.rglob("*.py"))


def scan(root: Path) -> dict[str, list[int]]:
    """Every module under ``root`` that spells the condition, with the lines."""
    found: dict[str, list[int]] = {}
    for path in modules(root):
        lines = spellings(path.read_text())
        if lines:
            found[str(path.relative_to(APP_ROOT))] = lines
    return found


def test_no_module_spells_the_condition_itself() -> None:
    found = scan(TESTS)
    found.pop(DECIDES, None)
    assert not found, (
        "these modules decide for themselves whether the app can boot; mark the tests "
        "NEEDS_THE_APP or NEEDS_LIVE_AI (tests/integration/_app_boot.py) instead: "
        + ", ".join(f"{path}:{lines}" for path, lines in found.items())
    )


def test_the_module_that_decides_is_the_one_the_census_lets_through() -> None:
    """Its exemption is live: the census does see the module that decides."""
    assert spellings((APP_ROOT / DECIDES).read_text())


def test_the_census_walks_every_test_directory() -> None:
    """A scan that skipped a directory would pass over everything in it."""
    walked = {str(p.relative_to(APP_ROOT)) for p in modules(TESTS)}
    for module in (
        "tests/integration/routes/test_ku_apply_fragment.py",
        "tests/integration/migrations/test_task_contributes_to_goal_migration.py",
        "tests/integration/test_askesis_rag_wiring.py",
        "tests/unit/config/test_credential_store.py",
    ):
        assert module in walked


SHAPES = {
    "pytestmark_list": """
pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    pytest.mark.skipif(
        IntelligenceTier.from_env().ai_enabled and not get_credential("OPENAI_API_KEY"),
        reason="r",
    ),
]
""",
    "pytestmark_single": """
pytestmark = pytest.mark.skipif(
    IntelligenceTier.from_env().ai_enabled and not get_credential("OPENAI_API_KEY"), reason="r"
)
""",
    "named_marker": """
NEEDS = pytest.mark.skipif(
    IntelligenceTier.from_env().ai_enabled and not get_credential("OPENAI_API_KEY"), reason="r"
)
""",
    "function_body_if": """
async def app_client(skuel_app):
    if IntelligenceTier.from_env().ai_enabled and not get_credential("OPENAI_API_KEY"):
        pytest.skip("r")
""",
    "inverse_inline": """
pytestmark = pytest.mark.skipif(
    not get_credential("OPENAI_API_KEY") or not IntelligenceTier.from_env().ai_enabled, reason="r"
)
""",
    "inverse_through_names": """
_has_openai_key = bool(get_credential("OPENAI_API_KEY"))
_tier = IntelligenceTier.from_env()
_skip = pytest.mark.skipif(not _has_openai_key or not _tier.ai_enabled, reason="r")
""",
    "nested_if": """
def test_x():
    if IntelligenceTier.from_env().ai_enabled:
        if not get_credential("OPENAI_API_KEY"):
            pytest.skip("r")
""",
    "environment": """
pytestmark = pytest.mark.skipif(
    os.getenv("INTELLIGENCE_TIER") == "full" and not os.environ.get("OPENAI_API_KEY"), reason="r"
)
""",
    "the_reader_called_inline": """
pytestmark = pytest.mark.skipif(
    IntelligenceTier.from_env().ai_enabled and not key_configured(), reason="r"
)
""",
}


def test_every_shape_of_the_condition_is_found() -> None:
    missed = [name for name, source in SHAPES.items() if not spellings(source)]
    assert not missed


def test_a_tier_read_or_a_credential_read_alone_is_not_the_condition() -> None:
    """The controls: each read alone, as the unit tier writes them, is let through."""
    alone = [
        "assert services.intelligence_tier.ai_enabled",
        'assert get_credential("OPENAI_API_KEY") == "sk-x"',
        'monkeypatch.setenv("OPENAI_API_KEY", "sk-x")\ntier = IntelligenceTier.from_env()',
        "tier = IntelligenceTier.FULL\nassert tier.ai_enabled",
    ]
    assert [spellings(source) for source in alone] == [[] for _ in alone]
