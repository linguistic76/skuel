"""
Move Detection - Content Matching for Uid-Less Vault Renames
=============================================================

Pure matching logic for the move-detection pre-pass
(``IngestionTracker.plan_moves``, applied by ``detect_and_apply_moves``), two
strategies in sequence:

- **Phase 1 — exact hash**: a gone tracked row and a new untracked file
  sharing a SHA-256 1:1 is a pure rename — the tracker row is rewritten
  (old path → new path, same uid) so the #616 path-keyed upsert channel
  reuses the uid instead of delete+creating.
- **Phase 2 — lexical similarity** over Phase 1's residual (the
  still-unmatched delete-candidate rows vs still-unmatched new files):
  a rename + edit in one sync changes the hash, so the gone node's
  last-ingested body (``UserEntry.content``) is compared against the new
  file's resolved on-disk content with word-shingle Jaccard, and only a
  MUTUAL best match at or above ``SIMILARITY_MOVE_THRESHOLD`` is a move.
  Everything else stays delete+create — a missed move is the safe
  failure; a wrong merge silently fuses two notes' identities.

The pre-pass's third pass, a personal Activity file paired by its unchanged
title, reads the graph and lives in the tracker
(``IngestionTracker._detect_title_moves``).

Contract: docs/roadmap/done/hash-assisted-move-detection.md
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


@dataclass(frozen=True)
class MoveCandidate:
    """A would-be-deleted tracked row: gone from disk, uid unclaimed — move source."""

    file_path: str  # canonical absolute path (tracker key form)
    entity_uid: str
    content_hash: str  # last-ingested SHA-256
    # The row's frontmatter edge fingerprint — re-keyed with the row on a move so
    # the file's next ingest can still retract what it dropped.
    authored_edges: tuple[str, ...] = ()
    # Post-write SHA-256 recorded when SKUEL's outbound pass modified the file
    # since its last ingest; None once the file is next ingested.
    written_hash: str | None = None

    def candidate_hashes(self) -> tuple[str, ...]:
        """Distinct non-empty content hashes this row may match on disk."""
        hashes: list[str] = []
        if self.content_hash:
            hashes.append(self.content_hash)
        if self.written_hash and self.written_hash not in hashes:
            hashes.append(self.written_hash)
        return tuple(hashes)


@dataclass(frozen=True)
class NewFileCandidate:
    """An untracked file the current sync will ingest — move destination."""

    file_path: str  # canonical absolute path (tracker key form)
    content_hash: str  # on-disk SHA-256, computed at pre-pass time


@dataclass(frozen=True)
class MovePair:
    """An unambiguous 1:1 hash match: ``row``'s identity moves to ``new_file``."""

    row: MoveCandidate
    new_file: NewFileCandidate


@dataclass(frozen=True)
class HashMatchResult:
    """Outcome of exact-hash matching, residual included (Phase 2 seam)."""

    pairs: tuple[MovePair, ...] = ()
    # One message per hash shared by 2+ gone rows or 2+ new files — those
    # fall back to delete+create (a wrong merge fuses two notes' identities;
    # a missed move is the safe failure).
    ambiguous: tuple[str, ...] = ()
    # Unmatched candidates on both sides — the similarity pass's input.
    residual_rows: tuple[MoveCandidate, ...] = ()
    residual_files: tuple[NewFileCandidate, ...] = ()


