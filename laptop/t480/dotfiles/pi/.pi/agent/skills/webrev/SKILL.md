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

For implementation requests, share plan path and use `--approve-plan` on every round. Its panel shows when edits need review; no separate chat confirmation is required. Default overlay size for plan approval is 90%; `--size` overrides it. Always pass `--output` with fresh absolute path in private temporary directory. Bash combines stdout and stderr; read JSON from output file after exit `0`, not from tool transcript.

```sh
python3 ~/.pi/agent/skills/webrev/scripts/webrev.py review "/ABSOLUTE/PLAN.md" --approve-plan --output "/PRIVATE_TEMP/RESULT"
```

Add `--notes` for undecided options. Require `approve_plan: true`, valid `notes` and `replies` arrays, and matching canonical plan path. Resolve relative result path against review command's working directory. Compare `plan_sha256` with SHA-256 of current plan bytes before acting. Check replies against original card IDs, anchors, and offered options. Recommendations, ambiguous replies, and missing required replies do not resolve decisions. Stop on concurrent changes and reconcile first.

If Submit requires any plan change, including writing selected scope into plan, apply only authorized edits, show diff, and reopen updated plan with `--approve-plan`. Omit resolved cards. Do not implement in that round. If validated Submit leaves plan unchanged, has no new notes, and resolves all required decisions, start implementation in same turn without asking again. Do not rewrite unchanged plan just to reopen it.

Use ordinary review for plan-only or review-only requests. Ordinary Submit never authorizes implementation. Cancel stops review. Only verified plan submission authorizes implementation. If webrev is unavailable or disallowed, show plan and unresolved choices in chat and get explicit approval there before implementing. Do not treat plan approval as permission to publish, commit, or perform operations that require separate consent.

## Pi execution

Run review with Pi's normal `bash` tool as foreground command and set timeout long enough for user review. Page handles user input, so command needs no shell TTY. Do not wrap review in `interactive_shell`: it returns `sessionId` before command exits. Running session does not prove page opened or notes arrived.

Wait for Bash to finish. Webrev checks for explicit page load failure during polling. `webrev: page <id>` means agterm accepted its open request, not that page loaded. If asked to diagnose pending review, check matching ID and state in target session's `htmlOverlays` via `agtermctl tree --json`. Add `--window "$AGTERM_WINDOW_ID"` and `--socket "$AGTERM_SOCKET"` when set. Do not check whether closed page is still loaded after Submit.

Read exit code and result before editing. Apply notes only after confirmed submission. Start next review after current command exits and edits are saved.

Read exit code and output:

- Exit `0`: submitted. In plain mode, empty output means no notes. With `--approve-plan` or `--notes`, read JSON as described in relevant section. Answer question annotations in chat and treat other annotations as requested edits.
- Exit `2`: user cancelled. Stop; cancellation is not approval. Do not edit, publish, or commit based on that review.
- Exit `1`: report error details. Do not treat failed or missing results as approval.
- Timeout, Bash abort, or signal (including exit `130` or `143`): read `--output PATH`. For `pending PAGE_ID`, run `python3 ~/.pi/agent/skills/webrev/scripts/webrev.py result PAGE_ID`. Accept recovered submission only from recorded final output or `result` with exit `0`. Apply usual path, digest, note and reply checks to recovered results. Missing, pending, failed or dismissed results do not authorize edits or implementation.

## Requirements and recovery

Supported baseline (upstream cookbook): Python 3.9+; standard library only. Source reviews need agterm 0.35.0+; `--fit` needs 0.38.1+.

Close any existing HTML page or program overlay in session slot before review. Webrev replaces HUD and cannot open over another program overlay.

Markdown images may load from linked URLs, including network URLs. No-network guarantee applies only to `--render`.

Pass unique, fresh `--output PATH` when recovery matters. If waiter is killed, private page HTML remains available for overlay reloads. Run `result PAGE_ID` with unchanged `AGTERM_SOCKET` and temporary directory settings. It removes registered HTML after verified Submit or Cancel. It leaves HTML if outcome cannot be verified. Agterm retains only 32 finished page outcomes. Completed `--output` files remain available after outcome history expires.

In shared agterm sessions, page may open on another peer. If page is missing, check peer. Taking lead back may reload page and lose unsent notes; submit saved notes first.

## Rendered HTML review

Use `--render` to review `.html` or `.htm` files as static previews instead of source text:

```sh
python3 ~/.pi/agent/skills/webrev/scripts/webrev.py review "/ABSOLUTE/PAGE.html" --render --output "/PRIVATE_TEMP/RESULT"
```

Scripts do not run and preview makes no network requests. Remote images, fonts, stylesheets and frames do not load; inline CSS and `data:` images and fonts work. Text cannot be selected, links are not followed, hover effects are absent, and `<details>` elements are open. Preview removes tags that could trigger loading or redirects, including `base`, `model`, meta refresh and link hints. It also removes those tags when shown as source text. Embedded `srcdoc` frames appear empty. If dangerous tags remain after sanitization, review exits before opening page.

Notes attach to innermost clicked elements and cover their source lines. Cards attach to most specific visible elements on those lines. Element boxes show one line per note or card until click, focus, or jump opens them. If content was hidden, first click only expands its box. Open editors stay expanded. File-level notes and cards scroll with page content. Jumping to either returns preview to top. Use `s` or Hide notes to hide notes and cards. `--fit` is not supported with `--render`.

## Keyboard controls

Shortcuts work in outer review page when no editor is open and Contents search is closed.

