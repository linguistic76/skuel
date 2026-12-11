---
updated: 2026-12-11
---

# How Your Content Is Used — SKUEL.app

This guide explains what happens to everything you put into SKUEL: your tasks and goals, your journal entries, your audio recordings, your vault files. It covers what stays on your device, what is stored by SKUEL, and what (if anything) leaves SKUEL to reach an external service.

---

## The short version

- Everything you create in SKUEL is **private to you by default**, with one exception on an install that several accounts share: the file a journal upload leaves in `je_out/` can be downloaded by any signed-in user who knows its name (see [Journal entries](#journal-entries) below).
- You control what you share with teachers or peers — nothing is shared without your action. A synced vault note is a draft and always stays private; setting `status: submitted` files a frozen copy of it for the note's `audience:` (your teachers, when it names no one).
- When you use an AI feature, the relevant content is sent to an external AI service for that request only. It is not retained by the AI service or used to train AI models.
- When SKUEL's AI features are on, syncing your vault sends the text of your knowledge notes and activity notes (periodic notes included) to the AI service, so SKUEL can link each note to the lessons it engages. Mark a note `private: true` and it is not sent for that, and the lessons SKUEL linked it to on its own are unlinked on the next sync.
- Your audio is transcribed by a third-party service (Deepgram). The audio is not stored by SKUEL after transcription.
- SKUEL's own team cannot read your private content through the application.

---

## What SKUEL stores

### Tasks, goals, habits, events, choices, principles

These are stored in SKUEL's database under your account. Only you can read them. They are never visible to other users, teachers, or SKUEL admins through the application.

When you request AI features that use these — for example, asking the Journal Thought Partner to connect your entry to your active goals — SKUEL sends a brief summary (up to six titles from each of Goals, Tasks, and Habits) to the AI service for that request. The full content of your tasks and goals is not transmitted; only titles.

### Journal entries

A typed journal discussion is not stored by default. It is processed for that request and shown to you; when you leave the page it is gone. Only a chat you explicitly **Save** is kept — under your account, always private, with no sharing option by design — and a saved chat is never used to build SKUEL's understanding of you. An uploaded file or recording leaves its transcript or compiled output as a file in the `je_out/` folder of the vault the install runs against — your own vault on a single-user install, one folder shared by every account otherwise — never in the database (see [Journal Privacy](journal-privacy.md)).

When you request an AI response, your text is sent to the provider of the model that answers. The FOUNDER Scribe stage sends your text alone. A typed discussion and its follow-ups, and the Thought Partner and What Is Related stages, send a short context summary with it: your display name, your active goals, tasks, and habits, what you are studying, and short snippets of your synced knowledge notes that are not marked `private: true` ([Journal Privacy](journal-privacy.md) has the full list). A follow-up sends the conversation so far along with your new message, so choosing a different model partway through a chat sends the earlier turns to the newly chosen provider. The reply is shown to you and discarded with the discussion unless you save the chat.

**See:** [Journal Privacy](journal-privacy.md) for detail on journal-specific policy and the database-layer encryption roadmap.

### Activity reports

Activity reports are AI-generated summaries of your activity across a time period. They are stored under your account and are private by default. You choose whether to share one with a teacher, and you can annotate or revise it before sharing.

When a report is generated, your recent activity data (task counts, habit completion, goals progress — not the full text of your entries) is sent to the AI service to produce the summary.

### Vault files (Obsidian sync)

If you use the vault sync feature (`/submissions/sync`), SKUEL reads your personal vault folder and ingests selected files as entries in your account. Ingestion is **fail-closed**: only files inside allowed folders are ever read into your account — the code-defined doorway folders `periodic_notes/`, `personal_notes/`, `activity_notes/`, and `knowledge/`, plus `je_pro/`, where a file is read only when its own frontmatter says so (an explicit `pipeline:` line, and a `je_use:` that is not exemplar-only). Every other folder in your vault is walled off — SKUEL never reads it into the graph, never searches it, and never sends it to an AI service. The wall is on by default (it does not depend on any setting being present), and a new folder you create stays private until you deliberately add it to the allowlist.

In addition, the journal staging folders below are **always** excluded — unconditionally, regardless of your allowlist or their contents — because they hold pipeline artifacts (e.g. `je_out/` holds generated transcripts that must never sync back):

| Folder | Why it is never ingested |
|--------|------------------|
| `je_in/` | Audio staging — processed via the journals upload tool, not vault sync |
| `je_out/` | Transcript staging — text files written by batch transcription |
| `je_raw/` | Reference archive input |

Excluded here means never read by a vault sync. The journal upload tool reads two of these folders for its own work: a single-pass compile of an upload reads up to three matching `je_raw/` and `je_pro/` example pairs from the install's vault and sends an excerpt of each to the AI model with the upload (the table under *What leaves SKUEL* below lists it).

The wall works retroactively: if you narrow it — remove a folder from the allowlist, or a folder becomes disallowed — the entries that were previously synced from that folder are **removed from SKUEL on the next sync**, not just excluded going forward. Your vault file stays put (it is the source of truth), so re-allowing the folder re-ingests it.

What a file in your vault can create is limited to your own things: your tasks, goals, habits, events, choices and principles, your life path, and your notes — journals, knowledge notes, and responses to exercises. Lessons and other curriculum, groups, and standalone link files belong to the shared content vault; if your vault holds one, the sync lists it as ignored and says why, and nothing is created from it. Whatever a vault file creates is yours alone: a file cannot take over or change another person's entry — even one with the same file name — and the links it declares reach only your own entries or shared lessons.

Vault sync reads your vault and creates SKUEL entries. When SKUEL's AI features are on, it also sends some of what it read to the AI service — the next section says what. It writes back only task markers on the task lines you created from vault files: the `🆔 sk_<id>` that ties a line to its task, and `[x] ✅ date` when you complete that task in SKUEL — removed again if you reopen it.

#### What a vault sync sends out

When SKUEL's AI features are on (see [Intelligence tier](intelligence-tier.md)), two kinds of synced note are sent to the AI service — **knowledge notes** (`pipeline: knowledge`, from `knowledge/` or a consented `je_pro/` file) and **activity notes** (`pipeline: extract_activities` — your daily, weekly and other periodic notes, when their frontmatter says so):

- **Its title and text, to make its embedding** — the numeric fingerprint SKUEL uses to find related notes and lessons. A knowledge note's text is also sent in sections, for the journal companion to search. The text is sent again only when the note changes.
- **Its title, its first 1,500 characters and the titles of up to eight lessons it most resembles**, after the sync, so the AI model can judge which of those lessons the note really engages. The lessons it judges you engaged appear as links under the note, each one removable.

**`private: true` in a note's frontmatter keeps it out of both** — it is not embedded, not sent to judge lessons, and an embedding made before you marked it is removed on the next sync, together with the lesson links SKUEL inferred from it. A lesson you linked yourself with `@ku()` stays linked. A lesson unlinked this way is not linked to that note again if you later remove `private: true`; the note is otherwise judged afresh. A note you move to a pipeline other than `knowledge` or `extract_activities` is treated the same way. A note you mark `private: true` while it is still waiting to be embedded is not sent; if its text was already on its way at that moment, the embedding that comes back is not kept. Other entries from your vault — a plain note, an exercise response — are neither embedded nor sent to judge lessons.

An activity note that is not a periodic note is also sent, without its task lines, so the AI model can recognize the activities in it — `private: true` does not stop this. A periodic note is never sent for that: its tasks come only from its own checkbox lines and `@context()` markers.

### Audio recordings

When you upload an audio file through the journals page, it is sent to Deepgram's API for transcription. The transcript comes back to SKUEL, and what is written into the install's `je_out/` folder — one folder per install, see [Journal Privacy](journal-privacy.md) — depends on the upload: the transcript for a transcribe-only upload; the compiled note alone, with no separate transcript, for a single recording uploaded with instructions; both the transcript and the compiled note for each recording of a several-file upload with instructions; and the transcript only for a single recording on a FOUNDER account, where the stage responses appear on the page alone: saving the chat keeps your entry and the last stage's response, so copy the Scribe and Thought Partner responses before you move on. None of it is stored in SKUEL's database. SKUEL does not store the original audio file after transcription.

Deepgram processes audio under its own privacy terms. SKUEL uses Deepgram's API in a way that does not permit Deepgram to retain or train on your audio.

---

## What leaves SKUEL — summary

| What you do | What is sent externally | To whom |
|-------------|------------------------|---------|
| Upload audio for transcription | Your audio file | Deepgram |
| Request a journal AI response | Your discussion or upload text; on a follow-up, the conversation so far as well. A typed discussion and the Thought Partner / What Is Related stages add a short context summary (display name, goal/task/habit titles, what you are studying, snippets of non-private synced notes); the Scribe stage sends your text alone; a single-pass upload compile adds excerpts of up to three of the install's example pairs — files in the vault's `je_raw/` and `je_pro/` folders, read by the upload tool whatever vault sync excludes | The provider of the model that answers — OpenAI or Anthropic, by the model selected |
| See the "Suggested activities" panel under a journal reply | What you typed + up to five of your active goal titles | OpenAI, whichever model answered |
| Turn on a FOUNDER source dial (canon shelf or your notes) | What you typed, to find matching passages; then the passages found — excerpts of your non-private synced notes when the notes dial is on — with your text | What you typed: the embedding provider (OpenAI). The passages: the provider of the model that answers (OpenAI or Anthropic) |
| Request an activity report | Aggregate activity data (counts, completion rates — not entry text) | The configured AI provider (OpenAI or Anthropic) |
| Use Askesis | PathStep content + your learning context | The configured AI provider (OpenAI or Anthropic) |
| Sync your vault, or edit a synced note in SKUEL (AI features on) | The title and text of each knowledge note and activity note, periodic notes included, to embed it; after a sync, its title, first 1,500 characters and up to eight lesson titles, to judge which lessons it engages; a non-periodic activity note's text without its task lines, to recognize activities. A `private: true` note is neither embedded nor judged | The configured AI provider — OpenAI for embeddings |
| Sync your vault (AI features off) | Nothing — inbound read only | — |
| All other SKUEL actions | Nothing leaves SKUEL | — |

All external AI calls go to the configured AI provider — OpenAI or Anthropic, chosen per model by the deployment — and both are used under API terms that prohibit training on API-submitted data by default.

---

## Who can read your content

| Who | Can read your private content? |
|-----|-------------------------------|
| You | Yes — your content only |
| Other users | No — ownership enforced at every query. The exception is a journal upload's output file on a shared install: it is a file in the install's `je_out/` folder, not an entry in your account, and any signed-in user who knows its name can download it |
| Teachers | Only what you explicitly send them — a submission from the Submit page, or the frozen copy a vault note files when you set `status: submitted` |
| SKUEL admins | No — admin access covers user accounts and system metrics only; no admin route reads your content |
| SKUEL's development team | No — policy commitment; see below |

### SKUEL's policy commitment

SKUEL's development team and operators will not read, export, query, or otherwise access a user's private content — tasks, goals, habits, journal entries, activity reports, or vault files. This applies to direct database access, log inspection, or any other path.

Application logs record operational events (a save succeeded, a request failed) using entry identifiers and account IDs. They do not record the text of what you wrote.

---

## What SKUEL is working toward

Saved journal chats, synced vault notes, and activity reports are currently stored as plaintext in SKUEL's database. Application-layer access control prevents any route from exposing them to other users or admins — but a server operator with direct database access could technically read them.

SKUEL intends to close this gap with **field-level encryption**: encrypting sensitive content before it is written to the database, using a key that lives in the server environment. A raw database dump would then show ciphertext. This makes the privacy commitment technically enforced rather than relying solely on operator conduct.

---

*Last updated: 2026-12-11*
