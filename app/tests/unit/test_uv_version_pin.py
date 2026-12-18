"""One uv version, named in every place that installs uv (ADR-067 § 2).

A ``setup-uv`` step with no ``version:`` installs the newest uv on every run, and
an image tag of ``latest`` does the same on every build: CI then runs a uv
released the day before, and the image is built by another one. Every such place
names one exact release and they all name the same one. Renovate moves them as
one PR (``renovate.json``, the ``uv`` group), so a place this test does not hold
would be left behind by it.
"""

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
GITHUB_DIR = REPO_ROOT / ".github"
DOCKERFILES = (REPO_ROOT / "app" / "Dockerfile", REPO_ROOT / "app" / "Dockerfile.production")

EXACT_RELEASE = re.compile(r"\d+\.\d+\.\d+")
UV_IMAGE = re.compile(r"ghcr\.io/astral-sh/uv(?::(?P<tag>[^\s/]+))?(?=[\s/]|$)")


def _setup_uv_steps(node: object) -> list[dict[str, object]]:
    """Every mapping that uses the setup-uv action, wherever it sits in the file."""
    if isinstance(node, dict):
        found = [node] if str(node.get("uses", "")).startswith("astral-sh/setup-uv@") else []
        return found + [step for value in node.values() for step in _setup_uv_steps(value)]
    if isinstance(node, list):
        return [step for value in node for step in _setup_uv_steps(value)]
    return []


def _workflow_versions() -> dict[str, object]:
    """``file#n`` → the ``version:`` each setup-uv step passes (``None`` when absent)."""
    versions: dict[str, object] = {}
    for path in sorted([*GITHUB_DIR.rglob("*.yml"), *GITHUB_DIR.rglob("*.yaml")]):
        steps = _setup_uv_steps(yaml.safe_load(path.read_text(encoding="utf-8")))
        for n, step in enumerate(steps, start=1):
            inputs = step.get("with")
            version = inputs.get("version") if isinstance(inputs, dict) else None
            versions[f"{path.relative_to(REPO_ROOT)}#{n}"] = version
    return versions


def _dockerfile_versions() -> dict[str, object]:
    """``file:line`` → the tag of each uv image reference (``None`` when untagged)."""
    versions: dict[str, object] = {}
    for path in DOCKERFILES:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if line.lstrip().startswith("#"):
                continue
            for match in UV_IMAGE.finditer(line):
                versions[f"{path.relative_to(REPO_ROOT)}:{number}"] = match.group("tag")
    return versions


def test_ci_runs_this_guard_when_a_dockerfile_changes() -> None:
    """The unit job runs on the `py` path filter; the Dockerfiles are not Python."""
    ci = yaml.safe_load((GITHUB_DIR / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    filters = [
        yaml.safe_load(step["with"]["filters"])
        for job in ci["jobs"].values()
        for step in job.get("steps", [])
        if str(step.get("uses", "")).startswith("dorny/paths-filter@")
    ]
    assert len(filters) == 1
    missing = {str(path.relative_to(REPO_ROOT)) for path in DOCKERFILES} - set(filters[0]["py"])
    assert not missing, (
        f"ci.yml's `py` filter does not list {sorted(missing)}: a PR that changes only "
        "that file's uv tag would skip the unit job, and this guard with it."
    )


def test_the_scan_finds_the_places() -> None:
    """A wrong path would make the agreement below hold over nothing."""
    assert len(_workflow_versions()) >= 12
    assert len(_dockerfile_versions()) == len(DOCKERFILES)


def test_every_place_names_an_exact_uv_release() -> None:
    places = {**_workflow_versions(), **_dockerfile_versions()}
    floating = {
        place: version
        for place, version in places.items()
        if not (isinstance(version, str) and EXACT_RELEASE.fullmatch(version))
    }
    assert not floating, (
        f"uv is installed without an exact version here: {floating}. Name the release "
        "the other places name (ADR-067 § 2): `version:` on a setup-uv step, the image "
        "tag in a Dockerfile."
    )


def test_every_place_names_the_same_uv_release() -> None:
    places = {**_workflow_versions(), **_dockerfile_versions()}
    assert len(set(places.values())) == 1, (
        f"uv is named at more than one version: {places}. CI, both images and the "
        "laptop that wrote the lock run one uv (ADR-067 § 2)."
    )