- `j`/`↓` and `k`/`↑`: move current block or element. In source review, `Left`/`Right` scroll wide table containing current block. `PageDown`/`PageUp`: scroll by page. `Home`/`End`: jump to first or last item. In rendered preview, `Space`/`Shift+Space` also scroll by page.
- `Enter`/`a`: edit note on current item. `f`/`A`: edit file note. `t`: open Contents. `m`: open note list. `i`: open card inbox. `u`: jump to next unanswered question. `n`/`p`: move to next or previous note.
- `s` hides or shows notes and cards in source review; in rendered preview, it hides or shows floating annotations.
- In ordinary review, `q` or Submit submits immediately when no questions remain unanswered. `⌘↵` submits when no notes or replies exist; with saved notes or replies, press twice within 3 seconds. In plan review, activate `Approve plan`, `Submit decisions`, or `Submit feedback` directly; global Submit shortcuts do not apply. `Answer questions` jumps to first unanswered question. `Esc` or `Q` cancels; saved notes or replies require second confirmation.
- Inside editor, `⌘↵` or `Ctrl+Enter` saves; `Esc` cancels editing. Buttons offer Save, Cancel, and Delete for saved notes.
- Click card text or press Enter on focused card to open reply editor. Click existing reply to edit. `Space` chooses focused option; Enter opens reply editor for focused option. Multi-choice questions use checkboxes.
- With Contents open, `↑`/`↓` moves selection, Enter jumps, Esc closes, and `Ctrl+n`/`Ctrl+p` moves selection.

## Inline cards

Use cards for questions that need nearby document context, remarks, or explanations of applied edits. For questions that stand alone, use chat. If user asks for choices in Markdown review, pin cards without editing Markdown. Prepare JSON in private temporary directory:

```json
[{"kind":"question","lines":"7","text":"Which detail should stay?","options":[{"label":"Limits","recommended":true},{"label":"Examples"}]}]
```

Write cards file before launching `review` with `--notes /ABSOLUTE/cards.json`; do not combine with `--fit`. Use nonempty array of cards. Each has `kind` (`question`, `remark`, or `change`), `text`, and `lines` (source line or inclusive range as string, or `null` for file level). Questions require answers before Submit. Questions can accept free text or include `options` with distinct `label` values, optional `description`, and at most one `recommended: true`. Use `multi: true` only with options. Reopen with cards only if there is something to show or ask; otherwise use normal review for rechecking edits.

For `--notes`, parse submitted JSON `{path, notes, replies}` from stdout or recovered result. Require matching canonical file and valid arrays before taking action. `notes` are user annotations with `lines` and `text`; apply edit scope below. Match `replies` by `id` (`A1`, `A2`, etc., in card order) and expected `lines`. Read `picks`, `text`, and optional `none`; do not treat replies as new edit directives. Apply only changes explicitly authorized by user's answer to that question. Do not infer approval from empty replies, malformed JSON, or missing or mismatched IDs. Empty `notes` means no new annotations, not approval of optional cards. After recovery or completion, remove temporary cards and result files you created.

In webrev workflow, answer question annotations in chat. Treat all other annotations as edit requests by default, even when user asked to review file. Apply edits; do not only summarize requests. Treat task as review-only only when user clearly asks for feedback without edits.

## Review drafts before posting

Use this for PR or issue bodies, comments, release notes, or commit messages that need review before posting.

1. Create private temporary directory and write draft as `draft.md` for Markdown or forge text, or `draft.txt` for commit message. Create separate private directory for result file.
2. Review with `--title` naming draft and destination. Use `--fit` for short comments, commit messages, or bodies; omit it for long descriptions and release notes. Do not use `--notes` for draft review.
3. On exit 0 with annotations, answer questions in chat and apply clear edit requests to draft. Review updated draft again. Questions do not authorize edits.
4. On exit 2, stop: draft is not approved. On exit 1 or lost result, follow recovery instructions above; unreadable review is not clean.
5. On exit 0 with empty output, review is clean. Commit message is approved only when user already requested commit; this does not authorize changes to staged content. Forge posts still need explicit user approval. Show final text, action and destination, then wait for approval. Use same reviewed file for commit or post.
6. Any edit after clean review requires another review.

Use Pi's normal `git_publish` flow for commits. Do not run `git commit` or `gh pr create` through Bash. Never publish without user request required by project instructions.

## Edit scope

- Read scope from each submitted note header: `## path:7 ( )` covers line 7 only; `## path:7-9 ( )` covers lines 7 through 9, inclusive. Use line numbers from reviewed text. For example, `напиши менее детально` on line 7 shortens only its paragraph, not neighboring blocks. Notes on headings do not cover their sections.
- `## path (file-level)` has no line anchor. Edit only text clearly identified by that note. Rewrite whole file only if user explicitly requests it. If scope is unclear, anchor is missing or stale, or edit needs to extend beyond its scope, ask before writing. Leave file unchanged while waiting.
- Reread current file before editing. If it differs from reviewed text, stop and reconcile with user. Use Pi's `edit` with exact replacements limited to approved text, not `write` for scoped changes. Before writing, check that all text outside approved spans stays byte-for-byte unchanged, including whitespace. Resolve all spans against reviewed text before applying any changes so line shifts do not move later edits.

After edits, show relevant diff. Run `git diff -- FILE` only inside Git worktree; otherwise report changed lines. Open file again for review. Stop only after submitted review with no notes.

Do not publish, send, or commit reviewed content unless user separately asks. Review instructions do not technically block those actions.

If `agtermctl` is not on `PATH`, set `AGTERMCTL` to its executable path. `webrev.py` uses `AGTERM_SESSION_ID` and requires Pi to run inside that agterm session.
