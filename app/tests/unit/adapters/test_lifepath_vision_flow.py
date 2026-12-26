"""Life Path's vision flow, form to chosen path, answers in the Life Path shell
(adapters/inbound/lifepath_ui.py, ui/lifepath/vision.py).

htmx sends the vision form. A captured vision is redirected to the recommendations
page, which rebuilds them from the SAVED vision's themes, so a reload is a GET that
extracts nothing. A refused or unsaved vision is the form again, a fragment at the
refusal's status with its banner and the learner's text; a validation refusal's
banner reads its reason. The recommendations page sends a learner with no saved
vision back to the form, and a failed read is a banner, never an empty result. A
learner with a designated path sees it once, as "Your current path" above the
recommendations — linked to its page, with its match against the themes — whether
the search found it or not, and the header says the path is theirs; one without is
asked to choose. The vision page itself fills the form from the saved vision, and a
failed read there is the banner alone. Each recommendation's "Choose This Path" is
sent by htmx too; a designation is redirected to the alignment page, a refused one
is its banner and the way back, which replace the recommendations block.

Neither door answers a POST with a page. One that htmx did not send (a browser with
scripting off) gets a 303: to where a write lands, or back to the form's page, empty,
when it is refused. CSRF is enforced for real: cookie plus the form field.
"""

from __future__ import annotations

import re
from unittest.mock import MagicMock

import pytest
from fasthtml.common import fast_app, to_xml
from httpx import Response
from starlette.testclient import TestClient

import adapters.inbound.lifepath_ui as lifepath_ui
from adapters.inbound.csrf import CSRF_COOKIE_NAME, mint_token
from adapters.inbound.route_factories.route_helpers import REFUSAL_HEADER, REFUSAL_RENDERED
from core.models.type_hints import UserUID
from core.ports.query_types import LpMatches, LpMatchResult, SavedVision, VisionData
from core.ports.service_protocols import LifePathOperations
from core.utils.csrf_token_context import CSRF_FORM_FIELD
from core.utils.result_simplified import Errors, Result
from tests.helpers.settings_stub import settings_stub
from ui.lifepath import render_path_matches, render_recommendations_page, vision_form
from ui.lifepath.vision import RECOMMENDATIONS_BLOCK_ID

VISION = SavedVision(
    statement="I want to become a patient teacher and a mindful leader",
    themes=["teaching", "leadership"],
    life_path_uid=None,
)
MATCHES = [
    LpMatchResult(
        lp_uid="lp.x.teacher",
        lp_name="Patient Teaching",
        match_score=0.5,
        matching_themes=["teaching"],
    ),
]
OTHER_MATCH = LpMatchResult(
    lp_uid="lp.x.leader",
    lp_name="Mindful Leadership",
    match_score=0.5,
    matching_themes=["leadership"],
)
CURRENT = LpMatchResult(
    lp_uid="lp.x.elsewhere",
    lp_name="Quiet Craft",
    match_score=0.0,
    matching_themes=[],
)
#: The learner's vision with ``CURRENT`` designated.
DESIGNATED = SavedVision(**{**VISION, "life_path_uid": CURRENT["lp_uid"]})
#: What a capture answers: the vision as saved.
CAPTURED = VisionData(statement=VISION["statement"], themes=VISION["themes"])
RECOMMENDATIONS = "/lifepath/vision/recommendations"


def _matches(others: list[LpMatchResult], current: LpMatchResult | None = None) -> LpMatches:
    return LpMatches(current=current, others=others)


def _service() -> MagicMock:
    """The facade as the routes see it: the protocol, and nothing past it."""
    return MagicMock(spec=LifePathOperations)


def _client(monkeypatch: pytest.MonkeyPatch, service: MagicMock) -> TestClient:
    def signed_in(_request: object) -> UserUID:
        return UserUID("user_learner")

    monkeypatch.setattr(lifepath_ui, "require_authenticated_user", signed_in)
    monkeypatch.setattr(lifepath_ui, "get_settings", settings_stub(debug=False))
    app, rt = fast_app(pico=False, default_hdrs=False)
    lifepath_ui.create_lifepath_ui_routes(rt, service, MagicMock())
    return TestClient(app)


