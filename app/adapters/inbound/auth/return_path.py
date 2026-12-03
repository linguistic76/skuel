"""
Where a sign-in returns its reader
==================================

A signed-out page navigation is sent to the sign-in page with the address it asked for
(``sign_in_address``: ``/login?next=<the address>``, minted by
``adapters/inbound/status_pages.py``). The sign-in page carries ``next`` in a hidden field and
a successful sign-in returns there.

``next`` arrives from the address bar and from a posted form, so a stranger can write it. One
judge, ``local_return_path``, decides it at both doors — the sign-in page and the sign-in
POST — on the value exactly as it arrived (never trimmed first), and admits only a path on this
site. A value it refuses is dropped: the sign-in lands where it lands without one.

See: /docs/patterns/AUTH_PATTERNS.md § Where a sign-in returns its reader
"""

from urllib.parse import quote, urlsplit

#: The sign-in page every signed-out page navigation is sent to.
SIGN_IN_PATH = "/login"

#: The longest return address honoured; a longer one is refused, not cut.
RETURN_PATH_MAX = 2048

#: The sign-in and sign-up doors themselves: returning to one would only show it again.
_SIGN_IN_DOORS = frozenset({"/login", "/login/submit", "/logout", "/register", "/register/submit"})


def local_return_path(candidate: object) -> str | None:
    """``candidate`` when it is a path on this site, else None.

    A path on this site is a string of at most ``RETURN_PATH_MAX`` characters that starts with
    one ``/`` not followed by another ``/`` or a ``\\`` (``//host`` and ``/\\host`` are other
    sites to a browser), holds no backslash, no whitespace and no unprintable character (a
    browser drops a tab or a newline from a URL, so ``/<tab>/host`` would become ``//host``),
    and parses with no scheme and no host. The sign-in and sign-up doors are refused. A query
    and a fragment are kept: they stay on this site.
    """
    if not isinstance(candidate, str) or not candidate or len(candidate) > RETURN_PATH_MAX:
        return None
    if not candidate.startswith("/") or candidate.startswith(("//", "/\\")):
        return None
    if "\\" in candidate or any(ch.isspace() or not ch.isprintable() for ch in candidate):
        return None
    parts = urlsplit(candidate)
    if parts.scheme or parts.netloc:
        return None
    if (parts.path.rstrip("/") or "/") in _SIGN_IN_DOORS:
        return None
    return candidate


def sign_in_address(return_to: str) -> str:
    """The sign-in page's address that returns its reader to ``return_to`` once signed in."""
    return f"{SIGN_IN_PATH}?next={quote(return_to, safe='')}"


__all__ = ["RETURN_PATH_MAX", "SIGN_IN_PATH", "local_return_path", "sign_in_address"]
