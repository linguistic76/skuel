"""The auth forms post what their handlers read.

``login_submit`` / ``register_submit`` (``adapters/inbound/auth_ui.py``) read
fixed form keys; a renamed input in ``ui/auth/components.py`` would reach the
handler as a blank field and fail every submission with "X is required". These
tests pin the form half of that contract against the rendered HTML.
"""

from html.parser import HTMLParser

import pytest
from fasthtml.common import to_xml

from ui.auth.components import AuthComponents


class _FormScan(HTMLParser):
    """Collect each form's action and the names of the fields it submits."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[tuple[str | None, set[str]]] = []
        self.alerts: list[str] = []
        self._in_form = False
        self._in_alert = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag == "form":
            self.forms.append((attr.get("action"), set()))
            self._in_form = True
        elif tag in {"input", "select", "textarea"} and self._in_form and attr.get("name"):
            self.forms[-1][1].add(attr["name"])
        if attr.get("role") == "alert":
            self._in_alert += 1
            self.alerts.append("")
        elif self._in_alert and tag == "div":
            self._in_alert += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._in_form = False
        if self._in_alert and tag == "div":
            self._in_alert -= 1

    def handle_data(self, data: str) -> None:
        if self._in_alert:
            self.alerts[-1] += data


def _scan(component: object) -> _FormScan:
    scan = _FormScan()
    scan.feed(to_xml(component))
    scan.alerts = [" ".join(text.split()) for text in scan.alerts]
    return scan


_LOGIN_FIELDS = {"username", "password"}
_REGISTRATION_FIELDS = {"username", "email", "display_name", "password", "confirm_password"}


def test_login_form_posts_the_fields_login_submit_reads() -> None:
    [(action, fields)] = _scan(AuthComponents.render_login_page()).forms

    assert action == "/login/submit"
    assert fields >= _LOGIN_FIELDS
    assert "csrf_token" in fields


def test_login_form_carries_no_return_address_unless_given() -> None:
    page = to_xml(AuthComponents.render_login_page())
    [(_action, fields)] = _scan(AuthComponents.render_login_page()).forms

    assert "next" not in fields
    assert 'id="login-returns"' not in page


def test_login_form_posts_back_the_return_address_it_was_given() -> None:
    """The route hands over a return address it judged a path on this site; the form posts it
    back as ``next`` (judged again there) and says why the reader is signing in."""
    page = to_xml(AuthComponents.render_login_page(next_path="/tasks?uid=ex.a&tab=2"))
    [(_action, fields)] = _scan(AuthComponents.render_login_page(next_path="/tasks")).forms

    assert fields >= {*_LOGIN_FIELDS, "next"}
    assert 'name="next" value="/tasks?uid=ex.a&amp;tab=2"' in page
    assert 'id="login-returns"' in page and "Sign in to see that page." in page


@pytest.mark.parametrize("value", ['/a"><script>x</script>', "/a\"'><script>x</script>"])
def test_login_form_escapes_the_return_address(value: str) -> None:
    """Markup in the value stays a value: the page holds no tag of it and parses it back whole."""
    page = to_xml(AuthComponents.render_login_page(next_path=value))
    posted: list[str | None] = []

    class _Hidden(HTMLParser):
        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if dict(attrs).get("name") == "next":
                posted.append(dict(attrs).get("value"))

    _Hidden().feed(page)
    assert "<script>x</script>" not in page
    assert posted == [value]


@pytest.mark.parametrize("gated", [False, True])
def test_registration_form_posts_the_fields_register_submit_reads(gated: bool) -> None:
    [(action, fields)] = _scan(
        AuthComponents.render_registration_page(require_invite_code=gated)
    ).forms

    assert action == "/register/submit"
    assert _REGISTRATION_FIELDS | {"accept_terms", "csrf_token"} <= fields
    assert ("invite_code" in fields) is gated


@pytest.mark.parametrize(
    "render",
    [
        AuthComponents.render_login_page,
        AuthComponents.render_registration_page,
        AuthComponents.render_forgot_password_form,
    ],
)
def test_error_message_is_announced_only_when_given(render) -> None:
    assert _scan(render()).alerts == []
    assert _scan(render(error_message="Invalid username or password")).alerts == [
        "Invalid username or password"
    ]
