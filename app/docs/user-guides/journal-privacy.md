---
updated: 2026-12-11
---

# Journal Privacy — What SKUEL Stores, Who Can See It, and Our Commitment

This document covers journal entries specifically. For how SKUEL handles all other content types (tasks, goals, audio, vault files), see [How Your Content Is Used](how-your-content-is-used.md).

This document explains exactly what happens to the content you write in the SKUEL journal, who has access to it, and what SKUEL.app commits to as policy.

---

## What the journal stores

**Nothing in the database, by default, for discussions and file uploads.** A typed discussion is processed for that request and shown to you. When you leave the page it is gone — no copy of what you typed or of the AI's reply is kept anywhere, and an unsaved discussion creates no record at all.

An uploaded file or audio recording is different in one respect: its transcript, or its compiled output, is **written as a file** into the `je_out/` folder of your own vault. That file is the deliverable, and it stays where it was written until you delete it. Uploading alone writes nothing to SKUEL's database, and the vault sync never reads `je_out/` back in — though on a single-file upload result (on either `/submissions/journal` or `/journals`), clicking **Save this chat** stores that file's text and compiled output as a private saved chat in Neo4j (below).

What persists, and why:

- **Periodic notes you open or edit in SKUEL** (`/journals/daily` and weekly, monthly, quarterly, or yearly notes) — opening a period creates a `UserEntry` stub in Neo4j immediately so the note is waiting for you when you return, even before you type or click Save. A new in-app periodic note starts private by default (`private=False`, `pipeline=none`) — not sent to AI for embedding or activity extraction while it stays on `pipeline=none`, though unlike a saved chat it can be explicitly shared with an eligible group or co-member via your GradeBook/sharing controls. If you also sync a same-date vault note authored with `pipeline: extract_activities` that resolves to the same periodic-note UID (no different authored `uid:`), that shared note moves onto `extract_activities` (parsing checkboxes and `@context(...)` lines into ordinary Activity nodes — which still run even if the note itself is `private: true` — and embedding/grounding the note itself to published Kus on FULL tier unless `private: true`). A vault note with a different authored `uid:` creates a separate entry, leaving the in-app note on `pipeline=none`.
- **A saved chat** — only when you click **Save this chat** (in the optional `/journals` AI discussion workshop, on a single-file `FileOutputFragment` result from `/submissions/journal` or `/journals`, or after a FOUNDER audio upload finishes Stage 3 — the initial FOUNDER audio transcript review step offers review and Scribe rather than a Save control). It stores that discussion's turns (including the uploaded source text and compiled output when saved from an upload result) and title under your account as an owner-private conversation; nothing is saved until you click.
- **The output file of an upload** — because you uploaded it (`/submissions/journal` or the `/journals` upload panel). Uploading alone writes only to your vault's `je_out/` folder for you to open in Obsidian, never to the database.
- **Vault notes you sync** — because you put them in a sync doorway folder (`knowledge/`, `periodic_notes/`, or a frontmatter-consented `je_pro/` file). They are stored under your account as drafts, and only the frozen copy that `status: submitted` files reaches the note's `audience:`. Mark one `private: true` and the journal companion will not retrieve it, and the note itself is not sent to the AI provider to be embedded or linked to lessons (below); the lesson links SKUEL inferred from it are removed on the next sync. For a `je_pro/` file paired by filename stem with a `je_raw/` file, `private: true` prevents retrieval and embedding, while `je_use: understanding` is the separate setting that excludes it from being sent to the LLM as a style exemplar during journal compilation.

A saved chat is **never used to understand you**. It is not searched, embedded, or fed into the context the journal companion or Askesis works from — the only channel into that context is the vault notes you choose to sync.

When you request an AI response, your text and a short summary of your active goals, tasks, and habits are sent to the configured AI model for that request only. The reply is shown to you and, unless you save the chat, discarded with the rest of the discussion; for an upload, the reply *is* the output file described above.

