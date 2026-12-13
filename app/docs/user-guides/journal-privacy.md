---
updated: 2026-12-13
---

# Journal Privacy — What SKUEL Stores, Who Can See It, and Our Commitment

This document covers journal entries specifically. For how SKUEL handles all other content types (tasks, goals, audio, vault files), see [How Your Content Is Used](how-your-content-is-used.md).

This document explains exactly what happens to the content you write in the SKUEL journal, who has access to it, and what SKUEL.app commits to as policy.

---

## What the journal stores

**Nothing in the database, by default, for discussions and file uploads.** A typed discussion is processed for that request and shown to you. When you leave the page it is gone — no copy of what you typed or of the AI's reply is kept anywhere, and an unsaved discussion creates no record at all.

An uploaded file or audio recording is different in one respect: its transcript, or its compiled output, is **written as a file** into the `je_out/` folder of your own personal vault — the vault SKUEL syncs for you. That file is the deliverable, and it stays where it was written until you delete it or a later upload that produces the same output name replaces it. The output is named after the uploaded file's name without its extension — `meeting.wav` and `meeting.m4a` both write `meeting.txt` — so changing only the extension does not keep the first transcript. Several recordings uploaded together with instructions leave two files each, the transcript (`meeting.txt`) and the compiled note (`meeting_out.md`); deleting one leaves the other in the folder. Uploading alone writes nothing to SKUEL's database, and the vault sync never reads `je_out/` back in — though on a single-file upload result (on either `/submissions/journal` or `/journals`), clicking **Save this chat** stores that file's text and compiled output as a private saved chat in Neo4j (below).

**Your `je_out/` is yours alone.** Each account's upload output goes to the `je_out/` folder of that account's own vault, so two people who upload a file with the same name each keep their own output. The download link on a result (`/journals/je-out/{filename}`) serves a file from your own `je_out/` only; any other name answers *Not found*, the same answer as for a file that does not exist. A new output file can be opened only by the operating-system account SKUEL runs as — on your own computer, that is you — and an output SKUEL rewrites keeps the permissions it had. An output you have made read-only is never replaced. A single upload then shows its result on the page. A folder run lists it as not written and skips only the step that would have made it: a read-only transcript (`meeting.txt`) keeps its recording from being sent to be transcribed, while a read-only compiled note (`meeting_out.md`) keeps the text from being sent to be compiled. In a run that transcribes and then compiles, the recording is still sent to be transcribed. File permissions are not a way to keep a recording from the transcription service.

**A run uses only the folders it checked.** SKUEL reads and writes your journal folders only as they were when a run checked them, and follows no link inside them. If one of them is moved, renamed or replaced by a link while a run is going, SKUEL reads nothing from and writes nothing to what then sits at its name: the files it had not reached yet are listed in the result as not processed, with the reason, and example pairs from a moved folder are not used (a single upload whose output cannot be written shows its result on the page instead). A file replaced by a link is not read either. Several files uploaded together are held in a temporary folder on the server while they are processed, and that folder is deleted when the run ends.

**An account without vault folders SKUEL can write to uploads one file at a time.** For example, an account with no personal vault set up for it, or one whose vault SKUEL reaches through the vault agent on your device. The result of the upload is shown on the page and no output file is written: copy it, or click **Save this chat** where the result offers it. (SKUEL writes no copy of a single audio recording: it reads the upload and sends it to the transcription provider. While the request is being received, the web server holds an upload over 1 MB in a temporary file, deleted when the request ends — the same for every account.) Uploading several files at once, and processing a `je_in/` folder, are refused for such an account.

What persists, and why:

