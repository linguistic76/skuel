#!/usr/bin/env python3
"""
Has a newer Neo4j monthly been published than the server pin names?
=====================================================================

The server pin (``infrastructure/docker-compose.yml``, read by
``scripts/neo4j_pin.py``) tracks the newest monthly with a published image
(ADR-067 § 3a). This check reads the exact calendar tags Docker Hub lists for
``library/neo4j`` and gives one verdict:

- **pass** — no exact tag is newer than the pin; prints the pin.
- **pass** — a newer tag exists, but every newer tag was published ``GRACE`` ago
  or less; prints the newest and its age.
- **FAIL** — a newer tag was published more than ``GRACE`` ago: bump the pin.
- **could not measure** (pass) — Docker Hub did not answer (a network error, a
  timeout, a status other than 200); prints the reason.
- **FAIL** — Docker Hub answered, but the answer holds no exact calendar tag, or
  not the pin's own: the read is broken, and a check that reads nothing must not
  read as a pass.

The read asks for the tags of every year from the pin's to the one after now's
(``name=YYYY.``), every page, and keeps exact tags only (``^\\d{4}\\.\\d{2}\\.\\d+$``):
a floating ``2026.10`` or a suffixed ``2026.10.2-ubi10`` is never a candidate.

Docker Hub reports when a tag was last pushed, not when it was first: a tag
rebuilt after its release reads younger than it is, so the check can fail late,
never early.

It is a ``./dev quality`` check and local only (``DELIBERATELY_LOCAL_ONLY`` in
``tests/unit/scripts/test_quality_ci_parity.py``): a lapse is a fact about the
date, not about a pull request's diff. ``./dev deps`` prints the same line.

Usage:
    uv run python scripts/neo4j_pin_check.py
    uv run python scripts/neo4j_pin_check.py --pin 2026.07.1      # judge another pin
    uv run python scripts/neo4j_pin_check.py --hub http://127.0.0.1:9/tags  # an unreachable hub

See: /docs/decisions/ADR-067-dependency-upgrade-policy.md § 3a
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from scripts.neo4j_pin import neo4j_image_from_compose, server_version

#: How long a newer published monthly may wait for the bump before the check fails.
GRACE = timedelta(days=14)

HUB_TAGS = "https://hub.docker.com/v2/repositories/library/neo4j/tags"

#: A generic client name: nothing in the request says which repository asks.
USER_AGENT = "image-tag-check/1.0"

TIMEOUT_SECONDS = 10.0

#: More pages than any one year of tags fills; past it the answer is not a tag listing.
MAX_PAGES_PER_YEAR = 20

EXACT_CALENDAR_TAG = re.compile(r"^\d{4}\.\d{2}\.\d+$")

#: One page of Docker Hub's answer, as JSON.
Page = Mapping[str, object]
GetPage = Callable[[str], Page]


class Outcome(StrEnum):
    """What the check says."""

    PASS = "pass"
    FAIL = "FAIL"
    UNMEASURED = "could not measure"


@dataclass(frozen=True)
class PublishedTag:
    """An exact calendar tag and when Docker Hub says it was last pushed."""

    name: str
    pushed_at: datetime


@dataclass(frozen=True)
class Verdict:
    outcome: Outcome
    message: str

    @property
    def failed(self) -> bool:
        return self.outcome is Outcome.FAIL

    def line(self) -> str:
        return f"Neo4j server pin: {self.outcome.value} — {self.message}"


class HubUnreachableError(Exception):
    """Docker Hub did not answer with a page: a network error, a timeout, a status other than 200."""


def calendar_key(tag: str) -> tuple[int, int, int]:
    """``YYYY.MM.N`` as numbers, so a ``.10`` patch sorts after a ``.9`` one."""
    year, month, patch = tag.split(".")
    return int(year), int(month), int(patch)


def _age(delta: timedelta) -> str:
    if delta < timedelta(days=1):
        return f"{int(delta.total_seconds() // 3600)} hours"
    return f"{delta.days} days"


def verdict(
    pin: str, published: Sequence[PublishedTag], now: datetime, grace: timedelta = GRACE
) -> Verdict:
    """The check's verdict on ``pin`` (``YYYY.MM.N``) against the published tags, at ``now``.

    A lapse is dated from the first newer tag to be published: once one exists the pin
    is behind, whichever newer tag came later.
    """
    exact = [tag for tag in published if EXACT_CALENDAR_TAG.match(tag.name)]
    if not exact:
        return Verdict(
            Outcome.FAIL,
            "Docker Hub answered with no exact calendar tag: the read is broken, not the pin",
        )
    newest_published = max(exact, key=lambda tag: calendar_key(tag.name))
    if pin not in {tag.name for tag in exact}:
        return Verdict(
            Outcome.FAIL,
            f"Docker Hub lists no `{pin}` tag (its newest exact tag is "
            f"`{newest_published.name}`): the pin names no published image, or the read is broken",
        )
    newer = [tag for tag in exact if calendar_key(tag.name) > calendar_key(pin)]
    if not newer:
        return Verdict(Outcome.PASS, f"`{pin}` is the newest published monthly")
    newest = max(newer, key=lambda tag: calendar_key(tag.name))
    first = min(newer, key=lambda tag: tag.pushed_at)
    behind = now - first.pushed_at
    if behind > grace:
        return Verdict(
            Outcome.FAIL,
            f"pin `{pin}`, newest published `{newest.name}` ({_age(now - newest.pushed_at)} old); "
            f"a newer tag than the pin has been published since `{first.name}` "
            f"({_age(behind)} ago), past the {grace.days}-day grace: bump the pin "
            "(ADR-067 § 3a)",
        )
    return Verdict(
        Outcome.PASS,
        f"pin `{pin}`, newest published `{newest.name}` ({_age(now - newest.pushed_at)} old), "
        f"inside the {grace.days}-day grace",
    )


def _parse_pushed(value: str) -> datetime | None:
    """Docker Hub's ``tag_last_pushed`` as an aware instant; None for a value that is not one."""
    try:
        pushed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return pushed if pushed.tzinfo is not None else None


