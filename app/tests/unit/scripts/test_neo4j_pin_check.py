"""
The server pin's freshness check (``scripts/neo4j_pin_check.py``): every verdict,
the grace's boundary, what the read keeps and how far it looks — Docker Hub
injected, so no test touches the network.
"""

from __future__ import annotations

import io
import urllib.error
import urllib.request
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import pytest

from scripts import neo4j_pin_check as check
from scripts.neo4j_pin_check import (
    GRACE,
    HubUnreachableError,
    Outcome,
    PublishedTag,
    read_published_tags,
    verdict,
)

NOW = datetime(2031, 6, 15, 12, 0, tzinfo=UTC)


def tag(name: str, days_ago: float) -> PublishedTag:
    return PublishedTag(name, NOW - timedelta(days=days_ago))


def hub_entry(name: str, pushed: datetime) -> dict[str, object]:
    return {"name": name, "tag_last_pushed": pushed.isoformat().replace("+00:00", "Z")}


class FakeHub:
    """Docker Hub's tag listing, paged: one list of pages per ``name=YYYY.`` query."""

    def __init__(self, pages_by_year: Mapping[int, list[list[dict[str, object]]]]) -> None:
        self.pages_by_year = pages_by_year
        self.asked: list[str] = []

    def __call__(self, url: str) -> Mapping[str, object]:
        self.asked.append(url)
        year = int(url.split("name=")[1].split(".")[0])
        page = int(url.split("page=")[1]) if "&page=" in url else 1
        pages = self.pages_by_year.get(year, [[]])
        following = f"{check.HUB_TAGS}?name={year}.&page_size=100&page={page + 1}"
        return {
            "results": pages[page - 1],
            "next": following if page < len(pages) else None,
        }


# --- the verdict ---------------------------------------------------------------------------


def test_no_newer_tag_passes_and_names_the_pin() -> None:
    result = verdict("2031.05.1", [tag("2031.04.0", 60), tag("2031.05.1", 20)], NOW)
    assert result.outcome is Outcome.PASS
    assert "`2031.05.1` is the newest" in result.message


def test_a_newer_tag_inside_the_grace_passes_and_says_its_age() -> None:
    result = verdict("2031.05.1", [tag("2031.05.1", 30), tag("2031.06.0", 3)], NOW)
    assert result.outcome is Outcome.PASS
    assert "`2031.06.0` (3 days old)" in result.message
    assert "inside the 14-day grace" in result.message


def test_the_grace_ends_after_fourteen_days_not_on_the_fourteenth() -> None:
    at_the_edge = verdict("2031.05.1", [tag("2031.05.1", 30), tag("2031.06.0", 14)], NOW)
    assert at_the_edge.outcome is Outcome.PASS
    past_it = [tag("2031.05.1", 30), PublishedTag("2031.06.0", NOW - GRACE - timedelta(seconds=1))]
    assert verdict("2031.05.1", past_it, NOW).outcome is Outcome.FAIL


def test_a_lapse_is_dated_from_the_first_newer_tag_and_names_the_newest() -> None:
    published = [tag("2031.01.1", 120), tag("2031.02.1", 90), tag("2031.06.0", 2)]
    result = verdict("2031.01.1", published, NOW)
    assert result.outcome is Outcome.FAIL
    assert "newest published `2031.06.0` (2 days old)" in result.message
    assert "since `2031.02.1` (90 days ago)" in result.message
    assert result.failed


def test_a_floating_tag_is_never_a_candidate() -> None:
    result = verdict(
        "2031.05.1", [tag("2031.05.1", 30), tag("2031.06", 40), tag("latest", 40)], NOW
    )
    assert result.outcome is Outcome.PASS


def test_a_pin_newer_than_every_published_tag_fails() -> None:
    result = verdict("2031.07.0", [tag("2031.05.1", 30), tag("2031.06.0", 3)], NOW)
    assert result.outcome is Outcome.FAIL
    assert "lists no `2031.07.0` tag" in result.message
    assert "`2031.06.0`" in result.message


def test_an_answer_with_no_exact_tag_fails_as_a_broken_read() -> None:
    result = verdict("2031.05.1", [tag("2031.05", 3)], NOW)
    assert result.outcome is Outcome.FAIL
    assert "no exact calendar tag" in result.message
    assert verdict("2031.05.1", [], NOW).outcome is Outcome.FAIL


def test_a_patch_ten_sorts_after_a_patch_nine() -> None:
    result = verdict("2031.05.9", [tag("2031.05.9", 30), tag("2031.05.10", 20)], NOW)
    assert result.outcome is Outcome.FAIL
    assert "`2031.05.10`" in result.message


# --- the read --------------------------------------------------------------------------------


def test_the_read_follows_every_page() -> None:
    hub = FakeHub(
        {
            2031: [
                [hub_entry("2031.06.0", NOW - timedelta(days=3))],
                [hub_entry("2031.05.1", NOW - timedelta(days=30))],
                [hub_entry("2031.04.0", NOW - timedelta(days=60))],
            ]
        }
    )
    tags = read_published_tags("2031.05.1", NOW, hub)
    assert [t.name for t in tags] == ["2031.04.0", "2031.05.1", "2031.06.0"]
    assert sum("name=2031." in url for url in hub.asked) == 3


