"""Unit tests for content-based move detection (exact hash + similarity).

Contract: docs/roadmap/done/hash-assisted-move-detection.md. A uid-less vault rename must
rewrite the tracker row (old path → new path, SAME uid) so the #616
path-keyed upsert reuses the uid instead of delete+creating. Phase 1's exact
hash catches pure renames; Phase 2's mutual-best lexical similarity over the
residual catches rename + edit in one sync. Ambiguity, trivial content, and
sub-threshold similarity fall back to delete+create — a wrong merge fuses two
notes' identities, so the missed move is the safe failure.

The matchers and scorer are pure (tested against fixture rows directly); the
tracker pre-pass is tested with a mocked backend + real tmp_path files,
mirroring test_deletion_reconciliation.py.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.models.enums.entity_enums import EntityType
from core.models.user_entry.user_entry import periodic_note_uid
from core.services.ingestion.config import DEFAULT_MAX_FILE_SIZE_BYTES
from core.services.ingestion.ingestion_tracker import (
    PENDING_MTIME,
    TITLE_PASS_FAILED,
    IngestionTracker,
)
from core.services.ingestion.move_detection import (
    SIMILARITY_MOVE_THRESHOLD,
    MoveCandidate,
    NewFileCandidate,
    match_moves_by_hash,
    match_moves_by_similarity,
    similarity_score,
)
from core.services.ingestion.types import FileMove
from core.services.ingestion.vault_policy import (
    MINTED_IDENTITY_TYPES,
    TrackedIdentity,
    personal_file_uid,
    read_uids_held_elsewhere,
)
from core.utils.result_simplified import Errors, Result
from core.utils.uid_grammar import hashed_uid


def _sha(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def _row(path: str, uid: str, content: str, *, written_content: str | None = None) -> MoveCandidate:
    return MoveCandidate(
        file_path=path,
        entity_uid=uid,
        content_hash=_sha(content),
        written_hash=_sha(written_content) if written_content is not None else None,
    )


def _new(path: str, content: str) -> NewFileCandidate:
    return NewFileCandidate(file_path=path, content_hash=_sha(content))


class TestMatchMovesByHash:
    def test_one_to_one_match_pairs(self) -> None:
        row = _row("/v/old.md", "ue_abc", "note body")
        new_file = _new("/v/new.md", "note body")

        result = match_moves_by_hash([row], [new_file])

        assert len(result.pairs) == 1
        assert result.pairs[0].row == row
        assert result.pairs[0].new_file == new_file
        assert result.ambiguous == ()
        assert result.residual_rows == ()
        assert result.residual_files == ()

    def test_hash_mismatch_no_pair_both_in_residual(self) -> None:
        # Rename + edit in one sync: hashes differ → the Phase 2 case.
        row = _row("/v/old.md", "ue_abc", "original body")
        new_file = _new("/v/new.md", "edited body")

        result = match_moves_by_hash([row], [new_file])

        assert result.pairs == ()
        assert result.residual_rows == (row,)
        assert result.residual_files == (new_file,)

    def test_ambiguous_two_gone_rows_share_hash(self) -> None:
        rows = [
            _row("/v/a.md", "ue_a", "same body"),
            _row("/v/b.md", "ue_b", "same body"),
        ]
        new_file = _new("/v/c.md", "same body")

        result = match_moves_by_hash(rows, [new_file])

        assert result.pairs == ()
        assert len(result.ambiguous) == 1
        assert "2 deleted" in result.ambiguous[0]
        # Ambiguous candidates stay in the residual — Phase 2's similarity +
        # mutual-best matching may still resolve them.
        assert set(result.residual_rows) == set(rows)
        assert result.residual_files == (new_file,)

    def test_ambiguous_two_new_files_share_hash(self) -> None:
        row = _row("/v/a.md", "ue_a", "same body")
        new_files = [_new("/v/b.md", "same body"), _new("/v/c.md", "same body")]

        result = match_moves_by_hash([row], new_files)

        assert result.pairs == ()
        assert len(result.ambiguous) == 1
        assert result.residual_rows == (row,)
        assert set(result.residual_files) == set(new_files)

    def test_multiple_distinct_hashes_pair_independently(self) -> None:
        rows = [
            _row("/v/one.md", "ue_1", "body one"),
            _row("/v/two.md", "ue_2", "body two"),
        ]
        new_files = [
            _new("/v/moved-two.md", "body two"),
            _new("/v/moved-one.md", "body one"),
        ]

        result = match_moves_by_hash(rows, new_files)

        assert len(result.pairs) == 2
        by_uid = {pair.row.entity_uid: pair.new_file.file_path for pair in result.pairs}
        assert by_uid == {"ue_1": "/v/moved-one.md", "ue_2": "/v/moved-two.md"}
        assert result.residual_rows == ()
        assert result.residual_files == ()

    def test_matches_via_written_hash_when_content_hash_differs(self) -> None:
        row = _row("/v/old.md", "ue_abc", "pre-write body", written_content="post-write body")
        new_file = _new("/v/new.md", "post-write body")

        result = match_moves_by_hash([row], [new_file])

        assert len(result.pairs) == 1
        assert result.pairs[0].row == row
        assert result.pairs[0].new_file == new_file
        assert result.ambiguous == ()
        assert result.residual_rows == ()
        assert result.residual_files == ()

    def test_matches_via_content_hash_when_written_hash_also_set(self) -> None:
        # Undo + rename: post-write hash is present on the row, file carries pre-write bytes.
        row = _row("/v/old.md", "ue_abc", "pre-write body", written_content="post-write body")
        new_file = _new("/v/new.md", "pre-write body")

        result = match_moves_by_hash([row], [new_file])

        assert len(result.pairs) == 1
        assert result.pairs[0].row == row
        assert result.pairs[0].new_file == new_file
        assert result.ambiguous == ()
        assert result.residual_rows == ()
        assert result.residual_files == ()

    def test_written_hash_equal_to_content_hash_is_deduplicated(self) -> None:
        row = _row("/v/old.md", "ue_abc", "same body", written_content="same body")
        new_file = _new("/v/new.md", "same body")

        result = match_moves_by_hash([row], [new_file])

        assert len(result.pairs) == 1
        assert result.pairs[0].row == row
        assert result.pairs[0].new_file == new_file
        assert result.ambiguous == ()

    def test_ambiguous_when_one_row_matches_both_pre_write_and_post_write_files(self) -> None:
        row = _row("/v/old.md", "ue_abc", "pre-write body", written_content="post-write body")
        pre_file = _new("/v/pre.md", "pre-write body")
        post_file = _new("/v/post.md", "post-write body")
        unrelated_row = _row("/v/other.md", "ue_other", "other original")
        unrelated_file = _new("/v/other-moved.md", "other edited")

        result = match_moves_by_hash([row, unrelated_row], [pre_file, post_file, unrelated_file])

        assert result.pairs == ()
        assert len(result.ambiguous) == 1
        # Dual-hash ambiguity participants are excluded from residual so Phase 2
        # similarity cannot bypass the refusal by scoring pre-write higher than
        # post-write, while unrelated candidates remain eligible for Phase 2.
        assert result.residual_rows == (unrelated_row,)
        assert result.residual_files == (unrelated_file,)

    def test_ambiguous_when_two_gone_rows_share_written_hash(self) -> None:
        rows = [
            _row("/v/a.md", "ue_a", "body a", written_content="shared post-write"),
            _row("/v/b.md", "ue_b", "body b", written_content="shared post-write"),
        ]
        new_file = _new("/v/c.md", "shared post-write")

        result = match_moves_by_hash(rows, [new_file])

        assert result.pairs == ()
        assert len(result.ambiguous) == 1
        assert result.residual_rows == ()
        assert result.residual_files == ()

    def test_ambiguous_when_written_hash_collides_with_another_rows_content_hash(self) -> None:
        rows = [
            _row("/v/a.md", "ue_a", "body a", written_content="body b"),
            _row("/v/b.md", "ue_b", "body b"),
        ]
        new_file = _new("/v/c.md", "body b")

        result = match_moves_by_hash(rows, [new_file])

        assert result.pairs == ()
        assert len(result.ambiguous) == 1
        assert result.residual_rows == ()
        assert result.residual_files == ()

    def test_ambiguous_chain_when_row_matches_own_content_and_colliding_written_hash(self) -> None:
        # Row a matches both file_a (via content_hash) and file_b (via written_hash,
        # which also matches row b). Neither pair is guessed, and neither enters Phase 2.
        rows = [
            _row("/v/a.md", "ue_a", "body a", written_content="body b"),
            _row("/v/b.md", "ue_b", "body b"),
        ]
        file_a = _new("/v/new-a.md", "body a")
        file_b = _new("/v/new-b.md", "body b")

        result = match_moves_by_hash(rows, [file_a, file_b])

        assert result.pairs == ()
        assert len(result.ambiguous) >= 1
        assert result.residual_rows == ()
        assert result.residual_files == ()


_LONG_BODY = (
    "The Feynman technique asks you to explain a concept in plain language "
    "as if teaching a child, then identify the gaps in your explanation, "
    "return to the source material to fill them, and finally simplify again "
    "until the explanation flows without jargon or hand-waving."
)


class TestSimilarityScore:
    def test_identical_text_scores_one(self) -> None:
        assert similarity_score(_LONG_BODY, _LONG_BODY) == 1.0

    def test_whitespace_and_case_normalized(self) -> None:
        reflowed = _LONG_BODY.upper().replace(". ", ".\n\n").replace(" ", "  ")
        assert similarity_score(_LONG_BODY, reflowed) == 1.0

    def test_disjoint_text_scores_zero(self) -> None:
        unrelated = (
            "Sourdough starters need equal weights of flour and water once "
            "the culture peaks and begins to fall each feeding cycle."
        )
        assert similarity_score(_LONG_BODY, unrelated) == 0.0

    def test_empty_side_scores_zero(self) -> None:
        assert similarity_score("", _LONG_BODY) == 0.0
        assert similarity_score(_LONG_BODY, "   \n  ") == 0.0

    def test_small_edit_scores_high(self) -> None:
        edited = _LONG_BODY + " Added one trailing sentence after the rename."
        assert SIMILARITY_MOVE_THRESHOLD <= similarity_score(_LONG_BODY, edited) < 1.0

    def test_rewrite_scores_low(self) -> None:
        rewrite = (
            "Spaced repetition schedules reviews at increasing intervals so "
            "that each recall lands just before the memory would decay, "
            "which strengthens retention far more than massed practice."
        )
        assert similarity_score(_LONG_BODY, rewrite) < SIMILARITY_MOVE_THRESHOLD

    def test_sub_floor_bodies_abstain(self) -> None:
        # Codex #618 round 5: a tiny body carries no identity evidence — two
        # unrelated notes whose stored body is just "done" would score 1.0
        # and FUSE. Below the token floor the scorer abstains entirely.
        assert similarity_score("done", "done") == 0.0
        nine_tokens = "one two three four five six seven eight nine"
        assert similarity_score(nine_tokens, nine_tokens) == 0.0

    def test_floor_boundary_ten_tokens_scores(self) -> None:
        ten_tokens = "one two three four five six seven eight nine ten"
        assert similarity_score(ten_tokens, ten_tokens) == 1.0


class TestMatchMovesBySimilarity:
    def test_edit_above_threshold_pairs_with_score(self) -> None:
        row = MoveCandidate(file_path="/v/old.md", entity_uid="ue_a", content_hash="h1")
        new_file = NewFileCandidate(file_path="/v/new.md", content_hash="h2")
        edited = _LONG_BODY + " Small addition."

        result = match_moves_by_similarity([(row, _LONG_BODY)], [(new_file, edited)])

        assert len(result.pairs) == 1
        pair = result.pairs[0]
        assert pair.row == row
        assert pair.new_file == new_file
        assert pair.score >= SIMILARITY_MOVE_THRESHOLD
        assert result.ambiguous == ()

    def test_rewrite_below_threshold_not_merged(self) -> None:
        # False-positive guard: one note deleted + one unrelated note added
        # in the same sync must NOT fuse identities.
        row = MoveCandidate(file_path="/v/old.md", entity_uid="ue_a", content_hash="h1")
        new_file = NewFileCandidate(file_path="/v/new.md", content_hash="h2")
        unrelated = (
            "Grocery run for the week: oats, lentils, spinach, olive oil, "
            "and whatever citrus looks fresh at the market stand."
        )

        result = match_moves_by_similarity([(row, _LONG_BODY)], [(new_file, unrelated)])

        assert result.pairs == ()

    def test_threshold_boundary_inclusive(self) -> None:
        row = MoveCandidate(file_path="/v/old.md", entity_uid="ue_a", content_hash="h1")
        new_file = NewFileCandidate(file_path="/v/new.md", content_hash="h2")
        edited = _LONG_BODY + " Added one trailing sentence after the rename."
        score = similarity_score(_LONG_BODY, edited)

        at_threshold = match_moves_by_similarity(
            [(row, _LONG_BODY)], [(new_file, edited)], threshold=score
        )
        above_threshold = match_moves_by_similarity(
            [(row, _LONG_BODY)], [(new_file, edited)], threshold=score + 1e-9
        )

        assert len(at_threshold.pairs) == 1  # >= is inclusive
        assert above_threshold.pairs == ()

    def test_mutual_best_resolves_competing_candidates(self) -> None:
        # G1 scores against both N1 (identical) and N2 (edited): G1's unique
        # best is N1, so only G1↔N1 pairs even though (G1, N2) also clears
        # the threshold — N2's best row is G1, but the agreement isn't mutual.
        row = MoveCandidate(file_path="/v/g1.md", entity_uid="ue_g1", content_hash="h1")
        n1 = NewFileCandidate(file_path="/v/n1.md", content_hash="h2")
        n2 = NewFileCandidate(file_path="/v/n2.md", content_hash="h3")
        edited = _LONG_BODY + " Small addition."
        assert similarity_score(_LONG_BODY, edited) >= SIMILARITY_MOVE_THRESHOLD

        result = match_moves_by_similarity([(row, _LONG_BODY)], [(n1, _LONG_BODY), (n2, edited)])

        assert len(result.pairs) == 1
        assert result.pairs[0].new_file == n1
        assert result.pairs[0].score == 1.0

    def test_tied_top_score_abstains_as_ambiguous(self) -> None:
        # Two new files with identical content: the row's top score is tied,
        # so no unique best exists — abstain rather than guess.
        row = MoveCandidate(file_path="/v/old.md", entity_uid="ue_a", content_hash="h1")
        n1 = NewFileCandidate(file_path="/v/twin1.md", content_hash="h2")
        n2 = NewFileCandidate(file_path="/v/twin2.md", content_hash="h3")

        result = match_moves_by_similarity(
            [(row, _LONG_BODY)], [(n1, _LONG_BODY), (n2, _LONG_BODY)]
        )

        assert result.pairs == ()
        assert any("tied" in message for message in result.ambiguous)

    def test_two_pairs_resolve_independently(self) -> None:
        other_body = (
            "Deliberate practice targets the edge of current ability with "
            "immediate feedback, full concentration, and repetition designed "
            "around specific weaknesses rather than comfortable strengths."
        )
        row_a = MoveCandidate(file_path="/v/a.md", entity_uid="ue_a", content_hash="h1")
        row_b = MoveCandidate(file_path="/v/b.md", entity_uid="ue_b", content_hash="h2")
        new_a = NewFileCandidate(file_path="/v/moved-a.md", content_hash="h3")
        new_b = NewFileCandidate(file_path="/v/moved-b.md", content_hash="h4")

        result = match_moves_by_similarity(
            [(row_a, _LONG_BODY), (row_b, other_body)],
            [
                (new_b, other_body + " Tweaked ending sentence here."),
                (new_a, _LONG_BODY + " Small addition."),
            ],
        )

        assert {(p.row.entity_uid, p.new_file.file_path) for p in result.pairs} == {
            ("ue_a", "/v/moved-a.md"),
            ("ue_b", "/v/moved-b.md"),
        }


def _backend_for_moves(
    tracked_rows: list[dict],
    live_uids: list[str],
    entity_contents: dict[str, str] | None = None,
    periods: dict[str, str] | None = None,
) -> MagicMock:
    """Mocked backend: gone rows come from get_tracked_files_under; the
    metadata lookup answers per-path from the same rows (a canonical-path
    subset query, like the real Cypher); get_entity_contents answers per-uid
    from ``entity_contents`` with each node's ``period_key`` from ``periods``
    (only live nodes with non-empty content yield a row, like the real Cypher)."""
    backend = MagicMock()
    backend.get_tracked_files_under = AsyncMock(return_value=Result.ok(tracked_rows))

    contents = entity_contents or {}
    period_of = periods or {}

    async def _contents_for(uids: list[str]) -> Result[list[dict]]:
        return Result.ok(
            [
                {"uid": uid, "content": contents[uid], "period_key": period_of.get(uid)}
                for uid in uids
                if uid in contents
            ]
        )

    backend.get_entity_contents = AsyncMock(side_effect=_contents_for)

    async def _metadata_for(paths: list[str]) -> Result[list[dict]]:
        by_path = {row["file_path"]: row for row in tracked_rows}
        return Result.ok(
            [
                {
                    "file_path": p,
                    "content_hash": by_path[p].get("content_hash", ""),
                    "file_mtime": 0.0,
                    "last_ingested_at": None,
                    "entity_uid": by_path[p]["entity_uid"],
                }
                for p in paths
                if p in by_path
            ]
        )

    backend.get_ingestion_metadata = AsyncMock(side_effect=_metadata_for)
    backend.get_entity_owner_uids = AsyncMock(return_value=Result.ok([]))
    backend.get_live_entity_uids = AsyncMock(
        return_value=Result.ok([{"uid": uid} for uid in live_uids])
    )
    backend.get_rename_identities = AsyncMock(return_value=Result.ok([]))
    backend.update_ingestion_metadata = AsyncMock(return_value=Result.ok([]))
    backend.delete_ingestion_metadata = AsyncMock(return_value=Result.ok([{"deleted": 1}]))
    return backend


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestDetectAndApplyMoves:
    @pytest.mark.asyncio
    async def test_plan_moves_names_the_move_and_writes_nothing(self, tmp_path) -> None:
        new_path = tmp_path / "renamed-note.md"
        new_path.write_text("uid-less knowledge note body", encoding="utf-8")
        anchor = tmp_path / "anchor.md"
        anchor.write_text("anchor", encoding="utf-8")
        backend = _backend_for_moves(
            [
                {
                    "file_path": str(tmp_path / "note.md"),
                    "entity_uid": "ue_1a1a1a1a1a1a1a1a",
                    "content_hash": _file_hash(new_path),
                },
                {
                    "file_path": str(anchor),
                    "entity_uid": "ue_0c0c0c0c0c0c0c0c",
                    "content_hash": "other",
                },
            ],
            live_uids=["ue_1a1a1a1a1a1a1a1a"],
        )

        result = await IngestionTracker(backend).plan_moves(tmp_path, [new_path])

        assert result.is_ok
        assert [move.line for move in result.value.moves] == ["note.md → renamed-note.md"]
        backend.update_ingestion_metadata.assert_not_called()
        backend.delete_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("uid", ["ku.thing", "ku.ns.thing", "ue.thing"])
    async def test_a_uid_in_the_authored_shape_is_never_bridged(self, tmp_path, uid) -> None:
        # The file names that uid itself (its uid: line or its file name): a new
        # file with the same bytes claims it or not by itself, and the moved/stale
        # split decides the rename. Bridging it would put the old uid on a row the
        # ingest then overwrites, stranding the old node.
        new_path = tmp_path / "renamed.md"
        new_path.write_text("---\ntype: ku\ntitle: Thing\n---\nbody\n", encoding="utf-8")
        anchor = tmp_path / "anchor.md"
        anchor.write_text("anchor", encoding="utf-8")
        backend = _backend_for_moves(
            [
                {
                    "file_path": str(tmp_path / "thing.md"),
                    "entity_uid": uid,
                    "content_hash": _file_hash(new_path),
                },
                {
                    "file_path": str(anchor),
                    "entity_uid": "ue_0c0c0c0c0c0c0c0c",
                    "content_hash": "other",
                },
            ],
            live_uids=[uid],
            entity_contents={uid: "body"},
        )

        result = await IngestionTracker(backend).detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_pure_rename_rewrites_tracker_row(self, tmp_path) -> None:
        # Old path tracked + gone; new path on disk with identical content.
        old_path = tmp_path / "note.md"  # never created (renamed away)
        new_path = tmp_path / "renamed-note.md"
        new_path.write_text("uid-less knowledge note body", encoding="utf-8")
        anchor = tmp_path / "anchor.md"  # keeps the physical-existence valve open
        anchor.write_text("anchor", encoding="utf-8")

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(old_path),
                    "entity_uid": "ue_1a1a1a1a1a1a1a1a",
                    "content_hash": _file_hash(new_path),
                },
                {
                    "file_path": str(anchor),
                    "entity_uid": "ue_0c0c0c0c0c0c0c0c",
                    "content_hash": "other",
                },
            ],
            live_uids=["ue_1a1a1a1a1a1a1a1a"],
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert len(result.value.moves) == 1
        move = result.value.moves[0]
        assert move.entity_uid == "ue_1a1a1a1a1a1a1a1a"
        assert move.old_path == str(old_path)
        assert move.new_path == str(new_path.resolve())
        # Row rewritten: new path claims the uid marked pending (mtime
        # PENDING_MTIME) so a failed ingest this run still retries next sync,
        # with the file's real hash so a second rename is still recognised.
        (upsert,) = backend.update_ingestion_metadata.await_args.args[0]
        assert upsert == {
            "file_path": str(new_path.resolve()),
            "content_hash": _file_hash(new_path),
            "file_mtime": PENDING_MTIME,
            "entity_uid": "ue_1a1a1a1a1a1a1a1a",
            "authored_edges": [],
        }
        backend.delete_ingestion_metadata.assert_awaited_once_with([str(old_path)])

    @pytest.mark.asyncio
    async def test_rename_matching_written_hash_rewrites_row_with_new_file_hash(
        self, tmp_path
    ) -> None:
        old_path = tmp_path / "probe.md"
        new_path = tmp_path / "garden.md"
        new_path.write_text("- [x] Water the plants 🆔 sk_abc ✅ 2026-08-24\n", encoding="utf-8")
        anchor = tmp_path / "anchor.md"
        anchor.write_text("anchor", encoding="utf-8")

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(old_path),
                    "entity_uid": "ue_1a1a1a1a1a1a1a1a",
                    "content_hash": _sha("- [ ] Water the plants 🆔 sk_abc\n"),
                    "written_hash": _file_hash(new_path),
                },
                {
                    "file_path": str(anchor),
                    "entity_uid": "ue_0c0c0c0c0c0c0c0c",
                    "content_hash": "other",
                    "written_hash": None,
                },
            ],
            live_uids=["ue_1a1a1a1a1a1a1a1a"],
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert len(result.value.moves) == 1
        move = result.value.moves[0]
        assert move.entity_uid == "ue_1a1a1a1a1a1a1a1a"
        assert move.old_path == str(old_path)
        assert move.new_path == str(new_path.resolve())
        (upsert,) = backend.update_ingestion_metadata.await_args.args[0]
        assert upsert == {
            "file_path": str(new_path.resolve()),
            "content_hash": _file_hash(new_path),
            "file_mtime": PENDING_MTIME,
            "entity_uid": "ue_1a1a1a1a1a1a1a1a",
            "authored_edges": [],
        }
        backend.delete_ingestion_metadata.assert_awaited_once_with([str(old_path)])

    @pytest.mark.asyncio
    async def test_mark_pending_forwards_written_hash_and_normalizes_empty(self, tmp_path) -> None:
        note = tmp_path / "probe.md"
        backend = MagicMock()
        backend.mark_ingestion_metadata = AsyncMock(return_value=Result.ok(None))
        tracker = IngestionTracker(backend)

        res = await tracker.mark_pending(note, written_hash="deadbeef")
        assert res.is_ok
        backend.mark_ingestion_metadata.assert_awaited_once_with(
            str(note.resolve()), PENDING_MTIME, written_hash="deadbeef"
        )

        backend.mark_ingestion_metadata.reset_mock()
        res_empty = await tracker.mark_pending(note, written_hash="")
        assert res_empty.is_ok
        backend.mark_ingestion_metadata.assert_awaited_once_with(
            str(note.resolve()), PENDING_MTIME, written_hash=None
        )

    @pytest.mark.asyncio
    async def test_rename_plus_edit_falls_back_to_delete_create(self, tmp_path) -> None:
        # Hash differs (content edited in the same sync) AND the gone node has
        # no stored content to similarity-match against → no move. A node
        # with empty/None content can never be a similarity move source.
        old_path = tmp_path / "note.md"
        new_path = tmp_path / "renamed-note.md"
        new_path.write_text("EDITED body", encoding="utf-8")
        anchor = tmp_path / "anchor.md"  # keeps the physical-existence valve open
        anchor.write_text("anchor", encoding="utf-8")

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(old_path),
                    "entity_uid": "ue_ee90ef12ee90ef12",
                    "content_hash": _sha("original body"),
                },
                {
                    "file_path": str(anchor),
                    "entity_uid": "ue_0c0c0c0c0c0c0c0c",
                    "content_hash": "other",
                },
            ],
            live_uids=["ue_ee90ef12ee90ef12"],
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()
        backend.delete_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_ambiguous_identical_notes_never_matched(self, tmp_path) -> None:
        # Two gone rows share one hash with two new files → all skipped.
        new_a = tmp_path / "moved-a.md"
        new_b = tmp_path / "moved-b.md"
        new_a.write_text("duplicated template", encoding="utf-8")
        new_b.write_text("duplicated template", encoding="utf-8")
        shared = _file_hash(new_a)
        anchor = tmp_path / "anchor.md"  # keeps the physical-existence valve open
        anchor.write_text("anchor", encoding="utf-8")

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(tmp_path / "a.md"),
                    "entity_uid": "ue_0a0a0a0a0a0a0a0a",
                    "content_hash": shared,
                },
                {
                    "file_path": str(tmp_path / "b.md"),
                    "entity_uid": "ue_0b0b0b0b0b0b0b0b",
                    "content_hash": shared,
                },
                {
                    "file_path": str(anchor),
                    "entity_uid": "ue_0c0c0c0c0c0c0c0c",
                    "content_hash": "other",
                },
            ],
            live_uids=["ue_0a0a0a0a0a0a0a0a", "ue_0b0b0b0b0b0b0b0b"],
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_a, new_b])

        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()
        backend.delete_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_trivial_content_never_matched(self, tmp_path) -> None:
        # Whitespace-only files hash-collide meaninglessly — excluded.
        new_path = tmp_path / "empty-note.md"
        new_path.write_text("   \n\n  ", encoding="utf-8")
        anchor = tmp_path / "anchor.md"
        anchor.write_text("anchor", encoding="utf-8")

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(tmp_path / "old-empty.md"),
                    "entity_uid": "ue_0e0e0e0e0e0e0e0e",
                    "content_hash": _file_hash(new_path),
                },
                {
                    "file_path": str(anchor),
                    "entity_uid": "ue_0c0c0c0c0c0c0c0c",
                    "content_hash": "other",
                },
            ],
            live_uids=["ue_0e0e0e0e0e0e0e0e"],
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_dead_node_guard_skips_rewrite(self, tmp_path) -> None:
        # A stale row pointing at a hand-deleted node is not a move source.
        new_path = tmp_path / "renamed.md"
        new_path.write_text("body", encoding="utf-8")
        anchor = tmp_path / "anchor.md"
        anchor.write_text("anchor", encoding="utf-8")

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(tmp_path / "old.md"),
                    "entity_uid": "ue_0d0d0d0d0d0d0d0d",
                    "content_hash": _file_hash(new_path),
                },
                {
                    "file_path": str(anchor),
                    "entity_uid": "ue_0c0c0c0c0c0c0c0c",
                    "content_hash": "other",
                },
            ],
            live_uids=[],  # uid names no live node
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()
        backend.delete_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_authored_uid_move_already_reclaimed_is_not_a_candidate(self, tmp_path) -> None:
        # Regression guard: an authored-uid rename whose identity is already
        # claimed by the new tracked path (the existing uid-based moved/stale
        # split) is a STALE row, not a delete candidate — the hash pre-pass
        # must not double-handle it.
        new_path = tmp_path / "renamed" / "ku.thing.md"
        new_path.parent.mkdir()
        new_path.write_text("ku body", encoding="utf-8")
        old_path = tmp_path / "ku.thing.md"  # gone

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(old_path),
                    "entity_uid": "ku.thing",
                    "content_hash": _file_hash(new_path),
                },
                {
                    "file_path": str(new_path),
                    "entity_uid": "ku.thing",
                    "content_hash": _file_hash(new_path),
                },
            ],
            live_uids=["ku.thing"],
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()
        backend.delete_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_whole_folder_rename_still_detects_moves(self, tmp_path) -> None:
        # Codex #617: renaming EVERY tracked note at once makes all old paths
        # vanish — the physical-existence mass-deletion valve reads that as an
        # unmounted vault, but the valves are deletion-only and must not gate
        # move detection. The disambiguating evidence is the new files on
        # disk, which a real unmount cannot produce.
        new_a = tmp_path / "reorg" / "note-a.md"
        new_b = tmp_path / "reorg" / "note-b.md"
        new_a.parent.mkdir()
        new_a.write_text("unique body alpha", encoding="utf-8")
        new_b.write_text("unique body beta", encoding="utf-8")

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(tmp_path / "note-a.md"),
                    "entity_uid": "ue_0a0a0a0a0a0a0a0a",
                    "content_hash": _file_hash(new_a),
                },
                {
                    "file_path": str(tmp_path / "note-b.md"),
                    "entity_uid": "ue_0b0b0b0b0b0b0b0b",
                    "content_hash": _file_hash(new_b),
                },
            ],
            live_uids=["ue_0a0a0a0a0a0a0a0a", "ue_0b0b0b0b0b0b0b0b"],
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_a, new_b])

        assert result.is_ok
        assert {m.entity_uid for m in result.value.moves} == {
            "ue_0a0a0a0a0a0a0a0a",
            "ue_0b0b0b0b0b0b0b0b",
        }
        assert backend.update_ingestion_metadata.await_count == 2
        assert backend.delete_ingestion_metadata.await_count == 2

    @pytest.mark.asyncio
    async def test_rename_plus_edit_similarity_preserves_identity(self, tmp_path) -> None:
        # The Phase 2 case: rename + edit in ONE sync. Hash no longer
        # matches, but the gone node's stored body is ≥ threshold similar to
        # the new file's resolved content → tracker row rewritten under the
        # same uid, with the score carried on the FileMove.
        old_path = tmp_path / "feynman-technique.md"  # renamed away
        new_path = tmp_path / "feynman-method.md"
        edited_body = _LONG_BODY + " Added one trailing sentence after the rename."
        new_path.write_text(
            f"---\ntype: user_entry\ntitle: Feynman method\ntags: [learning]\n---\n{edited_body}",
            encoding="utf-8",
        )

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(old_path),
                    "entity_uid": "ue_ab12cd34ab12cd34",
                    "content_hash": _sha("frozen pre-rename file bytes"),
                }
            ],
            live_uids=["ue_ab12cd34ab12cd34"],
            entity_contents={"ue_ab12cd34ab12cd34": _LONG_BODY},
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert len(result.value.moves) == 1
        move = result.value.moves[0]
        assert (
            move.entity_uid == "ue_ab12cd34ab12cd34"
        )  # minted uid-less shape — the only sanctioned source
        assert move.old_path == str(old_path)
        assert move.new_path == str(new_path.resolve())
        assert move.similarity is not None
        assert SIMILARITY_MOVE_THRESHOLD <= move.similarity < 1.0
        # Same rewrite rails as exact moves: marked pending so a failed
        # ingest this run still retries next sync.
        (upsert,) = backend.update_ingestion_metadata.await_args.args[0]
        assert upsert == {
            "file_path": str(new_path.resolve()),
            "content_hash": _file_hash(new_path),
            "file_mtime": PENDING_MTIME,
            "entity_uid": "ue_ab12cd34ab12cd34",
            "authored_edges": [],
        }
        backend.delete_ingestion_metadata.assert_awaited_once_with([str(old_path)])

    @pytest.mark.asyncio
    async def test_genuinely_replaced_file_not_merged(self, tmp_path) -> None:
        # False-positive guard: delete note A + add unrelated note B in the
        # same sync — low similarity must NOT fuse their identities.
        old_path = tmp_path / "feynman-technique.md"
        new_path = tmp_path / "grocery-list.md"
        new_path.write_text(
            "---\ntype: user_entry\n---\n"
            "Grocery run for the week: oats, lentils, spinach, olive oil, "
            "and whatever citrus looks fresh at the market stand.",
            encoding="utf-8",
        )

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(old_path),
                    "entity_uid": "ue_ab12cd34ab12cd34",
                    "content_hash": _sha("frozen pre-rename file bytes"),
                }
            ],
            live_uids=["ue_ab12cd34ab12cd34"],
            entity_contents={"ue_ab12cd34ab12cd34": _LONG_BODY},
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()
        backend.delete_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_frontmatter_resolved_before_scoring(self, tmp_path) -> None:
        # TRAP (found shipping P1): the node's `content` is the resolved BODY,
        # but the on-disk file includes YAML frontmatter. The file must be
        # resolved the same way ingestion resolves it before scoring — this
        # fixture's frontmatter is bulky enough that scoring the raw file
        # text would fall below the threshold.
        old_path = tmp_path / "note.md"
        new_path = tmp_path / "note-renamed.md"
        frontmatter = (
            "---\n"
            "type: user_entry\n"
            "title: A note with a deliberately verbose frontmatter block\n"
            "tags: [alpha, beta, gamma, delta, epsilon, zeta, eta, theta]\n"
            "description: this block exists to dilute raw-text similarity\n"
            "aliases: [one, two, three, four, five, six, seven, eight]\n"
            "extra: padding padding padding padding padding padding padding\n"
            "more: padding padding padding padding padding padding padding\n"
            "---\n"
        )
        raw_file_text = frontmatter + _LONG_BODY
        new_path.write_text(raw_file_text, encoding="utf-8")
        # Premise: raw text scores below threshold, resolved body scores 1.0.
        assert similarity_score(_LONG_BODY, raw_file_text) < SIMILARITY_MOVE_THRESHOLD

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(old_path),
                    "entity_uid": "ue_bb34ef56bb34ef56",
                    "content_hash": _sha("frozen pre-rename file bytes"),
                }
            ],
            live_uids=["ue_bb34ef56bb34ef56"],
            entity_contents={"ue_bb34ef56bb34ef56": _LONG_BODY},
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert len(result.value.moves) == 1
        assert result.value.moves[0].similarity == 1.0

    @pytest.mark.asyncio
    async def test_explicit_empty_content_field_suppresses_matching(self, tmp_path) -> None:
        # `content: ""` in frontmatter suppresses body capture (key presence,
        # not truthiness — mirrors build_user_entry_request), so the resolved
        # comparison content is empty → never a similarity candidate.
        old_path = tmp_path / "note.md"
        new_path = tmp_path / "note-renamed.md"
        new_path.write_text(
            f'---\ntype: user_entry\ntitle: Suppressed\ncontent: ""\n---\n{_LONG_BODY}',
            encoding="utf-8",
        )

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(old_path),
                    "entity_uid": "ue_cc56ab78cc56ab78",
                    "content_hash": _sha("frozen pre-rename file bytes"),
                }
            ],
            live_uids=["ue_cc56ab78cc56ab78"],
            entity_contents={"ue_cc56ab78cc56ab78": _LONG_BODY},
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_yaml_file_never_a_similarity_candidate(self, tmp_path) -> None:
        # Similarity matching is markdown-only: uid-less notes are markdown;
        # YAML entity files author their uids and have no body to compare.
        old_path = tmp_path / "note.md"
        new_path = tmp_path / "note.yaml"
        new_path.write_text(f"title: whatever\ncontent: {_LONG_BODY}", encoding="utf-8")

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(old_path),
                    "entity_uid": "ue_dd78cd90dd78cd90",
                    "content_hash": _sha("frozen pre-rename file bytes"),
                }
            ],
            live_uids=["ue_dd78cd90dd78cd90"],
            entity_contents={"ue_dd78cd90dd78cd90": _LONG_BODY},
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])

        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_exact_and_similarity_moves_in_one_sync(self, tmp_path) -> None:
        # A pure rename and a rename+edit in the SAME sync: the exact pass
        # takes the hash match, the similarity pass takes the residual —
        # neither double-handles the other's candidate.
        pure_new = tmp_path / "pure-renamed.md"
        pure_new.write_text("stable body preserved verbatim by the rename", encoding="utf-8")
        edited_new = tmp_path / "edited-renamed.md"
        edited_new.write_text(
            f"---\ntype: user_entry\n---\n{_LONG_BODY} Small addition.", encoding="utf-8"
        )

        backend = _backend_for_moves(
            [
                {
                    "file_path": str(tmp_path / "pure.md"),
                    "entity_uid": "ue_1c1c1c1c1c1c1c1c",
                    "content_hash": _file_hash(pure_new),
                },
                {
                    "file_path": str(tmp_path / "edited.md"),
                    "entity_uid": "ue_ee90ef12ee90ef12",
                    "content_hash": _sha("frozen pre-rename file bytes"),
                },
            ],
            live_uids=["ue_1c1c1c1c1c1c1c1c", "ue_ee90ef12ee90ef12"],
            entity_contents={"ue_ee90ef12ee90ef12": _LONG_BODY},
        )
        tracker = IngestionTracker(backend)

        result = await tracker.detect_and_apply_moves(tmp_path, [pure_new, edited_new])

        assert result.is_ok
        by_uid = {move.entity_uid: move for move in result.value.moves}
        assert set(by_uid) == {"ue_1c1c1c1c1c1c1c1c", "ue_ee90ef12ee90ef12"}
        assert by_uid["ue_1c1c1c1c1c1c1c1c"].similarity is None  # exact hash — no score
        assert by_uid["ue_ee90ef12ee90ef12"].similarity is not None
        assert by_uid["ue_ee90ef12ee90ef12"].similarity >= SIMILARITY_MOVE_THRESHOLD
        assert backend.update_ingestion_metadata.await_count == 2
        assert backend.delete_ingestion_metadata.await_count == 2

    # ---- Codex #618 candidacy gates: similarity is uid-less-UserEntry-only ----

    async def _similarity_case(
        self,
        tmp_path,
        file_name: str,
        file_text: str,
        row_uid: str = "ue_aa11bb22aa11bb22",
        period_key: str | None = None,
    ):
        """One gone row (minted-uid unless overridden, content=_LONG_BODY) vs one new file."""
        new_path = tmp_path / file_name
        new_path.write_text(file_text, encoding="utf-8")
        backend = _backend_for_moves(
            [
                {
                    "file_path": str(tmp_path / "gone.md"),
                    "entity_uid": row_uid,
                    "content_hash": _sha("frozen pre-rename file bytes"),
                }
            ],
            live_uids=[row_uid],
            entity_contents={row_uid: _LONG_BODY},
            periods={row_uid: period_key} if period_key else None,
        )
        tracker = IngestionTracker(backend)
        result = await tracker.detect_and_apply_moves(tmp_path, [new_path])
        return result, backend

    @pytest.mark.asyncio
    async def test_authored_uid_new_file_never_a_destination(self, tmp_path) -> None:
        # Codex #618 P1: a new file carrying an authored `uid:` ignores the
        # rewritten row's uid at ingestion (uid_override wins) and re-stamps
        # the row — the gone node would be orphaned, never reconciled.
        result, backend = await self._similarity_case(
            tmp_path,
            "similar-but-authored.md",
            f"---\ntype: user_entry\nuid: moc.worldview\n---\n{_LONG_BODY} Small addition.",
        )
        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_bare_null_uid_still_a_destination(self, tmp_path) -> None:
        # Codex #618 round 3: a bare `uid:` parses to YAML null, which
        # build_user_entry_request treats as NO override — the prior
        # (rewritten) uid is still honored, so the file is safe to bridge.
        result, _backend = await self._similarity_case(
            tmp_path,
            "template-note.md",
            f"---\ntype: user_entry\nuid:\n---\n{_LONG_BODY} Small addition.",
        )
        assert result.is_ok
        assert len(result.value.moves) == 1
        assert result.value.moves[0].entity_uid == "ue_aa11bb22aa11bb22"

    @pytest.mark.asyncio
    async def test_empty_string_uid_still_a_destination(self, tmp_path) -> None:
        # `uid: ""` names nothing: build_user_entry_request honors the prior
        # (rewritten) uid exactly as for a bare `uid:`, so the file is safe
        # to bridge.
        result, _backend = await self._similarity_case(
            tmp_path,
            "empty-uid-note.md",
            f'---\ntype: user_entry\nuid: ""\n---\n{_LONG_BODY} Small addition.',
        )
        assert result.is_ok
        assert len(result.value.moves) == 1
        assert result.value.moves[0].entity_uid == "ue_aa11bb22aa11bb22"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("entry_kind", "period_field"),
        [
            ("daily", "date: 2026-07-12"),
            ("weekly", "week_of: 2026-W28"),
            ("monthly", "month_of: 2026-07"),
            ("quarterly", "quarter_of: 2026-Q3"),
            ("yearly", "year_of: 2026"),
        ],
    )
    async def test_periodic_new_file_never_a_destination(
        self, tmp_path, entry_kind: str, period_field: str
    ) -> None:
        # A periodic note derives its uid (``periodic_note_uid``) — it
        # never honors a prior uid, so rewriting a row toward it would orphan
        # the gone node. The gate reads PERIODIC_NOTE_KINDS, so every kind in
        # that vocabulary must be excluded, not just the original three.
        result, backend = await self._similarity_case(
            tmp_path,
            f"{entry_kind}-note.md",
            f"---\ntype: user_entry\nmetadata:\n  entry_kind: {entry_kind}\n"
            f"{period_field}\n---\n"
            f"{_LONG_BODY} Small addition.",
        )
        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_exercise_note_is_a_destination(self, tmp_path) -> None:
        # A vault note declaring an exercise is a living draft like any other
        # (R9) — it honors the prior uid, so a moved one keeps its node.
        result, _backend = await self._similarity_case(
            tmp_path,
            "exercise-note.md",
            "---\ntype: user_entry\nfulfills_exercise_uid: ex_12345678\n---\n"
            f"{_LONG_BODY} Small addition.",
        )
        assert result.is_ok
        assert len(result.value.moves) == 1
        assert result.value.moves[0].entity_uid == "ue_aa11bb22aa11bb22"

    @pytest.mark.asyncio
    async def test_non_user_entry_type_never_a_destination(self, tmp_path) -> None:
        # A `type: Ku` file routes through the curriculum pipeline, which
        # stamps its own uid over the rewritten row — gone node orphaned.
        result, backend = await self._similarity_case(
            tmp_path,
            "similar-ku.md",
            f"---\ntype: Ku\ntitle: Similar Ku\n---\n{_LONG_BODY} Small addition.",
        )
        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_retired_alias_type_never_a_destination(self, tmp_path) -> None:
        # Codex #618 round 4: ADR-054-retired type aliases (je_input,
        # je_output, exercise_submission) alias back to USER_ENTRY via
        # EntityType.from_string, but the ingestion detector REJECTS them —
        # such a file fails ingestion, so a rewritten row toward it would
        # keep the gone node alive forever. The gate uses the detector's own
        # verdict.
        result, backend = await self._similarity_case(
            tmp_path,
            "legacy-submission.md",
            f"---\ntype: exercise_submission\n---\n{_LONG_BODY} Small addition.",
        )
        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_authored_uid_gone_row_never_a_source(self, tmp_path) -> None:
        # Codex #618 P1, other direction: a gone AUTHORED identity is stable
        # across paths — bridging it onto a uid-less note would fuse the new
        # note into the deleted note's identity. Only a generated uid can be
        # a minted one, so the content fetch is not even attempted.
        result, backend = await self._similarity_case(
            tmp_path,
            "similar-note.md",
            f"---\ntype: user_entry\n---\n{_LONG_BODY} Small addition.",
            row_uid="ue.worldview",
        )
        assert result.is_ok
        assert result.value.moves == ()
        backend.get_entity_contents.assert_not_called()
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_periodic_gone_row_never_a_source(self, tmp_path) -> None:
        # A periodic note's uid derives from its period (``period_key``), so it
        # is stable across paths like an authored one. Its uid has the minted
        # shape — the node's period is what keeps it out.
        result, backend = await self._similarity_case(
            tmp_path,
            "similar-note.md",
            f"---\ntype: user_entry\n---\n{_LONG_BODY} Small addition.",
            row_uid=periodic_note_uid("daily", "user_mike", "2026-07-12"),
            period_key="2026-07-12",
        )
        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_note_with_no_period_is_a_source(self, tmp_path) -> None:
        # A note with no period — a periodic kind with no period field among
        # them — mints its uid (a plain living draft), so a moved one keeps
        # its node like any other.
        result, _backend = await self._similarity_case(
            tmp_path,
            "similar-note.md",
            f"---\ntype: user_entry\n---\n{_LONG_BODY} Small addition.",
        )
        assert result.is_ok
        assert [move.entity_uid for move in result.value.moves] == ["ue_aa11bb22aa11bb22"]

    @pytest.mark.asyncio
    async def test_list_frontmatter_skipped_not_fatal(self, tmp_path) -> None:
        # Codex #618 P2: valid-YAML-but-not-a-mapping frontmatter (a list)
        # must skip the file, not abort the whole sync with AttributeError.
        result, backend = await self._similarity_case(
            tmp_path,
            "list-frontmatter.md",
            f"---\n- alpha\n- beta\n---\n{_LONG_BODY} Small addition.",
        )
        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_new_file_over_the_size_limit_is_not_read(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The parse refuses a file over the limit unread; the move pass, which runs
        # before it, holds to the same limit. A file at the limit is read.
        over, at_limit = tmp_path / "over.md", tmp_path / "at-limit.md"
        for path, size in (
            (over, DEFAULT_MAX_FILE_SIZE_BYTES + 1),
            (at_limit, DEFAULT_MAX_FILE_SIZE_BYTES),
        ):
            with path.open("wb") as sparse:
                sparse.truncate(size)
        backend = _backend_for_moves(
            [
                {
                    "file_path": str(tmp_path / "gone.md"),
                    "entity_uid": "ue_0f0f0f0f0f0f0f0f",
                    "content_hash": _sha("body"),
                },
            ],
            live_uids=["ue_0f0f0f0f0f0f0f0f"],
        )
        read: list[str] = []

        def read_bytes(path: Path) -> bytes:
            read.append(path.name)
            return b"some other body"

        monkeypatch.setattr(Path, "read_bytes", read_bytes)

        result = await IngestionTracker(backend).plan_moves(tmp_path, [over, at_limit])

        assert result.is_ok
        assert result.value.moves == ()
        assert read == ["at-limit.md"]

    @pytest.mark.asyncio
    async def test_no_new_files_no_moves(self, tmp_path) -> None:
        anchor = tmp_path / "anchor.md"
        anchor.write_text("anchor", encoding="utf-8")
        backend = _backend_for_moves(
            [
                {
                    "file_path": str(tmp_path / "gone.md"),
                    "entity_uid": "ue_0f0f0f0f0f0f0f0f",
                    "content_hash": _sha("body"),
                },
                {
                    "file_path": str(anchor),
                    "entity_uid": "ue_0c0c0c0c0c0c0c0c",
                    "content_hash": "other",
                },
            ],
            live_uids=["ue_0f0f0f0f0f0f0f0f"],
        )
        tracker = IngestionTracker(backend)

        # The only file to process is already tracked (not new) → no move.
        result = await tracker.detect_and_apply_moves(tmp_path, [anchor])

        assert result.is_ok
        assert result.value.moves == ()
        backend.update_ingestion_metadata.assert_not_called()


class TestPendingRows:
    """A pending row (``PENDING_MTIME``) is re-ingested on its next sync, whatever its hash."""

    def test_a_pending_row_is_never_skipped_even_when_its_hash_matches(self, tmp_path) -> None:
        from datetime import datetime

        from core.services.ingestion.ingestion_tracker import FileIngestionMetadata

        note = tmp_path / "note.md"
        note.write_text("a note that persisted but must retry", encoding="utf-8")
        tracker = IngestionTracker(MagicMock())
        row = FileIngestionMetadata(
            file_path=str(note.resolve()),
            content_hash=_file_hash(note),  # the real hash — kept for move detection
            file_mtime=PENDING_MTIME,
            last_ingested_at=datetime.now(),
            entity_uid="ue_1b1b1b1b1b1b1b1b",
        )
        decision = tracker.needs_ingestion(note, row)
        assert decision.needs_ingestion
        assert decision.reason == "pending"

    def test_a_stamped_row_with_the_same_hash_is_skipped(self, tmp_path) -> None:
        from datetime import datetime

        from core.services.ingestion.ingestion_tracker import FileIngestionMetadata

        note = tmp_path / "note.md"
        note.write_text("an unchanged note", encoding="utf-8")
        row = FileIngestionMetadata(
            file_path=str(note.resolve()),
            content_hash=_file_hash(note),
            file_mtime=note.stat().st_mtime,
            last_ingested_at=datetime.now(),
            entity_uid="ue_1d1d1d1d1d1d1d1d",
        )
        assert not IngestionTracker(MagicMock()).needs_ingestion(note, row).needs_ingestion

    @pytest.mark.asyncio
    async def test_a_pending_row_keeps_the_real_hash_and_the_fingerprint(self, tmp_path) -> None:
        note = tmp_path / "note.md"
        note.write_text("a note that persisted but must retry", encoding="utf-8")
        backend = _backend_for_moves([], live_uids=[])
        result = await IngestionTracker(backend).update_ingestion_metadata_batch(
            [], pending=[(note, "ue_1b1b1b1b1b1b1b1b", None)]
        )
        assert result.is_ok
        (written,) = backend.update_ingestion_metadata.await_args.args[0]
        assert written == {
            "file_path": str(note.resolve()),
            "content_hash": _file_hash(note),
            "file_mtime": PENDING_MTIME,
            "entity_uid": "ue_1b1b1b1b1b1b1b1b",
            "authored_edges": None,  # the row's fingerprint is kept
        }

    @pytest.mark.asyncio
    async def test_a_pending_file_that_cannot_be_hashed_fails_the_stamp(self, tmp_path) -> None:
        """Its uid would be recorded nowhere: the caller says so, and no row is written."""
        stored, gone = tmp_path / "stored.md", tmp_path / "gone.md"
        stored.write_text("a note that persisted", encoding="utf-8")
        backend = _backend_for_moves([], live_uids=[])
        result = await IngestionTracker(backend).update_ingestion_metadata_batch(
            [(stored, "ue_1c1c1c1c1c1c1c1c", "hash", ())],
            pending=[(gone, "ue_1b1b1b1b1b1b1b1b", None)],
        )
        assert result.is_error
        backend.update_ingestion_metadata.assert_not_called()


# ---------------------------------------------------------------------------
# The title pass: a renamed personal Activity file, its title unchanged
# ---------------------------------------------------------------------------

_OWNER = "user_0a1b2c3d4e5f6a7b"
_GOAL_UID = "goal_1a1a1a1a1a1a1a1a"
_GOAL = "---\ntype: goal\ntitle: Learn to swim\nprogress_percentage: 10\n---\n\nSwim a length.\n"
_GOAL_EDITED = _GOAL.replace("progress_percentage: 10", "progress_percentage: 20")


def _title_backend(
    tracked_rows: list[dict],
    identities: dict[str, tuple[str | None, list[str], list[str]]],
) -> MagicMock:
    """``_backend_for_moves`` with every row owned by ``_OWNER`` and the title pass's read
    answering ``identities``: uid → (stored title, labels, owners); a uid absent names no node."""
    backend = _backend_for_moves(
        tracked_rows, live_uids=[row["entity_uid"] for row in tracked_rows]
    )
    backend.get_entity_owner_uids = AsyncMock(
        return_value=Result.ok(
            [{"uid": row["entity_uid"], "user_uid": _OWNER} for row in tracked_rows]
        )
    )

    def _identities_for(uids: list[str]) -> Result[list[dict]]:
        return Result.ok(
            [
                {"uid": uid, "title": title, "labels": labels, "owners": owners}
                for uid in uids
                if uid in identities
                for title, labels, owners in [identities[uid]]
            ]
        )

    backend.get_rename_identities = AsyncMock(side_effect=_identities_for)
    return backend


def _gone(tmp_path: Path, name: str, uid: str = _GOAL_UID) -> dict:
    return {"file_path": str(tmp_path / name), "entity_uid": uid, "content_hash": _sha(name)}


def _a_goal(title: str | None = "Learn to swim", owners: list[str] | None = None):
    return (title, ["Entity", "Goal"], [_OWNER] if owners is None else owners)


class TestTitleMoves:
    """``plan_moves``' title pass, over a mocked backend and real files."""

    async def _plan(
        self,
        tmp_path: Path,
        new_files: dict[str, str],
        *,
        gone: list[dict] | None = None,
        identities: dict | None = None,
        owner_uid: str | None = _OWNER,
        owner_only: bool = True,
        wall_folders: frozenset[str] | None = None,
    ):
        paths = []
        for name, text in new_files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            paths.append(path)
        backend = _title_backend(
            [_gone(tmp_path, "notes/learn-to-swim.md")] if gone is None else gone,
            {_GOAL_UID: _a_goal()} if identities is None else identities,
        )
        result = await IngestionTracker(backend).plan_moves(
            tmp_path,
            paths,
            owner_uid=owner_uid,
            owner_only=owner_only,
            wall_folders=wall_folders,
        )
        assert result.is_ok, result
        return result.value.moves, backend

    @pytest.mark.asyncio
    async def test_a_gone_goal_and_a_new_goal_file_of_its_title_are_paired(self, tmp_path) -> None:
        moves, backend = await self._plan(tmp_path, {"notes/swimming.md": _GOAL_EDITED})

        assert [(move.line, move.entity_uid) for move in moves] == [
            ("notes/learn-to-swim.md → notes/swimming.md (same title)", _GOAL_UID)
        ]
        assert moves[0].same_title and moves[0].similarity is None
        backend.get_rename_identities.assert_awaited_once_with([_GOAL_UID])

    @pytest.mark.asyncio
    async def test_a_byte_copy_is_the_hash_pass_and_reads_no_title(self, tmp_path) -> None:
        gone = {**_gone(tmp_path, "notes/learn-to-swim.md"), "content_hash": _sha(_GOAL)}

        moves, backend = await self._plan(tmp_path, {"notes/swimming.md": _GOAL}, gone=[gone])

        assert [move.line for move in moves] == ["notes/learn-to-swim.md → notes/swimming.md"]
        backend.get_rename_identities.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("new_files", "kwargs"),
        [
            pytest.param(
                {"notes/swimming.md": _GOAL_EDITED}, {"owner_only": False}, id="content-vault"
            ),
            pytest.param({"notes/swimming.md": _GOAL_EDITED}, {"owner_uid": None}, id="no-owner"),
            pytest.param(
                {"notes/swimming.md": "---\ntype: goal\n---\n\nSwim.\n"}, {}, id="no-title-line"
            ),
            pytest.param(
                {"notes/swimming.md": "---\ntype: goal\nname: Learn to swim\n---\n\nSwim.\n"},
                {},
                id="a-name-line",
            ),
            pytest.param(
                {"notes/swimming.md": "---\ntype: goal\ntitle: '  '\n---\n"}, {}, id="blank"
            ),
            pytest.param(
                {"notes/swimming.md": "---\ntype: goal\ntitle: 2026-08-23\n---\n"}, {}, id="a-date"
            ),
            pytest.param(
                {"notes/swimming.md": "---\ntype: goal\ntitle: [Learn to swim]\n---\n"},
                {},
                id="a-list",
            ),
            pytest.param(
                {
                    "notes/swimming.md": "---\ntype: user_entry\ntitle: Learn to swim\n---\nA note.\n"
                },
                {},
                id="a-note",
            ),
            pytest.param(
                {"notes/swimming.md": "---\ntype: life_path\ntitle: Learn to swim\n---\n"},
                {},
                id="a-life-path",
            ),
            pytest.param(
                {"notes/swimming.md": "---\ntype: goal\ntitle: Learn to swim\nx: [1\n---\n"},
                {},
                id="frontmatter-that-cannot-be-read",
            ),
            pytest.param(
                {"notes/swimming.md": _GOAL_EDITED.replace("progress", "uid:\nprogress")},
                {},
                id="only-a-file-with-a-uid-key",
            ),
            pytest.param(
                {"notes/swimming.md": _GOAL_EDITED, "notes/swim-2.md": _GOAL_EDITED + "More.\n"},
                {},
                id="two-new-files-with-the-title",
            ),
            pytest.param(
                {
                    "notes/swimming.md": _GOAL_EDITED,
                    "notes/swim-2.md": _GOAL_EDITED.replace("progress", "uid: goal.x\nprogress"),
                },
                {},
                id="a-tie-with-a-file-the-sync-refuses",
            ),
            pytest.param(
                {"notes/learn-to-swim.md": _GOAL, "notes/swimming.md": _GOAL_EDITED},
                {},
                id="the-gone-file-is-on-disk",
            ),
            pytest.param(
                {"notes/swimming.md": _GOAL_EDITED},
                {"wall_folders": frozenset({"other"})},
                id="the-gone-file-is-outside-the-wall",
            ),
        ],
    )
    async def test_no_pair_and_no_title_read(self, tmp_path, new_files, kwargs) -> None:
        if "notes/learn-to-swim.md" in new_files:
            # Still on disk (walled where it is), and not one of the files to process.
            (tmp_path / "notes").mkdir(parents=True, exist_ok=True)
            (tmp_path / "notes/learn-to-swim.md").write_text(_GOAL, encoding="utf-8")
            new_files = {k: v for k, v in new_files.items() if k != "notes/learn-to-swim.md"}

        moves, backend = await self._plan(tmp_path, new_files, **kwargs)

        assert moves == ()
        backend.get_rename_identities.assert_not_called()

    @pytest.mark.asyncio
    async def test_inside_the_wall_the_gone_file_is_paired(self, tmp_path) -> None:
        moves, _ = await self._plan(
            tmp_path, {"notes/swimming.md": _GOAL_EDITED}, wall_folders=frozenset({"notes"})
        )

        assert [move.entity_uid for move in moves] == [_GOAL_UID]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("identities", "gone"),
        [
            pytest.param({_GOAL_UID: _a_goal("Learn to Swim")}, None, id="the-case-differs"),
            pytest.param({_GOAL_UID: _a_goal("Learn to swim well")}, None, id="another-title"),
            pytest.param({_GOAL_UID: _a_goal(None)}, None, id="the-node-has-no-title"),
            pytest.param({}, None, id="the-node-is-gone"),
            pytest.param(
                {_GOAL_UID: ("Learn to swim", ["Entity", "Task"], [_OWNER])}, None, id="a-task-node"
            ),
            pytest.param(
                {_GOAL_UID: ("Learn to swim", ["Entity", "UserEntry"], [_OWNER])},
                None,
                id="a-note-node",
            ),
            pytest.param(
                {
                    _GOAL_UID: _a_goal(),
                    "goal_2b2b2b2b2b2b2b2b": _a_goal(),
                },
                "two",
                id="two-gone-goals-with-the-title",
            ),
        ],
    )
    async def test_read_and_no_pair(self, tmp_path, identities, gone) -> None:
        rows = (
            [
                _gone(tmp_path, "notes/a.md"),
                _gone(tmp_path, "notes/b.md", "goal_2b2b2b2b2b2b2b2b"),
            ]
            if gone == "two"
            else None
        )

        moves, backend = await self._plan(
            tmp_path, {"notes/swimming.md": _GOAL_EDITED}, gone=rows, identities=identities
        )

        assert moves == ()
        backend.get_rename_identities.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_an_ordinary_sync_makes_no_title_read(self, tmp_path) -> None:
        """A note renamed with an edit, beside a goal: nothing for the title pass to read."""
        moves, backend = await self._plan(
            tmp_path,
            {"notes/breathing.md": f"---\ntype: user_entry\n---\n{_LONG_BODY} Small addition."},
            gone=[_gone(tmp_path, "notes/old-breathing.md", "ue_aa11bb22aa11bb22")],
        )

        assert moves == ()
        backend.get_rename_identities.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("labels", "owners"),
        [
            pytest.param(["Entity", "Goal"], [_OWNER], id="the-owners-goal"),
            pytest.param(["Entity", "Task"], [_OWNER], id="another-kind"),
            pytest.param(["Entity", "Goal"], [_OWNER, "user_9f9f9f9f9f9f9f9f"], id="two-owners"),
            pytest.param(["Entity", "Goal"], ["user_9f9f9f9f9f9f9f9f"], id="another-owner"),
            pytest.param(["Entity", "Goal"], [], id="no-owner"),
        ],
    )
    async def test_a_pair_is_made_exactly_when_the_parse_keeps_the_uid(
        self, tmp_path, labels, owners
    ) -> None:
        """The title pass and the parse read one rule: a pair whose uid the parse would refuse
        would leave the old node with no tracker row, never deleted."""
        moves, _ = await self._plan(
            tmp_path,
            {"notes/swimming.md": _GOAL_EDITED},
            identities={_GOAL_UID: ("Learn to swim", labels, owners)},
        )
        tracked = TrackedIdentity(uid=_GOAL_UID, labels=frozenset(labels), owners=frozenset(owners))
        kept = (
            personal_file_uid(EntityType.GOAL, tmp_path / "notes/swimming.md", _OWNER, tracked)
            == _GOAL_UID
        )

        assert bool(moves) == kept

    @pytest.mark.asyncio
    async def test_the_pre_pass_re_points_the_row_for_a_title_pair(self, tmp_path) -> None:
        new_path = tmp_path / "notes/swimming.md"
        new_path.parent.mkdir(parents=True)
        new_path.write_text(_GOAL_EDITED, encoding="utf-8")
        backend = _title_backend(
            [_gone(tmp_path, "notes/learn-to-swim.md")], {_GOAL_UID: _a_goal()}
        )

        result = await IngestionTracker(backend).detect_and_apply_moves(
            tmp_path, [new_path], owner_uid=_OWNER, owner_only=True
        )

        assert result.is_ok
        (written,) = backend.update_ingestion_metadata.await_args.args[0]
        assert (written["file_path"], written["entity_uid"], written["file_mtime"]) == (
            str(new_path),
            _GOAL_UID,
            PENDING_MTIME,
        )
        backend.delete_ingestion_metadata.assert_awaited_once_with(
            [str(tmp_path / "notes/learn-to-swim.md")]
        )

    def test_a_title_pair_is_named_so(self) -> None:
        move = FileMove(
            old_path="/v/a.md",
            new_path="/v/b.md",
            entity_uid=_GOAL_UID,
            display_old="a.md",
            display_new="b.md",
            same_title=True,
        )

        assert move.line == "a.md → b.md (same title)"

    @pytest.mark.asyncio
    async def test_a_failed_title_read_keeps_the_hash_pair_and_warns(self, tmp_path) -> None:
        habit = "---\ntype: habit\ntitle: Stretch\n---\n\nTen minutes.\n"
        copy = {
            **_gone(tmp_path, "notes/stretch.md", "habit_2b2b2b2b2b2b2b2b"),
            "content_hash": _sha(habit),
        }
        gone = [_gone(tmp_path, "notes/learn-to-swim.md"), copy]
        files = {"notes/swimming.md": _GOAL_EDITED, "notes/stretching.md": habit}
        paths = []
        for name, text in files.items():
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).write_text(text, encoding="utf-8")
            paths.append(tmp_path / name)
        backend = _title_backend(gone, {})
        backend.get_rename_identities = AsyncMock(
            return_value=Result.fail(Errors.database(operation="title read", message="down"))
        )

        result = await IngestionTracker(backend).plan_moves(
            tmp_path, paths, owner_uid=_OWNER, owner_only=True
        )

        assert result.is_ok
        assert [move.line for move in result.value.moves] == [
            "notes/stretch.md → notes/stretching.md"
        ]
        assert result.value.warnings == (TITLE_PASS_FAILED,)
        assert "down" not in TITLE_PASS_FAILED and "title read" not in TITLE_PASS_FAILED


