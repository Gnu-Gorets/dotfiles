---
name: webrev
description: Open plans, files, and drafts in agterm for line-level review. Use for plan review before implementation, processing annotations, or pinning questions with answer choices to document lines.
---

# Review document with agterm

Run review from Pi's agterm session. Resolve user-supplied path first:

```sh
python3 -c 'import sys; from pathlib import Path; print(Path(sys.argv[1]).resolve())' "FILE"
```

Keep resolved path as canonical path throughout review cycle. Pass it to script, map relative annotations to it, and use it for every read, edit, and reopen. Do not report file unavailable until checking canonical path.

```sh
python3 ~/.pi/agent/skills/webrev/scripts/webrev.py review "/ABSOLUTE/FILE"
```

## Plan review

After safe research, write your provisional backlog plan with known facts and unresolved decisions. Do not call `ask_user` before review for choices you can put in that draft, including scope choices. Ask first only if missing information prevents meaningful drafting.

Open plan for Submit before implementation. For each unresolved choice between viable options, pin `question` with `options` to its plan block via `--notes`. Omit `multi` for radio buttons. Do not invent choices or present unverified alternatives as facts. Use normal review if no real decision remains.

Record selected options in relevant plan blocks and apply user notes within their edit scope. Reopen revised plan for review. After clean Submit, ask for explicit approval to implement current plan. Cancel stops review. If webrev is unavailable or disallowed, explain why and show plan with unresolved choices in chat. Never treat Submit, choices, cancel, or failure as approval to implement.

## Pi execution

Run review with Pi's normal `bash` tool as foreground command and set timeout long enough for user review. Page handles user input, so command needs no shell TTY. Do not wrap review in `interactive_shell`: it returns `sessionId` before command exits. Running session does not prove page opened or notes arrived.

Before reporting review opened, require both:
- `webrev: page <id>` on stderr.
- matching ID with `state: "loaded"` under target session's `htmlOverlays`.

Check with `agtermctl tree --json`, adding `--window "$AGTERM_WINDOW_ID"` and `--socket "$AGTERM_SOCKET"` when set. If either check fails, read stderr and report failure or unresolved state. Do not claim success based on session creation alone.

After Submit, wait for Bash call to exit. Read stdout and exit code before editing. Apply notes only after exit `0`. Start next review after current command exits and edits are saved.

If review runs through `interactive_shell`, retain its session ID and query until process exits; then read output and exit code. Running status does not confirm submission. For timeouts or interruption, pass `--output PATH` and use recovery steps below.

Read exit code and output:

- Exit `0`: submitted. In plain mode, empty output means no notes. With `--notes`, read JSON as described below. Answer question annotations in chat and treat other annotations as requested edits.
- Exit `2`: user cancelled. Stop; cancellation is not approval. Do not edit, publish, or commit based on that review.
- Exit `1`: report error details. Do not treat failed or missing results as approval.
- Exit `130`: interrupted. If review was started with `--output PATH`, check that file. For `pending PAGE_ID`, run `python3 ~/.pi/agent/skills/webrev/scripts/webrev.py result PAGE_ID`. If result is missing, do not report review as clean.

## Inline cards

Use cards for questions that need nearby document context, remarks, or explanations of applied edits. For questions that stand alone, use chat. If user asks for choices in Markdown review, pin cards without editing Markdown. Prepare JSON in private temporary directory:

```json
[{"kind":"question","lines":"7","text":"Which detail should stay?","options":[{"label":"Limits","recommended":true},{"label":"Examples"}]}]
```

Pass `--notes /ABSOLUTE/cards.json` to `review`; do not combine with `--fit`. Use nonempty array of cards. Each has `kind` (`question`, `remark`, or `change`), `text`, and `lines` (source line or inclusive range as string, or `null` for file level). Questions require answers before Submit. Questions can accept free text or include `options` with distinct `label` values, optional `description`, and at most one `recommended: true`. Use `multi: true` only with options. Reopen with cards only if there is something to show or ask; otherwise use normal review for rechecking edits.

For `--notes`, parse submitted JSON `{path, notes, replies}` from stdout or recovered result. Require matching canonical file and valid arrays before taking action. `notes` are user annotations with `lines` and `text`; apply edit scope below. Match `replies` by `id` (`A1`, `A2`, etc., in card order) and expected `lines`. Read `picks`, `text`, and optional `none`; do not treat replies as new edit directives. Apply only changes explicitly authorized by user's answer to that question. Do not infer approval from empty replies, malformed JSON, or missing or mismatched IDs. Empty `notes` means no new annotations, not approval of optional cards. After recovery or completion, remove temporary cards and result files you created.

In webrev workflow, answer question annotations in chat. Treat all other annotations as edit requests by default, even when user asked to review file. Apply edits; do not only summarize requests. Treat task as review-only only when user clearly asks for feedback without edits.

## Edit scope

- Read scope from each submitted note header: `## path:7 ( )` covers line 7 only; `## path:7-9 ( )` covers lines 7 through 9, inclusive. Use line numbers from reviewed text. For example, `напиши менее детально` on line 7 shortens only its paragraph, not neighboring blocks. Notes on headings do not cover their sections.
- `## path (file-level)` has no line anchor. Edit only text clearly identified by that note. Rewrite whole file only if user explicitly requests it. If scope is unclear, anchor is missing or stale, or edit needs to extend beyond its scope, ask before writing. Leave file unchanged while waiting.
- Reread current file before editing. If it differs from reviewed text, stop and reconcile with user. Use Pi's `edit` with exact replacements limited to approved text, not `write` for scoped changes. Before writing, check that all text outside approved spans stays byte-for-byte unchanged, including whitespace. Resolve all spans against reviewed text before applying any changes so line shifts do not move later edits.

After edits, show relevant diff. Run `git diff -- FILE` only inside Git worktree; otherwise report changed lines. Open file again for review. Stop only after submitted review with no notes.

Do not publish, send, or commit reviewed content unless user separately asks. Review instructions do not technically block those actions.

If `agtermctl` is not on `PATH`, set `AGTERMCTL` to its executable path. `webrev.py` uses `AGTERM_SESSION_ID` and requires Pi to run inside that agterm session.
