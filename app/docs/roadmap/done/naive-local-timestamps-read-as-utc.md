---
title: "Naive-Local Timestamps Read as UTC"
updated: 2027-01-02
status: "done 2027-01-02 — closed by the UTC Instants arc"
registered: 2026-09-27
ruled: 2026-09-27
---

# Naive-Local Timestamps Read as UTC

*Closed case file. It was the [deferred-work.md](../deferred-work.md) entry of the same name.*

**Closed 2027-01-02 by the [UTC Instants arc](utc-instants-arc.md)**, decided in
[ADR-089](../../decisions/ADR-089-instants-utc-days-in-a-zone.md): instants are stored and compared in
UTC, calendar values belong to the user's zone (with an app default), and the stored cohorts were
migrated row by row on 2026-09-28. The arc's closing walk-through saw the cooldown refuse a second
report within the hour, and a new share read "just now" with the right time in its notification. What
follows is the record as registered on 2026-09-27; the arc's verified ground truth superseded its
census.

## The defect (as registered)

Writers stamp naive local wall-clock time, and Neo4j reads an offset-less stamp as UTC:

- `Entity.created_at` defaults to `datetime.now()` (`core/models/entity.py`), which the mapper
  stores as an `isoformat()` string with no offset.
- The notification writer and every sharing writer build `now = datetime.now().isoformat()` and
  store `datetime($now)` / `datetime($shared_at)` — a native DateTime carrying the local wall clock
  under a `Z` zone.
- A read that compares either against `datetime()` (the server's UTC now) is off by the host's UTC
  offset. On the development laptop (America/Vancouver, UTC−7) every stamp reads seven hours old.

## What it broke (observed, as registered)

- **The activity-report generation cooldown never fires on a host west of UTC.**
  `ActivityReportGeneratorBackend.check_cooldown` counts reports with
  `datetime(ar.created_at) >= datetime() - duration({minutes: 60})`; a report written a minute ago
  reads as seven hours old, so `recent_count` is always 0. Probed read-only on AuraDB
  (2026-09-26): an activity report's stored `created_at` of `2026-09-25T07:24:38.717603` (local
  wall clock) parses as `2026-09-25T07:24:38.717603Z`. The arc-close step 5 verified the
  human-report exclusion with a timezone-corrected read-only mirror instead (`localdatetime(...)`),
  because the live check is vacuous here.
- **Relative times on shares read hours off** (a share made minutes ago shows "7h ago") — the
  residual recorded at Submit & Share PR 6b and PR 6c.
- **Notification stamps** (`created_at`) hold the local wall clock under a UTC zone, so any future
  window read over them inherits the same skew. (`MEMBER_OF.joined_at` has a local-clock writer too,
  `GroupService.add_member`, but both stored rows came from true-UTC writers — the arc's census.)

## Why it waited (as registered)

It is cross-cutting — every writer that stamps `datetime.now()`, and every stored stamp (a data-shape
migration) — and no arc has owned time handling. A host running in UTC shows no skew, so the defect
is dormant wherever the server clock is UTC.

## Shape of the fix (as registered — superseded by the arc)

Stamp aware UTC at the writers (`datetime.now(UTC)`), migrate stored offset-less stamps by the
host's historical offset, and pin one window read (the cooldown) with an integration test that
seeds a stamp from the writer's own clock under a forced non-UTC process timezone
(`monkeypatch.setenv("TZ", "America/Vancouver")` + `time.tzset()`, restored after). CI runners and
the Neo4j testcontainer run in UTC, where a naive `datetime.now()` equals UTC, so without the forced
zone the pin passes with or without the fix — and the existing `test_created_at_window_coercion.py`
seeds UTC-aware strings, which is why it passes on any host.
