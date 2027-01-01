"""A choice's review log: the request, the append, the storage, the page section, the file rule.

A review is attention paid to a choice on a date: an instant and the note kept of it,
appended to ``Choice.reviews`` by ``ChoicesCoreService.add_review`` and never edited or
removed.

- ``ChoiceReviewRequest`` reads the note: trimmed, 1 to
  ``ChoiceReviewLimits.NOTE_MAX_LENGTH`` characters, a line break one character, and no
  refusal repeats the text;
- ``add_review`` plans the append from the choice as held under its lock and writes the
  log alone; a full log refuses; the event names the field and no log line holds the note;
- the mapper stores the log as one JSON string and reads it back equal;
- ``ReviewsSection`` lists the newest first, the note as text, and its form posts to the
  review door;
- a choice file that names ``reviews`` is refused (``vault_policy``).

The fake (``tests.helpers.status_guarded_backend``) plans from the held choice and
records each write; the lock itself is held to a real graph by
``tests/integration/test_choice_review_log.py``.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fasthtml.common import to_xml
from pydantic import ValidationError

from adapters.persistence.neo4j.neo4j_mapper import (
    from_neo4j_node,
    to_neo4j_node,
    to_neo4j_patch,
    undeclared_keys,
    unreadable_fields,
)
from core.constants import ChoiceReviewLimits
from core.events import BaseEvent, ChoiceUpdated
from core.models.choice.choice import Choice
from core.models.choice.choice_request import ChoiceReviewRequest, ChoiceUpdateRequest
from core.models.choice.choice_review import ChoiceReview
from core.models.enums.entity_enums import EntityStatus, EntityType
from core.models.type_hints import UserUID
from core.services.choices.choices_core_service import ChoicesCoreService
from core.services.ingestion.validator import validate_entity_data, validate_file
from core.services.ingestion.vault_policy import APP_WRITTEN_FIELDS, app_written_field_refusal
from core.utils.result_simplified import ErrorCategory
from core.utils.zone_context import zone_scope
from tests.helpers.status_guarded_backend import StatusGuardedWriteRecorder, guarded_backend
from ui.activities.choices_views import (
    REVIEWS_SHOWN,
    ReviewsSection,
    review_note_id,
    reviews_newest_first,
)

USER = "user_choice_reviews"
UID = "choice_1"
MARKER = "ZQXJ-the-note-nobody-else-reads"
LIMIT = ChoiceReviewLimits.NOTE_MAX_LENGTH
CAP = ChoiceReviewLimits.MAX_PER_CHOICE
NOON = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
ODD_NOTES = [
    "two\nlines",
    'a "quoted" word and a back\\slash',
    "a | pipe, a # hash, - a dash",
    "🌊 an emoji and é",
    "<script>alert(1)</script> & co",
    "    indented after the trim's first word\n\ttabbed",
    "🌊" * LIMIT,
]


def _reviews(count: int, start: datetime = NOON) -> tuple[ChoiceReview, ...]:
    """``count`` reviews, one a minute from ``start``, in the order added."""
    return tuple(
        ChoiceReview(reviewed_at=start + timedelta(minutes=n), note=f"review {n}")
        for n in range(count)
    )


def _choice(**fields: Any) -> Choice:  # boundary: Choice field values of several types
    return Choice(uid=UID, user_uid=USER, title="Where to practise", **fields)


# ---------------------------------------------------------------------------
# The limits
# ---------------------------------------------------------------------------


def test_the_limits() -> None:
    assert LIMIT == 1000
    assert CAP == 100


# ---------------------------------------------------------------------------
# The request
# ---------------------------------------------------------------------------


class TestRequest:
    def test_the_note_is_trimmed_at_both_ends(self) -> None:
        assert ChoiceReviewRequest(note="  \n kept as  written \n\t").note == "kept as  written"

    @pytest.mark.parametrize("note", ["", "   ", "\n\t \r\n"])
    def test_a_note_with_nothing_in_it_is_refused(self, note: str) -> None:
        with pytest.raises(ValidationError, match="at least 1 character"):
            ChoiceReviewRequest(note=note)

    def test_no_note_at_all_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="Field required"):
            ChoiceReviewRequest.model_validate({})

    @pytest.mark.parametrize("note", [None, 5, ["a note"], {"note": "nested"}])
    def test_a_note_that_is_not_text_is_refused(self, note: object) -> None:
        with pytest.raises(ValidationError, match="valid string"):
            ChoiceReviewRequest.model_validate({"note": note})

    @pytest.mark.parametrize("character", ["x", "é", "🌊"])
    def test_the_longest_note_is_counted_in_characters(self, character: str) -> None:
        assert len(ChoiceReviewRequest(note=character * LIMIT).note) == LIMIT
        with pytest.raises(ValidationError, match=f"at most {LIMIT} characters"):
            ChoiceReviewRequest(note=character * (LIMIT + 1))

    def test_the_length_is_counted_after_the_trim(self) -> None:
        assert len(ChoiceReviewRequest(note="  " + "x" * LIMIT + "\n\n").note) == LIMIT

    def test_a_line_break_is_one_character_however_it_was_posted(self) -> None:
        """A form posts each break as two characters; the longest note of single-line
        rows fits either way."""
        rows = ["x"] * (LIMIT // 2)
        posted = "\r\n".join(rows)
        assert len(posted) > LIMIT

        note = ChoiceReviewRequest(note=posted).note

        assert note == "\n".join(rows)
        assert ChoiceReviewRequest(note="one\rtwo").note == "one\ntwo"

    def test_a_nul_character_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="no NUL character"):
            ChoiceReviewRequest(note="before\x00after")

    def test_a_lone_surrogate_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="valid string"):
            ChoiceReviewRequest(note="before\ud800after")

    @pytest.mark.parametrize(
        "note",
        [
            MARKER + "x" * LIMIT,
            MARKER + "\x00",
            MARKER + "\ud800",
        ],
        ids=["too-long", "nul", "surrogate"],
    )
    def test_a_refusal_never_repeats_the_note(self, note: str) -> None:
        with pytest.raises(ValidationError) as refused:
            ChoiceReviewRequest(note=note)

        assert MARKER not in str(refused.value)
        assert "input_value" not in str(refused.value)

    def test_the_request_holds_the_note_and_nothing_else(self) -> None:
        """No date, no author: the door stamps the instant and the route names the owner."""
        assert set(ChoiceReviewRequest.model_fields) == {"note"}
        sent = ChoiceReviewRequest.model_validate(
            {"note": "kept", "reviewed_at": "2020-01-01T00:00:00", "user_uid": "user_other"}
        )
        assert sent.model_dump() == {"note": "kept"}


def test_the_update_request_holds_no_reviews() -> None:
    """A body naming ``reviews`` at the update door reaches no patch."""
    request = ChoiceUpdateRequest.model_validate({"title": "Renamed", "reviews": []})

    assert "reviews" not in ChoiceUpdateRequest.model_fields
    assert request.to_intent().to_changes() == {"title": "Renamed"}
    assert ChoiceUpdateRequest.model_validate({"reviews": []}).to_intent().to_changes() == {}


# ---------------------------------------------------------------------------
# The append
# ---------------------------------------------------------------------------


class _RecordingBus:
    """Records what the service publishes; ``publish_async`` is the whole contract."""

    def __init__(self) -> None:
        self.events: list[BaseEvent] = []

    async def publish_async(self, event: BaseEvent) -> None:
        self.events.append(event)


def _service(
    current: Choice,
) -> tuple[ChoicesCoreService, StatusGuardedWriteRecorder[Choice], _RecordingBus]:
    backend, recorder = guarded_backend(current, current)
    bus = _RecordingBus()
    return ChoicesCoreService(backend=backend, event_bus=bus), recorder, bus


@pytest.mark.asyncio
class TestAddReview:
    async def test_it_appends_and_writes_the_log_alone(self) -> None:
        held = _reviews(2)
        service, recorder, _bus = _service(_choice(reviews=held))

        result = await service.add_review(UID, "a third look")

        assert result.is_ok
        assert set(recorder.last_updates) == {"reviews"}, "a review write carries the log alone"
        written = recorder.last_updates["reviews"]
        assert written[:2] == list(held), "what the choice held stays, in its order"
        assert written[2].note == "a third look"
        assert len(written) == 3
        assert recorder.last_guard.refuse_if_prior_in == frozenset()

    async def test_the_first_review_starts_the_log(self) -> None:
        service, recorder, _bus = _service(_choice())

        assert (await service.add_review(UID, "the first look")).is_ok

        assert [review.note for review in recorder.last_updates["reviews"]] == ["the first look"]

    async def test_the_review_is_dated_now_on_the_process_clock(self) -> None:
        service, recorder, _bus = _service(_choice())
        before = datetime.now()

        assert (await service.add_review(UID, "now")).is_ok

        stamped = recorder.last_updates["reviews"][-1].reviewed_at
        assert stamped.tzinfo is None, "as decided_at is stamped: the process clock, held on UTC"
        assert before <= stamped <= datetime.now()

    @pytest.mark.parametrize(
        "current",
        [
            _choice(),
            _choice(status=EntityStatus.ACTIVE, decided_at=NOON),
            _choice(status=EntityStatus.COMPLETED, decided_at=NOON, completed_at=NOON),
            _choice(status=EntityStatus.ARCHIVED),
            _choice(status=EntityStatus.CANCELLED),
        ],
        ids=["pending", "decided", "completed", "archived", "cancelled"],
    )
    async def test_a_choice_takes_a_review_in_any_state(self, current: Choice) -> None:
        service, recorder, _bus = _service(current)

        result = await service.add_review(UID, "looked again")

        assert result.is_ok, result
        assert set(recorder.last_updates) == {"reviews"}

    async def test_the_last_place_in_the_log_is_taken(self) -> None:
        service, recorder, _bus = _service(_choice(reviews=_reviews(CAP - 1)))

        assert (await service.add_review(UID, "the hundredth")).is_ok

        assert len(recorder.last_updates["reviews"]) == CAP

    @pytest.mark.parametrize("held", [CAP, CAP + 1])
    async def test_a_full_log_refuses_and_writes_nothing(self, held: int) -> None:
        service, recorder, bus = _service(_choice(reviews=_reviews(held)))

        result = await service.add_review(UID, MARKER)

        assert result.is_error
        error = result.expect_error()
        assert error.category is ErrorCategory.VALIDATION
        assert f"holds {CAP} reviews" in error.message
        assert MARKER not in repr(error)
        assert recorder.calls == []
        assert bus.events == []

    async def test_the_cap_is_asked_of_the_choice_as_locked(self) -> None:
        """The plan reads the log the lock hands it: a log filled after the service was
        built still refuses."""
        service, recorder, _bus = _service(_choice(reviews=_reviews(CAP - 1)))
        recorder.set_state(_choice(reviews=_reviews(CAP)), _choice(reviews=_reviews(CAP)))

        result = await service.add_review(UID, "one too many")

        assert result.is_error
        assert recorder.calls == []

    async def test_the_event_names_the_field_and_holds_no_text(self) -> None:
        service, _recorder, bus = _service(_choice())

        assert (await service.add_review(UID, MARKER)).is_ok

        assert len(bus.events) == 1
        event = bus.events[0]
        assert isinstance(event, ChoiceUpdated)
        assert event.choice_uid == UID
        assert event.user_uid == USER
        assert event.updated_fields == {"reviews": "Added a review"}
        assert MARKER not in repr(event)

    async def test_no_log_line_holds_the_note(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        full, _recorder, _bus = _service(_choice(reviews=_reviews(CAP)))
        open_, _recorder2, _bus2 = _service(_choice())
        # A stdlib logger answers the same calls and is what caplog captures.
        for service in (full, open_):
            monkeypatch.setattr(service, "logger", logging.getLogger("test.choice_review_log"))

        with caplog.at_level(logging.DEBUG, logger="test.choice_review_log"):
            assert (await open_.add_review(UID, MARKER)).is_ok
            assert (await full.add_review(UID, MARKER)).is_error

        assert caplog.records, "the premise: the service logged the write"
        for record in caplog.records:
            assert MARKER not in record.getMessage()
            assert MARKER not in repr(record.__dict__)


# ---------------------------------------------------------------------------
# The storage
# ---------------------------------------------------------------------------


class TestStorage:
    def test_a_choice_holds_no_review_until_one_is_added(self) -> None:
        assert _choice().reviews == ()

    def test_the_log_is_stored_as_one_json_string(self) -> None:
        patch = to_neo4j_patch({"reviews": list(_reviews(2))}, Choice)

        assert isinstance(patch["reviews"], str)
        assert json.loads(patch["reviews"]) == [
            {"reviewed_at": "2026-12-24T12:00:00+00:00", "note": "review 0"},
            {"reviewed_at": "2026-12-24T12:01:00+00:00", "note": "review 1"},
        ]

    @pytest.mark.parametrize("note", ODD_NOTES)
    def test_a_note_is_read_back_as_it_was_written(self, note: str) -> None:
        review = ChoiceReview(reviewed_at=NOON, note=note)
        node = to_neo4j_node(_choice(reviews=(review,)), Choice)

        assert from_neo4j_node(node, Choice).reviews == (review,)
        assert unreadable_fields(node, Choice) == []
        assert undeclared_keys(node, Choice) == []

    def test_an_instant_with_a_zone_is_read_back_equal(self) -> None:
        review = ChoiceReview(reviewed_at=NOON.replace(tzinfo=UTC), note="aware")
        node = to_neo4j_node(_choice(reviews=(review,)), Choice)

        assert from_neo4j_node(node, Choice).reviews == (review,)

    def test_a_full_log_of_the_longest_notes_is_read_back_equal(self) -> None:
        reviews = tuple(
            ChoiceReview(reviewed_at=NOON + timedelta(seconds=n), note="🌊" * LIMIT)
            for n in range(CAP)
        )
        node = to_neo4j_node(_choice(reviews=reviews), Choice)

        assert from_neo4j_node(node, Choice).reviews == reviews
        assert unreadable_fields(node, Choice) == []

    def test_a_node_with_no_log_stored_reads_as_no_review(self) -> None:
        node = to_neo4j_node(_choice(), Choice)
        born_empty = node.pop("reviews")

        assert born_empty == []
        assert from_neo4j_node(node, Choice).reviews == ()

    @pytest.mark.parametrize(
        "stored",
        [
            '[{"note": "no date"}]',
            '[{"reviewed_at": "not a date", "note": "x"}]',
            '[{"reviewed_at": "2026-12-24T12:00:00"}]',
            '["a bare string"]',
            "not json",
        ],
    )
    def test_a_stored_log_a_read_would_refuse_is_named_by_the_census(self, stored: str) -> None:
        node = to_neo4j_node(_choice(), Choice) | {"reviews": stored}

        assert [refusal.field for refusal in unreadable_fields(node, Choice)] == ["reviews"]


# ---------------------------------------------------------------------------
# The page section
# ---------------------------------------------------------------------------


def _html(choice: Choice) -> str:
    return to_xml(ReviewsSection(choice))


def _rows(html: str) -> list[tuple[str, str]]:
    """Each review row of ``html``: (the day shown, the note as the markup holds it)."""
    return re.findall(
        r'<li data-choice-review="1"[^>]*>\s*<p[^>]*>([^<]*)</p>\s*<p[^>]*>(.*?)</p>\s*</li>',
        html,
        flags=re.DOTALL,
    )


class TestSection:
    def test_a_choice_with_no_review_says_so_and_still_offers_the_form(self) -> None:
        html = _html(_choice())

        assert "No review yet." in html
        assert _rows(html) == []
        assert "<details" not in html
        assert 'data-choice-add-review="1"' in html

    def test_the_newest_review_is_first(self) -> None:
        html = _html(_choice(reviews=_reviews(3)))

        assert [note for _day, note in _rows(html)] == ["review 2", "review 1", "review 0"]
        assert "No review yet." not in html

    def test_the_order_is_by_the_stored_instant_not_the_order_held(self) -> None:
        early, late = _reviews(2)
        choice = _choice(reviews=(late, early))

        assert reviews_newest_first(choice) == [late, early]

    def test_two_reviews_at_one_instant_show_the_one_added_later_first(self) -> None:
        first = ChoiceReview(reviewed_at=NOON, note="added first")
        second = ChoiceReview(reviewed_at=NOON, note="added second")
        older = ChoiceReview(reviewed_at=NOON - timedelta(days=1), note="older")

        ordered = reviews_newest_first(_choice(reviews=(older, first, second)))

        assert [review.note for review in ordered] == ["added second", "added first", "older"]

    def test_an_instant_with_a_zone_and_one_without_are_ordered_together(self) -> None:
        naive = ChoiceReview(reviewed_at=NOON, note="stamped by the door")
        aware = ChoiceReview(
            reviewed_at=(NOON + timedelta(hours=1)).replace(tzinfo=UTC), note="aware"
        )

        assert reviews_newest_first(_choice(reviews=(naive, aware))) == [aware, naive]

    def test_the_day_shown_is_the_day_in_the_reader_s_zone(self) -> None:
        """06:30 UTC on the 24th is still the 23rd in Vancouver."""
        review = ChoiceReview(reviewed_at=datetime(2026, 12, 24, 6, 30), note="late evening")

        with zone_scope(ZoneInfo("UTC")):
            in_utc = _rows(_html(_choice(reviews=(review,))))
        with zone_scope(ZoneInfo("America/Vancouver")):
            in_vancouver = _rows(_html(_choice(reviews=(review,))))

        assert in_utc == [("2026-12-24", "late evening")]
        assert in_vancouver == [("2026-12-23", "late evening")]

    def test_a_note_is_text_never_markup(self) -> None:
        note = '<script>alert("x")</script> & <b>bold</b> "quoted"'
        html = _html(_choice(reviews=(ChoiceReview(reviewed_at=NOON, note=note),)))

        assert "<script>" not in html
        assert "<b>" not in html
        assert "&lt;script&gt;alert(" in html
        assert "&lt;/script&gt; &amp; &lt;b&gt;bold&lt;/b&gt;" in html

    def test_a_note_keeps_its_line_breaks_and_wraps(self) -> None:
        html = _html(_choice(reviews=(ChoiceReview(reviewed_at=NOON, note="one\ntwo"),)))

        ((_day, note),) = _rows(html)
        assert note == "one\ntwo"
        assert re.search(
            r'<p class="[^"]*whitespace-pre-wrap[^"]*break-words[^"]*">one\ntwo</p>', html
        )

    def test_as_many_as_are_shown_fold_nothing_away(self) -> None:
        html = _html(_choice(reviews=_reviews(REVIEWS_SHOWN)))

        assert len(_rows(html)) == REVIEWS_SHOWN
        assert "<details" not in html

    @pytest.mark.parametrize(
        ("held", "summary"),
        [
            (REVIEWS_SHOWN + 1, "Show 1 earlier review"),
            (REVIEWS_SHOWN + 2, "Show 2 earlier reviews"),
            (CAP, f"Show {CAP - REVIEWS_SHOWN} earlier reviews"),
        ],
    )
    def test_earlier_reviews_fold_behind_a_count(self, held: int, summary: str) -> None:
        html = _html(_choice(reviews=_reviews(held)))

        before, _, folded = html.partition("<details")
        assert f">{summary}</summary>" in folded
        assert [note for _day, note in _rows(before)] == [
            f"review {n}" for n in range(held - 1, held - 1 - REVIEWS_SHOWN, -1)
        ]
        assert [note for _day, note in _rows(folded)] == [
            f"review {n}" for n in range(held - 1 - REVIEWS_SHOWN, -1, -1)
        ]

    def test_the_form_posts_the_note_to_the_review_door_and_swaps_the_section_alone(self) -> None:
        html = _html(_choice(reviews=_reviews(1)))
        form = re.search(r"<form[^>]*data-choice-add-review[^>]*>", html)
        assert form is not None
        tag = form.group(0)

        assert f'hx-post="/api/choices/{UID}/reviews"' in tag
        assert f'hx-target="#choice-reviews-{UID}"' in tag
        assert f'hx-select="#choice-reviews-{UID}"' in tag
        assert 'hx-swap="outerHTML"' in tag
        assert 'hx-disabled-elt="find button[type=submit]"' in tag
        assert html.startswith(f'<div id="choice-reviews-{UID}"')
        assert html.count(f'id="choice-reviews-{UID}"') == 1

    def test_the_textarea_is_labelled_capped_and_described(self) -> None:
        html = _html(_choice())
        textarea = re.search(r"<textarea[^>]*>", html)
        assert textarea is not None
        tag = textarea.group(0)
        field_id = re.search(r'\bid="([^"]+)"', tag)
        described_by = re.search(r'aria-describedby="([^"]+)"', tag)
        assert field_id is not None
        assert described_by is not None

        assert 'name="note"' in tag
        assert f'maxlength="{LIMIT}"' in tag
        assert " required" in tag
        assert re.search(rf'<label for="{field_id.group(1)}"[^>]*>Add a review</label>', html)
        helper = re.search(rf'<div id="{described_by.group(1)}"[^>]*>([^<]*)</div>', html)
        assert helper is not None, "the helper line the textarea names is on the page"
        assert helper.group(1) == "Dated today. A review cannot be edited or removed."
        assert html.count(f'id="{described_by.group(1)}"') == 1

    @pytest.mark.parametrize("held", [0, 1, REVIEWS_SHOWN + 3])
    def test_a_note_being_typed_is_kept_until_the_log_grows(self, held: int) -> None:
        """htmx keeps an ``hx-preserve`` element by its id: the id holds while the log
        does, whatever else of the choice changes, and is another once a review lands."""
        choice = _choice(reviews=_reviews(held))
        elsewhere = _choice(reviews=_reviews(held), description="decided since", priority="high")
        grown = _choice(reviews=_reviews(held + 1))

        def field(shown: Choice) -> tuple[str, str]:
            html = _html(shown)
            tag = re.search(r"<textarea[^>]*>", html)
            assert tag is not None
            field_id = re.search(r'\bid="([^"]+)"', tag.group(0))
            assert field_id is not None
            assert html.count(f'id="{field_id.group(1)}"') == 1
            return tag.group(0), field_id.group(1)

        tag, field_id = field(choice)

        assert re.search(r'\bhx-preserve="true"', tag)
        assert field_id == review_note_id(choice) == f"review-note-{UID}-{held}"
        assert field(elsewhere)[1] == field_id
        assert field(grown)[1] != field_id
        assert len(re.findall(r"hx-preserve", _html(choice))) == 1

    def test_the_section_holds_one_submit_button_and_no_other_control(self) -> None:
        html = _html(_choice(reviews=_reviews(CAP)))

        assert re.findall(r"<button[^>]*>([^<]*)</button>", html) == ["Add review"]
        assert len(re.findall(r"<(?:input|select|textarea)\b", html)) == 1
        assert "<a " not in html


# ---------------------------------------------------------------------------
# The file rule
# ---------------------------------------------------------------------------


class TestFileRule:
    def test_the_fields_only_an_app_door_writes(self) -> None:
        assert {entity_type: set(fields) for entity_type, fields in APP_WRITTEN_FIELDS.items()} == {
            EntityType.CHOICE: {"reviews"}
        }

    @pytest.mark.parametrize(
        "value",
        [[{"reviewed_at": "2026-12-01T10:00:00", "note": "from the file"}], [], None, "", "text"],
        ids=["a-list", "an-empty-list", "a-bare-line", "blank", "text"],
    )
    def test_a_choice_file_naming_reviews_is_refused_whatever_the_line_holds(
        self, value: object
    ) -> None:
        data = {"title": "Where to live", "reviews": value}

        refusal = app_written_field_refusal(EntityType.CHOICE, data)
        result = validate_entity_data(EntityType.CHOICE, data, Path("Where to live.md"))

        assert refusal is not None
        field, reason = refusal
        assert field == "reviews"
        assert "added on the choice's page" in reason
        assert "Remove the line" in reason
        assert result.is_error
        error = result.expect_error()
        assert error.category is ErrorCategory.VALIDATION
        assert error.message == reason
        assert "from the file" not in error.message
        assert "from the file" not in error.display_message

    def test_a_choice_file_without_the_line_is_admitted(self) -> None:
        data = {"title": "Where to live", "description": "City or coast"}

        assert app_written_field_refusal(EntityType.CHOICE, data) is None
        assert validate_entity_data(EntityType.CHOICE, data, Path("Where to live.md")).is_ok

    @pytest.mark.parametrize(
        ("line", "valid"),
        [("reviews: []\n", False), ("reviews:\n", False), ("", True)],
        ids=["an-empty-list", "a-bare-line", "no-line"],
    )
    async def test_the_dry_run_validator_reports_the_same_refusal(
        self, tmp_path: Path, line: str, valid: bool
    ) -> None:
        path = tmp_path / "where-to-live.md"
        path.write_text(f"---\ntype: choice\ntitle: Where to live\n{line}---\n\nCity or coast.\n")

        checked = await validate_file(path, UserUID("user_0123456789abcdef"))

        assert checked.is_ok, checked
        assert checked.value.valid is valid, checked.value.errors
        assert any("added on the choice's page" in error for error in checked.value.errors) is (
            not valid
        )

    @pytest.mark.parametrize(
        "entity_type", [member for member in EntityType if member is not EntityType.CHOICE]
    )
    def test_the_rule_is_the_choice_s_alone(self, entity_type: EntityType) -> None:
        assert app_written_field_refusal(entity_type, {"title": "x", "reviews": []}) is None