- **Periodic notes you open or edit in SKUEL** (`/journals/daily` and weekly, monthly, quarterly, or yearly notes) — opening a period creates a `UserEntry` stub in Neo4j immediately so the note is waiting for you when you return, even before you type or click Save. A new in-app periodic note is visible only to you and starts on `pipeline=none` — not sent to AI for embedding or activity extraction while it stays on `pipeline=none`, though unlike a saved chat it can be explicitly shared with an eligible group or co-member via your GradeBook/sharing controls. If you also sync a vault note for the same period — one whose frontmatter names the same kind and period (`metadata.entry_kind` plus `date: 2026-06-24`, `week_of: 2026-W26`, `month_of: 2026-06`, `quarter_of: 2026-Q2`, or `year_of: 2026`, or a calendar date in that period such as `week_of: 2026-06-22` or `quarter_of: 2026-07-01`) — the two are one note: the sync writes the vault file's text and pipeline onto it (unless the vault note is marked `private: true` and the in-app note is already shared, in which case the sync refuses the write so private text never reaches an existing recipient). Authored with `pipeline: extract_activities`, that note moves onto `extract_activities` (parsing checkboxes and `@context(...)` lines into ordinary Activity nodes — which still run even if the note itself is `private: true` — and embedding/grounding the note itself to published Kus on FULL tier unless `private: true`). A vault file in your personal vault never sets its own `uid:`; one that does is refused by the sync and changes nothing.
- **A saved chat** — only when you click **Save this chat** (in the optional `/journals` AI discussion workshop, on a single-file `FileOutputFragment` result from `/submissions/journal` or `/journals`, or after a FOUNDER audio upload finishes Stage 3 — the initial FOUNDER audio transcript review step offers review and Scribe rather than a Save control). It stores that discussion's turns (including the uploaded source text and compiled output when saved from an upload result) and title under your account as an owner-private conversation; nothing is saved until you click. Once a chat is saved, each further turn you take in it is stored with it as you go; deleting the chat from the list removes all of it.
- **The output file of an upload** — because you uploaded it (`/submissions/journal` or the `/journals` upload panel). Uploading alone writes only to your vault's `je_out/` folder (above) for you to open in Obsidian — or, on an account without vault folders, nothing at all — never to the database.
- **Vault notes you sync** — because you put them in a sync doorway folder (`knowledge/`, `periodic_notes/`, or a frontmatter-consented `je_pro/` file). They are stored under your account as drafts, and only the frozen copy that `status: submitted` files reaches the note's `audience:`. Mark one `private: true` and the journal companion will not retrieve it, and the note itself is not sent to the AI provider to be embedded or linked to lessons (below); the lesson links SKUEL inferred from it are removed on the next sync. For a `je_pro/` file paired by filename stem with a `je_raw/` file, `private: true` prevents retrieval and embedding, while `je_use: understanding` is the separate setting that excludes it from being sent to the LLM as a style exemplar during journal compilation.

A saved chat is **never used to understand you**. It is not searched, embedded, or fed into the context the journal companion or Askesis works from — the only channel into that context is the vault notes you choose to sync.

When you request an AI response, your text is sent to the configured AI model for that request only. The FOUNDER Scribe stage sends your text alone. A discussion and its follow-ups, and the FOUNDER Thought Partner and What Is Related stages, send a short context summary with it: your display name, up to six each of your active goals, tasks, and habits (titles, with progress, overdue and streak marks), the titles of up to three learning steps you are studying and how many concepts you have mastered or have in progress, and the title and first 300 characters of up to eight of your most recently updated synced knowledge notes (never one marked `private: true`). With a FOUNDER source dial on, passages retrieved from the canon shelf or from your non-private synced notes are sent as well; to find those passages, what you typed is first sent to the embedding provider (OpenAI), whichever model answers the discussion. A follow-up sends the conversation so far — your earlier messages and the replies to them — along with your new message, to the provider of the model that answers that turn; choosing a different model partway through a chat therefore sends the earlier turns to the newly chosen provider. The reply is shown to you and, unless you save the chat, discarded with the rest of the discussion; for an upload, the reply *is* the output file described above. When the activity-suggestion panel is available, what you typed and the titles of up to five of your active goals are sent once more to draft the "Suggested activities" lines shown under the reply. That request always goes to OpenAI, even when a Claude model answers the discussion. The lines are suggestions to copy, and nothing is created from them.

