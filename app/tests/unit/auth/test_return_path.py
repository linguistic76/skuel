"""The one judge of where a sign-in returns its reader: a path on this site, or nowhere.

``local_return_path`` reads ``next`` exactly as it arrived, at the sign-in page and at the
sign-in POST. Each refused shape below is one a browser would follow off this site (or back to
a sign-in door); each accepted one stays here.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest

from adapters.inbound.auth import RETURN_PATH_MAX, local_return_path, sign_in_address

ACCEPTED = [
    "/tasks",
    "/",
    "/revised-exercises/detail?uid=ex.week-one-a",
    "/search?entity_type=revised_exercise&query=kestrel",
    "/tasks#notes",
    # A percent-encoded slash pair is a path here: the browser asks this site for it.
    "/%2F%2Fevil.example",
    # A second `next` inside `next` is that page's own query: the sign-in never follows it.
    "/tasks?next=//evil.example",
    "/tâches",
    "/" + "a" * (RETURN_PATH_MAX - 1),
]

REFUSED = [
    "https://evil.example/x",
    "//evil.example/x",
    "/\\evil.example/x",
    "\\\\evil.example",
    "/\t/evil.example",
    "/\n/evil.example",
    "/\r/evil.example",
    "javascript:alert(1)",
    "http:/evil.example",
    # The raw value with no leading slash (decoded once it would be `//evil.example`).
    "%2F%2Fevil.example",
    " /tasks",
    "/tasks ",
    "/ta sks",
    "tasks",
    "/tasks‮",
    "/login",
    "/login/",
    "/login?next=/tasks",
    "/login/submit",
    "/logout",
    "/register",
    "/register/submit",
    "/" + "a" * RETURN_PATH_MAX,
    "",
]


@pytest.mark.parametrize("value", ACCEPTED)
def test_a_path_on_this_site_is_returned_to(value: str) -> None:
    assert local_return_path(value) == value


@pytest.mark.parametrize("value", REFUSED)
def test_anything_else_is_refused(value: str) -> None:
    assert local_return_path(value) is None


@pytest.mark.parametrize("value", [None, 42, b"/tasks", ["/tasks"], object()])
def test_a_value_that_is_not_text_is_refused(value: object) -> None:
    """A posted form can hand back a file or nothing at all."""
    assert local_return_path(value) is None


def test_the_cap_is_inclusive() -> None:
    at_cap = "/" + "a" * (RETURN_PATH_MAX - 1)
    assert len(at_cap) == RETURN_PATH_MAX
    assert local_return_path(at_cap) == at_cap
    assert local_return_path(at_cap + "a") is None


@pytest.mark.parametrize(
    "return_to",
    ["/tasks", "/revised-exercises/detail?uid=ex.a&x=1", "/tasks%20done", "/search?query=a+b#top"],
)
def test_the_sign_in_address_carries_its_return_address_back_unchanged(return_to: str) -> None:
    address = sign_in_address(return_to)
    parts = urlsplit(address)
    assert parts.path == "/login"
    assert parse_qs(parts.query)["next"] == [return_to]
    assert local_return_path(parse_qs(parts.query)["next"][0]) == return_to
