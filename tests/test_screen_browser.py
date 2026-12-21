import copy
import importlib.util
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

if importlib.util.find_spec("playwright") is None:
    raise unittest.SkipTest("playwright not installed; run with the measure extra")

from playwright.sync_api import sync_playwright  # noqa: E402

from piggyback import fingerprint as fp  # noqa: E402
from piggyback import gap as gap_mod  # noqa: E402
from piggyback import server  # noqa: E402
from tests.offline import offline_dns  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "fingerprints"
PNG = b"\x89PNG\r\n\x1a\n" + b"stub"


@offline_dns
class ScreenSharedLinesTests(unittest.TestCase):
    def test_shared_lines_span_comparison_and_preserve_line_breaks(self):
        def measure(url, *, allow_loopback=False, screenshot=None, **_):
            Path(str(screenshot)).write_bytes(PNG)
            data = fp.load(FIXTURES / ("build.json" if allow_loopback else "ref.json"))
            return {**data, "url": url, "screenshot": str(screenshot)}

        real_gap = gap_mod.gap

        # The two pins of test_server's test_build_match_stays_in_markdown_not_screen_values,
        # in the server's own formats: a compared pin with a shared line, and one with two
        # page-data lines and nothing compared.
        def gap(ref, build):
            pins = real_gap(ref, build)
            n = max([pin.number or 0 for pin in pins] + [0])
            return pins + [
                gap_mod.Pin(
                    n + 1,
                    "motion_reach",
                    "motion count differs in whole document: fade_in, opacity, 300ms duration, "
                    "0ms delay, easing: ease, 5 → 6 elements\neasing: ease",
                    None,
                    None,
                ),
                gap_mod.Pin(
                    n + 2,
                    "reduced_motion",
                    "fix the build: more animations still running with reduced motion requested — "
                    "build: 2, reference: 0 (whole document)\n```page-data\n"
                    "animation: spin, 1000ms, infinite iterations — 2 elements at div.x\n"
                    "animation: pulse, 400ms, infinite iterations — 1 element at span.y\n```",
                    None,
                    None,
                ),
            ]

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(server, "measure", side_effect=measure),
            mock.patch.object(server.gap_mod, "gap", side_effect=gap),
        ):
            screen = server.Screen(0, tmp, tmp)
            threading.Thread(target=screen.serve_forever, daemon=True).start()
            try:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch()
                    try:
                        for width in (1440, 390):
                            with self.subTest(width=width):
                                page = browser.new_page(viewport={"width": width, "height": 1000})
                                page.goto(f"http://127.0.0.1:{screen.port}/?t={screen.token}")
                                page.fill("#ref-input", "https://example.com")
                                page.click("#ref-add")
                                page.fill("#build-input", "http://localhost:3000")
                                page.click("#measure")
                                page.wait_for_selector(".delta > p.value", timeout=20000)
                                # [left, width] of the comparison, then of its shared line.
                                delta, shared = page.locator(
                                    ".delta > p.value", has_text="easing: ease"
                                ).evaluate(
                                    """e => [e.parentElement, e].map(x => {
                                        const r = x.getBoundingClientRect();
                                        return [r.left, r.width];
                                    })"""
                                )
                                self.assertAlmostEqual(shared[0], delta[0], delta=1)
                                self.assertAlmostEqual(shared[1], delta[1], delta=1)
                                # A short line spans both only on paper; the rule above it shows it.
                                rule = page.locator(
                                    ".delta > p.value", has_text="easing: ease"
                                ).evaluate("e => getComputedStyle(e).borderTopStyle")
                                self.assertEqual(rule, "solid")
                                lines = page.locator("p.value", has_text="animation: spin")
                                self.assertRegex(
                                    lines.inner_text(), r"animation: spin[^\n]*\nanimation: pulse"
                                )
                                page.close()
                    finally:
                        browser.close()
            finally:
                screen.shutdown()
                screen.server_close()


@offline_dns
class ScreenTrackingColumnTests(unittest.TestCase):
    def test_each_sides_tracking_renders_in_its_own_column(self):
        # B33 (round 54): the C1-20 heading (Patagonia, recorded 2026-11-19) put the build's
        # -0.02em under Reference. Then the same build with only its tracking left to fix.
        ref, c120 = fp.load(FIXTURES / "ref.json"), fp.load(FIXTURES / "build.json")
        fp.anchor(ref, "heading").update(
            font_size="48px", line_height="64px", letter_spacing="normal"
        )
        fp.anchor(c120, "heading").update(
            font_size="56px", line_height="56px", letter_spacing="-1.25px"
        )
        tracking_only = copy.deepcopy(c120)
        fp.anchor(tracking_only, "heading").update(font_size="48px", line_height="64px")
        cases = {
            "C1-20": (c120, "56/56, tracking -0.02em", "48/64, tracking 0.00em"),
            "tracking only": (tracking_only, "48/64, tracking -0.03em", "48/64, tracking 0.00em"),
        }
        pages = {"ref": ref}

        def measure(url, *, allow_loopback=False, screenshot=None, **_):
            Path(str(screenshot)).write_bytes(PNG)
            data = pages["build" if allow_loopback else "ref"]
            return {**copy.deepcopy(data), "url": url, "screenshot": str(screenshot)}

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(server, "measure", side_effect=measure),
        ):
            screen = server.Screen(0, tmp, tmp)
            threading.Thread(target=screen.serve_forever, daemon=True).start()
            try:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch()
                    try:
                        for name, (build, mine, theirs) in cases.items():
                            with self.subTest(name):
                                pages.update(build=build)
                                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                                page.goto(f"http://127.0.0.1:{screen.port}/?t={screen.token}")
                                page.fill("#ref-input", "https://example.com")
                                page.click("#ref-add")
                                page.fill("#build-input", "http://localhost:3000")
                                page.click("#measure")
                                page.wait_for_selector(".delta", timeout=20000)
                                row = page.locator("li.spec", has_text="Heading at heading anchor")
                                cells = [
                                    row.locator(f".side.{side}").inner_text()
                                    for side in ("before", "after")
                                ]
                                self.assertEqual(
                                    cells,
                                    [
                                        f"Your build\nHeading at heading anchor: {mine}",
                                        f"Reference\n{theirs}",
                                    ],
                                )
                                page.close()
                    finally:
                        browser.close()
            finally:
                screen.shutdown()
                screen.server_close()