def _post_form(
    client: TestClient,
    path: str,
    data: dict[str, str],
    *,
    follow: bool = False,
    htmx: bool = True,
):
    """The form as htmx sends it (``htmx=False``: as a browser with scripting off does):
    the token rides in the form field, as the page renders it."""
    token = mint_token()
    client.cookies.set(CSRF_COOKIE_NAME, token)
    return client.post(
        path,
        data={CSRF_FORM_FIELD: token, **data},
        headers={"HX-Request": "true"} if htmx else {},
        follow_redirects=follow,
    )


def _assert_a_rendered_refusal(response: Response, status: int) -> None:
    """A fragment for the swap, at the refusal's status: no page around it."""
    assert response.status_code == status
    assert response.headers[REFUSAL_HEADER] == REFUSAL_RENDERED
    assert "<html" not in response.text.lower()
    assert 'id="main-content"' not in response.text


def _assert_in_the_shell_on_vision(page: str) -> None:
    assert page.count('id="main-content"') == 1, "the page is not the shell's"
    assert re.search(r'<a href="/lifepath/vision"[^>]*aria-current="page"', page)


def _banner_text(page: str) -> str:
    """The banner's headline: its first row, which renders whatever the settings — the
    technical details, when shown at all, follow it in a collapsed ``<details>``."""
    headline = re.search(r'<div role="alert"[^>]*>(.*?)</div>', page, re.DOTALL)
    assert headline is not None, "no banner"
    return " ".join(re.sub(r"<[^>]+>", " ", headline.group(1)).split())


# ---------------------------------------------------------------------------
# The vision form
# ---------------------------------------------------------------------------


def test_a_captured_vision_is_redirected_to_its_recommendations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    service.capture_vision.return_value = Result.ok(CAPTURED)
    response = _post_form(
        _client(monkeypatch, service), "/lifepath/vision", {"vision_statement": VISION["statement"]}
    )

    assert response.status_code == 200
    assert response.headers["HX-Redirect"] == RECOMMENDATIONS
    assert response.text == ""
    service.capture_vision.assert_awaited_once_with("user_learner", VISION["statement"])
    service.match_learning_paths.assert_not_awaited()
    service.capture_and_recommend.assert_not_awaited()


