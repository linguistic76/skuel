"""Vault Sync Fragments — ADR-070
================================

FT fragment builders for the Obsidian vault sync page (/submissions/sync)
and its HTMX endpoints: sync/preview trigger buttons, the privacy wall,
the first-run consent form, and the post-run stats/preview/error fragments.

Route wiring lives in adapters/inbound/vault_routes.py; these builders are
pure presentation over core vault models (VaultDescription, VaultSyncPreview).

See: docs/decisions/ADR-070-bidirectional-vault-bridge.md
"""

from __future__ import annotations

from typing import Any

from fasthtml.common import FT, H3, Div, Form, Li, P, Span, Ul

from core.services.vault.vault_reconciler import VaultDescription, VaultSyncPreview
from ui.components import Button, ButtonT, Loading


def sync_button(label: str = "Sync", spinner_id: str = "vault-spinner") -> FT:
    """HTMX form that triggers vault sync and swaps the results area.

    The label is direction-neutral because the run is: ``/settings/vault/sync``
    calls the reconciler's full sync — ingest INTO SKUEL and the outbound
    ``🆔``/``[x] ✅ date`` writes back INTO the vault (ADR-070).
    """
    return Form(
        Button(
            label,
            type="submit",
        ),
        Loading(size="sm", id=spinner_id, cls="htmx-indicator ml-3"),
        hx_post="/settings/vault/sync",
        hx_target="#vault-results",
        hx_swap="innerHTML",
        hx_indicator=f"#{spinner_id}",
        cls="flex items-center gap-2",
    )


def preview_button(label: str = "Preview sync", spinner_id: str = "vault-preview-spinner") -> FT:
    """HTMX form for the dry-run preview — secondary styling, same results target."""
    return Form(
        Button(
            label,
            type="submit",
            cls=ButtonT.secondary,
        ),
        Loading(size="sm", id=spinner_id, cls="htmx-indicator ml-3"),
        hx_post="/settings/vault/preview",
        hx_target="#vault-results",
        hx_swap="innerHTML",
        hx_indicator=f"#{spinner_id}",
        cls="flex items-center gap-2",
    )


def _read_scope_phrase(description: VaultDescription) -> tuple[Any, ...]:
    """Inline FT children stating exactly what a sync may read — from the live wall.

    Shared by the consent form and the privacy panel so the two surfaces can
    never drift apart (or from the actual allowlist). Folder names arrive
    vault-relative (``VaultReconciler.describe``, #525 — no absolute paths).
    """
    if description.allowed_folders:
        return (
            "SKUEL will read notes from these folders of your vault — ",
            Span(
                ", ".join(f"{folder}/" for folder in description.allowed_folders),
                cls="font-mono text-sm",
            ),
            " — and nothing else",
        )
    return ("No folders are currently synced from this vault, so SKUEL will read nothing",)


def privacy_wall_panel(description: VaultDescription) -> FT:
    """The visible privacy wall: exactly which folders a sync may read."""
    if description.allowed_folders:
        scope: Any = Ul(
            *[
                Li(Span(f"{folder}/", cls="font-mono text-sm"))
                for folder in description.allowed_folders
            ],
            cls="list-disc pl-4 space-y-1 text-sm text-foreground/80",
        )
    else:
        scope = P(*_read_scope_phrase(description), ".", cls="text-sm text-foreground/80")
    return Div(
        H3("What SKUEL can see", cls="text-base font-semibold mb-2"),
        scope,
        P(
            "Everything else in your vault is never read, never searched, "
            "and never sent to an LLM.",
            cls="text-xs text-muted-foreground mt-3",
        ),
        cls="bg-card border border-border rounded-lg p-5 mb-6",
    )


