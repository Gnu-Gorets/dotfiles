"""Regression checks for webrev.py."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SPEC = importlib.util.spec_from_file_location(
    "webrev", Path(__file__).parent / "scripts" / "webrev.py"
)
webrev = importlib.util.module_from_spec(SPEC)
# dataclasses resolves deferred annotations through sys.modules on 3.9
sys.modules["webrev"] = webrev
SPEC.loader.exec_module(webrev)
Anchor = webrev.Anchor
CSP_META = webrev.CSP_META
HtmlAnchors = webrev.HtmlAnchors
PageData = webrev.PageData
ReviewOptions = webrev.ReviewOptions


def done(rc: int = 0, out: str = "", err: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], rc, out, err)


def doc_data(page: str) -> dict:
    return json.loads(page.split('id="doc-data">', 1)[1].split("</script>", 1)[0])


def browser_check(out: Path, script: str, size: str = "900,700") -> str | None:
    with out.open("a", encoding="utf-8") as page:
        page.write(script)
    result = subprocess.run(
        [
            shutil.which("chromium"), "--headless", "--no-first-run",
            "--disable-background-networking", "--no-proxy-server",
            "--dump-dom", "--virtual-time-budget=3000", f"--window-size={size}",
            f"--user-data-dir={out.with_suffix('.profile')}", out.as_uri(),
        ],
        capture_output=True, text=True, check=True, timeout=20,
    )
    match = re.search(r'<body\b[^>]*\bdata-preview-check="([^"]+)"', result.stdout)
    return match.group(1) if match else None


class TestPage(unittest.TestCase):
    def test_build_page_keeps_script_close_inert(self) -> None:
        page = webrev.build_page(
            PageData("doc.md", "markdown", "a </script><script>alert(1)</script>\n", "n1")
        )
        data = page.split('id="doc-data">', 1)[1].split("</script>", 1)[0]
        self.assertNotIn("<", data)
        self.assertEqual(json.loads(data)["source"], "a </script><script>alert(1)</script>\n")

    def test_build_page_keeps_placeholder_text_in_document(self) -> None:
        # regression: document holding library placeholder had library code spliced into its json
        src = "a /*__WEBREV_HIGHLIGHT__*/ b /*__WEBREV_MARKDOWN_IT__*/ c __WEBREV_TITLE__"
        self.assertEqual(
            doc_data(webrev.build_page(PageData("page.html", "text", src, "n1")))["source"],
            src,
        )

    @unittest.skipUnless(shutil.which("chromium"), "Chromium needed for table checks")
    def test_wide_table_scrolls_without_widening_page(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = root / "doc.md"
            out = root / "page.html"
            headers = " | ".join(f"Column {i}" for i in range(12))
            divider = " | ".join("---" for _ in range(12))
            values = " | ".join(f"value {i}" for i in range(12))
            source.write_text(f"Before\n\n| {headers} |\n| {divider} |\n| {values} |\n", encoding="utf-8")
            notes = root / "notes.json"
            notes.write_text(json.dumps([{"kind": "remark", "text": "Row note", "lines": "5"}]))
            webrev.render(source, out, notes=notes)
            script = """<script>