An audio upload is sent to the transcription provider (Deepgram) to be transcribed; SKUEL keeps no copy of the audio. Which uploads go on to a chat model depends on what you upload. A transcribe-only upload, one file or several, reaches Deepgram and no chat model. A single text file uploaded with instructions is compiled at once: through all three stages on a FOUNDER account, in a single pass otherwise. A single audio file on a FOUNDER account is transcribed and shown to you for review, and a stage runs only when you start it; only the transcript is written to `je_out/`, and the stage responses appear on the page alone — saving the chat keeps your entry and the last stage's response, so copy the Scribe and Thought Partner responses before you move on. Any other audio uploaded with instructions, and every file of a several-file upload with instructions, is compiled in a single pass, whatever the tier. An upload compiled in a single pass also sends up to three of your own `je_raw/`↔`je_pro/` example pairs as style examples (the first 2,000 characters of each side), read from your vault's folders and never another account's; an account without vault folders sends none.

**Synced notes are sent without a request.** When SKUEL's AI features are on, syncing your vault sends your knowledge notes and your activity notes — the periodic notes (daily, weekly, …) whose frontmatter says `pipeline: extract_activities` — to the AI provider: each note's title and text to make its embedding, and after the sync its title, its first 1,500 characters and the titles of up to eight lessons it resembles, so the AI model can judge which lessons the note engages. Those lessons appear as removable links under the note. A note marked `private: true` is neither embedded nor judged, and marking it takes back the lesson links SKUEL inferred from it (the ones you wrote with `@ku()` stay). A note you mark while it is still waiting to be embedded is not sent; if its text was already on its way at that moment, the embedding that comes back is not kept. The full list is in [How Your Content Is Used](how-your-content-is-used.md#what-a-vault-sync-sends-out).

---

## Who can read your journal entries

### Through the SKUEL application

| Role | Can read your journal content? |
|------|-------------------------------|
| You | ✅ Yes — your periodic notes, saved chats, and synced vault notes only |
| Other users | ❌ No by default — saved chats have no sharing surface; periodic notes and synced vault notes are private unless you explicitly share a note or file a frozen copy; an upload's output file downloads only to you |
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

5. **No sharing with third parties.** Journal content is never sold, exported, or shared with any party other than the AI providers named above — the provider of the model that answers you (OpenAI or Anthropic), and OpenAI for activity suggestions, source-dial retrieval, and the embedding and lesson-linking of synced notes — and, for an audio upload, the transcription provider (Deepgram).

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
| Uploads alone write nothing to the database (only a file in your `je_out/`, unless you click *Save this chat* on a single-file result) | ✅ Technically enforced |
| An upload's output file is written to your own vault and downloads only to you | ✅ Technically enforced |
| In-app periodic notes start private by default on `pipeline=none` (no AI processing while on `pipeline=none`; shareable only if you explicitly share them) | ⚠️ Enforced while on `pipeline=none` and unshared |
| Admin cannot read your journals via the app | ✅ Technically enforced |
| Other users cannot read your saved chats, unshared notes or upload output files | ✅ Technically enforced |
| Journal counts excluded from admin analytics | ✅ Technically enforced |
| AI responses use your content for that request only | ✅ By design |
| Synced knowledge and activity notes are sent to the AI provider to embed them and link them to Kus; `private: true` keeps the note itself out (extracted activity titles still embed on FULL tier, and `je_pro/` exemplar use is gated separately by `je_use`) | ✅ By design |
| SKUEL operators commit not to access journal content | ✅ Policy commitment (this document) |
| Journal content encrypted at rest in the database | 🔲 Planned — field-level encryption |

---

*Last updated: 2026-12-13*