# ---------------------------------------------------------------------------
# The path a moved file left: a new file there skips the moved file's uid
# ---------------------------------------------------------------------------


class TestAPathAMovedFileLeft:
    """``personal_file_uid``'s sequence and ``read_uids_held_elsewhere``'s rounds."""

    def _sequence(self, path: Path, steps: int) -> list[str]:
        canonical = str(path.resolve())
        return [hashed_uid("goal", _OWNER, canonical)] + [
            hashed_uid("goal", _OWNER, canonical, str(n)) for n in range(1, steps)
        ]

    @pytest.mark.parametrize("held", [0, 1, 2])
    def test_the_first_uid_of_the_path_no_other_row_holds(self, tmp_path, held) -> None:
        path = tmp_path / "goals/a.md"
        sequence = self._sequence(path, 3)

        uid = personal_file_uid(
            EntityType.GOAL, path, _OWNER, None, held_elsewhere=frozenset(sequence[:held])
        )

        assert uid == sequence[held]

    def test_a_kept_row_is_kept_whatever_is_held(self, tmp_path) -> None:
        path = tmp_path / "goals/a.md"
        tracked = TrackedIdentity(
            uid=_GOAL_UID, labels=frozenset({"Entity", "Goal"}), owners=frozenset({_OWNER})
        )

        uid = personal_file_uid(
            EntityType.GOAL, path, _OWNER, tracked, held_elsewhere=frozenset({_GOAL_UID})
        )

        assert uid == _GOAL_UID

    @staticmethod
    def _tracker(holders: dict[str, set[str]]) -> MagicMock:
        """A tracker whose rows hold ``holders``: uid → the canonical paths holding it."""
        tracker = MagicMock()

        def _paths(uids: list[str]) -> Result[dict[str, frozenset[str]]]:
            return Result.ok({uid: frozenset(holders[uid]) for uid in uids if uid in holders})

        tracker.tracked_uid_paths = AsyncMock(side_effect=_paths)
        return tracker

    @pytest.mark.asyncio
    async def test_no_files_no_read(self) -> None:
        tracker = self._tracker({})

        held = await read_uids_held_elsewhere(tracker, [], _OWNER, {})

        assert held.is_ok and held.value == frozenset()
        tracker.tracked_uid_paths.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_row_kept_for_a_type_reads_only_the_other_types(self, tmp_path) -> None:
        path = tmp_path / "goals/a.md"
        tracker = self._tracker({})
        kept = TrackedIdentity(
            uid=_GOAL_UID, labels=frozenset({"Entity", "Goal"}), owners=frozenset({_OWNER})
        )

        await read_uids_held_elsewhere(tracker, [path], _OWNER, {str(path.resolve()): kept})

        (read,) = [call.args[0] for call in tracker.tracked_uid_paths.await_args_list]
        assert len(read) == len(MINTED_IDENTITY_TYPES) - 1
        assert self._sequence(path, 1)[0] not in read

    @pytest.mark.parametrize(
        "row",
        [
            None,
            TrackedIdentity(uid="task_3c3c3c3c3c3c3c3c", labels=frozenset(), owners=frozenset()),
        ],
        ids=["no-row", "a-row-not-kept"],
    )
    @pytest.mark.asyncio
    async def test_each_round_reads_the_next_uid_of_one_held_elsewhere(self, tmp_path, row) -> None:
        path = tmp_path / "goals/a.md"
        sequence = self._sequence(path, 3)
        tracker = self._tracker({uid: {"/v/moved.md"} for uid in sequence[:2]})
        identities = {} if row is None else {str(path.resolve()): row}

        held = await read_uids_held_elsewhere(tracker, [path], _OWNER, identities)

        assert held.is_ok and held.value == frozenset(sequence[:2])
        rounds = [call.args[0] for call in tracker.tracked_uid_paths.await_args_list]
        assert [len(uids) for uids in rounds] == [len(MINTED_IDENTITY_TYPES), 1, 1]
        assert rounds[1:] == [[sequence[1]], [sequence[2]]]
        assert (
            personal_file_uid(EntityType.GOAL, path, _OWNER, row, held_elsewhere=held.value)
            == sequence[2]
        )

    @pytest.mark.asyncio
    async def test_the_files_own_row_is_not_elsewhere(self, tmp_path) -> None:
        path = tmp_path / "goals/a.md"
        sequence = self._sequence(path, 2)
        canonical = str(path.resolve())
        tracker = self._tracker({sequence[0]: {canonical}})
        gone = TrackedIdentity(uid=sequence[0], labels=frozenset(), owners=frozenset())

        held = await read_uids_held_elsewhere(tracker, [path], _OWNER, {canonical: gone})

        assert held.is_ok and held.value == frozenset()
        assert (
            personal_file_uid(EntityType.GOAL, path, _OWNER, gone, held_elsewhere=held.value)
            == sequence[0]
        )

    @pytest.mark.asyncio
    async def test_a_failed_read_fails(self, tmp_path) -> None:
        tracker = MagicMock()
        tracker.tracked_uid_paths = AsyncMock(
            return_value=Result.fail(Errors.database(operation="tracked uids", message="down"))
        )

        held = await read_uids_held_elsewhere(tracker, [tmp_path / "goals/a.md"], _OWNER, {})

        assert held.is_error