def test_the_read_keeps_exact_tags_only() -> None:
    pushed = NOW - timedelta(days=3)
    hub = FakeHub(
        {
            2031: [
                [
                    hub_entry("2031.06.0", pushed),
                    hub_entry("2031.06", pushed),
                    hub_entry("2031.06.0-ubi10", pushed),
                    hub_entry("2031.06.0-enterprise", pushed),
                    {"name": "2031.05.1"},  # no push instant: not a tag the check can date
                    {"name": "2031.05.0", "tag_last_pushed": "not a time"},
                ]
            ]
        }
    )
    assert [t.name for t in read_published_tags("2031.05.1", NOW, hub)] == ["2031.06.0"]


def test_the_read_sees_the_year_after_the_pins() -> None:
    january = datetime(2032, 1, 20, tzinfo=UTC)
    hub = FakeHub(
        {
            2031: [[hub_entry("2031.12.1", january - timedelta(days=30))]],
            2032: [[hub_entry("2032.01.0", january - timedelta(days=16))]],
        }
    )
    tags = read_published_tags("2031.12.1", january, hub)
    assert [t.name for t in tags] == ["2031.12.1", "2032.01.0"]
    result = verdict("2031.12.1", tags, january)
    assert result.outcome is Outcome.FAIL
    assert "`2032.01.0`" in result.message


def test_the_read_asks_from_the_pins_year_to_the_year_after_nows() -> None:
    hub = FakeHub({})
    read_published_tags("2030.11.0", NOW, hub)
    assert [url.split("name=")[1].split("&")[0] for url in hub.asked] == [
        "2030.",
        "2031.",
        "2032.",
    ]


def test_a_runaway_listing_is_not_read_forever() -> None:
    def endless(url: str) -> Mapping[str, object]:
        return {"results": [], "next": url + "x"}

    with pytest.raises(HubUnreachableError, match="more than"):
        read_published_tags("2031.05.1", NOW, endless)


# --- Docker Hub's answers, urllib replaced ---------------------------------------------------


def test_a_status_other_than_200_is_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(request: urllib.request.Request, timeout: float) -> object:
        raise urllib.error.HTTPError(request.full_url, 503, "Service Unavailable", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    with pytest.raises(HubUnreachableError, match="HTTP 503"):
        check.get_page(check.HUB_TAGS)


def test_a_refused_connection_is_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(request: urllib.request.Request, timeout: float) -> object:
        raise urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    with pytest.raises(HubUnreachableError, match="Connection refused"):
        check.get_page(check.HUB_TAGS)


def test_an_answer_that_is_not_json_reads_as_an_empty_page(monkeypatch: pytest.MonkeyPatch) -> None:
    class Answer(io.BytesIO):
        status = 200

    def answer(request: urllib.request.Request, timeout: float) -> Answer:
        assert request.get_header("User-agent") == check.USER_AGENT
        return Answer(b"<html>maintenance</html>")

    monkeypatch.setattr(urllib.request, "urlopen", answer)
    assert check.get_page(check.HUB_TAGS) == {}


# --- what the command prints and returns -----------------------------------------------------


def _published(*entries: tuple[str, float]) -> FakeHub:
    return FakeHub(
        {2031: [[hub_entry(name, NOW - timedelta(days=days)) for name, days in entries]]}
    )


def test_main_passes_on_a_fresh_pin(capsys: pytest.CaptureFixture[str]) -> None:
    hub = _published(("2031.05.1", 30))
    assert check.main(["--pin", "2031.05.1"], fetch=hub, now=NOW) == 0
    assert capsys.readouterr().out.startswith("Neo4j server pin: pass — ")


def test_main_fails_on_a_lapsed_pin(capsys: pytest.CaptureFixture[str]) -> None:
    hub = _published(("2031.03.0", 100), ("2031.04.0", 60), ("2031.06.0", 2))
    assert check.main(["--pin", "2031.03.0"], fetch=hub, now=NOW) == 1
    assert capsys.readouterr().out.startswith("Neo4j server pin: FAIL — ")


def test_main_passes_when_the_hub_does_not_answer(capsys: pytest.CaptureFixture[str]) -> None:
    def unreachable(url: str) -> Mapping[str, object]:
        raise HubUnreachableError("timed out")

    assert check.main(["--pin", "2031.05.1"], fetch=unreachable, now=NOW) == 0
    out = capsys.readouterr().out
    assert out.startswith("Neo4j server pin: could not measure — ")
    assert "timed out" in out


def test_main_reads_the_compose_pin_by_default(capsys: pytest.CaptureFixture[str]) -> None:
    pin = check.server_version(check.neo4j_image_from_compose())
    hub = FakeHub({int(pin[:4]): [[hub_entry(pin, NOW - timedelta(days=1))]]})
    assert check.main([], fetch=hub, now=NOW) == 0
    assert f"`{pin}`" in capsys.readouterr().out
