---
name: boardtrace-t00
description: Run the BoardTrace T00 synthetic browser to Codex feedback handoff.
---

Use only synthetic values and questions. Call `demo_publish` and `demo_wait` in that order. Pass the returned event ID to `demo_begin` only when starting analysis. Call `demo_commit` with the matching claim ID and a short synthetic receipt.

On timeout, cancellation or a new Codex session, use `demo_pending` and check the event ID before starting. Keep the local service running between Codex sessions.