def test_a_captured_vision_sent_without_htmx_answers_a_303_to_its_recommendations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    service.capture_vision.return_value = Result.ok(CAPTURED)
    response = _post_form(
        _client(monkeypatch, service),
        "/lifepath/vision",
        {"vision_statement": VISION["statement"]},
        htmx=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == RECOMMENDATIONS
    service.capture_vision.assert_awaited_once_with("user_learner", VISION["statement"])


def test_reloading_the_recommendations_captures_nothing_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The landing page is a GET: a reload re-reads the saved vision and searches,
    and the capture (theme extraction, the LLM in FULL tier) ran once."""
    service = _service()
    service.capture_vision.return_value = Result.ok(CAPTURED)
    service.get_vision.return_value = Result.ok(VISION)
    service.match_learning_paths.return_value = Result.ok(_matches(MATCHES))
    client = _client(monkeypatch, service)

    landed = _post_form(
        client,
        "/lifepath/vision",
        {"vision_statement": VISION["statement"]},
        follow=True,
        htmx=False,
    )
    reloaded = client.get(RECOMMENDATIONS)

    assert [r.status_code for r in landed.history] == [303]
    assert landed.request.method == "GET"
    assert str(landed.url).endswith(RECOMMENDATIONS)
    assert "Patient Teaching" in landed.text
    assert "Patient Teaching" in reloaded.text
    assert service.capture_vision.await_count == 1
    assert service.match_learning_paths.await_count == 2


def test_a_refused_vision_is_the_form_again_with_its_reason_and_the_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    service.capture_vision.return_value = Result.fail(
        Errors.validation(
            "Vision statement must be at least 10 characters", field="vision_statement"
        )
    )
    response = _post_form(
        _client(monkeypatch, service), "/lifepath/vision", {"vision_statement": "short"}
    )

    _assert_a_rendered_refusal(response, 400)
    assert response.text.lstrip().startswith("<form")
    assert "Vision statement must be at least 10 characters" in _banner_text(response.text)
    assert re.search(r'<textarea[^>]*name="vision_statement"[^>]*>short</textarea>', response.text)
    service.capture_vision.assert_awaited_once_with("user_learner", "short")


def test_a_refused_vision_sent_without_htmx_goes_back_to_the_form_and_is_no_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The answer to a POST the browser sent itself holds nothing: no form, no text."""
    service = _service()
    service.capture_vision.return_value = Result.fail(
        Errors.validation(
            "Vision statement must be at least 10 characters", field="vision_statement"
        )
    )
    response = _post_form(
        _client(monkeypatch, service), "/lifepath/vision", {"vision_statement": "short"}, htmx=False
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/lifepath/vision"
    assert response.text == ""
    service.capture_vision.assert_awaited_once_with("user_learner", "short")


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (Errors.integration("llm", "theme extraction timed out"), 502),
        (Errors.database("save_vision", "write failed"), 503),
    ],
    ids=["extraction-failed", "save-failed"],
)
def test_a_vision_that_was_not_saved_is_the_form_again_with_a_retry(
    monkeypatch: pytest.MonkeyPatch, error: object, status: int
) -> None:
    """A vision whose themes could not be read, or that could not be saved, is not
    captured: no redirect to recommendations a failed save never stored."""
    service = _service()
    service.capture_vision.return_value = Result.fail(error)
    response = _post_form(
        _client(monkeypatch, service), "/lifepath/vision", {"vision_statement": "A patient teacher"}
    )

    _assert_a_rendered_refusal(response, status)
    assert _banner_text(response.text) == "❌ Could not save your vision"
    assert re.search(
        r'<textarea[^>]*name="vision_statement"[^>]*>A patient teacher</textarea>', response.text
    )
    assert "timed out" not in response.text and "write failed" not in response.text


# ---------------------------------------------------------------------------
# The recommendations page
# ---------------------------------------------------------------------------


def test_the_recommendations_are_rebuilt_from_the_saved_themes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    service.get_vision.return_value = Result.ok(VISION)
    service.match_learning_paths.return_value = Result.ok(_matches(MATCHES))
    response = _client(monkeypatch, service).get(RECOMMENDATIONS)

    assert response.status_code == 200
    _assert_in_the_shell_on_vision(response.text)
    assert VISION["statement"] in response.text
    assert "Themes extracted: teaching, leadership" in response.text
    assert re.search(r'<form[^>]*action="/lifepath/designate"', response.text)
    service.get_vision.assert_awaited_once_with("user_learner")
    service.match_learning_paths.assert_awaited_once_with(["teaching", "leadership"], None)
    service.capture_vision.assert_not_awaited()
    service.capture_and_recommend.assert_not_awaited()


