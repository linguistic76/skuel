"""Unit tests for ``vault_id_line_matches_base`` — per-line outbound base guard."""

from __future__ import annotations

from core.ports.vault_bridge_protocol import vault_id_line_matches_base

VAULT_ID = "sk_a1b2c3"


class TestVaultIdLineMatchesBase:
    """Line selector and verbatim equality against ``EXTRACTED_FROM.source_line``."""

    def test_exact_match_lf(self) -> None:
        base = f"- [ ] Pay rent 📅 2026-08-01 🆔 {VAULT_ID}"
        content = f"# Daily\n\n{base}\n- [ ] Other task 🆔 sk_other1\n"
        assert vault_id_line_matches_base(content, VAULT_ID, base) is True

    def test_exact_match_crlf(self) -> None:
        base = f"- [ ] Pay rent 📅 2026-08-01 🆔 {VAULT_ID}"
        content = f"# Daily\r\n\r\n{base}\r\n"
        assert vault_id_line_matches_base(content, VAULT_ID, base) is True

    def test_exact_match_without_trailing_newline(self) -> None:
        base = f"- [x] Pay rent 🆔 {VAULT_ID} ✅ 2026-08-01"
        assert vault_id_line_matches_base(base, VAULT_ID, base) is True

    def test_exact_match_preserves_trailing_spaces_in_base(self) -> None:
        base = f"- [ ] Pay rent 🆔 {VAULT_ID}   "
        assert vault_id_line_matches_base(f"{base}\n", VAULT_ID, base) is True
        assert (
            vault_id_line_matches_base(f"- [ ] Pay rent 🆔 {VAULT_ID}\n", VAULT_ID, base) is False
        )

    def test_variation_selector_on_id_matches_when_identical(self) -> None:
        base = f"- [ ] Pay rent 🆔️ {VAULT_ID}"
        assert vault_id_line_matches_base(f"{base}\n", VAULT_ID, base) is True

    def test_refused_unchecked_dateless_edit_does_not_match(self) -> None:
        base = f"- [x] Pay rent 📅 2026-08-01 🆔 {VAULT_ID} ✅ 2026-08-01"
        edited = f"- [ ] Pay rent 🆔 {VAULT_ID}"
        assert vault_id_line_matches_base(f"{edited}\n", VAULT_ID, base) is False

    def test_unparsable_dsl_typo_does_not_match(self) -> None:
        base = f"- [x] Pay rent @context(task) 🆔 {VAULT_ID} ✅ 2026-08-01"
        edited = f"- [ ] Pay rent @context(tsak) 🆔 {VAULT_ID}"
        assert vault_id_line_matches_base(f"{edited}\n", VAULT_ID, base) is False

    def test_missing_vault_id_returns_false(self) -> None:
        base = f"- [ ] Pay rent 🆔 {VAULT_ID}"
        assert (
            vault_id_line_matches_base("- [ ] Other task 🆔 sk_other1\n", VAULT_ID, base) is False
        )

    def test_non_checkbox_prose_line_carrying_id_first_does_not_match(self) -> None:
        """Matches ``apply_mark_done``/``apply_mark_undone`` first-match semantics:
        prose carrying the 🆔 before the checkbox stops the scan."""
        base = f"- [ ] Pay rent 🆔 {VAULT_ID}"
        content = f"Notes about 🆔 {VAULT_ID}\n{base}\n"
        assert vault_id_line_matches_base(content, VAULT_ID, base) is False

    def test_duplicate_id_uses_first_matching_line(self) -> None:
        """If the first line carrying the 🆔 was edited, a later matching line
        cannot fool outbound into mutating the first line."""
        base = f"- [x] Pay rent @context(task) 🆔 {VAULT_ID} ✅ 2026-08-01"
        edited = f"- [ ] Pay rent @context(tsak) 🆔 {VAULT_ID}"
        content = f"{edited}\n{base}\n"
        assert vault_id_line_matches_base(content, VAULT_ID, base) is False

    def test_second_id_token_on_same_line_does_not_match_first_token_selector(self) -> None:
        """Matches ``VAULT_ID_RE.search`` first-token-per-line semantics."""
        line = f"- [ ] Combined 🆔 sk_first1 🆔 {VAULT_ID}"
        assert vault_id_line_matches_base(f"{line}\n", VAULT_ID, line) is False
        assert vault_id_line_matches_base(f"{line}\n", "sk_first1", line) is True