const check = (ok, reason) => { if (!ok) throw Error(reason); };
const table = document.querySelector('#doc table');
const row = table.querySelector('tr[data-ls="3"]');
const card = table.querySelector('tr.slot .agent-note');
try {
  check(table.scrollWidth > table.clientWidth, 'table must have its own horizontal overflow');
  check(document.documentElement.scrollWidth <= document.documentElement.clientWidth, 'page must not widen');
  check(card && card.getBoundingClientRect().width <= table.clientWidth + 1, 'row note must fit visible table width');
  table.scrollLeft = 0;
  row.dispatchEvent(new MouseEvent('mousemove', {bubbles: true, clientX: 10, clientY: 10}));
  document.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', bubbles: true, cancelable: true}));
  check(table.scrollLeft > 0, 'Right must scroll current wide table');
  document.body.dataset.previewCheck = 'passed';
} catch (error) { document.body.dataset.previewCheck = error.message; }
</script>"""
            self.assertEqual(browser_check(out, script), "passed")

    def test_build_page_uses_given_title(self) -> None:
        page = webrev.build_page(
            PageData("/tmp/x/pr.md", "markdown", "x", "n1", title="PR #12 <draft>")
        )
        self.assertIn("<title>PR #12 &lt;draft&gt;</title>", page)
        self.assertEqual(doc_data(page)["path"], "/tmp/x/pr.md")

    def test_build_page_escapes_title(self) -> None:
        self.assertIn(
            "<title>&lt;b&gt;.md</title>",
            webrev.build_page(PageData("dir/<b>.md", "text", "x", "n1")),
        )

    def test_build_page_inlines_library(self) -> None:
        page = webrev.build_page(PageData("a.md", "markdown", "x", "n1"))
        self.assertNotIn("__WEBREV_", page)
        self.assertIn("markdown-it 14.1.0", page)
        self.assertIn("Highlight.js v11.11.1", page)

    def test_build_page_inlines_styles_and_shared_script(self) -> None:
        page = webrev.build_page(PageData("a.md", "markdown", "x", "n1"))
        self.assertEqual(page.count(webrev.STYLESHEET.read_text(encoding="utf-8")), 1)
        self.assertEqual(page.count(webrev.SHARED.read_text(encoding="utf-8")), 1)

    def test_build_page_refuses_assets_that_close_their_element(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            for name, attr, texts in (
                ("shared.js", "SHARED", ("a </script> b", "a </SCRIPT> b", "a </Script\n> b")),
                ("webrev.css", "STYLESHEET", ("a </style> b", "a </STYLE> b")),
            ):
                bad = Path(d) / name
                for text in texts:
                    bad.write_text(text, encoding="utf-8")
                    with (
                        mock.patch.object(webrev, attr, bad),
                        self.assertRaisesRegex(ValueError, f"{name} contains </"),
                    ):
                        webrev.build_page(PageData("a.md", "markdown", "x", "n1"))

    def test_build_page_keeps_asset_markers_in_title_and_document(self) -> None:
        text = "/*__WEBREV_CSS__*/ /*__WEBREV_SHARED__*/ /*__WEBREV_HIGHLIGHT__*/ /*__WEBREV_MARKDOWN_IT__*/"
        page = webrev.build_page(PageData("a.md", "markdown", text, "n1", title=text))
        self.assertIn(f"<title>{text}</title>", page)
        self.assertEqual(doc_data(page)["source"], text)

    def test_build_page_sets_style(self) -> None:
        page = webrev.build_page(PageData("a.md", "markdown", "x", "n1", style="terminal"))
        self.assertIn('<html data-style="terminal">', page)
        self.assertIn(
            '<html data-style="">', webrev.build_page(PageData("a.md", "markdown", "x", "n1"))
        )

    def test_page_style(self) -> None:
        for env, want in (
            ({}, ""),
            ({"WEBREV_STYLE": ""}, ""),
            ({"WEBREV_STYLE": "terminal"}, "terminal"),
        ):
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(webrev.page_style(), want)
        with (
            mock.patch.dict(os.environ, {"WEBREV_STYLE": "Terminal"}),
            self.assertRaises(ValueError),
        ):
            webrev.page_style()

    def test_display_path(self) -> None:
        self.assertEqual(webrev.display_path(Path.cwd() / "docs" / "a.md"), "docs/a.md")
        self.assertEqual(
            webrev.display_path(Path("/nonexistent-webrev/a.md")), "/nonexistent-webrev/a.md"
        )

    def test_sidebar_shift(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "settings.json"
            cases = [
                ('{"sidebarBackgroundShift": 7}', 0.12),
                ('{"sidebarBackgroundShift": 2}', -0.18),
                ('{"sidebarBackgroundShift": 40}', 0.30),
                ("{}", 0.0),
                ("not json", 0.0),
                ("[1]", 0.0),
            ]
            for body, want in cases:
                f.write_text(body)
                self.assertAlmostEqual(webrev.sidebar_shift(f), want)
            self.assertEqual(webrev.sidebar_shift(Path(d) / "missing.json"), 0.0)


class TestOutcome(unittest.TestCase):
    def test_write_backup(self) -> None:
        cases = [
            ("pending", "ABC-1", "pending ABC-1\n"),
            ("dismissed", "", "dismissed\n"),
            ("submitted", "## a.md:1 ( )\nfix\n", "## a.md:1 ( )\nfix\n"),
            ("submitted", "", ""),
        ]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "out.md"
            for state, text, want in cases:
                webrev.write_backup(f, state, text)
                self.assertEqual(f.read_text(), want)
            self.assertEqual(sorted(x.name for x in Path(d).iterdir()), ["out.md"])

    def test_read_outcome(self) -> None:
        cases = [
            (
                0,
                '{"pageID":"id","outcome":"submitted","value":"notes"}',
                "",
                ("submitted", "notes"),
            ),
            (0, '{"pageID":"id","outcome":"submitted","value":""}', "", ("submitted", "")),
            (2, '{"pageID":"id","outcome":"dismissed"}', "", ("dismissed", "")),
            (1, '{"pageID":"id","outcome":"pending"}', "", ("pending", "")),
            (1, "", "error: no such page", ("error", "error: no such page")),
            (
                0,
                '{"outcome":"weird"}',
                "",
                ("error", 'unexpected outcome: {"outcome":"weird"}'),
            ),
        ]
        for rc, out, err, want in cases:
            with mock.patch.object(webrev, "agtermctl", return_value=done(rc, out, err)):
                self.assertEqual(webrev.read_outcome("id"), want)

    def test_read_outcome_rejects_invalid_results(self) -> None:
        cases = [
            (0, "null", "", "unexpected outcome"),
            (0, "[]", "", "unexpected outcome"),
            (0, '{"error":"page vanished"}', "", "page vanished"),
            (1, '{"pageID":"id","outcome":"submitted","value":""}', "", "exited 1"),
            (0, '{"pageID":"id","outcome":"dismissed"}', "", "exited 0"),
            (0, '{"pageID":"id","outcome":"pending"}', "", "exited 0"),
            (0, '{"pageID":"other","outcome":"submitted","value":"x"}', "", "requested page"),
            (0, '{"outcome":"submitted","value":"x"}', "", "requested page"),
            (0, '{"pageID":"id","outcome":"submitted"}', "", "string value"),
            (0, '{"pageID":"id","outcome":"submitted","value":7}', "", "string value"),
            (2, '{"pageID":"id","outcome":"dismissed","value":7}', "", "not a string"),
            (1, '{"pageID":"id","outcome":"pending","value":[]}', "", "not a string"),
            (1, "", "error: no such page", "error: no such page"),
            (1, "", "", "agtermctl exited 1"),
            (0, "not json", "diagnostic", "diagnostic"),
        ]
        for rc, out, err, message in cases:
            with mock.patch.object(webrev, "agtermctl", return_value=done(rc, out, err)):
                state, text = webrev.read_outcome("id")
            self.assertEqual(state, "error", (rc, out, err))
            self.assertIn(message, text, (rc, out, err))

    def test_wait_outcome_blinks_then_restores(self) -> None:
        pending = done(1, '{"pageID":"id","outcome":"pending"}')
        submitted = done(0, '{"pageID":"id","outcome":"submitted","value":""}')
        cases = (
            ("right", {}, ["--pane", "right"]),
            ("", {}, []),
            ("bogus", {}, []),
            ("right", {"AGTERM_PANE_ID": "P1"}, ["--pane", "right", "--pane-id", "P1"]),
            ("", {"AGTERM_PANE_ID": "P1"}, ["--pane-id", "P1"]),
            ("", {"AGTERM_PANE_ID": ""}, []),
        )
        for pane, env, want in cases:
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(
                    webrev, "agtermctl", side_effect=[done(), pending, submitted, done()]
                ) as m,
                mock.patch("time.sleep"),
            ):
                self.assertEqual(webrev.wait_outcome("id", "S", pane), ("submitted", ""))
            calls = [c.args for c in m.call_args_list]
            self.assertEqual(
                calls[0], ("session", "status", "blocked", "--blink", "--target", "S", *want)
            )
            self.assertEqual(calls[-1], ("session", "status", "idle", "--target", "S", *want))

    def marks(self, rows: list, pane: str, token: str) -> list:
        """Wait 60 polls while tree returns rows in turn, last one repeating; return every agtermctl call."""
        clock = {"now": 100.0}
        trees = iter(rows)
        last = {"node": rows[0]}
        results = iter(range(61))

        def ctl(*args: str) -> subprocess.CompletedProcess[str]:
            if args[0] == "tree":
                last["node"] = next(trees, last["node"])
                return done(
                    0,
                    "nope"
                    if last["node"] is None
                    else json.dumps({"windows": [{"sessions": [last["node"]]}]}),
                )
            if args[1] == "overlay":
                if next(results) == 60:
                    return done(0, '{"pageID":"id","outcome":"submitted","value":""}')
                return done(1, '{"pageID":"id","outcome":"pending"}')
            return done()

        env = {"AGTERM_WINDOW_ID": "W1", **({"AGTERM_PANE_ID": token} if token else {})}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(webrev, "agtermctl", side_effect=ctl) as m,
            mock.patch.object(webrev.time, "monotonic", side_effect=lambda: clock["now"]),
            mock.patch.object(
                webrev.time, "sleep", side_effect=lambda n: clock.update(now=clock["now"] + n)
            ),
        ):
            self.assertEqual(webrev.wait_outcome("id", "S", pane), ("submitted", ""))
        return [c.args for c in m.call_args_list]

    def test_wait_outcome_keeps_its_mark(self) -> None:
        row = {"id": "S", "status": "active", "statusChangedAt": 1.0, "statusPane": "left"}
        right = {**row, "statusPane": "right"}
        unnamed = {k: v for k, v in row.items() if k != "statusPane"}
        # P1 was spawned on the left and now sits on the right
        surfaces = [{"paneID": "P2", "kind": "left"}, {"paneID": "P1", "kind": "right"}]
        cases = (
            ("active and still", "left", "", [row], True),
            ("another pane's active", "left", "", [right], False),
            ("requested pane's active", "right", "", [right], True),
            ("no pane in row means left", "", "", [unnamed], True),
            ("already blocked", "left", "", [{**row, "status": "blocked"}], False),
            ("cleared by visit", "left", "", [{**row, "status": "idle"}], False),
            (
                "refreshed by working turn",
                "left",
                "",
                [{**row, "statusChangedAt": float(i)} for i in range(50)],
                False,
            ),
            ("no change time", "left", "", [{**row, "statusChangedAt": None}], False),
            ("unreadable tree", "left", "", [None], False),
            ("no such row", "left", "", [{**row, "id": "other"}], False),
            ("row that is not an object", "left", "", ["row"], False),
            (
                "swapped: its own mark is on the right now",
                "left",
                "P1",
                [{**right, "surfaces": surfaces}],
                True,
            ),
            (
                "swapped: other pane's active is on the left now",
                "left",
                "P1",
                [{**row, "surfaces": surfaces}],
                False,
            ),
            (
                "token of pane that is gone",
                "left",
                "P9",
                [{**row, "surfaces": surfaces}],
                False,
            ),
        )
        for name, pane, token, rows, remarked in cases:
            with self.subTest(name):
                calls = self.marks(rows, pane, token)
                blocked = [c for c in calls if c[:3] == ("session", "status", "blocked")]
                self.assertEqual(len(blocked) > 1, remarked)
                self.assertEqual(set(blocked), {blocked[0]})
                self.assertIn(("tree", "--json", "--window", "W1"), calls)

    def test_wait_outcome_ignores_other_page_failure_and_stops_for_its_own(self) -> None:
        now = 0.0
        tree_polls = 0

        def ctl(*args: str) -> subprocess.CompletedProcess[str]:
            nonlocal tree_polls
            if args[0] == "tree":
                tree_polls += 1
                return done(0, json.dumps({"sessions": [{
                    "id": "S", "htmlOverlays": [
                        {"id": "other", "state": "failed"},
                        {"id": "id", "state": "failed" if tree_polls == 2 else "opening"},
                    ],
                }]}))
            if args[1] == "overlay":
                return done(1, '{"pageID":"id","outcome":"pending"}')
            return done()

        def sleep(delay: float) -> None:
            nonlocal now
            now += delay
            self.assertLess(now, 3 * webrev.MARK_POLL_SECONDS)

        with (
            mock.patch.object(webrev, "agtermctl", side_effect=ctl),
            mock.patch.object(webrev.time, "monotonic", side_effect=lambda: now),
            mock.patch.object(webrev.time, "sleep", side_effect=sleep),
        ):
            self.assertEqual(webrev.wait_outcome("id", "S", ""), ("failed", "page id failed to load"))
        self.assertEqual(tree_polls, 2)

    def test_wait_outcome_restores_on_interrupt(self) -> None:
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(
                webrev, "agtermctl", side_effect=[done(), KeyboardInterrupt, done()]
            ) as m,
            self.assertRaises(KeyboardInterrupt),
        ):
            webrev.wait_outcome("id", "S", "")
        self.assertEqual(
            m.call_args_list[-1].args, ("session", "status", "idle", "--target", "S")
        )

    def test_wait_outcome_restores_on_sigterm(self) -> None:
        before = signal.getsignal(signal.SIGTERM)

        def ctl(*args: str) -> subprocess.CompletedProcess[str]:
            if args[1] == "overlay":
                os.kill(os.getpid(), signal.SIGTERM)
                return done(1, '{"pageID":"id","outcome":"pending"}')
            return done()

        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(webrev, "agtermctl", side_effect=ctl) as m,
            mock.patch("time.sleep"),
            self.assertRaises(SystemExit) as e,
        ):
            webrev.wait_outcome("id", "S", "left")
        self.assertEqual(e.exception.code, 143)
        self.assertEqual(
            m.call_args_list[-1].args,
            ("session", "status", "idle", "--target", "S", "--pane", "left"),
        )
        self.assertIs(signal.getsignal(signal.SIGTERM), before)


class TestControl(unittest.TestCase):
    def test_agtermctl_command(self) -> None:
        cases = [
            ({}, ["agtermctl", "tree", "--json"]),
            ({"AGTERMCTL": "", "AGTERM_SOCKET": ""}, ["agtermctl", "tree", "--json"]),
            ({"AGTERMCTL": "/opt/bin/agtermctl"}, ["/opt/bin/agtermctl", "tree", "--json"]),
            (
                {"AGTERM_SOCKET": "/tmp/a.sock"},
                ["agtermctl", "tree", "--json", "--socket", "/tmp/a.sock"],
            ),
        ]
        for env, want in cases:
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("subprocess.run", return_value=done()) as run,
            ):
                webrev.agtermctl("tree", "--json")
            self.assertEqual(run.call_args.args[0], want, env)

    def test_page_zoom(self) -> None:
        tree = {
            "windows": [
                {
                    "sessions": [
                        {
                            "htmlOverlays": [
                                {"id": "other", "zoom": 2},
                                {"id": "P", "zoom": 1.25},
                            ]
                        }
                    ]
                }
            ]
        }
        cases = (
            (json.dumps(tree), 1.25),
            (json.dumps({"windows": []}), 1.0),
            ("not json", 1.0),
            (json.dumps({"htmlOverlays": [{"id": "P"}]}), 1.0),
            (json.dumps({"htmlOverlays": [{"id": "P", "zoom": "2"}]}), 1.0),
        )
        for out, want in cases:
            with mock.patch.object(webrev, "agtermctl", return_value=done(0, out)):
                self.assertEqual(webrev.page_zoom("P"), want, out)

    def test_page_zoom_scopes_tree_to_window(self) -> None:
        for env, want in (
            ({"AGTERM_WINDOW_ID": "W1"}, ("tree", "--json", "--window", "W1")),
            ({"AGTERM_WINDOW_ID": ""}, ("tree", "--json")),
            ({}, ("tree", "--json")),
        ):
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(webrev, "agtermctl", return_value=done(0, "{}")) as m,
            ):
                webrev.page_zoom("P")
            self.assertEqual(m.call_args.args, want, env)

    def test_zoom_fit(self) -> None:
        cases = (
            (1.0, None),
            (0.0, None),
            (1.5, ["--width", "1263", "--height", "255"]),
            (0.8, ["--width", "674", "--height", "136"]),
        )
        for zoom, want in cases:
            with (
                mock.patch.object(webrev, "page_zoom", return_value=zoom),
                mock.patch.object(webrev, "agtermctl", return_value=done()) as m,
            ):
                webrev.zoom_fit("P", "S", 842, 170)
            if want is None:
                m.assert_not_called()
                continue
            args = list(m.call_args.args)
            self.assertEqual(
                args[:5], ["session", "overlay", "resize", "--size-percent", "95"]
            )
            self.assertEqual(args[5:9], want)
            self.assertEqual(args[9:], ["--target", "S"])


class TestReview(unittest.TestCase):
    def test_size_percent(self) -> None:
        self.assertEqual(webrev.size_percent("60"), 60)
        self.assertEqual(webrev.size_percent("1"), 1)
        for bad in ("0", "101"):
            with self.assertRaises(argparse.ArgumentTypeError):
                webrev.size_percent(bad)
        with self.assertRaises(ValueError):
            webrev.size_percent("big")

    def test_review_open_args(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "a.md"
            doc.write_text("x\n", encoding="utf-8")
            for pane, has, lacks in (
                ("right", ["--pane", "right"], "--size-percent"),
                (None, ["--size-percent", "60"], "--pane"),
            ):
                with (
                    mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                    mock.patch.object(
                        webrev, "agtermctl", return_value=done(1, "", "boom")
                    ) as m,
                ):
                    self.assertEqual(webrev.review(doc, ReviewOptions(pane, None, "", 60)), 1)
                args = list(m.call_args.args)
                i = args.index(has[0])
                self.assertEqual(args[i : i + 2], has)
                self.assertNotIn(lacks, args)

    def test_review_open_args_fit(self) -> None:
        cases = (
            (
                "draft.txt",
                "fix(x): subject\n\nbody line\n",
                ["--width", "674", "--height", "189"],
            ),
            (
                "draft.txt",
                "fix(x): subject\n\n" + "x" * 91 + "\n",
                ["--width", "935", "--height", "189"],
            ),
            ("comment.md", "short note\n", ["--width", "674", "--height", "151"]),
        )
        with tempfile.TemporaryDirectory() as d:
            for name, body, want in cases:
                doc = Path(d) / name
                doc.write_text(body, encoding="utf-8")
                with (
                    mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                    mock.patch.object(
                        webrev, "agtermctl", return_value=done(1, "", "boom")
                    ) as m,
                ):
                    self.assertEqual(webrev.review(doc, ReviewOptions(fit=True)), 1)
                args = list(m.call_args.args)
                i = args.index("--size-percent")
                self.assertEqual(args[i : i + 6], ["--size-percent", "95", *want])
                self.assertNotIn("--pane", args)

    def test_fit_rows(self) -> None:
        cases = [
            ("", 80, 1),
            ("a", 80, 1),
            ("a\n", 80, 1),
            ("a\n\n", 80, 2),
            ("a\n\nb\n", 80, 3),
            ("x" * 80 + "\n", 80, 1),
            ("x" * 81 + "\n", 80, 2),
            ("x" * 161, 80, 3),
            ("a\r\nb\r\n", 80, 2),
            ("x" * 150, 100, 2),
            ("x" * 150, 60, 3),
            ("\t" + "x" * 55, 60, 2),
        ]
        for src, cols, want in cases:
            self.assertEqual(webrev.fit_rows(src, cols), want, repr((src, cols)))

    def test_fit_columns(self) -> None:
        cases = [
            ("short\n", 60),
            ("x" * 72 + "\nshort\n", 72),
            ("subject\n\n" + "x" * 91 + "\n", 91),
            ("x" * 400 + "\n", 100),
            ("", 60),
            ("\t\t" + "x" * 58 + "\n", 74),
        ]
        for src, want in cases:
            self.assertEqual(webrev.fit_columns(src), want, repr(src[:10]))

    def test_fit_size(self) -> None:
        self.assertEqual(webrev.fit_size("a\n"), (674, 151))
        self.assertEqual(webrev.fit_size("a\n\nb\n"), (674, 189))
        self.assertEqual(webrev.fit_size("x" * 91 + "\n"), (935, 151))
        self.assertEqual(webrev.fit_size("x" * 250 + "\n\nend\n"), (1010, 227))

    def test_review_fit_rescales_after_open(self) -> None:
        opened = done(0, json.dumps({"result": {"pageID": "P"}}))
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "draft.txt"
            doc.write_text("fix(x): subject\n\nbody line\n", encoding="utf-8")
            for fit, calls in ((True, [mock.call("P", "S", 674, 189)]), (False, [])):
                with (
                    mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                    mock.patch.object(webrev, "agtermctl", return_value=opened),
                    mock.patch.object(webrev, "wait_outcome", return_value=("dismissed", "")),
                    mock.patch.object(webrev, "zoom_fit") as z,
                ):
                    self.assertEqual(webrev.review(doc, ReviewOptions(fit=fit)), 2)
                self.assertEqual(z.call_args_list, calls)

    def test_review_fit_falls_back_to_percent_when_points_are_refused(self) -> None:
        opened = done(0, json.dumps({"result": {"pageID": "P"}}))
        refusals = (
            '{"error":"--width\\/--height are not supported for an overlay shown on another Mac","ok":false}',
            (
                '{"error":"--width\\/--height are not supported for an overlay this Mac shows for another Mac; '
                'resize it on that Mac","ok":false}'
            ),
        )
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "draft.txt"
            doc.write_text("fix(x): subject\n\nbody line\n", encoding="utf-8")
            for reply in refusals:
                with (
                    mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                    mock.patch.object(
                        webrev, "agtermctl", side_effect=[done(1, reply), opened]
                    ) as m,
                    mock.patch.object(webrev, "wait_outcome", return_value=("dismissed", "")),
                    mock.patch.object(webrev, "zoom_fit") as z,
                ):
                    self.assertEqual(webrev.review(doc, ReviewOptions(fit=True)), 2, reply)
                retry = list(m.call_args_list[1].args)
                i = retry.index("--size-percent")
                self.assertEqual(retry[i : i + 2], ["--size-percent", "95"])
                self.assertNotIn("--width", retry)
                self.assertNotIn("--height", retry)
                self.assertEqual(z.call_args_list, [])

    def test_review_fit_keeps_other_open_failures(self) -> None:
        fails = (
            '{"error":"no such session","ok":false}',
            '{"error":"session.overlay.open: --width\\/--height need --size-percent","ok":false}',
        )
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "draft.txt"
            doc.write_text("fix(x): subject\n", encoding="utf-8")
            for reply in fails:
                with (
                    mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                    mock.patch.object(webrev, "agtermctl", return_value=done(1, reply)) as m,
                ):
                    self.assertEqual(webrev.review(doc, ReviewOptions(fit=True)), 1, reply)
                self.assertEqual(m.call_count, 1, reply)

    def test_review_writes_backup(self) -> None:
        opened = done(0, json.dumps({"result": {"pageID": "P"}}))
        cases = (
            (("submitted", "## a.md:1 ( )\nx\n"), "## a.md:1 ( )\nx\n"),
            (("submitted", ""), ""),
            (("dismissed", ""), "dismissed\n"),
            (("failed", "page P failed to load"), "failed\n"),
            (("error", "boom"), "pending P\n"),
        )
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "a.md"
            doc.write_text("x\n", encoding="utf-8")
            for outcome, want in cases:
                out = Path(d) / "result"
                out.unlink(missing_ok=True)
                seen = []

                def wait(
                    *_: str, out: Path = out, seen: list = seen, outcome: tuple = outcome
                ) -> tuple[str, str]:
                    seen.append(out.read_text())
                    return outcome

                with (
                    mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                    mock.patch.object(webrev.tempfile, "tempdir", d),
                    mock.patch.object(webrev, "agtermctl", return_value=opened) as ctl,
                    mock.patch.object(webrev, "wait_outcome", side_effect=wait),
                    mock.patch("sys.stdout"),
                    mock.patch("sys.stderr"),
                ):
                    webrev.review(doc, ReviewOptions(output=out))
                self.assertEqual(seen, ["pending P\n"], outcome)
                self.assertEqual(out.read_text(), want, outcome)
                cmd = ctl.call_args.args
                html = Path(cmd[cmd.index("--html") + 1])
                retained = outcome[0] == "error"
                self.assertEqual(html.exists(), retained)
                self.assertEqual(html.parent.exists(), retained)
                self.assertEqual(webrev.page_registration(html.parent.parent, "P").is_symlink(), retained)
                if retained:
                    self.assertEqual(html.parent.stat().st_mode & 0o777, 0o700)

    def test_result_cleans_review_after_interrupted_wait(self) -> None:
        for terminal, code in (("submitted", 0), ("dismissed", 2)):
            with (
                self.subTest(terminal=terminal),
                tempfile.TemporaryDirectory() as d,
                mock.patch.object(webrev.tempfile, "tempdir", d),
                mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S", "AGTERM_SOCKET": "/first"}),
                mock.patch("sys.stdout", new_callable=io.StringIO) as stdout,
                mock.patch("sys.stderr"),
            ):
                base = Path(d)
                plan, backup = base / "plan.md", base / "backup"
                plan.write_text("# Fixture\n", encoding="utf-8")
                response = {"pageID": "P", "outcome": terminal}
                if terminal == "submitted":
                    response["value"] = "confirmed"
                opened = done(0, '{"result":{"pageID":"P"}}')
                pending = done(1, '{"pageID":"P","outcome":"pending"}')
                mismatch = done(code, json.dumps({**response, "pageID": "other"}))
                finished = done(code, json.dumps(response))
                with mock.patch.object(webrev, "agtermctl", side_effect=[opened, pending, mismatch, finished, finished, finished]):
                    with (
                        mock.patch.object(webrev, "wait_outcome", side_effect=KeyboardInterrupt),
                        self.assertRaises(KeyboardInterrupt),
                    ):
                        webrev.review(plan, ReviewOptions(output=backup))
                    root = webrev.review_root()
                    registration = webrev.page_registration(root, "p")
                    page = root / os.readlink(registration) / "review.html"
                    self.assertEqual(backup.read_text(), "pending P\n")
                    self.assertEqual(webrev.result("P"), 1)
                    self.assertEqual(webrev.result("P"), 1)
                    with mock.patch.dict(os.environ, {"AGTERM_SOCKET": "/second"}):
                        self.assertEqual(webrev.result("p"), code)
                    self.assertTrue(page.is_file())
                    self.assertEqual(webrev.result("p"), code)
                    self.assertFalse(page.parent.exists())
                    self.assertFalse(registration.is_symlink())
                    self.assertEqual(webrev.result("P"), code)
                self.assertEqual(stdout.getvalue(), "confirmed" * 3 if code == 0 else "")
                self.assertEqual(backup.read_text(), "pending P\n")

    def test_result_never_purges_outside_private_root(self) -> None:
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(webrev.tempfile, "tempdir", d),
            mock.patch.object(webrev, "read_outcome", return_value=("dismissed", "")),
            mock.patch("sys.stderr"),
        ):
            root = webrev.review_root()
            root.mkdir(mode=0o700)
            external = Path(d) / "external"
            external.mkdir(mode=0o700)
            sentinel = external / "review.html"
            sentinel.touch()
            registration = webrev.page_registration(root, "P")
            registration.symlink_to(external)
            self.assertEqual(webrev.result("P"), 2)
            self.assertTrue(sentinel.is_file())
            registration.unlink()
            registration.symlink_to("review-link")
            (root / "review-link").symlink_to(external)
            self.assertEqual(webrev.result("P"), 2)
            self.assertTrue(sentinel.is_file())

    def test_main_usage_errors_exit_1(self) -> None:
        for argv in (
            ["review", "a.md", "--size", "0"],
            ["review", "a.md", "--size", "abc"],
            ["review", "a.md", "--bogus"],
            ["review", "a.md", "--pane", "top"],
            ["review"],
            [],
        ):
            with (
                mock.patch.object(sys, "argv", ["webrev.py", *argv]),
                mock.patch("sys.stderr"),
                mock.patch.object(webrev, "review") as m,
                self.assertRaises(SystemExit) as e,
            ):
                webrev.main()
            self.assertEqual(e.exception.code, 1, argv)
            m.assert_not_called()

    def test_main_refuses_fit_with_size_or_pane(self) -> None:
        for extra in (["--size", "60"], ["--size", "95"], ["--pane", "right"]):
            with (
                mock.patch.object(
                    sys, "argv", ["webrev.py", "review", "draft.txt", "--fit", *extra]
                ),
                mock.patch("sys.stderr"),
                mock.patch.object(webrev, "review") as m,
            ):
                self.assertEqual(webrev.main(), 1)
            m.assert_not_called()
        for argv, want in (
            (["--fit"], ReviewOptions(fit=True)),
            (["--size", "60"], ReviewOptions(size=60)),
            ([], ReviewOptions()),
        ):
            with (
                mock.patch.object(sys, "argv", ["webrev.py", "review", "draft.txt", *argv]),
                mock.patch.object(webrev, "review", return_value=0) as m,
            ):
                self.assertEqual(webrev.main(), 0)
            self.assertEqual(m.call_args.args[1], want)


class TestNotes(unittest.TestCase):
    def test_load_notes(self) -> None:
        items = [
            {
                "kind": "question",
                "text": "cache where?",
                "lines": "2-3",
                "options": [
                    {
                        "label": "sqlite",
                        "description": "survives restarts",
                        "recommended": True,
                    },
                    {"label": "memory", "recommended": False},
                ],
            },
            {
                "kind": "question",
                "text": "which?",
                "lines": "1",
                "options": [{"label": "a"}, {"label": "b"}],
                "multi": True,
            },
            {"kind": "remark", "text": "not sure about 5s", "lines": "4"},
            {"kind": "change", "text": "dropped task 4", "lines": None},
            {"kind": "question", "text": "split it?", "lines": "1-4"},
        ]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "notes.json"
            f.write_text(json.dumps(items), encoding="utf-8")
            got = webrev.load_notes(f, "a\nb\nc\nd\n")
            self.assertEqual([n.id for n in got], ["A1", "A2", "A3", "A4", "A5"])
            self.assertEqual(
                got[0],
                webrev.AgentNote(
                    "A1",
                    "question",
                    "cache where?",
                    [2, 3],
                    [
                        {
                            "label": "sqlite",
                            "description": "survives restarts",
                            "recommended": True,
                        },
                        {"label": "memory", "description": ""},
                    ],
                ),
            )
            self.assertEqual((got[1].lines, got[1].multi), ([1, 1], True))
            self.assertEqual(
                (got[2].kind, got[2].lines, got[2].options, got[2].multi),
                ("remark", [4, 4], [], False),
            )
            self.assertEqual((got[3].kind, got[3].lines), ("change", []))
            for src in ("a\nb\nc\nd\n", "a\nb\nc\nd"):
                f.write_text(
                    json.dumps([{"kind": "remark", "text": "last", "lines": "4"}]),
                    encoding="utf-8",
                )
                self.assertEqual(webrev.load_notes(f, src)[0].lines, [4, 4], repr(src))
            f.write_text(
                json.dumps([{"kind": "remark", "text": "t", "lines": "2"}]), encoding="utf-8"
            )
            self.assertEqual(webrev.load_notes(f, "a\u2028x\nb\n")[0].lines, [2, 2])
            f.write_text(
                json.dumps([{"kind": "remark", "text": "t", "lines": "3"}]), encoding="utf-8"
            )
            self.assertRaises(ValueError, webrev.load_notes, f, "a\u2028x\nb\n")
            f.write_text(
                json.dumps([{"kind": "remark", "text": "t", "lines": "1"}]), encoding="utf-8"
            )
            self.assertRaises(ValueError, webrev.load_notes, f, "")

    def test_load_notes_rejects_bad_files(self) -> None:
        ok = {"kind": "remark", "text": "t", "lines": "1"}
        q = {"kind": "question", "text": "t", "lines": "1"}
        cases = [
            ("not json", "notes"),
            (json.dumps({"kind": "remark"}), "non-empty JSON array"),
            ("[]", "non-empty JSON array"),
            (json.dumps([ok, "x"]), "A2: must be an object"),
            (json.dumps([{**ok, "line": "1"}]), "A1: unknown key line"),
            (
                json.dumps([{**q, "options": [{"label": "a", "desc": "x"}]}]),
                "A1: unknown option key desc",
            ),
            (json.dumps([{"text": "t", "lines": "1"}]), "A1: missing kind"),
            (json.dumps([{"kind": "remark", "lines": "1"}]), "A1: missing text"),
            (json.dumps([{"kind": "remark", "text": "t"}]), "A1: missing lines"),
            (
                json.dumps([{**ok, "kind": "note"}]),
                "A1: kind must be question, remark or change",
            ),
            (json.dumps([{**ok, "text": "  \n"}]), "A1: text must be a non-blank string"),
            (json.dumps([{**ok, "text": 5}]), "A1: text must be a non-blank string"),
            (json.dumps([{**ok, "lines": 3}]), "A1: lines must be"),
            (json.dumps([{**ok, "lines": "0"}]), "A1: lines 0 is outside 1..3"),
            (json.dumps([{**ok, "lines": "3-2"}]), "A1: lines 3-2 is outside 1..3"),
            (json.dumps([{**ok, "lines": "2-4"}]), "A1: lines 2-4 is outside 1..3"),
            (json.dumps([{**ok, "lines": "1,2"}]), "A1: lines must be"),
            (
                json.dumps([{**ok, "options": [{"label": "a"}]}]),
                "A1: options need kind question",
            ),
            (
                json.dumps([{**ok, "kind": "change", "options": [{"label": "a"}]}]),
                "A1: options need kind question",
            ),
            (json.dumps([{**q, "options": []}]), "A1: options must be a non-empty array"),
            (json.dumps([{**q, "options": ["a"]}]), "A1: each option must be an object"),
            (
                json.dumps([{**q, "options": [{"label": " "}]}]),
                "A1: option label must be a non-blank string",
            ),
            (
                json.dumps([{**q, "options": [{"label": 1}]}]),
                "A1: option label must be a non-blank string",
            ),
            (
                json.dumps([{**q, "options": [{"label": "a", "description": 2}]}]),
                "A1: option description must be a string",
            ),
            (
                json.dumps([{**q, "options": [{"label": "a"}, {"label": "a"}]}]),
                "A1: duplicate option label a",
            ),
            (json.dumps([{**q, "multi": True}]), "A1: multi needs options"),
            (
                json.dumps([{**q, "options": [{"label": "a"}], "multi": "yes"}]),
                "A1: multi must be true or false",
            ),
            (
                json.dumps([{**q, "options": [{"label": "a", "recommended": "yes"}]}]),
                "A1: option recommended must be true or false",
            ),
            (
                json.dumps(
                    [
                        {
                            **q,
                            "options": [
                                {"label": "a", "recommended": True},
                                {"label": "b", "recommended": True},
                            ],
                        }
                    ]
                ),
                "A1: only one option can be recommended",
            ),
        ]
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "a.md"
            doc.write_text("x\ny\nz\n", encoding="utf-8")
            notes = Path(d) / "notes.json"
            for body, want in cases:
                notes.write_text(body, encoding="utf-8")
                with (
                    mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                    mock.patch.object(webrev, "agtermctl") as m,
                    self.assertRaisesRegex(ValueError, re.escape(want)),
                ):
                    webrev.review(doc, ReviewOptions(notes=notes))
                m.assert_not_called()
            with (
                mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                mock.patch.object(webrev, "agtermctl") as m,
                self.assertRaises(FileNotFoundError),
            ):
                webrev.review(doc, ReviewOptions(notes=Path(d) / "missing.json"))
            m.assert_not_called()

    def test_build_page_with_notes(self) -> None:
        n = webrev.AgentNote(
            "A1",
            "question",
            "use </script> here?",
            [1, 1],
            [{"label": "<b>yes</b>", "description": ""}],
        )
        page = webrev.build_page(PageData("a.md", "markdown", "x\n", "n1", agent_notes=[n]))
        data = page.split('id="doc-data">', 1)[1].split("</script>", 1)[0]
        self.assertNotIn("<", data)
        self.assertEqual(
            json.loads(data)["agent_notes"],
            [
                {
                    "id": "A1",
                    "kind": "question",
                    "text": "use </script> here?",
                    "lines": [1, 1],
                    "options": [{"label": "<b>yes</b>", "description": ""}],
                    "multi": False,
                }
            ],
        )
        self.assertEqual(
            doc_data(webrev.build_page(PageData("a.md", "markdown", "x\n", "n1")))[
                "agent_notes"
            ],
            [],
        )

    def test_render_plan_approval_carries_source_digest(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            source = Path(d) / "plan.md"
            source.write_bytes(b"plan\r\n")
            out = Path(d) / "page.html"
            with mock.patch.object(webrev, "display_path", return_value="plan.md"):
                webrev.render(source, out, approve_plan=True)
            page = out.read_text(encoding="utf-8")
            data = doc_data(page)
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            self.assertEqual(data["path"], "plan.md")
            self.assertEqual(data["plan_path"], str(source.resolve()))
            self.assertEqual(data["plan_sha256"], digest)
            self.assertIn('id="approval-notice" hidden', page)

    @unittest.skipUnless(shutil.which("node"), "Node.js needed for shared.js regression test")
    def test_submit_serializes_plan_approval(self) -> None:
        script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[1], "utf8");
const resultStart = source.indexOf("const result = () => {");
const resultEnd = source.indexOf("// revdiff output format", resultStart);
const submitStart = source.indexOf("const submitValue = () =>");
const submitEnd = source.indexOf(";", submitStart) + 1;
assert(
  resultStart >= 0 && resultEnd > resultStart && submitStart >= 0 && submitEnd > submitStart
);
assert(source.includes("const value = submitValue();"));
const functions =
  source.slice(resultStart, resultEnd) + "\n" + source.slice(submitStart, submitEnd);
function submit(data, own = [], cards = [], answers = new Map()) {
  const notes = new Map(own);
  const context = {
    data,
    noteKeys: () => [...notes.keys()],
    keyLines: (key) => key,
    notes,
    agentNotes: cards,
    hasAnswer: (note) => answers.has(note.id),
    answers,
    spanText: () => "3-4",
    output: () => "plain annotations",
  };
  vm.runInNewContext(functions + "\nglobalThis.submitted = submitValue();", context);
  return context.submitted;
}
const plan = { path: "plan.md", plan_path: "/work/plan.md", plan_sha256: "digest" };
assert.deepStrictEqual(JSON.parse(submit(plan)), {
  path: "/work/plan.md", notes: [], replies: [], approve_plan: true, plan_sha256: "digest",
});
const card = { id: "A1" };
const answered = submit(
  plan,
  [["2", "revise scope"]],
  [card],
  new Map([["A1", { picks: ["keep"], text: "ok" }]]),
);
assert.deepStrictEqual(JSON.parse(answered), {
  path: "/work/plan.md",
  notes: [{ lines: "2", text: "revise scope" }],
  replies: [{ id: "A1", lines: "3-4", picks: ["keep"], text: "ok" }],
  approve_plan: true,
  plan_sha256: "digest",
});
assert.strictEqual(
  submit({ path: "doc.md", plan_path: "", plan_sha256: "" }), "plain annotations"
);
const regularCard = submit(
  { path: "doc.md", plan_path: "", plan_sha256: "" },
  [],
  [card],
  new Map([["A1", { picks: ["keep"], text: "ok" }]]),
);
assert.deepStrictEqual(JSON.parse(regularCard), {
  path: "doc.md",
  notes: [],
  replies: [{ id: "A1", lines: "3-4", picks: ["keep"], text: "ok" }],
});
"""
        result = subprocess.run(
            [
                shutil.which("node"),
                "-e",
                script,
                str(Path(__file__).parent / "assets" / "shared.js"),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which("chromium"), "Chromium needed for approval checks")
    def test_plan_submission_requires_explicit_action_and_missing_answers_block(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            plan, out, cards = (root / name for name in ("plan.md", "review.html", "cards.json"))
            plan.write_text("# Plan\n\nScope", encoding="utf-8")
            cards.write_text(json.dumps([{
                "kind": "question", "text": "Keep scope?", "lines": "3",
                "options": [{"label": "Yes", "recommended": True}],
            }]), encoding="utf-8")
            script = """<script>
const find = (sel) => document.querySelector(sel);
const check = (ok, reason) => { if (!ok) throw Error(reason); };
const sent = [];
window.agterm = { request: (name, arg) => { sent.push([name, arg]); return Promise.resolve(); } };
const key = (target, key, extra = {}) => target.dispatchEvent(new KeyboardEvent('keydown', {
  key, bubbles: true, cancelable: true, ...extra,
}));
const submit = find('#submit-btn');
const card = find('[data-agent="A1"]');
const badge = () => submit.querySelector('.unanswered-count')?.textContent;
const notice = find('#approval-notice');
const label = (text, starts) => submit.textContent.startsWith(text) && notice.textContent.startsWith(starts);
try {
  check(notice.hidden === !card && submit.getAttribute('aria-describedby') === notice.id,
    'notice visibility must match pending questions');
  if (!notice.hidden) {
    const header = find('header');
    const bar = header.getBoundingClientRect();
    const right = bar.right - parseFloat(getComputedStyle(header).paddingRight);
    const row = notice.getBoundingClientRect();
    const buttons = [...header.querySelectorAll('button')].filter((button) => button.getClientRects().length);
    check(buttons.every((button) => button.getBoundingClientRect().bottom <= row.top), 'notice must sit below buttons');
    check(Math.abs(submit.getBoundingClientRect().right - right) < 1 &&
      Math.abs(row.right - right) < 1 && getComputedStyle(notice).textAlign === 'end', 'toolbar right alignment');
    check(row.bottom <= bar.bottom && bar.right <= document.documentElement.clientWidth, 'toolbar overflow');
  }
  if (card) {
    const choice = card.querySelector('input');
    check(label('Answer questions', 'Answer all') && badge() === '1', 'initial question and count');
    check(!choice.checked, 'recommendation seeded an answer');
    submit.click();
    check(card.classList.contains('missing') && document.activeElement === choice && !sent.length, 'refuse and focus');
    choice.click();
    check(!badge() && !card.classList.contains('missing') && label('Submit decisions', 'Review again'), 'answer clears refusal');
    choice.click();
    check(badge() === '1' && card.classList.contains('missing') && label('Answer questions', 'Answer all'), 'undo restores refusal');
    find('#file-btn').click();
    find('.editor textarea').value = 'Change scope';
    find('.editor [data-act="save"]').click();
    check(label('Answer questions', 'Answer all'), 'questions take priority');
    submit.click();
    check(!sent.length, 'file note bypassed unanswered question');
    choice.click();
    check(label('Submit feedback', 'Feedback requires'), 'feedback label');
    submit.click();
    const feedback = JSON.parse(sent.pop()[1].args.value);
    check(feedback.notes.length === 1 && feedback.replies.length === 1, 'feedback result');
    find('#file-btn').click();
    find('.editor [data-act="delete"]').click();
    check(label('Submit decisions', 'Review again'), 'decisions do not approve revised plan');
  } else {
    check(submit.textContent.startsWith('Approve plan') && notice.hidden && !notice.textContent,
      'clean approval has no notice');
  }
  key(document, 'j');
  key(document, 'q');
  key(document, 'Enter', {metaKey: true});
  check(!sent.length, 'global shortcut approved plan');
  submit.focus();
  check(key(submit, 'Enter') && key(submit, ' ') && !find('.editor'), 'native button keys');
  submit.click();
  const [name, args] = sent.pop();
  const result = JSON.parse(args.args.value);
  const data = JSON.parse(find('#doc-data').textContent);
  check(name === 'session.overlay.submit' && result.approve_plan && !result.notes.length &&
    result.path === data.plan_path && result.plan_sha256 === data.plan_sha256 &&
    (card ? result.replies[0].picks[0] === 'Yes' : !result.replies.length), 'explicit plan result');
  document.body.dataset.previewCheck = 'passed';
} catch (error) {
  document.body.dataset.previewCheck = error.message;
}
</script>"""
            for style in ("", "terminal"):
                for notes in (cards, None):
                    for size in ("530,700", "1280,700"):
                        with self.subTest(style=style, notes=bool(notes), size=size), mock.patch.dict(os.environ, {"WEBREV_STYLE": style}):
                            out = out.with_name(f"review-{style or 'default'}-{bool(notes)}-{size}.html")
                            webrev.render(plan, out, notes=notes, approve_plan=True)
                            self.assertEqual(browser_check(out, script, size), "passed")

    def test_render_with_notes(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.md").write_text("x\ny\n", encoding="utf-8")
            (Path(d) / "n.json").write_text(
                json.dumps([{"kind": "remark", "text": "hm", "lines": "2"}]), encoding="utf-8"
            )
            out = Path(d) / "page.html"
            webrev.render(Path(d) / "a.md", out, notes=Path(d) / "n.json")
            got = doc_data(out.read_text(encoding="utf-8"))["agent_notes"]
            self.assertEqual([(n["id"], n["lines"]) for n in got], [("A1", [2, 2])])

    def test_main_notes_args(self) -> None:
        with (
            mock.patch.object(
                sys, "argv", ["webrev.py", "review", "a.md", "--notes", "n.json"]
            ),
            mock.patch.object(webrev, "review", return_value=0) as m,
        ):
            self.assertEqual(webrev.main(), 0)
        self.assertEqual(m.call_args.args[1], ReviewOptions(notes=Path("n.json")))
        with (
            mock.patch.object(
                sys, "argv", ["webrev.py", "review", "plan.md", "--approve-plan"]
            ),
            mock.patch.object(webrev, "review", return_value=0) as m,
        ):
            self.assertEqual(webrev.main(), 0)
        self.assertEqual(m.call_args.args[1], ReviewOptions(size=90, approve_plan=True))
        with (
            mock.patch.object(
                sys, "argv", ["webrev.py", "review", "plan.md", "--approve-plan", "--size", "80"]
            ),
            mock.patch.object(webrev, "review", return_value=0) as m,
        ):
            self.assertEqual(webrev.main(), 0)
        self.assertEqual(m.call_args.args[1], ReviewOptions(size=80, approve_plan=True))
        with (
            mock.patch.object(
                sys, "argv", ["webrev.py", "render", "a.md", "out.html", "--notes", "n.json"]
            ),
            mock.patch.object(webrev, "render") as m,
        ):
            self.assertEqual(webrev.main(), 0)
        self.assertEqual(
            m.call_args.args, (Path("a.md"), Path("out.html"), "", Path("n.json"))
        )
        with (
            mock.patch.object(
                sys, "argv", ["webrev.py", "review", "a.md", "--notes", "n.json", "--fit"]
            ),
            mock.patch("sys.stderr"),
            mock.patch.object(webrev, "review") as m,
        ):
            self.assertEqual(webrev.main(), 1)
        m.assert_not_called()

    def test_review_with_notes_passes_json_result(self) -> None:
        result = '{"path": "a.md", "notes": [], "replies": [{"id": "A1", "lines": "1", "picks": [], "text": "ok"}]}'
        opened = done(0, json.dumps({"result": {"pageID": "P"}}))
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "a.md"
            doc.write_text("x\n", encoding="utf-8")
            notes = Path(d) / "n.json"
            notes.write_text(
                json.dumps([{"kind": "question", "text": "q", "lines": "1"}]), encoding="utf-8"
            )
            backup = Path(d) / "result"
            out = io.StringIO()
            with (
                mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                mock.patch.object(webrev, "agtermctl", return_value=opened),
                mock.patch.object(webrev, "wait_outcome", return_value=("submitted", result)),
                mock.patch("sys.stdout", out),
                mock.patch("sys.stderr"),
            ):
                self.assertEqual(
                    webrev.review(doc, ReviewOptions(output=backup, notes=notes)), 0
                )
            self.assertEqual(out.getvalue(), result)
            self.assertEqual(backup.read_text(encoding="utf-8"), result)

    def test_review_plan_approval_returns_json_payload(self) -> None:
        opened = done(0, json.dumps({"result": {"pageID": "P"}}))
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "plan.md"
            doc.write_text("plan\n", encoding="utf-8")
            value = json.dumps(
                {
                    "approve_plan": True,
                    "path": str(doc.resolve()),
                    "plan_sha256": hashlib.sha256(doc.read_bytes()).hexdigest(),
                    "notes": [],
                    "replies": [],
                }
            )
            backup = Path(d) / "result"
            out = io.StringIO()
            with (
                mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                mock.patch.object(webrev, "agtermctl", return_value=opened),
                mock.patch.object(webrev, "wait_outcome", return_value=("submitted", value)),
                mock.patch("sys.stdout", out),
                mock.patch("sys.stderr"),
            ):
                self.assertEqual(
                    webrev.review(doc, ReviewOptions(output=backup, approve_plan=True)), 0
                )
            self.assertEqual(out.getvalue(), value)
            self.assertEqual(backup.read_text(encoding="utf-8"), value)

    def test_result_passes_json_result(self) -> None:
        value = '{"path": "a.md", "notes": [], "replies": []}'
        out = io.StringIO()
        reply = done(0, json.dumps({"pageID": "P", "outcome": "submitted", "value": value}))
        with (
            mock.patch.object(webrev, "agtermctl", return_value=reply),
            mock.patch("sys.stdout", out),
        ):
            self.assertEqual(webrev.result("P"), 0)
        self.assertEqual(out.getvalue(), value)


class TestHtmlAnchors(unittest.TestCase):
    def test_stamp_first_attribute(self) -> None:
        out, anchors = HtmlAnchors('<p class="x" data-webrev-a="9">a\nb</p>', "N").stamp()
        self.assertEqual(
            out,
            CSP_META
            + '<p data-webrev-a="0" class="x" data-webrev-a="9">a\nb</p><!--webrev-N-e0-->',
        )
        self.assertEqual(anchors, [Anchor(1, 1, 2, 1)])

    def test_ranges(self) -> None:
        cases = [
            ("<div>\n<p>a</p>\n</div>", [Anchor(1, 1, 3, 2), Anchor(2, 2, 2, 2)]),
            ('<div\n class="x">\n</div>', [Anchor(1, 2, 3, 1)]),
            ("<div>\n<br>\n<div/>\n</div>", [Anchor(1, 1, 4, 3), Anchor(2, 2), Anchor(3, 3)]),
            ("<ul>\n<li>a\n<li>b\n</ul>", [Anchor(1, 1, 4, 3), Anchor(2, 2), Anchor(3, 3)]),
            (
                "<div>\n<table><tr><td>\n</div>\nx</td></tr></table>\n</div>",
                [Anchor(1, 1, 3, 4), Anchor(2, 2), Anchor(2, 2), Anchor(2, 2)],
            ),
            ("</p>\n<p>x</p>", [Anchor(2, 2, 2, 1)]),
            ("<p>a</p\n>\n<p>b</p>", [Anchor(1, 1, 2, 1), Anchor(3, 3, 3, 2)]),
            (
                "<div>\n<p>a&#8212and</p>\n<p>b &# c</p>\n</div>",
                [Anchor(1, 1, 4, 3), Anchor(2, 2, 2, 2), Anchor(3, 3, 3, 3)],
            ),
            (
                "<div>\n<p>a <![ b</p>\n<p><![alt](x)</p>\n</div>",
                [Anchor(1, 1, 4, 3), Anchor(2, 2), Anchor(3, 3)],
            ),
        ]
        for src, want in cases:
            self.assertEqual(HtmlAnchors(src, "N").stamp()[1], want, src)

    def test_leave_template_unstamped(self) -> None:
        div, after = Anchor(1, 1, 5, 2), Anchor(4, 4, 4, 2)
        for inner in (
            "<p>x</p>",
            "<li>x",
            "</div></p>",
            "<template><p>x</template></div><p>y</p>",
        ):
            src = f"<div>\n<template>{inner}</template>\n\n<p>a</p>\n</div>"
            out, anchors = HtmlAnchors(src, "N").stamp()
            self.assertEqual(anchors, [div, after], src)
            self.assertIn(f"<template>{inner}</template>", out)

    def test_marker_follows_end_tag(self) -> None:
        for src, want in (
            ("<p>a</p>b", '<p data-webrev-a="0">a</p><!--webrev-N-e0-->b'),
            ("<p>a</p >b", '<p data-webrev-a="0">a</p ><!--webrev-N-e0-->b'),
            ("<p>a<div/></div>", '<p data-webrev-a="0">a<div data-webrev-a="1"/></div>'),
        ):
            self.assertEqual(HtmlAnchors(src, "N").stamp()[0], CSP_META + want, src)

    def test_leave_raw_text_unstamped(self) -> None:
        src = (
            "<script>if (a<b) x='<p>'</script><style>p>a{}</style><xmp><b>x</b></xmp>"
            "<textarea><i>t</i></textarea><title><u>u</u></title><iframe><b>f</b></iframe>"
            "<noembed><b>e</b></noembed><noframes><b>n</b></noframes>"
        )
        out, anchors = HtmlAnchors(src, "N").stamp()
        self.assertEqual(len(anchors), 8)
        for inner in (
            "x='<p>'",
            "<b>x</b>",
            "<i>t</i>",
            "<u>u</u>",
            "<b>f</b>",
            "<b>e</b>",
            "<b>n</b>",
        ):
            self.assertIn(inner, out)

    def test_neutralize(self) -> None:
        cases = [
            ('<link rel="preconnect" rel="stylesheet" href="x">', True),
            ('<link rel="Preload stylesheet" href="x">', True),
            ("<link rel=dns-prefetch href=x>", True),
            ('<link rel="stylesheet" href="x">', False),
            ('<meta http-equiv="Refresh" content="0;url=x">', True),
            ('<meta http-equiv="content-type" content="text/html">', False),
            ('<base href="x">', True),
            ('<model src="x">', True),
            ('<MODEL environmentmap="x">', True),
        ]
        for tag, removed in cases:
            out, anchors = HtmlAnchors(tag + "\n<p>x</p>", "N").stamp()
            self.assertEqual(
                f"<{tag[1:].split()[0]}" not in out.removeprefix(CSP_META), removed, tag
            )
            self.assertEqual(len(anchors), 1 if removed else 2, tag)
        out, anchors = HtmlAnchors("<link\nrel=preload href=x>\n<p>x</p>", "N").stamp()
        self.assertEqual(out, CSP_META + '\n\n<p data-webrev-a="0">x</p><!--webrev-N-e0-->')
        self.assertEqual(anchors, [Anchor(3, 3, 3, 1)])

    def test_neutralize_where_htmlparser_reads_text(self) -> None:
        # browser reads these as live tags while HTMLParser reads them as text, comment or raw text
        cases = [
            "<p>a</p><![CDATA[ > <link rel=preconnect href=https://x/> ]]>",
            "<svg><style><p><link rel=preconnect href=https://x/></style></svg>",
            '<svg><title><link rel="preconnect" href="https://x/"></title></svg>',
            "<script><!-- <script> </script> <!-- </script>\n<LINK REL=preconnect href=https://x/>\n<!-- -->",
            '<svg><style><p><meta http-equiv=refresh content="0; url=https://x/"></style></svg>',
            "<textarea><base href=https://x/></textarea>",
            '<p title="<link rel=preconnect href=https://x/>">a</p>',
            "<li<base>nk rel=preconnect href=https://x/>",
            "<link <base>rel=preconnect href=https://x/>",
            "<li<ba<base>se>nk rel=preconnect href=https://x/>",
            '<me<base>ta http-equiv=refresh content="0;url=https://x/">',
            "<ba<base>se href=https://x/>",
            "<li<link rel=dns-prefetch href=y>nk rel=preconnect href=https://x/>",
        ]
        for src in cases:
            out = HtmlAnchors(src, "N").stamp()[0]
            self.assertNotIn("https://x/", out, src)
            self.assertEqual(out.count("\n"), src.count("\n") + CSP_META.count("\n"), src)

    def test_refuse_deep_splices(self) -> None:
        # each pass exposes one new base, so an unbounded rescan is quadratic in the nesting depth
        self.assertEqual(
            HtmlAnchors("<ba" * 3 + "<base>" + "se>" * 3, "N").stamp()[0], CSP_META
        )
        for depth in (4, 100000):
            with self.assertRaisesRegex(ValueError, "too deep"):
                HtmlAnchors("<ba" * depth + "<base>" + "se>" * depth, "N")

    def test_scan_budget(self) -> None:
        # each unclosed opening scans to the end of the page, so many of them made one pass quadratic
        with self.assertRaisesRegex(ValueError, "too many unclosed tag openings"):
            HtmlAnchors("<link " * 50000, "N")
        _, anchors = HtmlAnchors(
            '<link rel="stylesheet" href="x">\n' * 20000 + "<p>x</p>", "N"
        ).stamp()
        self.assertEqual(len(anchors), 20001)

    def test_refuse_hint_exposed_by_stamping(self) -> None:
        # anchor's quote closes title where HTMLParser saw a <b> inside it, so rel=preconnect goes live
        src = '<svg><style><p><link title="</style><b rel=preconnect href=https://x/>" rel=stylesheet>'
        with self.assertRaisesRegex(ValueError, "would load past"):
            HtmlAnchors(src, "N").stamp()

    def test_tag_attrs(self) -> None:
        cases = [
            (" rel=preconnect href=x>", 23, [("rel", "preconnect"), ("href", "x")]),
            (" REL=\"a>b\" href='c d'>", 22, [("rel", "a>b"), ("href", "c d")]),
            (' rel = "dns-prefetch" / >', 25, [("rel", "dns-prefetch")]),
            (' rel="x"href=y>', 15, [("rel", "x"), ("href", "y")]),
            (' a"b=c rel=&#112;reconnect>', 27, [('a"b', "c"), ("rel", "preconnect")]),
            (" =x rel>", 8, [("=x", ""), ("rel", "")]),
            (" rel=>", 6, [("rel", "")]),
            (' rel="x', None, []),
            (" rel=x", None, [("rel", "x")]),
        ]
        for src, end, attrs in cases:
            self.assertEqual(HtmlAnchors.tag_attrs(src, 0), (end, attrs), src)

    def test_csp_position(self) -> None:
        cases = [
            ("<!doctype html><p>", "<!doctype html>" + CSP_META + '<p data-webrev-a="0">'),
            (
                "<!-- c -->\n<!DOCTYPE html>\n<p>",
                "<!-- c -->\n<!DOCTYPE html>" + CSP_META + '\n<p data-webrev-a="0">',
            ),
            ("<p>", CSP_META + '<p data-webrev-a="0">'),
            ("\ufeff<p>", CSP_META + '<p data-webrev-a="0">'),
            ("<p><!doctype html>", CSP_META + '<p data-webrev-a="0"><!doctype html>'),
            (
                "intro\n<!doctype html>\n<p>",
                CSP_META + 'intro\n<!doctype html>\n<p data-webrev-a="0">',
            ),
            (
                '<base href="http://x/">\n<!doctype html>\n<p>',
                "\n<!doctype html>" + CSP_META + '\n<p data-webrev-a="0">',
            ),
            (
                "\ufeff \n<!-- a --><!-- b -->\n<!doctype html><p>",
                " \n<!-- a --><!-- b -->\n<!doctype html>"
                + CSP_META
                + '<p data-webrev-a="0">',
            ),
            (
                "<!-- first -->intro<!-- second --><!doctype html><p>",
                CSP_META
                + '<!-- first -->intro<!-- second --><!doctype html><p data-webrev-a="0">',
            ),
            (
                "<!-- a --!>x<!-- b --><!doctype html><p>",
                CSP_META + '<!-- a --!>x<!-- b --><!doctype html><p data-webrev-a="0">',
            ),
            (
                "<!--><!---><!-- c --!><!doctype html><p>",
                "<!--><!---><!-- c --!><!doctype html>" + CSP_META + '<p data-webrev-a="0">',
            ),
        ]
        for src, want in cases:
            self.assertEqual(HtmlAnchors(src, "N").stamp()[0], want, src)

    def test_empties_frames_holding_a_document(self) -> None:
        # regression: preconnect hint escaped in srcdoc opened connection from preview
        stamped = '<iframe data-webrev-a="0"'
        cases = [
            (
                '<iframe srcdoc="&lt;link rel=preconnect href=https://x/&gt;"></iframe>',
                f"{stamped}></iframe>",
            ),
            (
                "<IFRAME src=https://x/ SRCDOC='&lt;p&gt;a&lt;/p&gt;'></iframe>",
                f"{stamped}></iframe>",
            ),
            ("<iframe\n srcdoc='a\nb'\n>\n</iframe>", f"{stamped}\n\n\n>\n</iframe>"),
            (
                '<iframe srcdoc="a"><b>fallback</b></iframe>',
                f"{stamped}><b>fallback</b></iframe>",
            ),
            ('<iframe src="https://x/"></iframe>', f'{stamped} src="https://x/"></iframe>'),
        ]
        for src, want in cases:
            out, anchors = HtmlAnchors(src + "\n<p>x</p>", "N").stamp()
            self.assertEqual(
                out,
                CSP_META
                + want
                + '<!--webrev-N-e0-->\n<p data-webrev-a="1">x</p><!--webrev-N-e1-->',
                src,
            )
            self.assertEqual(anchors[1].ls, src.count("\n") + 2, src)
        out = HtmlAnchors("<ifr<base>ame srcdoc=https://x/></iframe>", "N").stamp()[0]
        self.assertNotIn("https://x/", out)

    def test_refuse_removal_that_drops_other_tags(self) -> None:
        # regression: removing such tag took closer after it, and rest of page with that
        cases = [
            """<script>var h = '<iframe srcdoc="' + esc(d) + '"'; h += '></iframe>';</script>""",
            """<script>var h = '<link rel="preload" href="' + u + '"'; h += '>';</script>""",
            """<script>var h = '<model src="' + u + '"'; h += '></model>';</script>""",
            "<script>if (a<model && b) f();</script>",
            "<script>if (a<base && b) f();</script>",
            "<script>const example = '<base href=x';</script>",
            "<!-- <base -->",
            "<!-- see <base href=x -->",
            "<!-- <base --!><p>after</p>",
            "<style>/* a <model b */ p { color: red }</style>",
            """<textarea><base href="x</textarea><p title=">">after</p>""",
            """<title><base href="x</title><p title=">">after</p>""",
            "<svg><![CDATA[ <base ]]></svg><p>after</p>",
            "<svg><script><![CDATA[ if (a<base && b) f(); ]]></script></svg>",
            "<svg><style><![CDATA[ /* a <model b */ ]]></style></svg>",
            """<script><!-- var s="<script>"; if (a<base && b) f(); --></script>""",
            "<svg><style><!-- a <base --!></style></svg>",
            "<script>const e = '</scr<base>ipt><p>example</p><xmp>'; if (a<base && b) f();</script><p>actual</p></xmp>",
        ]
        for src in cases:
            with self.assertRaisesRegex(ValueError, "review it without --render", msg=src):
                HtmlAnchors("<p>a</p>\n" + src + "\n<p>b</p>\n<p>c</p>", "N").stamp()

        for src in (
            "<!doctype html><body>before<!-- <base -->after",
            "a<!-- <base -->b<!-- c -->d",
        ):
            with self.assertRaisesRegex(ValueError, "review it without --render", msg=src):
                HtmlAnchors(src, "N").stamp()

    def test_page_tags_comment_ends(self) -> None:
        for src, want in (
            ("<!-- a -->", {(7, "-->")}),
            ("<!-- a --", set()),
            ("<!-- a --!", set()),
            ("<!-- a", set()),
            ("<!-- a --><!-- b", {(7, "-->")}),
            ("<!doctype html>", set()),
        ):
            self.assertEqual(webrev.PageTags(src).tags, want, src)

    def test_removal_that_keeps_other_tags(self) -> None:
        cases = [
            """<script>var h = '<base href="' + u; h += '">';</script>""",
            "<script>if (a<base && b) f(x => x);</script>",
            "<script>if (a<base && c<d) [x].map(x => x);</script>",
            """<script>var h = '<iframe srcdoc="x"></iframe>';</script>""",
            '<link rel="preload" href="x" />',
            '<iframe srcdoc="<p>a</p><script>b()</script>"></iframe>',
            '<base href="x"><base href="y"><link rel="preload" href="z"><b>k</b>',
            '<!-- <link rel="preload" href="x"> -->',
            '<!-- a --><base href="x"><!-- b --><!-- <base href="y"> -->',
            '<textarea><base href="x"></textarea>',
        ]
        for src in cases:
            page = f"<p>a</p>\n{src}\n<p>b</p>\n<p>c</p>"
            stamper = HtmlAnchors(page, "N")
            self.assertNotEqual(stamper.source, page, src)
            self.assertEqual([a.ls for a in stamper.stamp()[1][-2:]], [3, 4], src)


class TestRender(unittest.TestCase):
    def test_render_html_writes_stamped_payload(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.HTML").write_text("<p>x</p>\n<p>y</p>\n", encoding="utf-8")
            (Path(d) / "n.json").write_text(
                json.dumps([{"kind": "remark", "text": "hm", "lines": "2"}]), encoding="utf-8"
            )
            out = Path(d) / "page.html"
            webrev.render_html(Path(d) / "a.HTML", out, "", Path(d) / "n.json")
            page = out.read_text(encoding="utf-8")
            data = doc_data(page)
        self.assertIn("<title>a.HTML</title>", page)
        self.assertNotIn("source", data)
        self.assertTrue(
            data["stamped"].startswith(
                CSP_META + '<p data-webrev-a="0">x</p><!--webrev-' + data["nonce"] + "-e0-->"
            )
        )
        self.assertEqual(
            data["anchors"],
            [{"ls": 1, "te": 1, "ce": 1, "hi": 1}, {"ls": 2, "te": 2, "ce": 2, "hi": 2}],
        )
        self.assertEqual(
            [(n["id"], n["lines"]) for n in data["agent_notes"]], [("A1", [2, 2])]
        )

    def test_render_html_refuses_other_files(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.md").write_text("x\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "an .html or .htm file, not a.md"):
                webrev.render_html(Path(d) / "a.md", Path(d) / "out.html")
            for argv in (
                ["review", str(Path(d) / "a.md"), "--render"],
                ["render", str(Path(d) / "a.md"), str(Path(d) / "out.html"), "--render"],
            ):
                err = io.StringIO()
                with (
                    mock.patch.object(sys, "argv", ["webrev.py", *argv]),
                    mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                    mock.patch.object(webrev, "agtermctl") as m,
                    mock.patch("sys.stderr", err),
                ):
                    self.assertEqual(webrev.main(), 1, argv)
                self.assertIn("an .html or .htm file", err.getvalue())
                m.assert_not_called()
            self.assertFalse((Path(d) / "out.html").exists())

    def test_render_html_keeps_script_close_inert_in_payload(self) -> None:
        source = (
            '<script>const x = "</script><script>alert(1)</script>";</script>\n<p>safe</p>'
        )
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "attack.html"
            out = Path(d) / "page.html"
            file.write_text(source, encoding="utf-8")
            webrev.render_html(file, out)
            page = out.read_text(encoding="utf-8")
        payload = page.split('id="doc-data">', 1)[1].split("</script>", 1)[0]
        data = json.loads(payload)
        self.assertNotIn("<", payload)
        self.assertIn('const x = "</script>', data["stamped"])
        self.assertIn("alert(1)</script>", data["stamped"])

    def test_render_html_locks_preview_and_keeps_csp(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "page.html"
            out = Path(d) / "review.html"
            file.write_text("<p>safe</p>", encoding="utf-8")
            webrev.render_html(file, out)
            page = out.read_text(encoding="utf-8")
        iframe = re.search(r'<iframe\b[^>]*\sid="frame"[^>]*>', page)
        self.assertIsNotNone(iframe)
        self.assertRegex(iframe.group(), r'\ssandbox="allow-same-origin"')
        self.assertIn("default-src 'none'", doc_data(page)["stamped"])
        self.assertIn("img-src data:", doc_data(page)["stamped"])
        self.assertIn("font-src data:", doc_data(page)["stamped"])

    @unittest.skipUnless(shutil.which("chromium"), "Chromium needed for preview checks")
    def test_file_slot_scroll_and_navigation(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            file = root / "page.html"
            out = root / "review.html"
            cards = root / "cards.json"
            file.write_text(
                '<h1>Start</h1>\n<div style="height:3000px"></div>\n<h2>End</h2>',
                encoding="utf-8",
            )
            cards.write_text(
                json.dumps([
                    {
                        "kind": "question",
                        "text": "File question",
                        "lines": None,
                        "options": [{"label": "Yes"}, {"label": "No"}],
                    },
                    *[{"kind": "remark", "text": "File remark", "lines": None}] * 16,
                ]),
                encoding="utf-8",
            )
            webrev.render_html(file, out, notes=cards)
            script = """<script>
const find = (selector) => document.querySelector(selector);
const frame = find('#frame');
frame.addEventListener('load', () => {
  const slot = find('#file-slot');
  const win = frame.contentWindow;
  const assert = (ok, reason) => { if (!ok) throw Error(reason); };
  const key = (key) => document.dispatchEvent(new KeyboardEvent('keydown', {key}));
  const save = (text) => {
    find('.editor textarea').value = text;
    find('.editor [data-act="save"]').click();
  };
  try {
    find('#file-btn').click();
    assert(slot.classList.contains('tall'), 'expected tall slot');
    slot.scrollTop = 100;
    assert(slot.scrollTop > 0 && slot.firstElementChild.getBoundingClientRect().top >=
      slot.getBoundingClientRect().top, 'sticky file label');
    save('File note');
    key('End');
    key('a');
    assert(win.scrollY > 900 && slot.getBoundingClientRect().bottom <
      find('#float').getBoundingClientRect().top, 'file slot did not scroll out');
    save('End note');
    key('n');
    assert(win.scrollY === 0 && slot.classList.contains('cur'), 'jump to file note');
    key('n');
    assert(win.scrollY > 900, 'note cursor did not move to end');
    key('p');
    assert(win.scrollY === 0 && slot.classList.contains('cur'), 'reverse jump to file');
    key('End');
    find('#submit-btn').click();
    assert(win.scrollY === 0 && slot.contains(document.activeElement), 'jump to question');
    find('#file-btn').click();
    find('#view').dispatchEvent(new WheelEvent('wheel', {bubbles: true, deltaY: 2000}));
    assert(win.scrollY > 900, 'scroll with editor open');
    find('#file-btn').click();
    assert(win.scrollY === 0 && document.activeElement === find('.editor textarea'),
      'reveal current file editor');
    document.body.dataset.previewCheck = 'passed';
  } catch (error) {
    document.body.dataset.previewCheck = error.message;
  }
});
</script>"""
            self.assertEqual(browser_check(out, script), "passed")

    @unittest.skipUnless(shutil.which("chromium"), "Chromium needed for preview checks")
    def test_rendered_element_cards_expand_without_opening_editor(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            file, out, cards = (root / name for name in ("page.html", "review.html", "cards.json"))
            file.write_text("<p>First</p>\n<p>Second</p>", encoding="utf-8")
            cards.write_text(json.dumps([
                {"kind": "question", "text": "First", "lines": "1", "options": [{"label": "Yes"}]},
                {"kind": "question", "text": "Second", "lines": "2", "options": [{"label": "Yes"}]},
                {"kind": "question", "text": "File", "lines": None, "options": [{"label": "Yes"}]},
            ]), encoding="utf-8")
            webrev.render_html(file, out, notes=cards)
            script = """<script>
const find = (sel) => document.querySelector(sel);
find('#frame').addEventListener('load', () => {
  const check = (ok, reason) => { if (!ok) throw Error(reason); };
  const first = find('[data-agent="A1"] .an-text');
  const second = find('[data-agent="A2"] .an-text');
  const opts = (text) => getComputedStyle(text.parentElement.querySelector('.an-opts')).display;
  try {
    check(opts(first) === 'none' && opts(second) === 'none', 'element cards not collapsed');
    check(opts(find('#file-slot .an-text')) !== 'none', 'file card collapsed');
    first.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, button: 0}));
    first.dispatchEvent(new MouseEvent('click', {bubbles: true, detail: 1}));
    check(opts(first) !== 'none' && !find('.editor'), 'first click should only expand card');
    first.click();
    check(find('.editor'), 'expanded card did not open editor');
    second.focus();
    check(opts(first) !== 'none' && opts(second) !== 'none', 'focused card or open editor collapsed');
    find('.editor [data-act="cancel"]').click();
    check(opts(first) === 'none', 'closed editor kept card expanded');
    find('#submit-btn').click();
    check(opts(first) !== 'none' && document.activeElement.closest('[data-agent="A1"]'),
      'jump did not expand first question');
    document.body.dataset.previewCheck = 'passed';
  } catch (error) {
    document.body.dataset.previewCheck = error.message;
  }
});
</script>"""
            self.assertEqual(browser_check(out, script), "passed")

    def test_removed_hints_preserve_note_source_lines(self) -> None:
        source = '<!doctype html>\n<base\n href="https://example.test/">\n<p>target</p>\n'
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "page.html"
            notes = Path(d) / "notes.json"
            out = Path(d) / "review.html"
            file.write_text(source, encoding="utf-8")
            notes.write_text(
                json.dumps([{"kind": "remark", "text": "target", "lines": "4"}]),
                encoding="utf-8",
            )
            webrev.render_html(file, out, notes=notes)
            data = doc_data(out.read_text(encoding="utf-8"))
        self.assertEqual(data["stamped"].count("\n"), source.count("\n"))
        self.assertEqual(data["anchors"][-1]["ls"], 4)
        self.assertEqual(data["agent_notes"][0]["lines"], [4, 4])

    def test_main_render_args(self) -> None:
        with (
            mock.patch.object(sys, "argv", ["webrev.py", "review", "a.html", "--render"]),
            mock.patch.object(webrev, "review", return_value=0) as m,
        ):
            self.assertEqual(webrev.main(), 0)
        self.assertEqual(m.call_args.args, (Path("a.html"), ReviewOptions(render=True)))
        with (
            mock.patch.object(
                sys, "argv", ["webrev.py", "render", "a.html", "out.html", "--render"]
            ),
            mock.patch.object(webrev, "render_html") as m,
            mock.patch.object(webrev, "render") as legacy,
        ):
            self.assertEqual(webrev.main(), 0)
        self.assertEqual(m.call_args.args, (Path("a.html"), Path("out.html"), "", None))
        legacy.assert_not_called()
        with (
            mock.patch.object(
                sys, "argv", ["webrev.py", "review", "a.html", "--render", "--fit"]
            ),
            mock.patch("sys.stderr"),
            mock.patch.object(webrev, "review") as m,
        ):
            self.assertEqual(webrev.main(), 1)
        m.assert_not_called()
        for extra in (("--render", "--approve-plan"), ("--fit", "--approve-plan")):
            with (
                mock.patch.object(sys, "argv", ["webrev.py", "review", "a.html", *extra]),
                mock.patch("sys.stderr"),
                mock.patch.object(webrev, "review") as m,
            ):
                self.assertEqual(webrev.main(), 1, extra)
            m.assert_not_called()

    def test_review_renders_and_passes_json_result(self) -> None:
        result = '{"path": "a.html", "notes": [], "replies": [{"id": "A1", "lines": "1", "picks": [], "text": "ok"}]}'
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "a.html"
            doc.write_text("<p>x</p>\n", encoding="utf-8")
            notes = Path(d) / "n.json"
            notes.write_text(
                json.dumps([{"kind": "question", "text": "q", "lines": "1"}]), encoding="utf-8"
            )
            out, pages = io.StringIO(), []

            def open_page(*args: str) -> subprocess.CompletedProcess[str]:
                pages.append(Path(args[args.index("--html") + 1]).read_text(encoding="utf-8"))
                return done(0, json.dumps({"result": {"pageID": "P"}}))

            with (
                mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": "S"}),
                mock.patch.object(webrev, "agtermctl", side_effect=open_page),
                mock.patch.object(webrev, "wait_outcome", return_value=("submitted", result)),
                mock.patch("sys.stdout", out),
                mock.patch("sys.stderr"),
            ):
                self.assertEqual(
                    webrev.review(doc, ReviewOptions(title="T", notes=notes, render=True)), 0
                )
        self.assertEqual(out.getvalue(), result)
        self.assertEqual(
            [
                (doc_data(page)["title"], [n["id"] for n in doc_data(page)["agent_notes"]])
                for page in pages
            ],
            [("T", ["A1"])],
        )
        self.assertEqual(
            [sorted(set(doc_data(page)) & {"stamped", "source"}) for page in pages],
            [["stamped"]],
        )

    def test_render_html_inlines_assets(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.html").write_text(
                "<p>__WEBREV_TITLE__ /*__WEBREV_SHARED__*/</p>\n", encoding="utf-8"
            )
            webrev.render_html(Path(d) / "a.html", Path(d) / "out.html", "a <b>")
            page = (Path(d) / "out.html").read_text(encoding="utf-8")
        self.assertEqual(page.count(webrev.STYLESHEET.read_text(encoding="utf-8")), 1)
        self.assertEqual(page.count(webrev.SHARED.read_text(encoding="utf-8")), 1)
        self.assertIn("<title>a &lt;b&gt;</title>", page)
        self.assertIn("__WEBREV_TITLE__ /*__WEBREV_SHARED__*/", doc_data(page)["stamped"])


if __name__ == "__main__":
    unittest.main()