def match_moves_by_hash(
    delete_candidates: Sequence[MoveCandidate],
    new_files: Sequence[NewFileCandidate],
) -> HashMatchResult:
    """Pair gone rows with new files by exact content hash — 1:1 matches only.

    A gone row matches a new file when the file's SHA-256 equals either the
    row's last-ingested ``content_hash`` or its post-write ``written_hash``. A
    pair is accepted iff the hash is claimed by exactly one gone row and
    exactly one new file, AND that row matches no other new file through its
    other hash. Any ambiguity (2+ rows or 2+ files on a hash, or one row
    matching 2+ distinct new files across its pre-write and post-write hashes)
    is skipped with a message. Pure ``content_hash`` collisions stay in the
    residual for Phase 2; ambiguities involving a ``written_hash`` are excluded
    from the residual because stored node bodies hold pre-write text, so
    Phase 2 similarity would asymmetrically favor the pre-write side instead
    of abstaining. Trivial-content filtering (empty / whitespace-only files)
    is the caller's job — this function assumes every candidate already
    carries a meaningful hash.
    """
    rows_by_hash: dict[str, list[MoveCandidate]] = {}
    for row in delete_candidates:
        for candidate_hash in row.candidate_hashes():
            rows_by_hash.setdefault(candidate_hash, []).append(row)
    files_by_hash: dict[str, list[NewFileCandidate]] = {}
    for new_file in new_files:
        files_by_hash.setdefault(new_file.content_hash, []).append(new_file)

    ambiguous: list[str] = []
    ambiguous_hashes: set[str] = set()
    excluded_row_paths: set[str] = set()
    excluded_hashes: set[str] = set()

    for content_hash, rows in rows_by_hash.items():
        files = files_by_hash.get(content_hash)
        if not files:
            continue
        if len(rows) > 1 or len(files) > 1:
            ambiguous_hashes.add(content_hash)
            ambiguous.append(
                f"content hash {content_hash[:12]}… shared by {len(rows)} deleted "
                f"and {len(files)} new file(s) — ambiguous, falling back to "
                "delete+create"
            )
            if any(
                row.written_hash == content_hash and row.content_hash != content_hash
                for row in rows
            ):
                excluded_row_paths.update(row.file_path for row in rows)
                excluded_hashes.add(content_hash)

    ambiguous_row_paths: set[str] = set()
    for row in delete_candidates:
        matching_hashes = [h for h in row.candidate_hashes() if files_by_hash.get(h)]
        if len(matching_hashes) > 1:
            matched_file_count = sum(len(files_by_hash[h]) for h in matching_hashes)
            ambiguous.append(
                f"gone row {row.file_path} matches {matched_file_count} new files across "
                "pre-write and post-write hashes — ambiguous, falling back to "
                "delete+create"
            )
            ambiguous_row_paths.add(row.file_path)
            excluded_row_paths.add(row.file_path)
            excluded_hashes.update(matching_hashes)

    pairs: list[MovePair] = []
    matched_row_paths: set[str] = set()
    matched_file_paths: set[str] = set()

    for content_hash, rows in rows_by_hash.items():
        if content_hash in ambiguous_hashes:
            continue
        files = files_by_hash.get(content_hash)
        if not files:
            continue
        row = rows[0]
        new_file = files[0]
        if row.file_path in ambiguous_row_paths:
            continue
        pairs.append(MovePair(row=row, new_file=new_file))
        matched_row_paths.add(row.file_path)
        matched_file_paths.add(new_file.file_path)

    return HashMatchResult(
        pairs=tuple(pairs),
        ambiguous=tuple(ambiguous),
        residual_rows=tuple(
            row
            for row in delete_candidates
            if row.file_path not in matched_row_paths and row.file_path not in excluded_row_paths
        ),
        residual_files=tuple(
            new_file
            for new_file in new_files
            if new_file.file_path not in matched_file_paths
            and new_file.content_hash not in excluded_hashes
        ),
    )


# Phase 2 crux — bias HIGH: a false positive silently fuses two notes'
# identities, a false negative just falls back to delete+create (today's
# behavior). Tuned on the live vault, not guessed: the real false-positive
# band is near-duplicate note FAMILIES (draft copies of one note), which
# score up to ~0.77 — genuinely unrelated notes stay ≤ ~0.08 — while a
# one-added-sentence edit scores ~0.75-0.81 on short notes and ≥ ~0.83 on
# longer ones. 0.8 sits just above the duplicate band; the price is missed
# moves on heavily-edited short notes, the safe failure. Full measurement:
# /docs/patterns/UNIFIED_INGESTION_GUIDE.md § "Threshold rationale".
SIMILARITY_MOVE_THRESHOLD = 0.8

# Word-shingle width for the Jaccard scorer. Trigrams capture phrasing and
# order (resistant to common-word inflation).
_SHINGLE_SIZE = 3

# Minimum tokens PER SIDE for a similarity score to mean anything (Codex
# #618): a tiny body ("done", "todo review") carries no identity evidence —
# two unrelated notes sharing it would score 1.0 and fuse. Below the floor
# the scorer abstains (0.0) and the sync falls back to delete+create, the
# safe failure. 10 is well under real notes (shortest in the live-vault
# measurement: 20 tokens) while killing trivia collisions.
_MIN_TOKENS = 10


@dataclass(frozen=True)
class SimilarityPair:
    """A mutual-best similarity match: ``row``'s identity moves to ``new_file``."""

    row: MoveCandidate
    new_file: NewFileCandidate
    score: float


@dataclass(frozen=True)
class SimilarityMatchResult:
    """Outcome of mutual-best similarity matching over the exact-hash residual."""

    pairs: tuple[SimilarityPair, ...] = ()
    # One message per candidate whose top score was tied between 2+ partners —
    # no unique best means no mutual agreement, so it abstains (delete+create).
    ambiguous: tuple[str, ...] = ()


