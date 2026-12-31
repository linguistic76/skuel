---
title: "ADR-070: Bidirectional VaultBridge — Obsidian ↔ SKUEL Task Sync"
updated: 2026-12-31
status: accepted
category: decisions
tags: [adr, decisions, vault, obsidian, bidirectional-sync, vault-bridge]
related: [ADR-014, ADR-044, ADR-054, ADR-069]
related_skills: [journals, security]
---

# ADR-070: Bidirectional VaultBridge — Obsidian ↔ SKUEL Task Sync

**Status:** Accepted — implemented in PR-3 (#319); **bidirectional for task state since
2026-09-16.** The inbound half — a vault-side check, uncheck, field edit, move or deletion of a
🆔 line reaching its task — is the R4 arc (#1343 identity survives one sync, #1344 the three-way
reconciliation, #1345 deletion cancels open tasks, #1346 these docs). Decisions 1–3 state the
mechanism as built; the record is
[r4-vault-inbound-propagation.md](../roadmap/done/r4-vault-inbound-propagation.md). The period
in which task state was outbound-only (2026-08-24 → 2026-09-16) is in the Changelog.

**Decision 10 partially superseded by
[ADR-091](ADR-091-one-door-for-curriculum.md) (2026-10-12):** its in-app exception,
user-scoped exercises, is gone (ADR-091 S4, change 4), and so goes the prerequisite-suggestion
approval that writes an Edge YAML into the content vault from the app (N3): Mike writes edge
files himself. The approval door is gone (ADR-091 change 7c).

**Date:** 2026-06-16

**Decision Type:** ⬜ Pattern/Practice  ⬜ Infrastructure  ✅ Architecture

**Related ADRs:**
- Extends: ADR-069 (EXTRACT_ACTIVITIES pipeline — one-way ingest)
- Depends on: ADR-044 (hexagonal boundary), ADR-054 (UserEntry), ADR-014 (ingestion one-way design)
- Context: PR-1 ✅ (#315), PR-2 ✅ (#316) — one-way PoC bricks already merged

---

## Context

Mike authors periodic notes (daily/weekly/monthly/quarterly/yearly) in Obsidian using the
**obsidian-tasks plugin** checkbox syntax. PR-1 + PR-2 established one-way ingest:
periodic note → `UserEntry`, `- [ ]` lines → `Task` entities via `EXTRACT_ACTIVITIES`.

The intended final state is **full bidirectional** ("Model D"):

- Mark a task done in Obsidian OR in SKUEL → both reflect it.
- Notes are **living documents** (not write-once); tasks re-sync as notes evolve.
- SKUEL holds history/lineage/relationships the flat `.md` can never hold.
- The user triggers sync via an **"Update from my vault" button** in SKUEL — no background watcher.

This requires resolving five hard sub-problems, each with real prior-art implications:

1. **Durable line identity** — which mechanism survives edits?
2. **What fields belong to whom** — when Obsidian and SKUEL both know a task, who is canonical for which fields?
3. **Conflict resolution** — same field changed in both since last sync: what wins?
4. **Safe outbound writes** — how does SKUEL write `[x]`, `✅ date`, and `🆔 id` into a live `.md` file without corrupting prose or frontmatter?
5. **Secure local-agent transport** — today local filesystem; tomorrow the vault is on a user's private device; can the same sync logic survive both without a rewrite?

Deep research (112 agents, 29 sources, 18 verified findings, 2026-06-16) ground-truths the decisions below.

---

## Decision

### Decision 1 — Durable Join Key: obsidian-tasks `🆔` block IDs

**The `🆔 <id>` field in the obsidian-tasks emoji format is the durable line↔task join key.**

Evidence: three primary sources confirm `🆔` stores an `id` field (e.g. `- [ ] do this first 🆔 dcf64c`). The plugin's own docs state "Task id values are intended to be unique across the whole vault." The field is the only mechanism in the ecosystem that survives edits, moves, and re-syncs.

**Content-hash (PR-2's current mechanism) is NOT the durable join key.** It is sufficient for first-ingestion dedup (no ID → no match → create), but fails as soon as the user edits the task title or due date. The `source_line_hash` field on `EXTRACTED_FROM` edges is retained as a change-detection signal, not an identity key.

**ID minting is SKUEL's responsibility.** GitHub issue #3347 (obsidian-tasks, closed "not planned", Feb 2025) confirms the plugin will never auto-generate IDs for all new tasks — only for tasks created via the dependency UI. On first recognition of a task line without a `🆔` token, SKUEL's VaultWriter **injects the ID into the file** as an atomic write.

**ID format:** 6-character base-36 alphanumeric (`[a-z0-9]{6}`), matching the plugin's documented examples (`dcf64c`). This gives ~2.18 billion combinations — sufficient for vault-wide uniqueness. IDs are stored on the `EXTRACTED_FROM` edge as `vault_id`.

**Implementation consequence:** `EXTRACTED_FROM {vault_id, extracted_at, source_line_hash, source_line}` — `vault_id` is the stable join key; `source_line_hash` detects whether the line changed since last sync; `source_line` is the line verbatim as SKUEL last saw it, the base Decision 3's merge diffs the current line against.

> **Amendment (2026-08-23, cascade-residue PR-C):** the 🆔 is now read as identity at *ingest* too. Extraction Guard 2 (`source_line_hash` dedup) gained an identity form — Guard 2b: a line whose 🆔 already carries an `EXTRACTED_FROM` edge to the entry is already extracted, whatever its hash says. Without it, SKUEL's own outbound write-back (`[x]` + `✅ date`) moved the line's hash, Guard 2 missed on the next sync, Guard 4 (ACTIVE twins only, by design) could not catch a just-completed task, and the primary personal-data path re-created every task it marked done (reproduced end-to-end in `tests/integration/test_vault_done_date_hash_roundtrip.py`). The digest itself is unchanged — the `✅` date stays inside it deliberately, as the only discriminator between two same-title completed occurrences in one note — so no stored hash moved and the agent protocol did not change.

> **Amendment (2026-09-15, line-deletion retirement):** the two keys also decide when an edge's line is **gone**. File-level deletion propagation deletes a task's edges with its note; a 🆔 line deleted from a note that *survives* was invisible — the edge and its digest stayed behind, feeding Guards 2/2b on every later sync of the entry, and the same text typed back later hashed into the dead edge and was swallowed (the #1143 census found five such edges into one weekly note). The extraction pre-pass now retires every `EXTRACTED_FROM` edge whose line is gone by **both** keys — 🆔 nowhere in the text AND digest on no 🆔-less line — (`UserEntryService.retire_extracted_from_links`, keyed on the 🆔 as read so a concurrently re-keyed edge is left alone) and drops its digest from the exact-match set before any line is checked. **The task stays, stamped** by that same statement with the edge's 🆔 and base (`retired_vault_id`, `retired_source_line`, `vault_line_retired_at`) — the one-sync grace record a re-appearing 🆔 re-links by; an OPEN task whose 🆔 stays gone is cancelled by the end-of-sync sweep two syncs later, a terminal one is left as it is (the R4 amendment below). **One key gone is not a deletion:** a 🆔-less line still hashing to its edge is that line with its token stripped — it is recognised by hash as before (retiring it would re-mint a duplicate `[x] ✅` task, the very shape Guard 2b closed), and the outbound pass's injection arm, which now runs for any edge whose 🆔 the file does not carry, mints a fresh 🆔 onto it and re-keys the edge. The residual ambiguity is a same-edit race: a completed-in-SKUEL task whose unchecked line is deleted and retyped *before* the write-back lands reads as a stripped token (re-keyed, then checked off), not as a new occurrence; after the write-back the `✅` inside the digest tells them apart. An empty body (a note emptied down to its frontmatter) is a legitimate extraction run — it is the case where every 🆔 edge is a gone line — not a validation failure. Pre-existing dangling edges on files unchanged since are retired by one `./dev vault-sync --force`.

> **Amendment (2026-09-16, R4 — identity, base and grace, as built in #1343):** the edge carries one more property and the Task three.
>
> - **`EXTRACTED_FROM.source_line`** — the line verbatim, 🆔 token included, as SKUEL last saw it: the *base* of Decision 3's three-way merge. Written on create; **seeded** where an edge has none (the first sight after the property existed applies nothing — SKUEL's state stands and the outbound pass writes it back); **carried unchanged** by a re-point and a revival (a line edited or checked during a move must still diff against what SKUEL last saw); **advanced** only when its diff has been consumed — on an ok reconciliation write, or a verdict with nothing to write (`advance_extracted_from_links`) — and by SKUEL's own outbound writes, each of which is applied to the base as to the file (`_OwnWrite` in `VaultReconciler`: the `[x] ✅` write-back, the un-check, the 🆔 injection), so SKUEL never reads its own write-back as a vault edit. A refused or failed write holds the base, and the next sync sees the same diff.
> - **`Task.retired_vault_id` / `retired_source_line` / `vault_line_retired_at`** — the grace record, non-null only between a 🆔 line's disappearance and the sweep (or its re-link). Written by the retiring statement itself from the edge it deletes (the extraction pre-pass for a line gone from a surviving note; `IngestionBackend.delete_entities_with_metadata` for a deleted note — and a note moved out of the synced folders is a deleted note to the tracker), with `datetime()` as the database's own clock. The record is on the Task, not a tombstone on the edge, because an edge cannot outlive its note. Read by the user-wide 🆔 lookup (`find_task_by_vault_id`: live edges ∪ stamped tasks) and by the end-of-sync sweep; cleared by a revival or by the sweep after it has acted.
> - **Moves re-point.** A 🆔 the note's parser reads on an activity line that none of the entry's own edges carry is looked up user-wide *before* the guards run: a live edge on another entry is moved here in **one statement** (`repoint_extracted_from_link`: delete the old edge keyed on `(task, 🆔)`, MERGE the new one carrying base, digest and `extracted_at` unchanged); a stamped task with no edge is **revived** in one statement (the stamp's base becomes the new edge's, the three stamps cleared). Two calls would leave a window in which the task's only identity edge is gone and a retry mints a twin. A 🆔 found nowhere is a phantom the guards resolve as before. A 🆔-less line Guard 4 merges into an owned OPEN twin that has no edge to this entry now gets one (`merged_links`) — a line retyped for an open task is tracked again.
> - **The sweep.** At the end of every sync with the task round-trip, `list_vault_retired_tasks(owner, cutoff)` returns every stamp older than the sync's start, the cutoff read from the graph clock *before* anything this sync retires (an application-clock cutoff against a database-clock stamp lets skew erase the grace). Terminal, or still tracked from another note (a task can hold two lines; losing one is not losing the task) ⇒ stamp cleared. **Open and untracked ⇒ `CANCELLED` through `TasksService.update_task` (the status-guarded door, ADR-087), the stamp cleared only when that write returns ok** — a refused cancel keeps its stamp as the retry record and is one warning naming the task; a task whose stored status cannot be read is held the same way. The sweep does nothing at all over an incomplete inbound pass (`VaultSyncStats.inbound_pass_incomplete`: a failed or unreadable file, a stale local-agent mirror file, or a vault that read as empty or whose deletion valve refused) — a note that has not had its say may hold the very line that would revive a stamped task, and clearing even a terminal task's stamp then would let the next clean sync mint a duplicate completed task. The count of cancels surfaces as `VaultSyncStats.tasks_cancelled_by_deletion` (rendered only when nonzero); a retirement alone still is not reported. **The stamp clears with the cancel:** a 🆔 line typed back *after* its cancel is a phantom — Guard 4 ignores terminal twins, so it mints a new open task beside the cancelled one, which stays as the record of the deletion. The two doors that keep a task: re-type the line *before* the next sync (the revival), or un-cancel in SKUEL *first* and then type it back (Guard 4 merges it into the open twin by title and writes the edge).

> **Amendment (2026-12-21, Mike's ruling — a deletion waits for a new file the sync could not store; rules A and B of [the groundwork ledger's row 6](../roadmap/done/entity-base-groundwork.md#row-6-what-a-vault-sync-does-with-a-file-it-could-not-store)):** a new file the sync cannot store (a syntax error, a refused field, type or vault, an unreadable file, a value the write refuses, an Edge whose target is missing) may be any file the sync finds gone, renamed: a syntax error names no uid, and a personal file never authors one (Decision 11). While such a new file is in the vault (a file the sync read that holds no tracker row once the sync has stamped; on `local_agent`, also a listed file the mirror could not fetch, ADR-075), the sync deletes no entity and no Edge whose file is gone from disk; a file still at its own path but walled (consent withdrawn, the allowlist narrowed) is no renamed file and is retracted as before, and so is a file under a folder the agent's wall does not open this sync (`local_agent`, ADR-075: the refresh sweeps such a file from the mirror, and the rule reads the wall, not the sweep, so a later sync retracts it too while the folder stays hidden). Every gone row is kept with its entity, so a deleted note stamps none of its tasks yet: the sweep's grace starts on the sync that stores or no longer finds the new file, and the sweep's rule is unchanged. One warning names the file to fix (`IngestionTracker.plan_deletions`, `DeletionPlan.held_for_unstored`), and the preview gives the same line for the refusals its parse stage sees. A non-entity note and a file the move pass paired hold nothing. The valves, the metadata-only cleanup and the refused-claimant hold (#1841) decide as before. **Rule A keeps the entity until the fix, not through it.** A personal Activity file fixed to text other than it had, with another title, is stored under the uid its new path gives (Decision 11), and the old entity is deleted on that sync, one sync later than before the hold. **Rule B: a renamed personal Activity file keeps its entity by its title** (ruled the same day). An Activity node stores no body, so the similarity pass has nothing to compare; in a personal vault, after the hash and similarity passes, the move pass pairs a gone row and a new file when, for one of the six Activity types and one title, exactly one gone row's node is the owner's node of that type whose stored title is the title, and exactly one new file reads as that type with that `title:` (`IngestionTracker._detect_title_moves`; the sync and the preview report `old → new (same title)`). No new data is stored. The title is compared exactly, and only a `title:` line gives one; a tie counts every new file of that type and title, one the sync refuses included; the node must be one the parse keeps the uid for (`keeps_tracked_uid`, the rule `personal_file_uid` reads), and the gone file one that may have been renamed (the hold's rule: not on disk, not under a folder the agent's wall closes). A file renamed with a refused value is paired before the write and kept through its fix. A rename that also changes the title, and a file with no `title:` line, are deleted and re-created as before. One wrong pair is accepted: an Activity file deleted in the same sync that another of its type and title is made hands the new file the old entity, its links and its status. A moved file keeps the uid its old path gave, so a file at that path whose tracked identity the parse does not keep takes the first uid of its path's sequence that no tracker row at another path holds (`vault_policy.read_uids_held_elsewhere`), whichever pass made the move; its own row never moves it on. A failed title read leaves the other passes' pairs standing, with a warning; that warning and the move pass's are fixed texts, the cause logged. While a gone note with extracted tasks is held, the outbound pass reports it unreadable (`read_note failed for …`), as it does for a note the mass-deletion valve keeps.

> **Amendment (2026-12-30 — a deletion waits for a file moved over another tracked file, too):** the amendment of 2026-12-21 asks of a file the sync could not store whether its *path* holds a tracker row, so a file moved over another tracked file, with a mistake in it, was taken for that other file: its own entity was deleted, with its links and the learners' edges on it. A file at a tracked path whose bytes are not the ones its row names was read and not stored, and is asked what it can be (`IngestionTracker._unstored_files`). A content file whose `uid:` line names a uid can be the gone file of that uid only, and holds that one; so a mistake in a file still under its own uid holds nothing. A file that names no uid (its YAML cannot be read, nobody can read it, its `uid:` line holds no uid, or it is a personal vault's, which authors none) can be any gone file and holds what a new file holds: the cost is that a deletion made beside a typo in such a file waits until the typo is fixed, and the line says so. A content file with no `uid:` line, an Edge file that can be read and a non-entity note hold nothing at a tracked path. The hold is one line in the sync's and the preview's own words, counted after the valves, as before; a uid the *write* refuses still has the refused-claimant hold and its line. **The hold keeps an entity until the fix.** A content file's move is then found by its uid, and nothing is lost but a link its author dropped with the move: the ingest compares the file with its entity's own old row, not with the row of the file it was moved over. A personal Activity file moved over another takes the uid of the path it now has (Decision 11), whether or not it held a mistake, and its old entity is deleted on the sync that stores it. **A link waits for a refused file.** A file or a map that links to a file refused before the write stays pending, as beside one the write refused, and its link is drawn on the sync that stores the target. A map is therefore read again on each sync until then, so its refresh spares an `ORGANIZES` edge that an Edge file authored, which only that file's deletion takes.

> **Amendment (2026-12-30, Mike's ruling — a file another tracked file was moved over is a deleted one):** the vault says what exists, and a file moved over another leaves the other's entity with no file. The next sync deletes that entity, or the relationship of an Edge file, behind the guards of any deletion, and says so; a learner's bookmark on it goes too, as when its file is deleted. A tracker row is found by its path and the moved file takes the path's row, so the stamp writes the overwritten entity's row again, in the same statement, at a path under the file's own where no file can be (`IngestionTracker._overwritten_rows`); the plan finds an ordinary gone row there. Its identity so outlives a sync that keeps it: one beside a file that could not be stored, one a valve refused, one a refused file claims, or the single-file door, which has no deletion pass. **What is read as a move:** the uid the path takes was tracked at another path, and every file it was tracked at is gone or names another uid now. Only a file the sync itself read is opened to ask: a walled file, one outside the run's `pattern`, an untyped note and one that cannot tell count as holding it. The rows of a sync are stamped in one statement, stored files and those to be read again together, so a file's new uid does not hide where its old one was; when that statement fails the sync says so and deletes nothing, since the rows are from before it. A uid changed in place, a file never tracked written over a tracked one, a copy, and an Edge file edited in place delete nothing: the entity stays, with no row. In a personal vault only a periodic note carries its uid with it, so only one moved over another file is read as a move. **What a person reads:** the preview lists `ps.b (its file b.md was overwritten)` among the deletions, and the sync's warnings say `deleted ps.b (its file b.md was overwritten)`. **Alternatives set aside:** a list of overwritten uids on the row that replaced them (a new stored key with its own write, read and clear, and lost with that row); deciding in the sync that reads the move and no other (a held or refused deletion would be lost for good); deleting any entity with no row (it would take entities no move left behind).

---

### Decision 2 — Field Authority Table

Lossless round-trip between graph and markdown is **impossible**. Logseq DB confirmed this (their own docs: "Export as standard Markdown cannot capture all data in a graph"). SKUEL's bidirectional sync requires an explicit per-field canonical-authority policy.

Every vault→SKUEL row below is read the same way on a tracked line (one carrying a 🆔 SKUEL
already holds an edge for): **three-way per field on the note's re-ingest** — base = the edge's
`source_line`, theirs = the current line, ours = the task. A field is applied only when the line's
value differs from the base's (`theirs ≠ base`); a field the vault left alone keeps SKUEL's value,
and the outbound pass writes it back. The fields go into one `TaskUpdateRequest(...).to_intent()`
with the checkbox verdict — one `update_task`, one write, one verdict per line. A refusal by the
domain door (a task keeps a day — removing its only date; a future `✅` date; a blank title) is a
sync warning naming the line, re-raised every sync until the line and the task agree; nothing is
written and the base holds. On a **first extraction** (no 🆔 yet) the row is simply the field the
line mints the task with.

| Field | Canonical authority | Sync direction | Notes |
|-------|--------------------|--------------|-|
| Task title / description | Markdown | vault→SKUEL | The line's description; a retitle in Obsidian follows on the next sync, a retitle in SKUEL with an untouched line survives it (the line is then out of date until the user edits it — title is not written back) |
| Checkbox status done (`[x]`) | **Both** (merge) | bidirectional | Done in either → both done. SKUEL→vault: the outbound pass writes `[x]` + `✅ date` from `completion_date`. Vault→SKUEL: a `[x] ✅ D` completes the task with `completion_date = D`; a **dateless** tick (the plugin did not write a date) completes with today, and the outbound pass then appends SKUEL's `✅ today` — from then on SKUEL owns that completion. Both sides completed: Decision 3 |
| Checkbox status undone (`[ ]`) | **Both** (merge) | bidirectional | SKUEL→vault (2026-08-24): re-opening in SKUEL un-checks the line and strips the `✅` date it wrote — gated on a TRAILING `✅` token, so it takes back only its own write. Vault→SKUEL (R4): un-checking a line SKUEL had completed reopens the task (`status = ACTIVE`); a stale trailing `✅` the user left behind is SKUEL's and the outbound un-check strips it. `[ ]` on a **CANCELLED** task is *not* a reopen — cancel is SKUEL's decision, and the line diverges visibly until the user acts (`[x]` on a cancelled task is a check, applied) |
| Due date (📅) | Markdown | vault→SKUEL | Three-way; removing the only date is refused (keep-a-day) with a warning naming the line |
| Scheduled date (⏳) | Markdown | vault→SKUEL | Three-way |
| Start date (🛫) | Markdown | not synced | `Task` has no start field: the marker is stripped from the title and otherwise ignored, on first extraction and on re-ingest alike (R4: out of scope by name) |
| Done date (✅ YYYY-MM-DD) | **Both** (merge) | bidirectional | The completion timestamp Decision 3 compares. Written by the side that marks done; a vault-side move of the `✅` date on a task SKUEL did not touch since re-dates the task as written |
| Priority (🔺⏫🔼🔽⏬) | Markdown | vault→SKUEL | Three-way; emoji → `Priority`, absence = medium |
| `#hashtag` tags | Markdown | vault→SKUEL | Three-way as a **set**: tags the vault added join `Task.tags`, tags it removed leave, tags SKUEL holds that the line never carried (`period:{kind}`, one set in the UI) are kept |
| `🆔` ID token | SKUEL (mints) | SKUEL→vault | Written on first sync |
| 🆔 line **moved** between notes | Markdown | vault→SKUEL | The `EXTRACTED_FROM` edge is re-pointed in one statement, base and digest unchanged — never a deletion plus a re-mint; a cut whose paste lands one sync later is a revival by the stamp (Decision 1, R4 amendment). Same note or another is the same case |
| 🆔 line **deleted** (or its note deleted, or moved out of the synced folders) | Markdown | vault→SKUEL | Retired and stamped on the file's re-ingest (or the note's deletion); gone for **two consecutive syncs** ⇒ an OPEN task is `CANCELLED` by the end-of-sync sweep, a terminal one is left as it is. Re-type the line before the next sync to keep the task; after the cancel, un-cancel in SKUEL and type it back — typed back alone it is a new task |
| `entity_uid` | SKUEL | SKUEL only | Never in markdown |
| `OWNS` / `EXTRACTED_FROM` edges | SKUEL | SKUEL only | Graph-native relationships |
| Interaction history | SKUEL | SKUEL only | Log, not synced back |
| ZPD scores | SKUEL | SKUEL only | Computed, not stored in vault |
| `created_at` (graph) | SKUEL | SKUEL only | PR-1 upsert preserves it |
| `period:{kind}` tag | SKUEL | SKUEL only | Derived from `entry_kind`, not in Obsidian |
| Recurrence (🔁) | Markdown | vault→SKUEL (read-only) | SKUEL reads; does not write recurrence back |
| Dependencies (⛔) | Markdown | vault→SKUEL (read-only) | SKUEL reads; does not write back |

---

### Decision 3 — Conflict Resolution Policy

**Cross-field concurrent edits: field-level merge (always safe).** If Obsidian changed the title and SKUEL changed the status, both changes are accepted — no conflict.

**Same-field concurrent edits: LWW by timestamp.**

For **checkbox status** (the primary round-trip case):
- The `✅ YYYY-MM-DD` done-date IS the timestamp.
- SKUEL stores `completion_date` on the Task — stamped on every transition into
  COMPLETED (completion-stamping arc, 2026-08-22) — or parses it from the `✅` token on
  the DSL `[x]` create door. Outbound writes derive the `✅` from that field, never from
  the mutable `updated_at`.
- On sync, when **both** sides completed since SKUEL last saw the line: the side with the
  **later** completion date wins; an equal date is a tie and changes nothing; a dateless vault
  tick makes no date claim, so SKUEL's date stands and is written onto the line.
- Practical reality: concurrent completion (both sides check it off within the same sync window) has identical semantic intent — either "winning" value is correct. LWW is sufficient.

**The merge, as built (R4, 2026-09-16 — `core/services/dsl/line_reconciliation.py`).** "Concurrent"
is decided against the line as SKUEL last saw it, never by comparing the line to the task: the
sync runs inbound *before* outbound, so on the sync right after a task is completed in SKUEL its
line still reads `- [ ]`, and a bare "line ≠ task ⇒ apply the line" would reopen it before the
write-back ever ran (the mirror: reopen in SKUEL, the line still reads `[x] ✅`, re-completed). So
each field is judged three ways — **base** = `EXTRACTED_FROM.source_line` (Decision 1), **theirs** =
the current line, **ours** = the task:

- theirs = base ⇒ the vault did not touch the field; SKUEL's value stands and the outbound pass
  writes it back (a completion or reopen made in SKUEL survives the next sync).
- theirs ≠ base, ours = base ⇒ only the vault changed it; applied (vault wins its own fields).
- theirs ≠ base, ours ≠ base ⇒ both changed it; **the vault wins** (the user just pushed "sync") —
  for the checkbox by the later `✅` date, a tie changing nothing.
- One exception by rule: `[ ]` on a `CANCELLED` task is not a reopen (Decision 2).

The verdict and the field patch go into **one intent, one `update_task`** (ADR-087's status-guarded
door: legality, the `completion_date` stamp and clear, `TaskCompleted` / `TaskReopened`, the
keep-a-day rule). **The base advances only when that write has landed**, or when the verdict asked
nothing — a refusal or failure holds base and digest, so the next sync sees the same `theirs ≠
base` and retries, re-warning until the line and the task agree — **and it advances with SKUEL's
own outbound writes**, each applied to the base as to the file, so a write-back is never mistaken
for a vault edit on the next ingest. First sight of a 🆔 line whose edge has no base seeds it and
applies nothing.

For **title/description** (both sides edited):
- The current sync is user-triggered; the user just pushed "Update from my vault."
- SKUEL applies vault-wins for markdown-authoritative fields. The user's most recent Obsidian authoring is the intent.
- SKUEL records the previous title in graph history (via `updated_at`) — the graph IS the audit trail.

**No CRDT library required.** Ink & Switch's Peritext paper (CSCW 2022) explicitly defers block-level structured-record CRDTs — no production-grade library handles this as of 2026. Automerge handles same-property conflicts via actor-ID-ordered LWW exposed in `getConflicts()` — identical to the policy above but without the library dependency. For SKUEL's use case (atomic task-line records, one dominant merge scenario), application-level field-merge + LWW-by-timestamp is complete and correct.

---

### Decision 4 — Safe In-Place Markdown Editing (VaultWriter)

**Pattern: read → mutate lines → write to temp → `os.rename()`.**

POSIX `rename()` is atomic on local filesystems — the target is either fully replaced or untouched. No partial write is ever visible to Obsidian. This is the canonical safe-write pattern (python-atomicwrites, POSIX standard).

Three outbound write operations the VaultWriter performs:
1. **Status round-trip**: toggle `- [ ]` → `- [x]` AND append `✅ YYYY-MM-DD` as the LAST token on the line. (Trailing is load-bearing, not cosmetic: operation 3 reverses this write by that trailing marker, so a completion that failed to leave one — as it did when its own idempotency tests matched a `✅ date` anywhere, e.g. inside the task's own text — flipped a checkbox nothing could flip back. Amended 2026-08-24.) (Critical: the plugin only appends the done-date when IT toggles; an external raw `[x]` write does NOT trigger the plugin's date-append. SKUEL must write the `✅` itself.)
2. **ID injection**: write `🆔 <id>` onto a task line that has no ID token — at the end of the line, except on a CHECKED line ending in a `✅ date`, where it goes in front of that marker so the marker stays the last token (the plugin's own ordering; amended 2026-09-15: appended *after* the marker, the 🆔 un-trailed it, so operation 1's no-op test failed on the next sync and appended a second date to an already-done line). On an UNCHECKED line a trailing `✅ date` is the user's own stray token — the adapter reads no completion from it — and the 🆔 is appended after it, which is what keeps it out of reach of operations 1 and 3 (left trailing, the un-check would strip it as SKUEL's and the done write would adopt it as the completion date). Idempotent: skip if `🆔` already present. The digest is 🆔-blind and whitespace-collapsed, so it is the same either way.
3. **Undone round-trip** (built 2026-08-24, amending Resolved Design Question 2): strip `[x]` → `[ ]` and strip the `✅ YYYY-MM-DD` token. Byte-exact reverse of operation 1 — the separating space operation 1 wrote in front of `✅` goes with the token, so a complete → reopen round-trip restores the line's original bytes. Driven by STATE, not by the `TaskReopened` event: the outbound pass queues it when a task is not `completed` and its line still carries the `✅` token, which is idempotent and re-evaluable on any sync. ⚠️ **A TRAILING `✅ date` is the trigger — not the checkbox, and not a token anywhere on the line.** Operation 1 always appends one at the END and — since 2026-08-24 — **keys its own two `✅` tests on the trailing marker too**, so it never changes a checkbox without leaving the marker that reverses it. That is what makes the two directions compose: SKUEL never authors a dateless `[x]` (one on a 🆔 line is the user's own Obsidian check — the inbound pass completes the task with today from it, Decision 3, and this pass then appends SKUEL's `✅ today`, after which SKUEL owns that completion), and a `✅ date` inside the task's own text is the user's prose (*"Compare ✅ 2025-01-01 vs now"*), never SKUEL's. Both wider readings destroy user-authored state: matching the checkbox reverts the user's own check, matching a token anywhere deletes words out of the description — and, on the completion side, suppresses the marker and leaves the `[x]` stuck forever. The un-check takes back only what SKUEL wrote.

**Amendment (2026-12-29) — the outbound half writes only into a note the inbound half has read.** All three operations leave alone a note the same sync refused or could not store, could not refresh from the device (`local_agent`), or that the wall or the `je_pro` consent gate does not open while its entry is still here. "Inbound before outbound" (Decision 3) holds a vault edit safe only where the inbound half took the note; in a refused one, operation 1 would re-check a box its owner had just unchecked. Each operation is driven by state, so the first sync that reads the note makes the writes that waited (`_unread_files`, `VaultReconciler._run_outbound`).

**Amendment (2026-12-31) — within a read note, the outbound half leaves alone any 🆔 line whose on-disk text differs from its edge's `source_line` base.** When a single task line's inbound edit is refused (keep-a-day, invalid field, task read/update failure, ownership mismatch) or cannot be parsed (e.g., an invalid `@context(...)` typo), inbound holds `EXTRACTED_FROM.source_line` at the pre-edit line while the note itself is read. Checking `vault_id_line_matches_base` before queuing `mark_done` or `mark_undone` keeps that line untouched on disk across syncs until fixed, while healthy sibling 🆔 lines in the same note continue to sync normally.

**Amendment (2026-12-29) — in a vault with no mirror, a note the outbound half has written into is read by the next sync, whatever its bytes.** The tracker row names the bytes of the last read. An owner who undoes SKUEL's write (unticks the line and takes its `✅ date` out, or ticks a line SKUEL has just un-checked) restores exactly those, so by its hash alone the note would be skipped as unchanged and the write made again over the edit. A write that changed the note therefore marks its row pending (`IngestionTracker.mark_pending`), and Decision 3's merge reads the line against the base that write advanced: the owner's edit is applied to the task. The mark sets the row's recorded mtime and nothing else, so it never changes which entity the row names and never makes a row; a write that changed nothing (a line already done, on every sync) marks nothing, so a quiet vault is skipped as ever. **Known limit:** a mirrored vault's note is not marked. On `local_agent` (ADR-075) an owner's undo of SKUEL's own write is still written over by the next sync: the mirror may go on holding its copy from before the write, after a fetch or a removal that failed, and a marked row would have that copy read as an undo nobody made.

**Change detection guard (stale-read prevention):**
Before writing, re-read the file and compute SHA-256. If it differs from the `vault_sync_hash` stored on the `UserEntry` Neo4j node (the hash at last successful sync), the file changed concurrently — abort the write and queue for re-sync. This handles Syncthing/iCloud delivery racing the write window. Hash is updated in the same Neo4j write as the task status update.

**Per-root sync serialization (added 2026-07-05, vault security arc PR 5):**
`VaultReconciler.sync` holds a lazily created `asyncio.Lock` keyed by the resolved vault root around the whole effectful body (consent gate + ingest + outbound). Two concurrent syncs of the SAME root serialize — the second waits, it never errors; distinct roots never block each other. The SHA-256 stale-read guard above remains the per-file defense against out-of-process writers; the lock removes in-process sync interleaving.

**No frontmatter library.** The writer edits task lines in place and never rewrites a note's frontmatter, so the frontmatter stays as its author wrote it. Reads go through `core/utils/frontmatter.py`. (`python-frontmatter`, named here until 2026-12-19, was never imported, and re-serializes frontmatter on write: ADR-067 § 3b.)

**NFS / network drives:** `rename()` atomicity is NOT guaranteed on NFS. If a user's vault is on a network drive, writes may appear partial to Obsidian. Document as unsupported; recommend local-disk vault.

---

### Decision 5 — VaultBridge as a Hexagonal Port

**All identity, change-detection, reconciliation, and conflict logic lives in `core/` behind a `VaultBridgePort` protocol.** The transport (filesystem vs. secure local-agent) is an interchangeable adapter.

```
core/ports/vault_bridge_protocol.py       ← VaultBridgePort protocol (pure interface)
core/services/vault/vault_reconciler.py   ← identity / merge / conflict (transport-agnostic)
adapters/vault/filesystem_adapter.py      ← Stage 1: direct file I/O (local Docker)
adapters/vault/local_agent_adapter.py     ← Stage 2+: secure agent channel (cloud)
```

The `VaultBridgePort` exposes:
- `read_note(user_uid, path) → NoteSnapshot`
- `write_task_updates(user_uid, path, updates, expected_sha256) → WriteResult`
- `list_changed_since(user_uid, since_hash) → list[ChangedNote]`

**Per-user from day one.** The port takes `user_uid` on every call — even though today only one user exists (Mike), the abstraction is multi-tenant. No global `INGESTION_PATH` is threaded through the port.

**Per-user personal ROOTS (amendment 2026-07-05).** "Per-user" originally stopped at the port signature: `VaultRegistry` held ONE personal template whose root every authenticated user resolved to (stamped with their own `owner_uid`), so in a multi-user deployment user B's sync would have ingested — and, after granting their own consent flag, written into — user A's vault directory. Resolution is now per-user end to end:

- The **primary** personal vault (`VAULT_ROOT`) is bound to one account at compose time (`SKUEL_PERSONAL_VAULT_OWNER`, else `SKUEL_DEFAULT_USER_UID`; boot refuses neither being set — ADR-091 S9). Its descriptor carries that real owner — the `SYSTEM_USER_UID` resolve-time stamping placeholder is gone.
- Every **other** user resolves to their own member vault at `{SKUEL_USER_VAULTS_ROOT}/{user_uid}/`, built on demand by a compose-injected `PersonalDescriptorFactory` (per-root fail-closed allowlist + root-bound bridge — the registry stays adapter-free, SKUEL022). A user with no member directory gets `Result.fail` — no code path serves one user another user's vault.
- `resolve_by_path` attributes personal paths to the vault's **bound** owner (primary root → its owner; `user_vaults/{uid}/…` → `{uid}`), making by-path ownership truly caller-independent. The nested-root guards treat member vaults as real vault roots (a scan of the user-vaults umbrella conflicts), and the reconciler's surface-independence guard refuses a sync whose by-kind and by-path owners disagree (e.g. a member family misplaced inside the primary root).

**Amendment (2026-12-12, Mike's ruling — a vault root belongs to one account).** The surface-independence guard covered the sync and its preview only, and only the owner disagreement. Measured over every layout an operator can make with a shell, one directory still answered for two accounts at other doors: a member directory that is a link (to `VAULT_ROOT`, to another member's folder, or anywhere else) handed that member the target's journal folders and showed "vault configured" on the sync page; `VAULT_ROOT` as another member's folder (by path or through a link) gave that member the owner's journal folders; a member family inside one of the owner's doorway folders had its notes ingested by the owner's sync as the owner's; and with `VAULT_ROOT` inside a member's folder, that member's sync passed the guard and, on `local_agent`, its mirror refresh deleted the owner's notes and wrote the member's files into the owner's vault before any refusal ran. The rule is now one predicate, `core/utils/vault_roots.py`, read twice:

- **At boot** `VaultConfig.validate_roots` refuses `VAULT_ROOT` and `SKUEL_USER_VAULTS_ROOT` when they are the same directory or either is inside the other, comparing resolved paths (as it already did against `INGESTION_PATH`, so a linked root that overlaps nothing stays allowed). The one sanctioned overlap is the owner's own seat: `VAULT_ROOT` exactly `{SKUEL_USER_VAULTS_ROOT}/{owner_uid}` — the owner reaches it as the primary vault, no one else's uid is that segment, and every door agrees.
- **On every lookup** `VaultRegistry.resolve` refuses a root that shares a directory with another registered root (the same predicate, so a link re-pointed after boot is caught), and a member directory that is a link — a real directory, never a link, the rule #1816 set for the four journal folders. Roots are compared resolved and by file identity — the same device and inode, the root itself or one of its ancestors — so a member directory that is the primary vault mounted again is refused, as is a root sitting inside another through a mount's second path. An identity that cannot be read for any reason but absence counts as shared: the root is refused. A member directory (or the owner's seat) that is a second mount of the family, or of a folder above it, holds every member vault, and is refused; a composed root is pinned to the directory its wall was built for, and the per-root lock is keyed by that directory, never the live path. Two member directories mounted from the same storage are not compared with each other, nor is a member directory mounted at `VAULT_ROOT` or `INGESTION_PATH` caught from the composed root's side (the member is refused; the owner or content scan still reaches it) — each is a stat of every member on every lookup, and a folder from *inside* another vault mounted at a member directory cannot be seen without the mount table: a member vault on another disk is a disk mounted at the family root, or storage no other vault uses mounted at the member directory. The two composed roots (content, primary) must still land where they did at composition — their descriptors' walls, bridges and mirrors serve that directory only — so a re-pointed root link is refused until restart. Sync and preview ask the registry again just before their first vault read, after the per-root lock and the consent read, and stop unless it names the directory the descriptor's wall was built for, with the device and inode it had when admitted, so a root that moves while one waits is refused there too. A root swapped during the mirror refresh's own agent calls is the check-then-open race filed with #1816's second row; a journal request holds its folders open and its root by identity (below). A refused root answers exactly as a missing one (`not_found` "personal vault"); the log names the path, for the operator. Every vault door — journals, sync, preview, describe (the sync page and consent form), the `local_agent` mirror, the duplicate-task cleanup script — gets its root there, so the reconciler's guard, which can no longer fire, is deleted, as is the preview's own nested-root check on the vault root. `ingest_directory`'s nested-root check stays: it guards a scan of any directory, not only a vault root, and still counts a linked member directory (never served, but a scan through it would sweep the vault it names). `resolve_by_path` does not apply the refusal: a path arrives resolved (so a linked member directory is judged by its target), and a real member directory the registry refuses — a second mount of another root — still names its uid by path. Falling through to the content default would hand such a path content authority; a refusal that ingestion carries as a hard failure is filed, not built.

**Admitted by identity (2026-12-13).** The lookup answers *which directory* it admitted, not only where it lands. `VaultRegistry.admit` looks at the root once (an `lstat` where it lands), hands that one look to every identity comparison the checks above make, looks again once they are done, and refuses a root that is not a directory, cannot be looked at, or changed while it was checked; it answers the descriptor with an `AdmittedRoot` (the landed path and the directory's device and inode — none for a composed root not made yet). A holder of the root compares against that identity: the journal door holds the root only when the directory it opened has it (`HeldFolder.open(..., identity=)`, else `FolderReplacedError`), and each of its place checks asks `VaultRegistry.admitted_root` — the same lookup and checks and one look, no descriptor built — and compares path and identity; the sync and preview record the admission's identity, never a second look taken after the lookup. So no request holds a directory the registry's checks did not judge: a root renamed and replaced, a link put at its name, or another vault's directory moved or mounted there, between the lookup and the open or during a run, is refused at the next check (the state × moment matrix is `tests/unit/adapters/test_vault_admitted_by_identity.py`). The limit above stands: a member is compared with the content and primary roots only, so another member's directory moved or mounted at a member's name *before* the lookup is admitted as that member's own.

**ADR-044 compliance.** The port lives in `core/ports/` (SKUEL022-clean). The adapters live in `adapters/vault/` (below the hexagonal boundary). No raw filesystem calls in `core/`.

---

### Decision 6 — Security Model (North-Star; NOT implemented in Stage 1)

**Local-agent trust boundary:** the local agent holds the only filesystem handle to the user's vault. The cloud app pushes/pulls only scoped delta changes through an encrypted channel. The vault path is never transmitted to the server.

**Syncthing relay model** is the strongest prior art: TLS session established inside the relay's plaintext connection — relay sees connection metadata (peer IDs) but cannot decrypt payload. Apply the same principle: local agent encrypts vault deltas before transmission; cloud stores and routes ciphertext only.

**Authentication:** per-device keypair enrolled once (similar to Syncthing device IDs), short-lived session token per sync operation. Revocation path needed before cloud deployment.

**Stage 1 (today, local Docker):** `filesystem_adapter.py` — direct file access, same machine, no encryption layer needed. All identity/reconciliation/conflict logic is identical.

**Stage 2+ (cloud deployment):** swap `filesystem_adapter.py` for `local_agent_adapter.py` with the encrypted outbound-only channel. Zero changes to `core/`. This is the "drop-in, not a rewrite" guarantee.

### Decision 7 — Access rights are the single axis; ingest owner is descriptor-by-path (2026-07-01)

The content vault and a personal vault do **not** differ in sync *nature* — the sync mechanism is uniform (files → `ingest_directory` → Neo4j). The only real difference is **access rights**, which SKUEL already derives from `EntityType` (Content Origin Tiers): curriculum is SHARED (no ownership check), activities/UserEntry are USER_OWNED (404 on non-owner). So both vaults ride **one descriptor-driven `VaultReconciler`** spine.

**Access rights stay `f(EntityType)`, computed at read time — never materialized on the node.** No `visibility`/owner is written onto SHARED curriculum; there is no schema change. The one thing ingest must get right uniformly is the **owner of USER_OWNED entities**, and it is resolved from the **vault descriptor governing the file's path** (`VaultRegistry.resolve_by_path`) at the ingestion **mechanism** — so no ingest surface (dashboard, reconciler, `vault_watch`, script) can substitute its own identity. Every `user_uid=` argument is reinterpreted as an *acting-user hint*, overridden by the descriptor for content-vault paths. `content_owner_uid` shrinks to "the account the content vault *acts as*."

Applied at **both** ingestion seams: the per-file `ingest_file` path *and* the `ingest_directory` bulk-upsert path (activity domains are bulk-ingested and never traverse `ingest_file`).

**Explicitly out of scope (documented invariant):** chunking/embedding. It is triggered by `entity_type == PathStep` *inside* `ingest_file` (a curriculum concern), decoupled via `ChunkEmbeddingRequested` → worker (FULL tier). The ownership refactor does not touch it.

**See:** `docs/patterns/UNIFIED_INGESTION_GUIDE.md` (Ownership section), `core/services/vault/vault_descriptor.py`.

---

### Decision 8 — The sync allowlist is code-defined; operator-configurability is deferred to a per-user mechanism, never a global knob (2026-07-01)

PR #482 (Decision 7) removed the `SKUEL_VAULT_SYNC_ALLOWED_DIRS` env read from `build_sync_allowlist`. It was reading a **privacy wall** (which folders of a personal vault may be ingested) from the ambient process environment, **deep in the call stack**. Because `main.py` loads `.env` with `load_dotenv()` (default `override=False`, [verified empirically](#verification)), a stale *exported shell* var silently shadowed `.env` and walled off `knowledge/` while `.env` said otherwise. The fix made the code-level doorway defaults (`_DEFAULT_SYNC_SUBDIRS`: `periodic_notes/`, `personal_notes/`, `activity_notes/`, `knowledge/`) the single source of truth.

Both Codex and Kody flagged that operators who relied on the env var now have it silently ignored. **We deliberately keep it removed (code-defined only), for two reasons that compound:**

1. **Re-wiring via `os.getenv` is unsound at *any* layer** — compose root included. `override=False` means an exported shell var still wins over `.env`, reintroducing the exact shadow bug. (This is *not* unique to the allowlist — `VAULT_ROOT`/`INGESTION_PATH`/`SKUEL_CONTENT_VAULT_OWNER` are equally shadowable. We tolerate it there because those fail **loud**; the allowlist was uniquely dangerous because it is a privacy wall that fails **silent**.)
2. **There is no current need, and the future need has a different shape.** One account holds a personal vault today (and since Decision 11 a second one could not write into the first's graph); the doorway folders are a deliberate ADR-073 design, a one-line `_DEFAULT_SYNC_SUBDIRS` edit if they ever change. Operator-configurability is **downstream of the hosting / multi-tenancy milestone** (ADR-073 §Consequences "multi-tenant allowlist" residual, R2, is hosting-gated). When it is needed it must be **per-user** — the personal vault *is* per-user (ADR-070 north star = per-user local agent). A global env var or a global config file is therefore **dominated: unneeded now, wrong shape later.**

**One Path Forward is preserved:** no second competing config source is introduced. `build_sync_allowlist(governed_root, *, allowed_dirs=..., content_root=...)` still accepts an explicit `allowed_dirs` (colon-separated, strictly-under-root validated, `":"` = wall-everything); compose simply never passes it. That parameter is the single seam — fed by code today, fed by a **per-user source** when hosting arrives.

**When the need is real, the mechanism is a vault-local marker file** (e.g. `.skuel-sync-allowed` at the personal vault root) read once and passed to `build_sync_allowlist(..., allowed_dirs=...)`. It is the only candidate that is per-user *without* moving allowlist resolution from compose-time to resolve-time, cannot be shadowed by shell env (read by path), reuses the existing strictly-under-root guard, and is owned/discoverable by the person whose privacy it governs. Graph-native per-user settings (UI-managed) remain the eventual north star but require resolve-time allowlist construction — a deliberate later step, not this decision.

**Rejected:** (a) `os.getenv` at compose (Kody's suggestion) — reintroduces the shadow; (b) a global app-level config file — shadow-proof but wrong shape (global, not per-user).

Fail-closed posture is unchanged: unset → doorway folders only; a newly-created folder stays silent until explicitly opted in; the `je_*` `STAGING_EXCLUDED_DIRS` floor applies unconditionally, beneath and independent of the allowlist.

<a name="verification"></a>**Verification (2026-07-01):** with a `.env` setting `X=from_dotenv` and an exported shell `X=from_shell`, `load_dotenv()` (override=False, as `main.py`) resolves `X=from_shell` — the shell shadows `.env`. `load_dotenv(override=True)` resolves `from_dotenv`. Confirms both that the original bug is real and that no `os.getenv`-based restore is sound while `main.py` loads with `override=False`.

**See:** `core/services/ingestion/config.py` (`build_sync_allowlist`, `_DEFAULT_SYNC_SUBDIRS`, `STAGING_EXCLUDED_DIRS`), `services_bootstrap/compose.py` (allowlist wiring), ADR-073 §Consequences (R2 multi-tenant allowlist residual).

---

### Decision 9 — Ingestion is human-initiated per event; one reconciler engine; the continuous watcher is deleted (2026-07-01)

`docs/Reviews/SYNC_UNIFICATION_REVIEW.md` (a *One Path Forward* pass over #482) surfaced two consolidation debts. PR 1's commit message promised PR 2 would *retire* `/api/ingest/directory` and `scripts/vault_watch.py`; PR 2 kept both working and removed only the admin button. The result: a parallel directory-ingest door (**A1**) and three sync triggers spanning two engines — the raw `/api/ingest/*` door vs. the `VaultReconciler` (**A2**). This decision resolves both. It also **enforces Alternative E** below, which rejected the continuous watcher in prose on 2026-06-16 while the code kept `vault_watch.py` alive as a live trigger — the exact intent-vs-reality drift the review caught. <!-- historical -->

**Ruling 1 — one engine (resolves A1).** The raw arbitrary-path `POST /api/ingest/directory` door is **deleted**. The single directory-ingest path is the `VaultReconciler`, reachable over HTTP as `POST /api/vault/sync` (PERSONAL, session user) and `POST /api/vault/sync/content` (CONTENT, admin, inbound-only); the admin dashboard's former "Ingest Directory" card becomes a **"Sync content vault"** button onto the latter. Arbitrary-path / glob admin ingest is retired with it — a pre-vault-era capability Mike confirmed (2026-07-01) is not needed, since the vault is the ingestion source of truth. PR 1's "to be retired" language is honoured, not deferred.

**Ruling 2 — human-initiated *per event* (resolves A2).** Ingestion happens exactly when a person asks for it. Sanctioned entry points, all explicit and all onto the one reconciler engine:
1. the "Update from my vault" button → `POST /api/vault/sync`;
2. the admin "Sync content vault" button → `POST /api/vault/sync/content` (the content vault, inbound-only);
3. a one-shot, human-run `scripts/vault_bridge_sync.py` (in-process reconciler).

**No unattended scheduler of any kind.** The continuous poll-loop is deleted, and cron / systemd-timer ingestion is out of scope. Mike's rationale: *a continuous watcher adds no value when the machinery is human-started anyway; per-event initiation is the cleaner, more honest system — you sync because you decided to.*

**Why per-event, not merely "machinery human-started."** The looser reading (launching a daemon is itself the explicit act, so a background watcher is fine) was considered and rejected: it re-imports the property we are removing — a scheduled `--once` is a continuous watcher wearing a cron hat, "not human per event" via a timer instead of a poll-loop. Sanctioning it would reopen the same drift this decision closes.

**Enforcement (done in this PR):** deleted `scripts/vault_watch.py` (the continuous poll-loop) and `scripts/provision_vault_watcher.py` (the watcher's HTTP service-account provisioner — obsolete once sync is in-process); deleted `POST /api/ingest/directory` and its route-level test; added `POST /api/vault/sync/content` (admin) onto the reconciler; rewired the ingestion dashboard's directory card to a "Sync content vault" button; replaced `./dev vault-watch` with one-shot `./dev vault-sync` (→ `vault_bridge_sync.py`); updated the CLAUDE.md ingestion note. <!-- historical -->

**Rejected:** (a) cron / systemd `--once` as sanctioned automation — violates per-event-human initiation; it is Alternative E by another name. (b) keeping `/api/ingest/directory` as a parallel raw ingest door — One Path Forward forbids two live paths to one outcome. <!-- historical -->

**Unchanged:** this decision governs *triggers and engine count only*. Descriptor-by-path ingest ownership (Decision 7) and the code-defined default-deny sync allowlist (Decision 8) are untouched; the fail-closed privacy wall still applies beneath every entry point above.

**Amendment (2026-09-21, Mike's ruling — Ruling 1 made true in code).** Two more raw directory doors outlived the 2026-07-01 deletion: `POST /api/ingest/vault` (`vault_path` + `subdirs`) and `POST /api/ingest/domain/{domain_name}` (`source_path` + glob `pattern`, the domain name a label, not a filter). Both called `ingest_directory` directly over a caller-chosen sub-directory — the partial ingest that leaves deletions unreconciled, authored edges unretracted and 🆔 lines unretired — and neither had a consumer (the domain door's only poster, a list-page trigger, was never mounted and was deleted 2026-02-26; nothing ever posted to the vault door). Both are deleted, with `UnifiedIngestionService.ingest_vault`, the `ingest_directory(dry_run=True)` preview mode (`DryRunPreview`, `check_existing_entities`) that only the domain door reached, and the two result fragments only it rendered — and with `scripts/ingest_user_activities.py`, a 2026-03 one-off (hard-coded user, a `data/user_vaults/` input that no longer exists, raw `ingest_directory` twice plus a hand-written `OWNS` merge the bulk upsert has written itself since ADR-086). **The reconciler is now the one directory-ingest path and `VaultReconciler.preview` the one dry run**, and there is no scoped re-ingest below a vault (see the 2026-09-22 amendment). `POST /api/ingest/file` (single file) and `POST /api/ingest/bundle` (manifest-listed files) remain — neither is a directory ingest. <!-- historical -->

**Amendment (2026-09-22, Mike's ruling — one ingestion system).** The two doors the first amendment left standing are deleted, with everything only they reached. `POST /api/ingest/bundle` → `UnifiedIngestionService.ingest_bundle` → `batch.ingest_bundle` (`manifest.yaml` → `import_order` → `find_entity_file` → per-file `ingest_file`, reported as `BundleStats`): nothing ever posted to it, no `manifest.yaml` exists in either vault or the repo (the five SEL bundles left the tree with `yaml_templates/` in 2026-03), and its one capability — caller-ordered phases — is what the two-phase directory ingest makes unnecessary (every node lands before any edge; same-sync forward references resolve on one pass). `POST /api/ingest/file` and the dashboard's "Ingest File" card: the card had posted without the CSRF header since the door was CSRF-protected on 2026-04-19, so every click 403'd for five months and nobody noticed — and a one-file re-sync is what smart mode already is (an edited file is the only one the walk re-processes; `--force` re-processes the rest). With them go `_validate_ingestion_path` / `_resolve_allowed_ingestion_roots` / `_reject_symlink_file` and the `SKUEL_INGESTION_ALLOWED_PATHS` knob — a path allowlist for HTTP doors that no longer exist (the reconciler resolves roots from vault descriptors, never from a request body) — and `scripts/ingest_nous.py` + `scripts/generate_kus_from_moc.py` + `core/utils/hierarchy_parser.py`, an initial-commit pair that generated a `ku:`-spelled file per MOC heading (the colon spelling is retired; the input MOC and output folder no longer exist; `moc: true` frontmatter is the ORGANIZES authoring surface). `ingest_file` the *method* stays: it is the per-file pipeline the walk runs and the vault UserEntry door. **Ruling 2's entry points are the three doors as built** — the two sync buttons and the script; the reconciler has no single-path variant. **A changed file is re-ingested by the next sync, the whole vault by `--force`; there is no single-path variant and none is scheduled** (Mike, 2026-09-22 — a forced re-ingest of one *unchanged* file is not a want, and smart mode already re-processes every file whose content changed). `ingestion_api.py` keeps one route, the chunk-regeneration admin tool. <!-- historical -->

**See:** `docs/Reviews/SYNC_UNIFICATION_REVIEW.md` (A1, A2), Alternative E (below), Decision 7, `scripts/vault_bridge_sync.py`, `adapters/inbound/vault_routes.py` (`POST /api/vault/sync`, `POST /api/vault/sync/content`), `core/services/vault/vault_reconciler.py` (`sync`).

---

### Decision 10 — Curriculum ingestion is one-way; the content vault is the sole author of curriculum structure (2026-09-03)

"Bidirectional" in this ADR is task state on PERSONAL vaults (Decisions 1–4). The content vault has
one direction: Obsidian authors, SKUEL ingests, nothing writes curriculum back. Mike ruled it
2026-07-11, when a "make the content vault bidirectional like the personal vault" request resolved,
on clarification, to the edit-and-resync workflow the inbound sync already is — an edited file
re-ingests on the next human-initiated sync (Decision 9); a deleted file removes what it declared.
The re-sync contract is stated once, in the `unified_ingestion_service` module docstring.

**Curriculum structure** here means Ku, PathStep and LearningPath — their properties, bodies and
edges — plus CURRICULUM-scope Exercises. Verified 2026-09-03:

- Ku, PathStep and LearningPath have no create/update/delete route: their `DomainRouteConfig`s
  (`ku_routes.py`, `path_steps_routes.py`, `pathways_routes.py`) declare no `crud=`. The PathStep
  composition endpoints (`/api/path-steps/{content,attach-to-path,detach-from-path,relationships,
  tags,organize,unorganize,reorder}` in `path_steps_api.py`) have no UI caller — the UI posts only
  learner state (`start`, `bookmark`, `mark-read`; Ku `mark-studying`, `mark-understood`).
- `ExerciseCreateRequest` refuses `scope: curriculum` — such exercises "are authored in the
  content vault and ingested, not created via the API".
- The one in-app curriculum-edge write, prerequisite-suggestion approval, lands as an Edge YAML in
  the content vault's `edges/` (`PrereqSuggestionService`) — the vault stays the author and the
  next sync reads it back. *(Superseded by ADR-091 N3: the approval door goes and Mike writes
  edge files himself — implementation pending; live until its change merges.)*

**What SKUEL does author in-app** (the sole-author claim stops here): PERSONAL / ASSIGNED /
ASSESSMENT exercises, which are user-owned. *(Superseded by ADR-091 S4: exercises are authored only
in the content vault — implemented, change 4.)* The six PathStep-owned Activity Templates keep a JSON
CRUD (TEACHER+), but the vault is their author. *(Superseded by ADR-091 S8: the JSON CRUD is gone — implemented, change 7b.)*

> **Amended 2026-09-05 — Activity Templates are no longer an exception.** Decision 10 named them
> in-app-authored because the teaching UI was their only door. It was also the reason zero
> templates existed: they had been given precisely the surface the Activity instances deleted in
> March. They are now vault-ingestible (`type: task_template`, …; a PathStep attaches them via
> `{domain}_template_uids:` frontmatter), so Decision 10's sole-author claim extends to them and
> the remaining exception is user-owned exercises. The teaching create/edit/detach forms were
> deleted 2026-09-06; `/teaching/ps/{ps_uid}/templates` survives as a read-only panel on the PS
> detail page. See [activity-templates-vault-door.md](../roadmap/done/activity-templates-vault-door.md).

**Consequence.** A SKUEL-side editor for curriculum structure is a new decision, not an extension
of this one: it needs outbound-before-inbound ordering in the reconciler, two-sided conflict
handling (dirty entity + changed file SHA → skip both, warn, explicit accept-vault / accept-SKUEL),
and merge-in-place frontmatter edits under Decision 4's VaultWriter rules. Until one ships, "make
the content vault bidirectional" resolves to this decision.

**See:** Decision 7 (the two vaults differ only in access rights), Decision 9 (human-initiated
sync), CLAUDE.md § Unified Content Ingestion, `docs/user-guides/how-your-content-is-used.md` (the
personal vault's own direction statement).

### Decision 11 — A personal vault writes only its owner's graph (2026-10-02)

The vault doors were built for one vault owner. Measured 2026-10-01 with two (the primary root
and a member vault, through `ingest_directory`): an Edge file wrote any relationship between any
two uids, `OWNS` and `SHARES_WITH` included; a file naming another user's uid re-owned that node —
and so did two users with the same filename and no `uid:` line, because the generated uid was
`{prefix}.{file stem}`; deleting the file that had taken the node then deleted it; frontmatter
targets linked across users; a Group file's `owner_uid` beat the vault owner; a member's
`type: ku` file rewrote a content-vault Ku. Ruled with Mike in three rounds (2026-10-01):

1. **What a personal vault holds.** The six Activity types, `life_path` and `user_entry`
   (journals, fulfilled assignments, knowledge notes). An Edge file, a Group file and every
   curriculum type (Ku, PathStep, LearningPath, Exercise, Resource, the six Activity Templates)
   are synced from the content vault only; in a personal vault each is refused and reported as
   ignored-with-reason, by the directory door, the single-file door and the preview alike.
   A typeless `moc: true` file is a PathStep and is refused with a pointer to
   `type: user_entry` + `pipeline: knowledge`. `life_path` takes the vault's owner, not its
   `user_uid:` line (how it meets the designation model is deferred —
   `docs/roadmap/vault-life-path-designation.md`).
2. **The upsert never changes a node's owner — in every vault.** The node template reads the
   node's owners (`:OWNS`, `user_uid`, `owner_uid`) under the MERGE's lock and writes nothing to a
   node someone else owns; the file is refused in words that never say whose it is. The
   single-owner "stale owner" delete it replaces was the same statement as the takeover.
3. **Per-file identity.** A uid-less personal Activity or life-path file takes
   `hashed_uid(prefix, owner, path)` (`{prefix}_{16 hex}`) — so a file that has not moved and
   took its path's first uid derives the same uid when its tracker row is lost, and two owners
   never share one — and
   keeps it through its tracker row (re-sync, rename, retry), the path-keyed identity
   `user_entry` notes already had. A moved file whose row is lost is made again under its new
   path's uid, and the earlier node stays until it is removed. The content vault keeps `{prefix}.{file stem}`.
   **A personal file never authors a `uid:` line** (ruled with Mike, 2026-10-18): its identity is
   always derived from its owner and path. Uids share one namespace across every user and the
   curriculum — two learners writing `uid: task.morning-run` would collide — so the authored
   `{prefix}.{ns}.{slug}` belongs to the content vault only. A personal file with a `uid:` line,
   of any personal type, is refused as ignored-with-reason by all three doors and the preview,
   telling its author to remove the line (`personal_vault_refusal`). On the day of the ruling no
   personal file carried one.
4. **Links.** A personal file's frontmatter targets are its owner's or unowned published
   content (a Ku marked `publication_state: draft` is refused, NB-2f) — the link-edge guard's rule (`partition_link_edges`), applied before the node lands; a refused
   target is warned exactly as a missing one is.
5. **The content vault.** An Edge file joins two `:Entity` nodes — every ownership, sharing or
   membership edge has a `:User` or `:Group` end, so none can be written — and never authors an
   access type even between two entities (`RelationshipName.is_access_relationship`: `OWNS`,
   `SHARES_WITH`, `SHARED_WITH_GROUP`, `SUBMITTED_TO_GROUP`, `MEMBER_OF`); a Group file's owner is
   the vault's resolved owner.
6. **One folder per vault.** Compose refuses a personal root that overlaps `INGESTION_PATH`, on
   every transport (`VaultConfig.validate_roots`): a path resolves to one vault, and a personal
   vault holds no curriculum.
7. **The content vault holds no one's own content** (ruled with Mike, 2026-11-23). It ingests
   curriculum, the curated resources, Edge files and Group files. Every personal type — the six
   Activities, `life_path`, `user_entry` — is refused as ignored-with-reason, the mirror of point 1:
   an Activity's reason points at its Activity Template (`type: task_template` …), the practice a
   step asks of its learners; a note's at a personal vault, or at removing its `type:` line to keep
   it as a plain note. An `interaction` is recorded by the app as a learner works, so both vaults
   refuse it. Every door gives one verdict (`vault_refusal`): the directory door's parse stage, the
   single-file door, and the preview, which runs that parse stage and so names a refused file in
   the sync's own line. Measured on the day: the content vault had written ten Activity samples and
   two curriculum drafts typed `user_entry`, each owned by the admin account the vault acts as; no
   learner-facing reader returned them. Mike ruled the samples become templates and the drafts
   plain notes.
8. **An old line does not undo a later move in the app** (ruled with Mike, 2026-12-28). A principle
   informs a choice or the choice went against it, never both ([ADR-090](ADR-090-one-link-per-fact-a-view-per-domain.md)
   § 3), so a file's line for one link deletes the other. A line the file already held at its last
   sync (its row's `authored_edges` fingerprint) is passed over while the pair holds the other link.
   A line the learner adds or changes counts. The old line stays in the note, out of date, until
   they edit it: SKUEL writes nothing into a note but its task lines. A link removed in the app
   comes back on the file's next ingest while the line is there, as every link written in a file
   does.

**See:** `core/services/ingestion/vault_policy.py`, `tests/integration/test_personal_vault_doors.py`
(every rule through all three doors), `tests/unit/services/ingestion/test_vault_writer_census.py`.

---

## Resolved Design Questions (2026-06-16)

**1. Trigger scope:** Originally "support BOTH — sync all changed notes AND sync a single note; the API supports both from day one." **As built (Decision 9, amended 2026-09-22): one trigger.** `VaultReconciler.sync` walks the whole vault in smart mode, so "sync a single note" is what the one button does when one note changed — the unchanged rest is hash-skipped. No single-path API variant was ever built, the raw per-file HTTP door that stood in for it is deleted, and no scoped re-ingest exists: a changed file is re-ingested by the next sync, the whole vault by `--force` (ruled 2026-09-22 — nothing is scheduled).

**2. Undone round-trip (SKUEL→Obsidian `- [ ]` write):** Originally **OUT OF SCOPE for v1** — *"re-opening a completed task is not a current workflow and re-introducing it does not justify the complexity."* The deferral rested on three claims, and it was **AMENDED 2026-08-24** because two of them turned out to be false:
- ~~The INBOUND direction (Obsidian edit `- [ ]` → SKUEL re-opens task) works for free~~ — **false, and it is what made the deferral unsafe.** At the time no status-reconciliation branch existed beside the extraction guards, and Guard 2b deliberately skipped any already-🆔'd line (it was built later, as the R4 arc — Decision 3). So the vault could not correct itself either: a task re-opened in SKUEL kept its `- [x] … ✅ date` line indefinitely, with a ✅ date recording a completion that had been withdrawn.
- ~~It is only a UX gap, not an architectural inconsistency~~ — a stale `✅ date` in the user's own files is a **wrong record**, not a missing feature. The vault is the source of truth for personal data (ADR-070's own premise); SKUEL writing a completion into it and then never withdrawing it is the app falsifying that record.
- The complexity claim held, and was paid down first: the un-check inherits `WriteResult.updates_applied` (protocol v2), so it reports its own per-update outcome instead of hiding a miss inside a file-level success.

**The amendment (Mike, 2026-08-24), stated as built:** a reopen DOES un-check its vault line and strip the `✅` date — **but only the lines SKUEL itself completed.** A **trailing** `✅ date` token is the discriminator, not the checkbox: the done write always appends one at the end, so a dateless `[x]` on a 🆔 line is definitionally the user's own Obsidian check — and because it appends at the END, a `✅ date` inside the task's own text was never SKUEL's either. The done write keys on the same trailing predicate, so every checkbox SKUEL changes carries the marker that reverses it. A vault-side dateless check is the user's edit — the inbound pass reads it as a completion (Decision 3) — and reverting it here would fight the completion it produced. So the operation is the narrow, defensible claim — *a withdrawn completion must not leave SKUEL's own completion token behind* — not a claim of ownership over the checkbox. A dateless `[x]` is not SKUEL's to take back: the inbound pass completes the task from it and the done write then dates the line. The trigger is the outbound pass's **state predicate** — "this task is not `completed` AND its line is still marked done" — not the `TaskReopened` event (whose subscribers are context invalidation and goal progress, never this write). `is_reopen` is only knowable after the guarded write returns the prior status (ADR-087), so the graph write has already committed before any consumer could run and a failed vault write would have **no retry**: re-issuing writes nothing, because the prior is no longer `completed`. A one-shot transition needs a state predicate, not an event. The field-authority table row for undone moves from "deferred" to SKUEL-authoritative.

**Inbound (R4, #1344, 2026-09-16):** a vault-side check or un-check of a 🆔 line reaches SKUEL on the note's ingest — Decision 3's merge, as built. The two directions meet on the base: SKUEL's own un-check advances it, so the next ingest does not read the restored `- [ ]` as a vault edit.

**3. Hash database location:** Neo4j. Stored as `vault_sync_hash` on the `UserEntry` node — no extra state file alongside the vault.

**4. ID injection consent:** **First-run notice.** Before SKUEL ever writes to the vault (first "Update from my vault" invocation per user), surface a one-time confirmation that explains SKUEL will inject `🆔` IDs into task lines. User must acknowledge once; subsequent syncs proceed silently. Gate stored as a user preference flag.

**Amendment (2026-07-05, vault security review):** consent now gates the ENTIRE first sync — read (inbound ingest of the allowed doorway folders) AND write — not just outbound. Previously the first sync ingested the whole allowed vault tree before asking; `VaultReconciler.sync` now checks `vault_write_consent` before the first `ingest_directory` call and returns `first_run_notice` without reading anything. The content vault (admin, inbound-only) stays consent-free.

**Amendment (2026-07-05, vault security arc PR 7):** the dry-run preview (`VaultReconciler.preview`, "Preview sync" on `/submissions/sync`) shares the same consent gate — preview hashes/compares vault files, which is a read, so a not-yet-consented user gets `first_run_notice` (the consent form), never a preview.

---

## Alternatives Considered

### Alternative A — Content hash as join key (PR-2 current)
**Rejected.** Fails on any edit to the task line (title change, date change, tag edit). The normalized checkbox hash (`- [ ]` canonical) handles the check/uncheck case but not general edits. Not viable as a durable identity mechanism.

### Alternative B — Line number as join key
**Rejected.** Fails on any insertion above the target line. Fragile by construction.

### Alternative C — Obsidian block references (`^block-id`)
**Not chosen for task lines.** Obsidian block refs (`^id`) work on ANY block (paragraphs, headings, list items). They're independent of the obsidian-tasks plugin and appear at the END of the line after a space. However, obsidian-tasks 🆔 IDs are the canonical identity for task-specific round-tripping (the plugin reads and writes them); using block refs would require maintaining a parallel ID scheme. 🆔 is the right choice for tasks; block refs remain available for non-task line references.

### Alternative D — Full CRDT (Automerge/Yjs)
**Rejected for now.** Ink & Switch's Peritext (CSCW 2022) explicitly defers block-level structured-record CRDTs — no production library solves the "task line as structured record" problem at the character level. Automerge handles same-property conflicts via actor-ID LWW, which is identical to the chosen field-merge + LWW policy without the library dependency. May be revisited if SKUEL expands to collaborative editing across multiple users on the same vault.

### Alternative E — Continuous background watcher (the former `vault_watch.py`)
**Explicitly rejected by Mike** (2026-06-16), **deleted in code by Decision 9** (2026-07-01; `vault_watch.py` is gone). User-triggered sync is the correct UX. The watcher also used `POST /api/ingest/directory` → `batch.ingest_directory`, which bypassed `UserEntryService` entirely (no OWNS edge, no extraction, no processor) — architecturally the wrong path for periodic notes regardless of the UX choice. Decision 9 extends this rejection to *all* unattended scheduling (cron / systemd `--once`) and removed the watcher rather than leaving it live.

---

## Consequences

### Positive
- ✅ Both surfaces (Obsidian and SKUEL) are first-class — no "primary" editor.
- ✅ SKUEL is the history/lineage/graph authority; Obsidian is the authoring surface.
- ✅ VaultBridge port makes Stage 1 → Stage 2 transport swap a single-adapter replacement.
- ✅ Per-user from day one — every SKUEL user gets a private vault bridge, not just Mike.
- ✅ LWW-by-timestamp conflict policy is complete, correct, and operationally simple.
- ✅ Atomic rename() prevents corrupt notes even on process kill during write.

### Negative
- ⚠️ SKUEL now writes to the user's vault — this is a new class of action (ADR-014's "ingestion one-way" is superseded for the VaultWriter adapter specifically).
- ⚠️ ID injection modifies vault files silently on first sync. Must be communicated to users.
- ⚠️ NFS/network-drive vaults are not supported for the atomic-write guarantee.
- ⚠️ The local-agent security model (Stage 2) is NOT implemented now — Stage 1 is local-only; cloud deployment cannot proceed without completing Stage 2.

### Risks

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| User edits file while sync write is in progress | Low (user-triggered, short window) | Medium (stale write) | SHA-256 stale-read guard — abort + re-queue |
| Duplicate `🆔` IDs (SKUEL mints same ID as plugin) | Low (different minting moments) | Medium (wrong task matched) | SKUEL mints from a `sk_` namespace prefix: `🆔 sk_<6chars>` to avoid collision space overlap |
| Plugin adds new emoji field in future version | Low | Medium (parse miss) | PR-2's obsidian adapter is the single parse boundary; update in one place |
| obsidian-tasks changes `🆔` semantics | Very low (stable since Tasks 6.1) | High | Pin a minimum Tasks plugin version in docs; monitor GitHub releases |

---

## Implementation Stages

**Stage 1 — Local filesystem VaultBridge (current target):**
- `VaultBridgePort` protocol + `FilesystemVaultAdapter`
- `VaultReconciler` — field-merge + LWW logic
- `VaultWriter` — atomic rename(), ID injection, status round-trip
- "Update from my vault" button → `POST /api/vault/sync` → reconciler
- Route the `user_entry` path out of `batch.ingest_directory` through `UserEntryService` (fixes the directory-routing gap discovered in PR-3 verification)
- Fix FULL-tier double-extraction (dsl_bridge must skip checkbox lines)

**Stage 2 — Local-agent transport (cloud deployment prerequisite):**
- `LocalAgentVaultAdapter` — encrypted outbound-only channel
- Per-device keypair enrollment + short-lived session tokens
- Relay-pattern: cloud routes ciphertext; never holds filesystem access
- **Concrete protocol + implementation spec: ADR-075 (2026-07-05)** — resolves the relay-vs-counterparty topology tension in Decision 6 and plans the B2/B3/B4 build.

**Not in scope for either stage:**
- Recurrence expansion in SKUEL (read `🔁`; create instances in Obsidian is the plugin's job)
- Dependency graph (⛔) write-back to vault (read-only import)
- Historical notes: periodic notes older than `INGESTION_PATH` scan start (treated as new on first sync)

---

## Documentation

### Related Documentation
- ADR-014: Ingestion one-way design (superseded by VaultWriter for vault sync only)
- ADR-044: Hexagonal boundary (VaultBridgePort lives in `core/ports/`)
- ADR-054: UserEntry unified pipeline
- ADR-069: EXTRACT_ACTIVITIES pipeline (one-way foundation)
- `docs/patterns/UNIFIED_INGESTION_GUIDE.md` (update when VaultWriter lands)

---

## Changelog

| Date | Author | Change | Version |
|------|--------|--------|---------|
| 2026-06-16 | Claude Code | Initial draft from deep research (112 agents, 29 sources) | 0.1 |
| 2026-06-16 | Mike | Resolved 4 design questions: trigger scope (both), undone (deferred v1), hash→Neo4j, ID injection→first-run notice | 0.2 |
| 2026-07-01 | Claude Code | Decision 7 — access rights as the single axis; ingest owner resolved descriptor-by-path at the mechanism (surface-independent); chunk/embed documented out of scope | 0.3 |
| 2026-07-01 | Claude Code | Decision 8 — sync allowlist stays code-defined; operator-configurability deferred to a per-user vault-local marker (hosting-gated); global env/file rejected (shadow + wrong shape). Closes PR #482 open question. | 0.4 |
| 2026-07-01 | Mike + Claude Code | Decision 9 — ingestion is human-initiated per event (1a); raw `/api/ingest/directory` deleted, content-vault sync unified onto the reconciler via new admin `POST /api/vault/sync/content` (resolves review A1); continuous watcher + provisioner deleted, all unattended scheduling out of scope, enforcing Alternative E (resolves review A2). | 0.5 |
| 2026-08-24 | Mike + Claude Code | **Resolved Design Question 2 AMENDED** — the undone round-trip is BUILT: a reopen un-checks its vault line and strips the `✅` date, byte-exact reverse of the done write, gated on a TRAILING `✅` token so it only ever takes back SKUEL's OWN write (a dateless `[x]` the user ticked, and a `✅ date` in their own task text, are both left alone). Two of the deferral's three premises were false (inbound does not "work for free"; a stale `✅` date is a wrong record, not a UX gap). Driven by the outbound pass's state predicate, not by `TaskReopened` (which stays published and deliberately unsubscribed). Field-authority row for undone moves to SKUEL. Wire-protocol change: `PROTOCOL_VERSION` 2 → 3. ⚠️ Outbound only — inbound propagation stays parked (deferred-work § R4). | 0.6 |
| 2026-09-03 | Mike + Claude Code | **Decision 10** — curriculum ingestion is one-way; the content vault is the sole author of curriculum structure (Ku/PathStep/LP + CURRICULUM-scope exercises: no create/update/delete route; the PS composition endpoints have no UI caller; prereq approval writes into the vault). The in-app-authored exceptions are named: Activity Templates (teaching UI) and user-scoped exercises. Records Mike's 2026-07-11 ruling (signal arc, Q3). | 0.7 |
| 2026-09-05 | Mike + Claude Code | **Decision 10 AMENDED** — Activity Templates leave the in-app-authored exception list: they are vault-ingestible (`type: <domain>_template`, PathStep attaches via `{domain}_template_uids:`). The teaching UI was their only door and the whole explanation for zero templates existing. User-scoped exercises remain the one exception. See `roadmap/done/activity-templates-vault-door.md`. | 0.8 |
| 2026-09-15 | Claude Code | **Decision 1 AMENDED** — a 🆔 line deleted from a surviving note retires its `EXTRACTED_FROM` edge on the file's re-ingest (both keys gone: 🆔 absent, digest on no 🆔-less line); the task stays, edge-less. A stripped token (one key gone) is recognised by hash and re-minted by the outbound injection arm, which now runs for any edge whose 🆔 the file does not carry. **Decision 4 op. 2 AMENDED** — the 🆔 is written in front of a trailing `✅ date`, so the done marker stays trailing and the next sync does not append a second date. Closes deferred-work § "Line Deletions Leave `EXTRACTED_FROM` Edges" (`roadmap/done/line-deletions-leave-extracted-from-edges.md`). | 0.9 |
| 2026-09-15 | Mike + Claude Code | **R4 PR 1 (#1343) — identity survives a line's disappearance for one sync.** `EXTRACTED_FROM.source_line` (the base — written on create, seeded where absent, carried by re-point and revival, not yet advanced); the three grace stamps on Task, written by the retiring statement (pre-pass and note deletion alike); `find_task_by_vault_id` (live edges ∪ stamped tasks); moves re-pointed and revivals re-linked in one statement each; Guard 4 writes the edge for a twin with none to the entry; the end-of-sync sweep (graph-clock cutoff, hold over an incomplete inbound pass) clears terminal and still-tracked tasks' stamps. | 0.10 |
| 2026-09-15 | Mike + Claude Code | **R4 PR 2 (#1344) — reconciliation, both directions.** Decision 3's merge built: `reconcile_task_line` (three-way per field: checkbox both ways, title, 📅, ⏳, priority, `#tags`), one intent through `update_task`, base and digest advance only on ok; a refusal re-warns every sync and leaves the note un-stamped. Found while building: SKUEL's own outbound writes advance the base too (`_OwnWrite`). A dateless vault tick completes with today; `[ ]` on a cancelled task is not a reopen. Decision 2's `[x]`/`[ ]`/field rows became true. | 0.11 |
| 2026-09-16 | Mike + Claude Code | **R4 PR 3 (#1345) — deletion cancels open tasks.** The sweep posts `CANCELLED` through the facade for an open, untracked task whose stamp predates the sync, clearing the stamp only on ok; `VaultSyncStats.tasks_cancelled_by_deletion`. Review-found: the hold was blind to a vault in doubt as a whole — `vault_read_refused` (empty walk / mass-deletion refusal) joined `inbound_pass_incomplete`. Ruled: the stamp clears with the cancel (a line typed back after it is a new task); a note moved into a walled folder is a deleted note to the tracker. | 0.12 |
| 2026-09-16 | Claude Code | **R4 PR 4 (#1346) — this ADR states the built mechanism.** Status annotation retired; Decision 1 gains the R4 amendment (base, stamps, moves, sweep); Decision 2's table rewritten row by row (three-way per field, the deletion and move rows, 🛫 not synced); Decision 3 gains "the merge, as built"; Decision 4 op. 3 and Resolved Design Question 2 no longer say a vault-side check does not reach SKUEL. Build plan → `roadmap/done/r4-vault-inbound-propagation.md`. | 1.0 |
| 2026-09-21 | Mike + Claude Code | **Decision 9 AMENDED** — Ruling 1 made true in code: `POST /api/ingest/vault` and `POST /api/ingest/domain/{domain_name}` (raw `ingest_directory` over a caller-chosen sub-directory, no consumer) deleted with `ingest_vault`, the `dry_run` preview mode of `ingest_directory` and its two fragments; the reconciler is the one directory door, `VaultReconciler.preview` the one dry run. | 1.1 |
| 2026-09-22 | Mike + Claude Code | **Decision 9 AMENDED again — one ingestion system.** `POST /api/ingest/file` (+ the dashboard card that had 403'd since 2026-04-19) and `POST /api/ingest/bundle` (+ `ingest_bundle`, `BundleStats`, `find_entity_file`; no manifest ever existed) deleted with the HTTP path allowlist (`_validate_ingestion_path`, `SKUEL_INGESTION_ALLOWED_PATHS`) and the nous generator pair (`ingest_nous.py`, `generate_kus_from_moc.py`, `hierarchy_parser.py`). Ruling 2's entry points restated as the three doors built; Resolved Design Question 1 restated as built (one trigger). | 1.2 |
| 2026-09-22 | Mike + Claude Code | **No scoped re-ingest — the open conditional closed.** The 2026-09-21 and 2026-09-22 amendments and Resolved Design Question 1 each ended by hedging that "a scoped re-ingest, if ever wanted, is a `--path` option on `scripts/vault_bridge_sync.py`". Ruled: a forced re-ingest of one *unchanged* file is not a want. All three now state the built behaviour — a changed file is re-ingested by the next sync, the whole vault by `--force` — and no `--path` option is registered as staged work. | 1.3 |
| 2026-10-02 | Mike + Claude Code | **Decision 11 — a personal vault writes only its owner's graph.** Type allowlist per vault kind; the node upsert never changes a node's owner (content vault included); per-file identity for uid-less personal Activity / life-path files; personal frontmatter targets admitted by the link-edge guard; content Edge files bound to `:Entity` ends and never `OWNS`; Group owner = the vault's; overlapping vault roots refused at boot. Decision 8's "single-tenant today" restated. |
| 2026-11-23 | Mike + Claude Code | **Decision 11 amended — the content vault holds no one's own content** (point 7). It refuses every personal type with where the file belongs; both vaults refuse `interaction`; the preview names a refused file in the sync's own line. |
| 2026-10-18 | Mike + Claude Code | **Decision 11 amended — a personal file never authors a `uid:` line.** Its identity is always derived from owner + path; a file with one is refused with a reason telling its author to remove the line. Authored dot uids belong to the content vault (ADR-013 § Amendment 2026-10-18). |
| 2026-10-12 | Mike + Claude Code | **Decision 10's in-app exception superseded by ADR-091** (S4, N3): exercises are authored only in the content vault, and the prerequisite-approval vault write goes. Implementation pending; both stay live until ADR-091's change removes them. |
| 2026-12-21 | Mike + Claude Code | **Decision 1 amended — a deletion waits for a new file the sync could not store** (rule A of the groundwork ledger's row 6). While a file the sync read, or on `local_agent` could not fetch, holds no tracker row, no entity or Edge is deleted and one warning names the file; the valves and the refused-claimant hold are unchanged; the sweep's grace starts once the file is stored or removed. Rule B: a renamed personal Activity file keeps its entity when its title is unchanged (the move pass's title pass; the one same-title wrong pair accepted). |
| 2026-12-28 | Mike + Claude Code | **Decision 11 amended — an old line does not undo a later move in the app** (point 8; #1932). It concerns the two links a choice and a principle may hold, of which a pair has one at most; a choice file can now write either (`connections.went_against`). |
| 2026-12-29 | Claude Code | **Decision 4 amended — a note the sync did not read is not written into.** The outbound half leaves alone every note the inbound half refused, could not store or could not refresh, or whose folder or consent is closed; its writes wait for the first sync that reads the note. |
| 2026-12-29 | Claude Code | **Decision 4 amended — in a vault with no mirror, a note SKUEL has written into is read by the next sync, whatever its bytes.** A write that changed a note marks its tracker row pending, so an owner's undo of it, which restores the bytes of the last read, is applied to the task and not written over. Not on `local_agent`, where such an undo is still written over. |
| 2026-12-30 | Claude Code | **Decision 1 amended — a deletion waits for a file moved over another tracked file, too.** A file at a tracked path that was read and not stored holds the gone file whose uid it names; one that names no uid holds what a new file holds. A link to a file refused before the write is drawn once that file is stored; a map's refresh spares an Edge file's `ORGANIZES` edge. |
| 2026-12-30 | Mike + Claude Code | **Decision 1 amended — a file another tracked file was moved over is a deleted one.** The entity of the overwritten file keeps a tracker row where no file can be, and the deletion plan decides it with the guards of any gone file; the preview and the sync name it. A uid changed in place, a copy and a file never tracked delete nothing. |
| 2026-12-31 | Antigravity | **Decision 4 amended — within a read note, outbound skips any 🆔 line whose on-disk text differs from its `source_line` base.** A single task line whose inbound edit was refused or unparsable stays untouched on disk by both `mark_done` and `mark_undone` across syncs while healthy sibling lines in the same note continue to sync (`vault_id_line_matches_base`). |