def consent_form(
    description: VaultDescription,
    *,
    post_to: str = "/settings/vault/consent",
    button_label: str = "Allow and sync",
) -> FT:
    """Fragment shown when first_run_notice is True.

    Consent covers BOTH directions of the sync (read + write) — nothing is
    ingested before the user accepts here. The folder list comes from the live
    allowlist (``VaultReconciler.describe``), never hardcoded prose.

    ⚠ **The write disclosure must enumerate every mutation the sync performs**,
    including the reopen un-check, and it must say what the un-check will NOT
    touch. "SKUEL only takes back what it wrote" is the actual contract
    (``_carries_skuel_done_marker``), and a user deciding whether to let an app
    edit their notes is entitled to it. Adding a write operation without
    updating this copy makes the consent cover something it never described.
    ``post_to``/``button_label`` keep the requested action honest: consent
    reached from Preview continues into a PREVIEW, never a real sync
    (Kody #527).
    """
    return Div(
        Div(
            H3("Allow SKUEL to sync your Obsidian vault?", cls="text-lg font-semibold mb-2"),
            P(
                "Syncing works in both directions. ",
                *_read_scope_phrase(description),
                ". It will also write ",
                Span("🆔 sk_XXXXXX", cls="font-mono text-sm"),
                " IDs back into your task lines, mark completed tasks with ",
                Span("[x] ✅ date", cls="font-mono text-sm"),
                ", and remove that same ",
                Span("[x] ✅ date", cls="font-mono text-sm"),
                " again if you re-open the task in SKUEL. It only ever takes"
                " back what it wrote — a box you tick yourself in Obsidian is"
                " left alone. Nothing is read or written until you allow it.",
                cls="text-muted-foreground mb-4",
            ),
            Form(
                Button(
                    button_label,
                    type="submit",
                ),
                Loading(size="sm", id="consent-spinner", cls="htmx-indicator ml-3"),
                hx_post=post_to,
                hx_target="#vault-results",
                hx_swap="innerHTML",
                hx_indicator="#consent-spinner",
                cls="flex items-center gap-2",
            ),
            cls="bg-card border border-border rounded-lg p-5",
        ),
        id="vault-results",
    )


