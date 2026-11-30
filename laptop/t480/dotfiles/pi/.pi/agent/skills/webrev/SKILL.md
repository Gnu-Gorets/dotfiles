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

## Pi execution

Run review with Pi's normal `bash` tool as foreground command and set timeout long enough for user review. Page handles user input, so command needs no shell TTY. Do not wrap review in `interactive_shell`: it returns `sessionId` before command exits. Running session does not prove page opened or notes arrived.

Before reporting review opened, require both:
- `webrev: page <id>` on stderr.
- matching ID with `state: "loaded"` under target session's `htmlOverlays`.

Check with `agtermctl tree --json`, adding `--window "$AGTERM_WINDOW_ID"` and `--socket "$AGTERM_SOCKET"` when set. If either check fails, read stderr and report failure or unresolved state. Do not claim success based on session creation alone.

After Submit, wait for Bash call to exit. Read stdout and exit code before editing. Apply notes only after exit `0`. Start next review after current command exits and edits are saved.

If review runs through `interactive_shell`, retain its session ID and query until process exits; then read output and exit code. Running status is not a review result. For timeouts or interruption, pass `--output PATH` and use recovery steps below.

Read the exit code and output:

- Exit `0`: submitted. Empty output means no notes and review is clean. With notes, answer questions in chat and treat other notes as requested edits.
- Exit `2`: user cancelled. Stop; cancellation is not approval. Do not edit, publish, or commit based on that review.
- Exit `1`: report the error. A failed or missing result is not a clean review.
- Exit `130`: interrupted. If review was started with `--output PATH`, check that file. For `pending PAGE_ID`, run `python3 ~/.pi/agent/skills/webrev/scripts/webrev.py result PAGE_ID`. Do not call a missing result a clean review.

In webrev workflow, answer question annotations in chat. Treat every other annotation as an edit request by default, even when user asked to review file. Apply it; do not only summarize it. Treat task as review-only only when user clearly asks for feedback without edits.

## Edit scope

- Read scope from each submitted note header: `## path:7 ( )` covers line 7 only; `## path:7-9 ( )` covers lines 7 through 9, inclusive. Use line numbers from reviewed text. For example, `напиши менее детально` on line 7 shortens only its paragraph, not neighboring blocks. Notes on headings do not cover their sections.
- `## path (file-level)` has no line anchor. Edit only text clearly identified by that note. Rewrite whole file only if user explicitly requests it. If scope is unclear, anchor is missing or stale, or edit needs to extend beyond its scope, ask before writing. Leave file unchanged while waiting.
- Reread current file before editing. If it differs from reviewed text, stop and reconcile with user. Use Pi's `edit` with exact replacements limited to approved text, not `write` for scoped changes. Before writing, check that all text outside approved spans stays byte-for-byte unchanged, including whitespace. Resolve all spans against reviewed text before applying any changes so line shifts do not move later edits.

After edits, show relevant diff. Run `git diff -- FILE` only inside Git worktree; otherwise report changed lines. Open file again for review. Stop only after submitted review with no notes.

Do not publish, send, or commit reviewed content unless user separately asks. Review instructions do not technically block those actions.

If `agtermctl` is not on `PATH`, set `AGTERMCTL` to its executable path. The script uses `AGTERM_SESSION_ID` and requires Pi to run inside that agterm session.
