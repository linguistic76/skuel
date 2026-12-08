"""`/search` finds the revised exercises a reader may read, by Type, to do and turned in
=====================================================================================

A revised exercise is searched only when the page's Type names it
(`SEARCH_PAGE_NAMED_ONLY`). Its card is headed by the exercise it revises, says who sent it
(to its student) or who it is addressed to (to its teacher), and carries a badge naming its
state under the one rule (`build_revision_state`): to do, turned in by its ADDRESSEE (against
it, or as a later version), or closed by its teacher's approval — the row's `_row_facts`, read
in the search's own statement, where anyone else's turn-in does not count. The Progress control
narrows to "To do" or "Turned in" in the same statement; a closed revision is under "All" only. A search with no query text never quotes one in its empty
line, and the whole list of revised exercises, when empty, says so.

The graph half (who reads what, the statement, the teacher's own turn-in) is pinned in
`tests/integration/test_search_page_revisions.py`.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fasthtml.common import fast_app, to_xml
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

from adapters.inbound.auth.session import set_current_user
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.search_routes import _kind_listed_whole, create_search_api_routes
from adapters.persistence.neo4j.backends.activity_backends import TasksBackend
from adapters.persistence.neo4j.backends.exercise_backends import RevisedExerciseBackend
from adapters.persistence.neo4j.query.cypher.relationship_filter_fragments import (
    build_addressee_turned_in,
    build_relationship_filter_fragments,
    build_revision_standing,
    build_revision_state,
)
from core.models.enums.entity_enums import EntityType
from core.models.relationship_filters import RelationshipFilters
from core.models.search_request import SearchRequest, SearchResponse
from core.utils.result_simplified import Result
from tests.helpers.css_contrast import AA_TEXT, THEMES, contrast, drawn, token
from ui.feedback import _BADGE_COLORS
from ui.learning_loop.revision_badge import REVISION_BADGE
from ui.patterns.unsearched_notice import NOTHING_FOUND_IN_SEARCHED_KINDS
from ui.search.components import _KIND_NAMES, render_search_results

TEACHER = "user_teacher"
STUDENT = "user_student"
ADDRESSEE_RULE = "turn_in.user_uid = entity.student_uid"
ADVICE = "Try adjusting your filters or search terms"


def _revision(
    *,
    state: str | None = "to_do",
    exercise_title: str | None = "Field notes on the kestrel",
    submissions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A revision row in the shape `graph_aware_faceted_search` hands the page."""
    context: dict[str, Any] = {
        "revises_exercise": (
            [{"revises_exercise_uid": "ex.kestrel", "revises_exercise_title": exercise_title}]
            if exercise_title
            else []
        ),
        "submissions": submissions or [],
    }
    row: dict[str, Any] = {
        "uid": "re_0000000000000001",
        "_domain": EntityType.REVISED_EXERCISE.value,
        "title": "Revision 1",
        "revision_number": 1,
        "user_uid": TEACHER,
        "student_uid": STUDENT,
        "instructions": "Add the date of each sighting.",
        "_graph_context": context,
    }
    if state is not None:
        row["_row_facts"] = {
            "revision_state": state,
            "owner_name": "Ms Rivera",
            "addressee_name": "Sam",
        }
    return row


def _page(rows: list[dict[str, Any]], viewer: str | None, **kwargs: Any) -> str:
    response = SearchResponse(
        results=rows, total=len(rows), limit=20, offset=0, search_time_ms=1, **kwargs
    )
    return to_xml(render_search_results(response, viewer_uid=viewer))


# ============================================================================
# The request: the Progress words, and the flags they become
# ============================================================================


class TestTheProgressWords:
    @pytest.mark.parametrize(
        ("word", "to_do", "turned_in"),
        [
            ("to_do", True, False),
            ("turned_in", False, True),
            (None, False, False),
            ("", False, False),
        ],
    )
    def test_a_word_becomes_its_flag(self, word: str | None, to_do: bool, turned_in: bool) -> None:
        request = SearchRequest.from_form_params(
            entity_type="revised_exercise", revision_state=word
        )

        assert (request.revision_to_do, request.revision_turned_in) == (to_do, turned_in)
        assert request.has_relationship_filters() is (to_do or turned_in)

    def test_a_word_outside_the_vocabulary_is_no_filter(self) -> None:
        # As the page's other facets do: an unknown value degrades to no filter.
        request = SearchRequest.from_form_params(
            entity_type="revised_exercise", revision_state="done"
        )

        assert not request.revision_to_do and not request.revision_turned_in
        assert not request.has_relationship_filters()

    def test_the_flags_cross_the_boundary_as_intent(self) -> None:
        filters = SearchRequest(revision_to_do=True).to_relationship_filters()

        assert filters.revision_to_do and not filters.revision_turned_in
        assert filters.has_any()