def sync_stats_fragment(stats_dict: dict[str, Any]) -> FT:
    """Fragment shown after a sync ran.

    "Sync complete" ONLY when the run was clean (G10) — failed files,
    ingestion errors, and dangling-target warnings flip the header and are
    listed in full, never hidden behind a success banner. Ignored files
    (content-caused: no ``type:``, malformed frontmatter) list with their
    reasons but do NOT flip the header — a sync whose only findings are
    ignored files is complete (2026-07-23 ruling).

    A clean sync that added content not yet vector-searchable (a CORE-tier
    period stores embeddings as NULL) STAYS clean: the header variant
    "Sync complete — N items not yet searchable" carries the signal, never a
    warning or error. ``coverage_probe_failed`` is deliberately not rendered —
    an optional probe's outage is not a sync problem.

    Edge YAMLs, deleted files, re-opened tasks and tasks cancelled because
    their vault line was removed (R4) report only when they happened. Entities and edges create no ``entries_ingested`` movement
    between them, so without these lines a sync that wrote five relationships
    and removed a note read exactly like one that did nothing at all.

    Every count here is what LANDED in the vault, not what the sync queued — a
    repeat sync of an unchanged vault reports zeros, which is the truth.
    """
    ingested = stats_dict.get("entries_ingested", 0)
    injected = stats_dict.get("ids_injected", 0)
    done = stats_dict.get("tasks_marked_done", 0)
    undone = stats_dict.get("tasks_marked_undone", 0)
    cancelled = stats_dict.get("tasks_cancelled_by_deletion", 0)
    failed = stats_dict.get("files_failed", 0)
    walled = stats_dict.get("files_walled", 0)
    unsupported = stats_dict.get("files_unsupported", 0)
    moved = stats_dict.get("moves_detected", 0)
    edges_created = stats_dict.get("edges_created", 0)
    edges_updated = stats_dict.get("edges_updated", 0)
    entities_deleted = stats_dict.get("entities_deleted", 0)
    edges_deleted = stats_dict.get("edges_deleted", 0)
    ignored: list[str] = stats_dict.get("ignored", [])
    errors: list[str] = stats_dict.get("errors", [])
    warnings: list[str] = stats_dict.get("warnings", [])

    items = [
        Li(Span(f"{ingested}", cls="font-semibold"), " notes ingested"),
        Li(Span(f"{injected}", cls="font-semibold"), " task IDs injected into vault"),
        Li(Span(f"{done}", cls="font-semibold"), " tasks marked done in vault"),
    ]
    if undone:
        # Only when it happened: reopening a task is rare, and a standing
        # "0 tasks re-opened" line beside the three always-shown counters would
        # read as a surface the user is expected to act on.
        items.append(
            Li(
                Span(f"{undone}", cls="font-semibold"),
                " tasks re-opened in vault (un-checked)",
            )
        )
    if cancelled:
        # A cancel is a state change the user should see; a retirement alone
        # (the one-sync grace behind it) is not, and has no line here.
        items.append(
            Li(
                Span(f"{cancelled}", cls="font-semibold"),
                " tasks cancelled — their lines were removed from the vault",
            )
        )
    if moved:
        items.append(
            Li(
                Span(f"{moved}", cls="font-semibold"),
                " renamed/moved notes recognized (identity preserved)",
            )
        )
    if edges_created:
        items.append(
            Li(Span(f"{edges_created}", cls="font-semibold"), " relationships created from edges/")
        )
    if edges_updated:
        items.append(
            Li(
                Span(f"{edges_updated}", cls="font-semibold"),
                " relationships refreshed (edge file already had one)",
            )
        )
    if entities_deleted:
        items.append(
            Li(Span(f"{entities_deleted}", cls="font-semibold"), " notes removed (file deleted)")
        )
    if edges_deleted:
        items.append(
            Li(
                Span(f"{edges_deleted}", cls="font-semibold"),
                " relationships removed (edge file deleted)",
            )
        )
    if failed:
        items.append(Li(Span(f"{failed}", cls="font-semibold text-error"), " files failed"))
    if ignored:
        items.append(
            Li(
                Span(f"{len(ignored)}", cls="font-semibold"),
                " files ignored (not ingestible — see list below)",
            )
        )
    if walled:
        items.append(
            Li(Span(f"{walled}", cls="font-semibold"), " files skipped (outside sync folders)")
        )
    if unsupported:
        items.append(
            Li(Span(f"{unsupported}", cls="font-semibold"), " files skipped (unsupported format)")
        )

    error_section = (
        Div(
            H3("Errors", cls="text-sm font-semibold text-error mt-3 mb-1"),
            Ul(*[Li(e, cls="text-xs text-error") for e in errors], cls="list-disc pl-4"),
        )
        if errors
        else Span()
    )
    warning_section = (
        Div(
            H3("Warnings", cls="text-sm font-semibold text-warning mt-3 mb-1"),
            Ul(*[Li(w, cls="text-xs text-warning") for w in warnings], cls="list-disc pl-4"),
        )
        if warnings
        else Span()
    )
    # Neutral styling on purpose: ignored files are information, not a
    # problem state — the reasons say which are deliberate non-entity notes
    # and which declared a type the author probably wants to fix.
    ignored_section = (
        Div(
            H3(
                "Ignored files (not ingested)",
                cls="text-sm font-semibold text-muted-foreground mt-3 mb-1",
            ),
            Ul(
                *[Li(line, cls="text-xs text-muted-foreground") for line in ignored],
                cls="list-disc pl-4",
            ),
        )
        if ignored
        else Span()
    )

    clean = not errors and not warnings and not failed
    # Every failed file also appends an error entry, so len(errors) already
    # covers files_failed — max() only guards a count drift between the two.
    problem_count = max(len(errors), failed)
    # Retrievability: a clean sync stays clean when it added not-yet-searchable
    # content — the header variant carries the signal (see docstring).
    unretrievable = stats_dict.get("retrievability_delta", 0)
    if not clean:
        header = H3(
            f"Sync finished with problems ({problem_count} error(s), {len(warnings)} warning(s))",
            cls="text-base font-semibold text-error mb-2",
        )
    elif unretrievable:
        header = H3(
            f"Sync complete — {unretrievable} items not yet searchable",
            cls="text-base font-semibold text-warning mb-2",
        )
    else:
        header = H3("Sync complete", cls="text-base font-semibold text-success mb-2")

    return Div(
        Div(
            header,
            Ul(*items, cls="list-disc pl-4 text-sm text-foreground/80 space-y-1"),
            error_section,
            warning_section,
            ignored_section,
            cls="bg-card border border-border rounded-lg p-5",
        ),
        sync_button("Sync again"),
        id="vault-results",
        cls="space-y-4",
    )


def sync_error_fragment(message: str) -> FT:
    """Fragment shown when sync fails."""
    return Div(
        P(f"Sync failed: {message}", cls="text-error text-sm"),
        sync_button("Try again"),
        id="vault-results",
        cls="space-y-3",
    )


def preview_error_fragment(message: str) -> FT:
    """Fragment shown when the dry-run preview fails."""
    return Div(
        P(f"Preview failed: {message}", cls="text-error text-sm"),
        preview_button("Try preview again"),
        id="vault-results",
        cls="space-y-3",
    )


def _example_list(examples: tuple[str, ...], total: int) -> Any:
    """Render up to the preview's example paths, noting how many are unlisted."""
    if not examples:
        return Span()
    items = [Li(Span(example, cls="font-mono text-xs")) for example in examples]
    if total > len(examples):
        items.append(Li(f"… and {total - len(examples)} more", cls="text-xs italic"))
    return Ul(*items, cls="list-disc pl-6 space-y-0.5 text-muted-foreground")


