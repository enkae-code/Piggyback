import base64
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

FIXTURES = Path(__file__).parent / "fixtures" / "fingerprints"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWJr9awAAAABJRU5ErkJggg=="
)


class ScreenSharedLinesTests(unittest.TestCase):
    def test_shared_lines_span_comparison_and_preserve_line_breaks(self):
        def measure(url, *, allow_loopback=False, screenshot=None, **_):
            Path(str(screenshot)).write_bytes(PNG)
            data = fp.load(FIXTURES / ("build.json" if allow_loopback else "ref.json"))
            return {**data, "url": url, "screenshot": str(screenshot)}

        real_gap = gap_mod.gap

        def gap(ref, build):
            pins = real_gap(ref, build)
            n = max([pin.number or 0 for pin in pins] + [0])
            return pins + [
                gap_mod.Pin(
                    n + 1, "motion_reach", "motion count differs\neasing: ease", None, None
                ),
                gap_mod.Pin(
                    n + 2,
                    "reduced_motion",
                    "two animation lines\nanimation: spin\nanimation: pulse",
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
                            page = browser.new_page(viewport={"width": width, "height": 1000})
                            page.goto(f"http://127.0.0.1:{screen.port}/?t={screen.token}")
                            page.fill("#ref-input", "https://example.com")
                            page.click("#ref-add")
                            page.fill("#build-input", "http://localhost:3000")
                            page.click("#measure")
                            page.wait_for_selector(".delta > .shared", timeout=20000)
                            box = page.locator(".delta > .shared").filter(has_text="easing: ease")
                            details = box.evaluate("""e => {
                                const parent = e.parentElement.getBoundingClientRect();
                                const shared = e.getBoundingClientRect();
                                return [parent.left, shared.left, parent.width, shared.width];
                            }""")
                            self.assertAlmostEqual(details[0], details[1], delta=1)
                            self.assertAlmostEqual(details[2], details[3], delta=1)
                            lines = (
                                page.locator(".shared")
                                .filter(has_text="animation: spin")
                                .inner_text()
                            )
                            self.assertIn("animation: spin\nanimation: pulse", lines)
                            page.close()
                    finally:
                        browser.close()
            finally:
                screen.shutdown()
