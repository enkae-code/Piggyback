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