# Why a set-aside note is not pending work: the ingest gate skips a file with
# no type: field on purpose (One Path Forward — no silent defaults), so the
# preview reports the count once and never lists the files as ingests.
_SET_ASIDE_HINT = "no type: field — not ingestible; add a type to opt one in"


def preview_fragment(preview: VaultSyncPreview) -> FT:
    """Dry-run report: what a sync WOULD do — nothing has been written yet."""
    items: list[Any] = [
        Li(
            "ingest ",
            Span(f"{preview.would_ingest_count}", cls="font-semibold"),
            f" notes ({preview.would_ingest_new} new, {preview.would_ingest_changed} changed)",
            _example_list(preview.would_ingest_examples, preview.would_ingest_count),
        ),
        Li(
            "delete ",
            Span(f"{preview.would_delete_entities}", cls="font-semibold"),
            " entities",
            _example_list(preview.would_delete_entity_examples, preview.would_delete_entities),
        ),
    ]
    if preview.would_move_count:
        # Before the delete line: a renamed note's old path is no deletion.
        items.insert(
            1,
            Li(
                "keep ",
                Span(f"{preview.would_move_count}", cls="font-semibold"),
                " renamed notes under their new names",
                _example_list(preview.would_move_examples, preview.would_move_count),
            ),
        )
    if preview.non_entity_notes:
        # One number, right under the ingest line: these files are not
        # pending work, they are notes the ingest gate sets aside (no type:).
        items.insert(
            1,
            Li(
                "set aside ",
                Span(f"{preview.non_entity_notes}", cls="font-semibold"),
                f" notes ({_SET_ASIDE_HINT})",
            ),
        )
    if preview.would_ignore_count:
        # Right under the ingest line: files the sync reads and refuses, each
        # with the reason the sync's own report will give.
        items.insert(
            1,
            Li(
                "ignore ",
                Span(f"{preview.would_ignore_count}", cls="font-semibold"),
                " files (each with the reason the sync would give)",
                _example_list(preview.would_ignore_examples, preview.would_ignore_count),
            ),
        )
    if preview.would_delete_edges:
        items.append(
            Li(
                "delete ",
                Span(f"{preview.would_delete_edges}", cls="font-semibold"),
                " relationships (edge files)",
                _example_list(preview.would_delete_edge_examples, preview.would_delete_edges),
            )
        )
    if preview.stale_cleanup_count:
        items.append(
            Li(
                "clean ",
                Span(f"{preview.stale_cleanup_count}", cls="font-semibold"),
                " moved-file tracking rows",
            )
        )

    warnings = list(preview.ownership_mismatches)
    if preview.refusal_warning:
        warnings.append(preview.refusal_warning)
    if preview.hold_warning:
        warnings.append(preview.hold_warning)
    warning_section = (
        Div(
            H3("Warnings", cls="text-sm font-semibold text-warning mt-3 mb-1"),
            Ul(*[Li(w, cls="text-xs text-warning") for w in warnings], cls="list-disc pl-4"),
        )
        if warnings
        else Span()
    )

    # A zero-count preview is only "in sync" when there are no warnings —
    # a refused mass deletion or an ownership mismatch must never hide
    # behind a harmless-sounding header (Kody #527).
    nothing_to_do = (
        not preview.would_ingest_count
        and not preview.would_ignore_count
        and not preview.would_move_count
        and not preview.would_delete_entities
        and not preview.would_delete_edges
        and not preview.stale_cleanup_count
        and not warnings
    )
    # "In sync" must still say why the sync's report will list N ignored files.
    in_sync_text = "This vault is already in sync — a sync would do nothing."
    if preview.non_entity_notes:
        in_sync_text += f" {preview.non_entity_notes} notes stay set aside ({_SET_ASIDE_HINT})."
    header = (
        H3("Preview — nothing has been changed", cls="text-base font-semibold mb-2")
        if not warnings
        else H3(
            f"Preview — {len(warnings)} warning(s), nothing has been changed",
            cls="text-base font-semibold text-warning mb-2",
        )
    )
    return Div(
        Div(
            header,
            P(in_sync_text, cls="text-sm")
            if nothing_to_do
            else Ul(
                Li("This sync would:", cls="list-none -ml-4 font-medium"),
                *items,
                cls="list-disc pl-4 text-sm text-foreground/80 space-y-1",
            ),
            warning_section,
            cls="bg-card border border-border rounded-lg p-5",
        ),
        Div(
            sync_button("Run sync now"),
            preview_button("Preview again"),
            cls="flex items-center gap-4",
        ),
        id="vault-results",
        cls="space-y-4",
    )