class TestTheFragments:
    def test_to_do_is_the_rule_s_to_do(self) -> None:
        (fragment,) = build_relationship_filter_fragments(RelationshipFilters(revision_to_do=True))

        assert fragment == (
            f"(entity.student_uid IS NOT NULL AND {build_revision_state()} = 'to_do')"
        )

    def test_turned_in_is_the_rule_s_turned_in(self) -> None:
        (fragment,) = build_relationship_filter_fragments(
            RelationshipFilters(revision_turned_in=True)
        )

        assert fragment == f"({build_revision_state()} = 'turned_in')"

    def test_the_rule_reads_the_addressee_s_turn_in_first_then_the_approval_then_a_later_version(
        self,
    ) -> None:
        rule = build_revision_state()
        arms = [rule.index(arm) for arm in (
            f"WHEN {build_addressee_turned_in()} THEN 'turned_in'",
            "WHEN entity.answer_approved_at IS NOT NULL THEN 'closed'",
            "later_version.turn_in_revision IS NOT NULL",
            "ELSE 'to_do' END",
        )]  # fmt: skip

        assert arms == sorted(arms)
        assert ADDRESSEE_RULE in rule

    def test_no_arm_reads_the_entry_the_revision_answers(self) -> None:
        """Closed is the revision's own stamp and a later version is sought by the revision's own
        exercise and time, so the rule reads the same once the answered entry is deleted."""
        for rule in (build_revision_state("r"), build_revision_standing("r")):
            assert "answered_entry" not in rule
            assert "{uid: r.submission_uid}" not in rule

    def test_the_approval_rests_on_the_entry_it_answers_whether_or_not_it_is_still_there(
        self,
    ) -> None:
        standing = build_revision_standing("r")

        assert (
            "WHEN r.answer_approved_at IS NOT NULL THEN "
            "{state: 'closed', basis: 'approved', entry_uid: r.submission_uid}"
        ) in standing

    def test_a_later_version_is_one_handed_in_after_the_revision(self) -> None:
        rule = build_revision_state("r")

        assert "datetime(later_version.created_at) > datetime(r.created_at)" in rule
        assert "later_version.turn_in_revision IS NOT NULL" in rule

    def test_a_later_version_is_sought_by_its_student_and_lineage_and_held_to_his_owns_edge(
        self,
    ) -> None:
        """Sought by the student's uid and the revision's own exercise (the lineage its answered
        entry's turn-in snapshot names) on the composite the hint names, then held to the
        student's ``OWNS`` edge, read between the two bound nodes: the text names no expand to
        it from everything he owns."""
        rule = build_revision_state("r")

        assert (
            "MATCH (later_version:Entity:UserEntry {user_uid: r.student_uid, "
            "turn_in_exercise_uid: r.original_exercise_uid}) "
            "USING INDEX SEEK later_version:UserEntry(user_uid, turn_in_exercise_uid, "
            "turn_in_revision) "
        ) in rule
        assert "EXISTS { (:User {uid: r.student_uid})-[:OWNS]->(later_version) }" in rule
        assert "-[:OWNS]->(later_version:" not in rule

    def test_the_rule_s_alias_is_the_callers_and_is_checked(self) -> None:
        rule = build_revision_state("r")

        assert "->(r)" in rule and "r.answer_approved_at" in rule and "entity" not in rule
        assert "r.original_exercise_uid" in rule
        with pytest.raises(ValueError):
            build_revision_state("r) DETACH DELETE (r")

    def test_both_turn_in_edges_count(self) -> None:
        assert "FULFILLS_EXERCISE|FULFILLS_REVISED_EXERCISE" in build_addressee_turned_in()

    def test_the_alias_is_the_callers(self) -> None:
        fragment = build_addressee_turned_in("r")

        assert "->(r)" in fragment and "r.student_uid" in fragment

    def test_an_alias_that_is_not_an_identifier_is_refused(self) -> None:
        with pytest.raises(ValueError):
            build_addressee_turned_in("r) DETACH DELETE (r")


class TestTheBackendHooks:
    def test_the_revision_row_facts_read_the_rule(self) -> None:
        facts = RevisedExerciseBackend._faceted_row_facts(MagicMock(), "entity")

        assert facts is not None
        assert f"revision_state: {build_revision_state('entity')}" in facts
        assert "addressee_turned_in" not in facts
        assert "owner_name:" in facts and "entity.user_uid" in facts
        assert "addressee_name:" in facts and "entity.student_uid" in facts

    def test_the_revision_text_matches_its_exercises_title(self) -> None:
        match = RevisedExerciseBackend._faceted_text_match(MagicMock(), "entity")

        assert match is not None
        assert "(entity)-[:REVISES_EXERCISE]->" in match
        assert "CONTAINS $query_text" in match

    def test_another_backend_reads_no_row_facts_and_no_extra_text(self) -> None:
        assert TasksBackend._faceted_row_facts(MagicMock(), "entity") is None
        assert TasksBackend._faceted_text_match(MagicMock(), "entity") is None


