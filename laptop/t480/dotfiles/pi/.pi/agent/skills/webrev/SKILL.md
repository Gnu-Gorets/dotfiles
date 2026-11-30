---
name: webrev
description: Open documents in agterm for line-level review and process annotations. Use for reviewing files and drafts inside an agterm session.
---

# Review document with agterm

Run review from the same agterm session as Pi. Resolve user-supplied path first:

```sh
python3 -c 'import sys; from pathlib import Path; print(Path(sys.argv[1]).resolve())' "FILE"
```

Keep resolved path as canonical path throughout review cycle. Pass it to script, map relative annotations to it, and use it for every read, edit, and reopen. Do not report file unavailable until checking canonical path.

```sh
python3 ~/.pi/agent/skills/webrev/scripts/webrev.py review "/ABSOLUTE/FILE"
```

Keep command in foreground and wait for result. Do not start second review while one is open.

Read the exit code and output:

- Exit `0`: submitted. Empty output means no notes and review is clean. With notes, answer questions in chat and treat other notes as requested edits.
- Exit `2`: user cancelled. Stop; cancellation is not approval. Do not edit, publish, or commit based on that review.
- Exit `1`: report the error. A failed or missing result is not a clean review.
- Exit `130`: interrupted. If review was started with `--output PATH`, check that file. For `pending PAGE_ID`, run `python3 ~/.pi/agent/skills/webrev/scripts/webrev.py result PAGE_ID`. Do not call a missing result a clean review.

In webrev workflow, answer question annotations in chat. Treat every other annotation as an edit request by default, even when user asked to review file. Apply it; do not only summarize it. Treat task as review-only only when user clearly asks for feedback without edits.

Before editing, reread current file. Preserve unrelated and concurrent edits; if file changed since review opened, stop and reconcile with user before writing. After edits, show relevant diff. Run `git diff -- FILE` only inside Git worktree; otherwise report changed lines. Open file again for review. Stop only after submitted review with no notes.

Do not publish, send, or commit reviewed content unless user separately asks. Review instructions do not technically block those actions.

If `agtermctl` is not on `PATH`, set `AGTERMCTL` to its executable path. The script uses `AGTERM_SESSION_ID` and requires Pi to run inside that agterm session.