def read_published_tags(
    pin: str, now: datetime, get_page: GetPage, hub: str = HUB_TAGS
) -> list[PublishedTag]:
    """Every exact calendar tag Docker Hub lists, from the pin's year to the year after now's.

    Raises ``HubUnreachableError`` when a page does not come back, or a year runs past
    ``MAX_PAGES_PER_YEAR`` pages.
    """
    first_year = int(pin.split(".")[0])
    last_year = max(first_year, now.year) + 1
    found: dict[str, PublishedTag] = {}
    for year in range(first_year, last_year + 1):
        url: str | None = f"{hub}?name={year}.&page_size=100"
        pages = 0
        while url:
            pages += 1
            if pages > MAX_PAGES_PER_YEAR:
                raise HubUnreachableError(f"more than {MAX_PAGES_PER_YEAR} pages for {year}")
            page = get_page(url)
            results = page.get("results")
            for result in results if isinstance(results, list) else []:
                if not isinstance(result, Mapping):
                    continue
                name, pushed = result.get("name"), result.get("tag_last_pushed")
                if not (isinstance(name, str) and EXACT_CALENDAR_TAG.match(name)):
                    continue
                pushed_at = _parse_pushed(pushed) if isinstance(pushed, str) else None
                if pushed_at is not None:
                    found[name] = PublishedTag(name, pushed_at)
            following = page.get("next")
            url = following if isinstance(following, str) and following else None
    return sorted(found.values(), key=lambda tag: calendar_key(tag.name))


def get_page(url: str) -> Page:
    """One page of Docker Hub's tag listing.

    An answer that is not a JSON object reads as an empty page: Docker Hub answered,
    and what it said holds no tag.
    """
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            if response.status != 200:
                raise HubUnreachableError(f"HTTP {response.status}")
            body = response.read()
    except urllib.error.HTTPError as error:
        raise HubUnreachableError(f"HTTP {error.code}") from error
    except OSError as error:  # URLError (refused, DNS) and a timeout are OSErrors too
        raise HubUnreachableError(str(getattr(error, "reason", error))) from error
    try:
        page = json.loads(body)
    except ValueError:
        return {}
    return page if isinstance(page, dict) else {}


def main(
    argv: Sequence[str] | None = None,
    *,
    fetch: GetPage = get_page,
    now: datetime | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        description="Has a newer Neo4j monthly been published than the server pin names?"
    )
    parser.add_argument("--pin", help="judge this YYYY.MM.N instead of the compose pin")
    parser.add_argument("--hub", default=HUB_TAGS, help="the tag listing to read")
    args = parser.parse_args(argv)
    if args.pin is not None:
        pin = args.pin
    else:
        try:
            pin = server_version(neo4j_image_from_compose())
        except RuntimeError as error:
            print(Verdict(Outcome.FAIL, str(error)).line())
            return 1
    at = now or datetime.now(UTC)
    try:
        published = read_published_tags(pin, at, fetch, args.hub)
    except HubUnreachableError as error:
        print(
            Verdict(Outcome.UNMEASURED, f"pin `{pin}`; Docker Hub did not answer ({error})").line()
        )
        return 0
    result = verdict(pin, published, at)
    print(result.line())
    return 1 if result.failed else 0


if __name__ == "__main__":
    sys.exit(main())