# ============================================================================
# The card
# ============================================================================


class TestTheCard:
    def test_the_student_reads_who_sent_it_and_to_do(self) -> None:
        page = _page([_revision(state="to_do")], STUDENT)

        assert "Field notes on the kestrel</h4>" in page
        assert "Revision 1 · from Ms Rivera" in page
        assert 'data-revision-state="to_do"' in page and ">To do</span>" in page
        assert "Add the date of each sighting." in page
        assert 'href="/revised-exercises/detail?uid=re_0000000000000001"' in page

    def test_the_student_reads_turned_in(self) -> None:
        page = _page([_revision(state="turned_in")], STUDENT)

        assert 'data-revision-state="turned_in"' in page and ">Turned in</span>" in page

    def test_each_reader_reads_a_closed_revision_in_their_own_words(self) -> None:
        student = _page([_revision(state="closed")], STUDENT)
        teacher = _page([_revision(state="closed")], TEACHER)

        assert 'data-revision-state="closed"' in student
        assert ">Closed: work approved</span>" in student and "you approved" not in student
        assert ">Closed: you approved</span>" in teacher and "work approved" not in teacher

    def test_a_state_outside_the_rule_s_three_draws_no_badge(self) -> None:
        page = _page([_revision(state="done")], STUDENT)

        assert "data-revision-state" not in page

    def test_the_teacher_reads_who_it_is_addressed_to(self) -> None:
        not_yet = _page([_revision(state="to_do")], TEACHER)
        done = _page([_revision(state="turned_in")], TEACHER)

        assert "Revision 1 · to Sam" in not_yet and "from Ms Rivera" not in not_yet
        assert 'data-revision-state="to_do"' in not_yet and ">Not turned in</span>" in not_yet
        assert ">Turned in</span>" in done

    def test_the_badge_is_the_row_fact_not_the_rows_turn_ins(self) -> None:
        # The row's neighbours carry the teacher's own turn-in; the fact says the
        # addressee has not turned in. The card reads the fact, and names no entry.
        teacher_entry = {"submissions_uid": "ue_teacher_own", "submissions_title": "Teacher answer"}
        page = _page([_revision(state="to_do", submissions=[teacher_entry])], STUDENT)

        assert 'data-revision-state="to_do"' in page
        assert "ue_teacher_own" not in page and "Teacher answer" not in page

    def test_a_row_with_no_fact_draws_no_badge(self) -> None:
        page = _page([_revision(state=None)], STUDENT)

        assert "data-revision-state" not in page
        assert "Field notes on the kestrel</h4>" in page

    def test_a_revision_whose_exercise_is_gone_is_headed_by_its_own_title(self) -> None:
        page = _page([_revision(exercise_title=None)], STUDENT)

        assert "Revision 1</h4>" in page
        assert "from Ms Rivera" in page
        assert "Revision 1 · from" not in page

    @pytest.mark.parametrize("theme", THEMES)
    @pytest.mark.parametrize("badge", sorted(REVISION_BADGE), ids=str)
    def test_each_state_badge_meets_aa_on_the_card(
        self, badge: tuple[bool, str], theme: str
    ) -> None:
        """Each badge's text over its own fill, on the card's background, in both themes."""
        _text, variant = REVISION_BADGE[badge]
        classes = _BADGE_COLORS[variant.value]
        fill = drawn(classes, "bg", theme, token(theme, "background"))

        assert contrast(drawn(classes, "text", theme, fill), fill) >= AA_TEXT

    def test_the_kind_is_named_in_a_sentence(self) -> None:
        assert _KIND_NAMES[EntityType.REVISED_EXERCISE.value] == "Revised exercises"


# ============================================================================
# The empty line
# ============================================================================


