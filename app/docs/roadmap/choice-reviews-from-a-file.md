---
title: "A Choice's Reviews From Its File"
updated: 2026-12-28
status: "deferred — designed, not built"
registered: "2026-12-28 (#1932)"
ruled: "2026-12-28 — a choice's reviews stay in the app for now; a file naming `reviews:` stays refused"
trigger: "a learner who works in their vault asks to write a choice's reviews there"
check: "`git grep -n '\"reviews\"' core/services/ingestion/vault_policy.py` — while `APP_WRITTEN_FIELDS` names the key, this is not built"
---

# A Choice's Reviews From Its File

*Case file for the [deferred-work.md](deferred-work.md) entry of the same name; move to `done/` when nothing in it remains open.*

A review is a dated note on a choice, added on the choice's page
([Choices § The Review Log](../domains/choices.md#the-review-log)). A choice file that names
`reviews:` is refused whole. So a learner who works only in Obsidian opens the app to add a
review, and deleting a choice's note deletes the choice and its reviews with it. Mike was told
both, and ruled that reviews stay in the app for now.

## Why the key cannot simply be let through

The node write merges the keys a file names, so `reviews:` in a file replaces the whole stored list.
Measured 2026-12-28 on a test graph, with the refusal taken out:

- A file with one review, synced after a review was added in the app, leaves the file's review
  alone: the app's is gone. `reviews: []` and a bare `reviews:` clear the list.
- Adding the file's reviews to the stored list instead keeps the app's, and also keeps every earlier
  version of a line: a corrected typo or a changed date is a second review.
- Nothing at that write checks a review. The page's limits (a note that is not blank, 1,000
  characters, 100 reviews a choice) are the request model's and the service's.

## The design

**The note's reviews follow the note; the app's are never touched.**

1. A file writes `reviews:` as a list of `date` and `note`. Each passes the page's limits, or the
   file is refused with a reason that names the line.
2. The file's tracker row keeps the reviews its last sync wrote, as `authored_edges` keeps its links.
3. A sync removes from the choice's list those the row holds and the file no longer does, adds those
   the file has gained, and leaves every other review alone. It is one `rewrite_under_lock`
   ([ADR-087](../decisions/ADR-087-status-guarded-conditional-writes.md)) over the locked choice, as
   the page's door is, so a review added in the app at that moment is kept. Tried as a prototype
   beside the door: 0 of 25 rounds lost a review; with the list read before the lock, 5 of 25 did.
4. No sync writes a review into the note.

**Open: may a review from a file carry a past date?** The page stamps each review with the moment it
is added, and the Analytics "Reviewed" figure counts a choice in the period its review is dated in.
A date written by hand can put a review in a period already reported on, or in the future. It is
Mike's to answer before this is built.