def test_no_saved_vision_goes_back_to_the_form(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service()
    service.get_vision.return_value = Result.ok(None)
    response = _client(monkeypatch, service).get(RECOMMENDATIONS, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/lifepath/vision"
    service.match_learning_paths.assert_not_awaited()


def test_a_vision_with_no_themes_is_sent_to_revise_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """No themes, no search (the service's half, on the real graph in
    tests/integration/test_lifepath_vision_recommendations.py)."""
    service = _service()
    service.get_vision.return_value = Result.ok(
        SavedVision(statement="I want it all.", themes=[], life_path_uid=None)
    )
    service.match_learning_paths.return_value = Result.ok(_matches([]))
    response = _client(monkeypatch, service).get(RECOMMENDATIONS)

    assert response.status_code == 200
    assert "No themes found in your vision" in response.text
    assert re.search(r'<a href="/lifepath/vision"[^>]*>\s*Revise your vision', response.text)
    assert "No Matching Learning Paths" not in response.text
    assert "Your current path" not in response.text
    service.match_learning_paths.assert_awaited_once_with([], None)


def test_a_failed_vision_read_is_a_banner(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service()
    service.get_vision.return_value = Result.fail(Errors.database("get_designation", "timeout"))
    response = _client(monkeypatch, service).get(RECOMMENDATIONS, follow_redirects=False)

    assert response.status_code == 200
    _assert_in_the_shell_on_vision(response.text)
    assert _banner_text(response.text) == "❌ Could not load your vision"
    service.match_learning_paths.assert_not_awaited()


def test_a_failed_path_read_is_a_banner_under_the_vision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    service.get_vision.return_value = Result.ok(VISION)
    service.match_learning_paths.return_value = Result.fail(
        Errors.database("text_search", "timeout")
    )
    response = _client(monkeypatch, service).get(RECOMMENDATIONS)

    assert response.status_code == 200
    assert VISION["statement"] in response.text
    assert _banner_text(response.text) == "❌ Could not load your Learning Paths"
    assert "No Matching Learning Paths" not in response.text
    assert "Recommended Learning Paths" not in response.text


def test_no_matching_paths_offers_the_paths_to_browse(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service()
    service.get_vision.return_value = Result.ok(VISION)
    service.match_learning_paths.return_value = Result.ok(_matches([]))
    response = _client(monkeypatch, service).get(RECOMMENDATIONS)

    assert "No Matching Learning Paths" in response.text
    assert re.search(r'<a href="/learning-paths"[^>]*>\s*Browse Learning Paths', response.text)


def _current_card(page: str) -> str:
    """The current path's section: from its header to the recommendations'."""
    start = page.index("Your current path")
    return page[start : page.index("Recommended Learning Paths", start)]


def test_the_designated_path_is_shown_once_above_the_recommendations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Found by the search or not: the service answers it as ``current`` and
    leaves it out of ``others``, so it is shown once and offers no button — choosing
    the path the learner already has would only re-designate it."""
    service = _service()
    service.get_vision.return_value = Result.ok(DESIGNATED)
    service.match_learning_paths.return_value = Result.ok(
        _matches([*MATCHES, OTHER_MATCH], CURRENT)
    )
    page = _client(monkeypatch, service).get(RECOMMENDATIONS).text

    service.match_learning_paths.assert_awaited_once_with(
        ["teaching", "leadership"], "lp.x.elsewhere"
    )
    assert page.index("Your current path") < page.index("Recommended Learning Paths")
    card = _current_card(page)
    assert re.search(r'<a href="/lp/lp.x.elsewhere"[^>]*>Quiet Craft</a>', card)
    assert "Match: 0%" in card
    assert "<form" not in card
    assert page.count("Quiet Craft") == 1
    assert page.count("Your current path") == 1
    forms = re.findall(r'<form[^>]*action="/lifepath/designate".*?</form>', page, re.DOTALL)
    assert [re.findall(r'name="life_path_uid" value="([^"]+)"', f) for f in forms] == [
        ["lp.x.teacher"],
        ["lp.x.leader"],
    ]


@pytest.mark.parametrize(
    ("saved", "current", "header"),
    [(DESIGNATED, CURRENT, "Your Life Path"), (VISION, None, "Choose Your Life Path")],
    ids=["designated", "undesignated"],
)
def test_the_header_says_whether_the_learner_has_a_path(
    monkeypatch: pytest.MonkeyPatch,
    saved: SavedVision,
    current: LpMatchResult | None,
    header: str,
) -> None:
    service = _service()
    service.get_vision.return_value = Result.ok(saved)
    service.match_learning_paths.return_value = Result.ok(_matches(MATCHES, current))
    page = _client(monkeypatch, service).get(RECOMMENDATIONS).text

    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.DOTALL)
    assert h1 is not None
    assert h1.group(1).strip() == header


def test_the_current_path_is_shown_above_no_matches() -> None:
    page = to_xml(render_path_matches(_matches([], CURRENT), has_themes=True))

    assert "Quiet Craft" in _current_card(page)
    assert page.index("Recommended Learning Paths") < page.index("No Matching Learning Paths")


def test_with_no_themes_the_current_path_carries_no_match() -> None:
    """Nothing to match it against: a percentage would read as a verdict."""
    page = to_xml(render_path_matches(_matches([], CURRENT), has_themes=False))

    card = _current_card(page)
    assert re.search(r'<a href="/lp/lp.x.elsewhere"[^>]*>Quiet Craft</a>', card)
    assert "Match:" not in page
    assert page.index("Recommended Learning Paths") < page.index("No themes found in your vision")


def test_the_current_path_shows_the_themes_it_matches() -> None:
    current = LpMatchResult(
        lp_uid="lp.x.teacher",
        lp_name="Patient Teaching",
        match_score=0.5,
        matching_themes=["teaching"],
    )
    page = to_xml(render_path_matches(_matches([OTHER_MATCH], current), has_themes=True))

    card = _current_card(page)
    assert "Match: 50%" in card
    assert ">teaching<" in card


def test_each_recommendation_is_sent_by_htmx_with_its_path_and_token() -> None:
    page = to_xml(render_path_matches(_matches(MATCHES), has_themes=True))
    form = re.search(r'<form[^>]*action="/lifepath/designate".*?</form>', page, re.DOTALL)

    assert form is not None
    assert 'method="post"' in form.group(0)
    assert 'hx-post="/lifepath/designate"' in form.group(0)
    assert f'hx-target="#{RECOMMENDATIONS_BLOCK_ID}"' in form.group(0)
    assert 'hx-swap="innerHTML show:window:top"' in form.group(0)
    # Every card's button, not only its own: one choice is sent at a time.
    assert f'hx-disabled-elt="#{RECOMMENDATIONS_BLOCK_ID} button[type=submit]"' in form.group(0)
    assert re.search(
        r'<input type="hidden" name="life_path_uid" value="lp.x.teacher"', form.group(0)
    )
    assert f'name="{CSRF_FORM_FIELD}"' in form.group(0)


def test_what_a_refused_choice_replaces_holds_the_current_path_and_every_card() -> None:
    """A choice can be stored and then refused: the answer replaces the block that
    names the current path, so the page never names the path it replaced."""
    matches = render_path_matches(_matches(MATCHES, CURRENT), has_themes=True)
    page = to_xml(render_recommendations_page(VISION, matches))

    block = re.match(rf'<div id="{RECOMMENDATIONS_BLOCK_ID}"[^>]*>', page)
    assert block is not None, page[:200]
    assert page.rstrip().endswith("</div>")
    assert page.count(f'id="{RECOMMENDATIONS_BLOCK_ID}"') == 1
    assert "Your current path" in page
    assert page.count('action="/lifepath/designate"') == len(MATCHES)


# ---------------------------------------------------------------------------
# The vision page
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("saved", "text"),
    [(VISION, VISION["statement"]), (None, "")],
    ids=["saved-vision", "no-vision"],
)
def test_the_vision_page_fills_the_form_from_the_saved_vision(
    monkeypatch: pytest.MonkeyPatch, saved: SavedVision | None, text: str
) -> None:
    service = _service()
    service.get_vision.return_value = Result.ok(saved)
    response = _client(monkeypatch, service).get("/lifepath/vision")

    assert response.status_code == 200
    _assert_in_the_shell_on_vision(response.text)
    assert re.search(
        rf'<textarea[^>]*name="vision_statement"[^>]*>{re.escape(text)}</textarea>', response.text
    )


def test_the_vision_form_is_sent_by_htmx_to_its_own_action() -> None:
    """htmx sends the form and swaps the answer in where it is; ``method`` and
    ``action`` stay for a browser with scripting off."""
    form = to_xml(vision_form("A patient teacher"))

    opening = form[: form.index(">") + 1]
    assert 'method="post"' in opening
    assert 'action="/lifepath/vision"' in opening
    assert 'hx-post="/lifepath/vision"' in opening
    assert 'hx-target="this"' in opening
    assert 'hx-swap="outerHTML show:window:top"' in opening
    assert f'name="{CSRF_FORM_FIELD}"' in form
    assert '<label for="vision"' in form


def test_a_failed_read_on_the_vision_page_is_the_banner_and_no_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty form would invite the learner to replace a vision they cannot see."""
    service = _service()
    service.get_vision.return_value = Result.fail(Errors.database("get_designation", "timeout"))
    response = _client(monkeypatch, service).get("/lifepath/vision")

    assert response.status_code == 200
    _assert_in_the_shell_on_vision(response.text)
    assert _banner_text(response.text) == "❌ Could not load your vision"
    assert "<textarea" not in response.text
    assert 'action="/lifepath/vision"' not in response.text


# ---------------------------------------------------------------------------
# The designation form
# ---------------------------------------------------------------------------


def test_a_designation_is_redirected_to_the_alignment_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    service.designate_and_calculate.return_value = Result.ok({})
    response = _post_form(
        _client(monkeypatch, service), "/lifepath/designate", {"life_path_uid": "lp.x.teacher"}
    )

    assert response.status_code == 200
    assert response.headers["HX-Redirect"] == "/lifepath/alignment"
    assert response.text == ""
    service.designate_and_calculate.assert_awaited_once_with("user_learner", "lp.x.teacher")


def test_a_designation_sent_without_htmx_answers_a_303_to_the_alignment_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    service.designate_and_calculate.return_value = Result.ok({})
    response = _post_form(
        _client(monkeypatch, service),
        "/lifepath/designate",
        {"life_path_uid": "lp.x.teacher"},
        htmx=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/lifepath/alignment"


_REFUSED_DESIGNATIONS: list[tuple[str, Result[bool] | None, str, int]] = [
    ("lp.x.teacher", Result.fail(Errors.database("designate", "write failed")), "Could not set your Life Path", 503),
    ("lp.x.teacher", Result.fail(Errors.validation("That path is not a Learning Path", field="life_path_uid")),
     "That path is not a Learning Path", 400),
    ("", None, "Please choose a Learning Path.", 400),
]  # fmt: skip


@pytest.mark.parametrize(("life_path_uid", "result", "reason", "status"), _REFUSED_DESIGNATIONS)
def test_a_refused_designation_answers_its_banner_and_the_way_back(
    monkeypatch: pytest.MonkeyPatch, life_path_uid: str, result: object, reason: str, status: int
) -> None:
    service = _service()
    service.designate_and_calculate.return_value = result
    response = _post_form(
        _client(monkeypatch, service), "/lifepath/designate", {"life_path_uid": life_path_uid}
    )

    _assert_a_rendered_refusal(response, status)
    assert _banner_text(response.text) == f"❌ {reason}"
    assert "write failed" not in response.text
    assert re.search(
        rf'<a href="{RECOMMENDATIONS}"[^>]*>Back to your recommendations</a>', response.text
    )
    assert "<form" not in response.text


@pytest.mark.parametrize(("life_path_uid", "result", "reason", "status"), _REFUSED_DESIGNATIONS)
def test_a_refused_designation_sent_without_htmx_goes_back_to_the_recommendations(
    monkeypatch: pytest.MonkeyPatch, life_path_uid: str, result: object, reason: str, status: int
) -> None:
    service = _service()
    service.designate_and_calculate.return_value = result
    response = _post_form(
        _client(monkeypatch, service),
        "/lifepath/designate",
        {"life_path_uid": life_path_uid},
        htmx=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == RECOMMENDATIONS
    assert response.text == ""


def test_a_post_without_the_token_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """The harness enforces CSRF: the field is what lets the forms through."""
    service = _service()
    response = _client(monkeypatch, service).post(
        "/lifepath/designate", data={"life_path_uid": "lp.x.teacher"}, follow_redirects=False
    )

    assert response.status_code == 403
    service.designate_and_calculate.assert_not_awaited()