class TestTheEmptyLine:
    @staticmethod
    def _empty(
        listed_kind: str | None, query: str | None = None, failed: list[str] | None = None
    ) -> str:
        response = SearchResponse(
            results=[], total=0, limit=20, offset=0, query_text=query, failed_domains=failed or []
        )
        return to_xml(render_search_results(response, listed_kind=listed_kind))

    def test_a_query_is_quoted_as_before(self) -> None:
        page = self._empty(None, "kestrel")

        assert ">No results found for 'kestrel'</p>" in page
        assert ADVICE in page

    def test_the_whole_list_of_revisions_says_there_are_none_yet(self) -> None:
        page = self._empty(EntityType.REVISED_EXERCISE.value)

        assert ">No revised exercises yet.</p>" in page
        assert ADVICE not in page and "None" not in page

    def test_another_types_whole_list_says_no_results_found(self) -> None:
        page = self._empty(EntityType.GOAL.value)

        assert 'id="search-nothing-found"' in page
        assert ">No results found</p>" in page and ADVICE in page
        assert "None" not in page

    def test_a_narrowed_search_with_no_query_says_no_results_found(self) -> None:
        page = self._empty(None)

        assert ">No results found</p>" in page and ADVICE in page
        assert "None" not in page

    def test_a_search_that_could_not_search_a_kind_says_so(self) -> None:
        page = self._empty(EntityType.REVISED_EXERCISE.value, failed=["task"])

        assert ">No results found</p>" in page and NOTHING_FOUND_IN_SEARCHED_KINDS in page


# ============================================================================
# The route: which request lists a kind whole, and what it hands the page
# ============================================================================


class TestTheListedKind:
    @pytest.mark.parametrize(
        ("params", "kind"),
        [
            ({"entity_type": "revised_exercise"}, "revised_exercise"),
            ({"entity_type": "revised_exercise", "sort_order": "title_asc"}, "revised_exercise"),
            ({"entity_type": "goal"}, "goal"),
            ({"entity_type": "revised_exercise", "query": "kestrel"}, None),
            ({"entity_type": "revised_exercise", "revision_state": "to_do"}, None),
            ({"entity_type": "revised_exercise", "tags": "outdoors"}, None),
            ({"entity_type": "revised_exercise", "not_yet_viewed": "true"}, None),
            ({"entity_type": "goal", "status": "completed"}, None),
        ],
    )
    def test_only_a_type_with_nothing_narrowing_it_lists_a_kind_whole(
        self, params: dict[str, str], kind: str | None
    ) -> None:
        from adapters.inbound.search_routes import scope_to_search_page

        request = scope_to_search_page(SearchRequest.from_form_params(**params))

        assert _kind_listed_whole(request) == kind

    def test_no_type_lists_no_kind_whole(self) -> None:
        from adapters.inbound.search_routes import scope_to_search_page

        request = scope_to_search_page(SearchRequest.from_form_params(sort_order="title_asc"))

        assert _kind_listed_whole(request) is None


def _client(rows: list[dict[str, Any]]) -> tuple[TestClient, AsyncMock]:
    app, rt = fast_app(pico=False, default_hdrs=False, secret_key="search-revisions-test-key")
    search_router = MagicMock()
    search_router.faceted_search = AsyncMock(
        return_value=Result.ok(
            SearchResponse(results=rows, total=len(rows), limit=20, offset=0, search_time_ms=1)
        )
    )
    create_search_api_routes(rt=rt, search_router=search_router)

    @rt("/sign-in/{uid}")
    def sign_in(request: Request, uid: str) -> PlainTextResponse:
        set_current_user(request, user_uid=uid)
        return PlainTextResponse("ok")

    return TestClient(app), search_router.faceted_search


class TestTheResultsRoute:
    def test_the_type_reaches_the_search_as_revised_exercises_and_progress(self) -> None:
        client, faceted_search = _client([])
        assert client.get(f"/sign-in/{STUDENT}").status_code == 200

        response = client.get(
            "/search/results", params={"entity_type": "revised_exercise", "revision_state": "to_do"}
        )

        assert response.status_code == 200
        call = faceted_search.await_args
        assert call is not None
        request = call.args[0]
        assert request.entity_types == [EntityType.REVISED_EXERCISE.value]
        assert request.revision_to_do and not request.revision_turned_in

    def test_the_whole_empty_list_of_revisions_says_none_yet(self) -> None:
        client, _ = _client([])
        assert client.get(f"/sign-in/{STUDENT}").status_code == 200

        listed = client.get("/search/results", params={"entity_type": "revised_exercise"})
        narrowed = client.get(
            "/search/results", params={"entity_type": "revised_exercise", "revision_state": "to_do"}
        )

        assert "No revised exercises yet." in listed.text
        assert "No revised exercises yet." not in narrowed.text
        assert ">No results found</p>" in narrowed.text

    def test_the_card_reads_to_its_reader(self) -> None:
        client, _ = _client([_revision(state="to_do")])

        assert client.get(f"/sign-in/{STUDENT}").status_code == 200
        as_student = client.get("/search/results", params={"entity_type": "revised_exercise"})
        assert client.get(f"/sign-in/{TEACHER}").status_code == 200
        as_teacher = client.get("/search/results", params={"entity_type": "revised_exercise"})

        assert "from Ms Rivera" in as_student.text and ">To do</span>" in as_student.text
        assert "to Sam" in as_teacher.text and ">Not turned in</span>" in as_teacher.text