@offline_dns
class ScreenNotComparedTests(unittest.TestCase):
    def test_comparison_limits_are_not_labelled_missing_and_qualify_the_headline(self):
        # The Atlassian replay's shape (round 48, F2): a cut motion row on both captures.
        cut = fp.load(FIXTURES / "ref.json")
        cut["motion"] = [{"kind": "transition", "props": ["opacity"], "count": 4, "lossy": True}]
        no_nav = copy.deepcopy(cut)
        del no_nav["anchors"]["nav"]
        equal = fp.load(FIXTURES / "ref.json")
        # B30 (round 52): a measured heading line height re-run against `normal`.
        lines = {}
        for line in ("36px", "normal", "58px"):
            lines[line] = copy.deepcopy(equal)
            lines[line]["anchors"]["heading"]["line_height"] = line
        motion, heading = ["Motion", "Motion"], ["Heading"]
        partial = "No differences found in what could be compared"
        # name: (reference, [first build, re-run build], headline, Not found items,
        # Not compared labels, fixed on re-run)
        cases = {
            "only notices": (cut, [cut], partial, 0, motion, 0),
            "one-page item": (cut, [no_nav], partial, 1, motion, 0),
            "equal": (equal, [equal], "No differences found", 0, [], 0),
            "line height turns normal": (
                equal,
                [lines["36px"], lines["normal"]],
                partial,
                0,
                heading,
                0,
            ),
            "line height fixed": (
                equal,
                [lines["36px"], lines["58px"]],
                "No differences found",
                0,
                [],
                1,
            ),
        }
        pages = {}

        def measure(url, *, allow_loopback=False, screenshot=None, **_):
            Path(str(screenshot)).write_bytes(PNG)
            data = pages["build" if allow_loopback else "ref"]
            return {**copy.deepcopy(data), "url": url, "screenshot": str(screenshot)}

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(server, "measure", side_effect=measure),
        ):
            screen = server.Screen(0, tmp, tmp)
            threading.Thread(target=screen.serve_forever, daemon=True).start()
            try:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch()
                    try:
                        for name, case in cases.items():
                            ref, builds, headline, missing, limits, fixed = case
                            with self.subTest(name):
                                pages.update(ref=ref, build=builds[0])
                                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                                page.goto(f"http://127.0.0.1:{screen.port}/?t={screen.token}")
                                page.fill("#ref-input", "https://example.com")
                                page.click("#ref-add")
                                page.fill("#build-input", "http://localhost:3000")
                                page.click("#measure")
                                page.wait_for_selector(".comparison h2.title", timeout=20000)
                                if builds[1:]:
                                    pages.update(build=builds[1])
                                    page.click("#rerun")
                                    status = page.locator("#status", has_text="Re-measured")
                                    status.wait_for(timeout=20000)
                                self.assertEqual(page.inner_text(".comparison h2.title"), headline)
                                sheet = page.locator('ol[aria-label="Differences"]')
                                text = sheet.inner_text()
                                rows = sheet.locator(":scope > li")
                                found = rows.filter(has_text="missing on one page")
                                self.assertEqual(found.count(), 1 if missing else 0)
                                if missing:
                                    self.assertEqual(
                                        found.locator("ul > li").all_inner_texts(),
                                        ["Navigation: not found on the build — can't compare"],
                                    )
                                noted = rows.filter(has=page.locator("h3", has_text="Not compared"))
                                self.assertEqual(noted.count(), 1 if limits else 0)
                                if limits:
                                    self.assertIn("check them by hand", noted.inner_text())
                                    items = noted.locator("ul > li").all_inner_texts()
                                    self.assertEqual([i.split(":")[0] for i in items], limits)
                                    # Each notice is shown once, in the Not compared row only.
                                    self.assertTrue(all(text.count(i) == 1 for i in items))
                                self.assertEqual(
                                    text.count("weren't compared"), limits.count("Motion")
                                )
                                self.assertEqual(text.count("Fixed on re-run"), fixed)
                                page.close()
                    finally:
                        browser.close()
            finally:
                screen.shutdown()
                screen.server_close()