def _shingle_set(tokens: list[str], width: int) -> frozenset[tuple[str, ...]]:
    """All ``width``-word shingles of a token sequence."""
    return frozenset(tuple(tokens[i : i + width]) for i in range(len(tokens) - width + 1))


def similarity_score(a: str, b: str) -> float:
    """Jaccard similarity of the two texts' word shingles, in [0.0, 1.0].

    Both sides must be comparable forms — the caller resolves frontmatter
    (explicit ``content:`` wins, else the markdown body) exactly the way
    ingestion does before scoring; this function only normalizes case and
    whitespace (``str.split()`` collapses all whitespace runs, so reflowed
    markdown scores identically). When either side is shorter than
    ``_MIN_TOKENS`` the scorer ABSTAINS (returns 0.0): a tiny body carries
    no identity evidence, and two unrelated notes sharing one would
    otherwise score 1.0 and fuse.
    """
    tokens_a = a.lower().split()
    tokens_b = b.lower().split()
    if min(len(tokens_a), len(tokens_b)) < _MIN_TOKENS:
        return 0.0
    set_a = _shingle_set(tokens_a, _SHINGLE_SIZE)
    set_b = _shingle_set(tokens_b, _SHINGLE_SIZE)
    intersection = len(set_a & set_b)
    if intersection == 0:
        return 0.0
    return intersection / len(set_a | set_b)


def _unique_best(scores_by_index: dict[int, float]) -> int | None:
    """Index with the strictly highest score, or None on empty/tied top."""
    if not scores_by_index:
        return None
    best_score = max(scores_by_index.values())
    winners = [idx for idx, score in scores_by_index.items() if score == best_score]
    return winners[0] if len(winners) == 1 else None


def match_moves_by_similarity(
    rows: Sequence[tuple[MoveCandidate, str]],
    new_files: Sequence[tuple[NewFileCandidate, str]],
    threshold: float = SIMILARITY_MOVE_THRESHOLD,
) -> SimilarityMatchResult:
    """Pair gone rows with new files by mutual-best lexical similarity.

    Each candidate arrives with its comparison content: the row's is the gone
    node's last-ingested body (``UserEntry.content``), the file's is the resolved
    on-disk content (frontmatter handled the way ingestion resolves it). A
    (row R, file F) pair is a move iff F is R's unique best match AND R is F's
    unique best match AND their score ≥ ``threshold`` — git-style two-way
    agreement, so a wrong merge needs two coinciding errors, not one lucky
    score. A tied top score on either side abstains (reported in
    ``ambiguous``); every unpaired candidate stays delete+create.
    """
    eligible: dict[tuple[int, int], float] = {}
    for i, (_, row_content) in enumerate(rows):
        for j, (_, file_content) in enumerate(new_files):
            score = similarity_score(row_content, file_content)
            if score >= threshold:
                eligible[(i, j)] = score

    best_file_for_row = {
        i: _unique_best({j: s for (ri, j), s in eligible.items() if ri == i})
        for i in range(len(rows))
    }
    best_row_for_file = {
        j: _unique_best({i: s for (i, fj), s in eligible.items() if fj == j})
        for j in range(len(new_files))
    }

    pairs: list[SimilarityPair] = []
    ambiguous: list[str] = []
    for i, (row, _) in enumerate(rows):
        best_j = best_file_for_row[i]
        if best_j is None:
            if any(ri == i for (ri, _fj) in eligible):
                ambiguous.append(
                    f"similarity top score for gone row {row.file_path} is tied "
                    "between multiple new files — ambiguous, falling back to "
                    "delete+create"
                )
            continue
        if best_row_for_file[best_j] != i:
            continue
        pairs.append(
            SimilarityPair(row=row, new_file=new_files[best_j][0], score=eligible[(i, best_j)])
        )
    for j, (new_file, _) in enumerate(new_files):
        if best_row_for_file[j] is None and any(fj == j for (_ri, fj) in eligible):
            ambiguous.append(
                f"similarity top score for new file {new_file.file_path} is tied "
                "between multiple gone rows — ambiguous, falling back to "
                "delete+create"
            )

    return SimilarityMatchResult(pairs=tuple(pairs), ambiguous=tuple(ambiguous))


__all__ = [
    "SIMILARITY_MOVE_THRESHOLD",
    "HashMatchResult",
    "MoveCandidate",
    "MovePair",
    "NewFileCandidate",
    "SimilarityMatchResult",
    "SimilarityPair",
    "match_moves_by_hash",
    "match_moves_by_similarity",
    "similarity_score",
]