**Synced notes are sent without a request.** When SKUEL's AI features are on, syncing your vault sends your knowledge notes and your activity notes — the periodic notes (daily, weekly, …) whose frontmatter says `pipeline: extract_activities` — to the AI provider: each note's title and text to make its embedding, and after the sync its title, its first 1,500 characters and the titles of up to eight lessons it resembles, so the AI model can judge which lessons the note engages. Those lessons appear as removable links under the note. A note marked `private: true` is neither embedded nor judged, and marking it takes back the lesson links SKUEL inferred from it (the ones you wrote with `@ku()` stay). A note you mark while it is still waiting to be embedded is not sent; if its text was already on its way at that moment, the embedding that comes back is not kept. The full list is in [How Your Content Is Used](how-your-content-is-used.md#what-a-vault-sync-sends-out).

---

## Who can read your journal entries

### Through the SKUEL application

| Role | Can read your journal content? |
|------|-------------------------------|
| You | ✅ Yes — your periodic notes, saved chats, and synced vault notes only |
| Other users | ❌ No by default — saved chats have no sharing surface; periodic notes and synced vault notes are private unless you explicitly share a note or file a frozen copy |
| Teachers | ❌ No — a saved chat has no sharing surface, and a synced vault note is never visible to your teachers; only the frozen copy it files on `status: submitted` is |
| SKUEL Admins | ❌ No — admin routes cover user accounts and platform statistics; no admin route reads journal content |

This is technically enforced, not just policy. A saved chat is read only through the owner-scoped conversation store, and a synced note only through `(YourAccount)-[:OWNS]->(Note)`. There is no admin route in the codebase that traverses either across users.

### At the raw database level

SKUEL's data lives in a Neo4j database. Currently, saved chats and synced notes are stored as **plaintext** in that database. Anyone with direct database access (for example, a server administrator running a raw Cypher query) can technically read every node in the database, including those.

**SKUEL's policy commitment on this point is stated below.**

---

## SKUEL.app's policy commitment

SKUEL.app commits to the following:

1. **No operator access to journal content.** SKUEL's development team and operators will not read, export, query, or otherwise access a user's saved chats or synced notes. This applies to direct database access, log inspection, or any other path.

2. **Journals are excluded from administrative statistics.** The admin dashboard shows platform-level metrics (user counts, active goals, tasks created). Journal counts and content are not included in any admin view — and this is enforced in the codebase.

3. **AI processing is request-scoped.** When you request an AI response, your journal text is transmitted to the configured AI provider's API for that request only. A synced knowledge or activity note is transmitted when it is synced, to embed it and to link it to lessons, and its text again when you edit it in SKUEL, as described above — unless it is marked `private: true`. SKUEL does not log the content of a discussion or a note to application logs. Record identifiers and your account ID are logged for operational purposes (e.g., confirming a save succeeded), but never the text of what you wrote.

4. **AI provider data handling.** Journal content sent to the AI provider is subject to that provider's privacy policy and API terms of service. SKUEL uses provider APIs under terms that prohibit the provider from training on API-submitted data by default.

5. **No sharing with third parties.** Journal content is never sold, exported, or shared with any party other than the configured AI provider (for AI response generation, as described above).

---

## What SKUEL is working toward (technical roadmap)

The current architecture enforces journal privacy at the **application layer** — unsaved discussions and uploads leave no database record, and the app never exposes your saved chats or unshared notes to another user or to an admin. The remaining gap is at the **database layer**: raw database access by a server operator could in principle expose plaintext.

SKUEL intends to close this gap with **field-level encryption**: encrypting saved chats and synced notes before writing them to the database, using a key that lives in the server environment (not in the database itself). With this in place, a raw database dump would show ciphertext — unreadable without the application's encryption key. This makes the policy commitment technically enforced rather than relying solely on operator conduct.

Until that is implemented, the protection rests on the combination of:
- Application-layer enforcement (implemented)
- This policy commitment (this document)

---

## Summary

| Protection | Status |
|-----------|--------|
| Unsaved typed discussions leave no record | ✅ Technically enforced |
| Uploads alone write only to your vault's `je_out/` (not the database unless you click *Save this chat* on a single-file result) | ✅ Technically enforced |
| In-app periodic notes start private by default on `pipeline=none` (no AI processing while on `pipeline=none`; shareable only if you explicitly share them) | ⚠️ Enforced while on `pipeline=none` and unshared |
| Admin cannot read your journals via the app | ✅ Technically enforced |
| Other users cannot read your saved chats or unshared notes | ✅ Technically enforced |
| Journal counts excluded from admin analytics | ✅ Technically enforced |
| AI responses use your content for that request only | ✅ By design |
| Synced knowledge and activity notes are sent to the AI provider to embed them and link them to Kus; `private: true` keeps the note itself out (extracted activity titles still embed on FULL tier, and `je_pro/` exemplar use is gated separately by `je_use`) | ✅ By design |
| SKUEL operators commit not to access journal content | ✅ Policy commitment (this document) |
| Journal content encrypted at rest in the database | 🔲 Planned — field-level encryption |

---

*Last updated: 2026-12-11*
