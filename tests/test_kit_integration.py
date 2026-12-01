import contextlib
import hashlib
import importlib.util
import json
import os
import re
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

if importlib.util.find_spec("playwright") is None:
    raise unittest.SkipTest("playwright not installed; run with the measure extra")

from piggyback import kit, motion, tools  # noqa: E402
from piggyback.cli import main  # noqa: E402
from piggyback.measure import MeasureError, write_measure  # noqa: E402
from tests.test_measure_integration import FIXTURES, serve  # noqa: E402


def browser_processes(root):
    """Command lines of Chromium browser processes (no renderers or helpers) under pid root."""
    procs = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            with contextlib.suppress(OSError):
                ppid = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
                procs[int(entry.name)] = (ppid, (entry / "cmdline").read_bytes())
    seen, frontier = set(), {root}
    while frontier:
        frontier = {pid for pid, (ppid, _) in procs.items() if ppid in frontier} - seen
        seen |= frontier
    return [
        procs[pid][1]
        for pid in seen
        if pid in procs and b"chrom" in procs[pid][1].lower() and b"--type=" not in procs[pid][1]
    ]


MARKER = "kit-marker-7f3a9c"  # in both fixtures' visible text and an HTML comment
PAGE_MARK = "pb7f3a-"
PAGE_FILE = "kit-page-data.html"
SCRIPT_MARK = PAGE_MARK + "script"
DETECT_SNIPPET = "border-left: 4px + border-radius: 37px"


def script_receipt(name):
    html = (FIXTURES / name).read_text(encoding="utf-8")
    source = html.split("<script>")[1].split("</script>")[0]
    return {
        "sha256": hashlib.sha256(source.encode()).hexdigest(),
        "utf16_length": len(source.encode("utf-16-le")) // 2,
    }


def design_body(test, text):
    first, front, body = text.split("---\n", 2)
    test.assertEqual(first, "")
    test.assertNotRegex(front, r"`|~{3}")
    test.assertNotIn(PAGE_FILE, front)
    test.assertNotIn(PAGE_MARK, front)
    test.assertNotRegex(front, r"fontFamily:")
    return body


def check_markdown(test, text):
    fence = ""
    page_data = False
    contents = []
    for number, line in enumerate(text.splitlines(), 1):
        if fence and re.fullmatch(rf" {{0,3}}{fence[0]}{{{len(fence)},}}[ \t]*", line):
            fence, page_data = "", False
        elif not fence and (m := re.fullmatch(r" {0,3}(`{3,})([^`]*)| {0,3}(~{3,})(.*)", line)):
            fence = m[1] or m[3]
            page_data = bool(m[1] and m[2].strip() == "page-data")
            test.assertNotIn(PAGE_MARK, line, f"opener on line {number}")
            test.assertNotIn(PAGE_FILE, line, f"opener on line {number}")
        elif page_data:
            contents.append(line)
        else:
            test.assertNotIn(PAGE_MARK, line, f"line {number}")
            test.assertNotIn(PAGE_FILE, line, f"line {number}")
            test.assertNotIn(DETECT_SNIPPET, line, f"line {number}")
    test.assertFalse(page_data, "unclosed page-data fence")
    return "\n".join(contents)


def check_json(test, value):
    if isinstance(value, dict):
        for key, child in value.items():
            test.assertNotIn(PAGE_MARK, key)
            check_json(test, child)
    elif isinstance(value, list):
        for child in value:
            check_json(test, child)
    elif isinstance(value, str) and PAGE_MARK in value:
        test.assertNotIn(SCRIPT_MARK, value)
        test.assertTrue(value.isprintable(), repr(value))
        test.assertLessEqual(len(value), 80 if PAGE_MARK + "heading" in value else 256)


def check_kit_file(test, path):
    raw = path.read_bytes()
    test.assertNotIn(SCRIPT_MARK.encode(), raw)
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return
    text = raw.decode("utf-8")
    if path.suffix == ".md":
        return check_markdown(test, design_body(test, text) if path.name == "DESIGN.md" else text)
    elif path.suffix == ".json":
        check_json(test, json.loads(text))
    else:
        test.assertNotIn(PAGE_MARK, text)


def without_detector_page_data(data):
    """CHECK.md minus the page-data fences inside its real `## Impeccable detect` section.

    One pass over the lines: a `## ` line inside any fence is fence content, never a heading, so
    a quoted heading can't open the exemption (Sol S2-R11-04)."""
    kept, fence, section, dropping = [], None, None, False
    for line in data.splitlines(keepends=True):
        bare = line.rstrip(b"\r\n")
        if fence is None:
            opener = re.match(rb"(`{3,}|~{3,})(.*)", bare)
            if opener:
                fence = opener.group(1)
                dropping = section == b"## Impeccable detect" and opener.group(2) == b"page-data"
            elif re.match(rb"#{1,2} ", bare):
                section = bare
        elif re.fullmatch(re.escape(fence[:1]) + b"{%d,}[ \t]*" % len(fence), bare):
            fence = None
            if dropping:
                dropping = False
                continue
        if not dropping:
            kept.append(line)
    return b"".join(kept)


class DetectorPageDataScan(unittest.TestCase):
    def test_only_real_detector_section_page_data_is_exempt(self):
        canary = b"PIGGYBACK_SCRIPT_CANARY"
        real = b"## Impeccable detect\n```page-data\n" + canary + b"\n```\n## Notes\nkept\n"
        self.assertNotIn(canary, without_detector_page_data(real))
        self.assertIn(b"## Notes\nkept\n", without_detector_page_data(real))
        # A quoted heading in an ordinary fence is not the section; the canary below stays.
        quoted = (
            b"## Notes\n```text\n## Impeccable detect\n```\n```page-data\n" + canary + b"\n```\n"
        )
        self.assertIn(canary, without_detector_page_data(quoted))
        # A longer fence holds a shorter one: the inner ``` doesn't close it.
        nested = b"## Impeccable detect\n````page-data\n```\n" + canary + b"\n````\n"
        self.assertNotIn(canary, without_detector_page_data(nested))


class KitScrollIntegration(unittest.TestCase):
    def require_plug(self, env, binary):
        found = tools.find(env, binary)
        identity, reason, _ = (
            tools.tool_identity(binary if binary != "rea" else "rea", found)
            if found
            else (None, None, None)
        )
        if found is None or identity is None:
            if os.environ.get("PIGGYBACK_REQUIRE_PLUGS") == "1":
                self.fail(
                    f"required plug missing or unverified: {binary} ({env}): "
                    f"{reason or 'not installed'}"
                )
            self.skipTest(f"{binary} is missing or unverified: {reason or 'not installed'}")

    @classmethod
    def setUpClass(cls):
        cls.server = serve()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def capture(self, name):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "kit"
        write_measure(f"{self.base}/{name}", out, allow_loopback=True, scroll=True)
        samples = json.loads((out / "scroll-samples.json").read_text(encoding="utf-8"))
        fingerprint = json.loads((out / "fingerprint.json").read_text(encoding="utf-8"))
        self.assertEqual(fingerprint["screenshot"], "screenshot.png")  # no local path in the kit
        return out, samples

    def test_motion_page_gives_six_frames_and_the_known_animation(self):
        out, s = self.capture("kit-motion.html")
        self.assertEqual(s["coverage"], {"scroll": "done"})
        self.assertEqual([step["step"] for step in s["steps"]], list(range(6)))
        for i in range(6):
            self.assertTrue((out / "scroll" / f"frame-{i}.png").read_bytes().startswith(b"\x89PNG"))
        # The scroll page uses normal motion: a leaked reduced-motion emulation would drop it.
        animations = [a for a in s["steps"][0]["animations"] if a["kind"] == "animation"]
        self.assertTrue(any(a["duration"] == 1600 and a["delay"] == 200 for a in animations))

    def test_sticky_element_top_is_constant_across_steps(self):
        _, s = self.capture("kit-motion.html")
        tops = [[e["box"][1] for e in step["elements"] if e["tag"] == "nav"] for step in s["steps"]]
        seen = [t[0] for t in tops if t]
        self.assertGreaterEqual(len(seen), 2)
        self.assertEqual(len(set(seen)), 1)

    def test_the_sticky_nav_has_a_numeric_top_and_a_stuck_pin_row(self):
        out, s = self.capture("kit-motion.html")
        navs = [e for step in s["steps"] for e in step["elements"] if e["tag"] == "nav"]
        self.assertTrue(navs)
        self.assertEqual({e["top"] for e in navs}, {0.0})
        self.assertIn("stuck at top 0 px", motion.build(s))

    def test_a_fixed_element_after_forty_plain_ones_is_sampled_and_off_screen_fixed_is_not(self):
        _, s = self.capture("kit-motion.html")
        toolbar = [0.0, s["viewport"]["height"] - 40.0, 200.0, 40.0]  # bottom: 0 of a 40 px bar
        for step in s["steps"]:
            fixed = [e["box"] for e in step["elements"] if e["position"] == "fixed"]
            self.assertIn(toolbar, fixed)
            self.assertFalse(any(box[0] == -5000.0 for box in fixed))
        self.assertIn(f"held at top {toolbar[1]:g} px, 200 x 40 px", motion.build(s))

    def test_a_fixed_bar_past_the_pin_scan_bound_is_not_sampled(self):
        # Only the top of the page has a full first-40 prefix; once it scrolls away the footer
        # is one of the first 40 visible elements, which is sampled by design.
        _, s = self.capture("kit-pin-scan.html")
        top = s["steps"][0]
        self.assertEqual((top["scroll_y"], len(top["elements"])), (0, 40))
        self.assertNotIn([0.0, 0.0, 300.0, 30.0], [e["box"] for e in top["elements"]])

    def test_scroll_triggered_element_fades_in_by_900_ms(self):
        _, s = self.capture("kit-motion.html")
        steps = s["steps"]
        entry = next(i for i, step in enumerate(steps) if step["scroll_y"] > 300)

        def aside(sample):
            return next(e for e in sample["elements"] if e["tag"] == "aside")

        dense = steps[entry]["dense"]
        self.assertLess(aside(dense[0])["opacity"], 1)
        self.assertGreaterEqual(aside(dense[-1])["opacity"], 0.99)

    def test_dense_samples_record_monotonic_actual_times(self):
        _, s = self.capture("kit-motion.html")
        for step in s["steps"]:
            actual = [d["actual_ms"] for d in step["dense"]]
            self.assertEqual(actual, sorted(actual))
            for sample in step["dense"]:
                self.assertGreaterEqual(sample["actual_ms"], sample["due_ms"])

    def test_static_page_has_no_animation_and_no_transform_or_opacity_change(self):
        _, s = self.capture("kit-static.html")
        self.assertEqual(s["coverage"], {"scroll": "done"})
        for step in s["steps"]:
            self.assertEqual(step["animations"], [])
        values = {}
        for step in s["steps"]:
            for e in step["elements"]:
                values.setdefault(e["index"], set()).add((json.dumps(e["transform"]), e["opacity"]))
        self.assertTrue(values)
        self.assertTrue(all(len(v) == 1 for v in values.values()))

    def test_a_host_change_during_scroll_refuses_the_whole_kit(self):
        # 127.0.0.2 is another loopback host on the same port: the page moves there on scroll.
        try:
            other = serve(host="127.0.0.2", port=self.server.server_address[1])
        except OSError as exc:
            self.skipTest(f"cannot bind 127.0.0.2 on this host: {exc}")
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "kit"
        with self.assertRaisesRegex(MeasureError, "navigated during its capture"):
            write_measure(
                f"{self.base}/kit-redirect-on-scroll.html", out, allow_loopback=True, scroll=True
            )
        self.assertFalse((out / "scroll-samples.json").exists())
        self.assertEqual(list((out / "scroll").glob("frame-*.png")), [])

    def test_same_document_url_changes_during_scroll_do_not_refuse(self):
        out, s = self.capture("kit-replacestate-on-scroll.html")
        self.assertEqual([step["step"] for step in s["steps"]], list(range(6)))
        self.assertEqual(len(list(out.glob("scroll/frame-?.png"))), 6)

    def test_a_slow_same_host_replacement_during_scroll_refuses_and_publishes_nothing(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "kit"
        with self.assertRaisesRegex(MeasureError, "navigated during its capture"):
            write_measure(
                f"{self.base}/kit-slow-replace-on-scroll.html",
                out,
                allow_loopback=True,
                scroll=True,
            )
        self.assertFalse((out / "scroll-samples.json").exists())
        self.assertEqual(list((out / "scroll").glob("frame-*.png")), [])

    def test_a_slow_same_host_replacement_during_settle_refuses_and_publishes_nothing(self):
        # The fixture moves only on its second load (the scroll page), 500 ms in: during settle.
        # Chromium holds the capture until that document loads, so its DOMContentLoaded also refuses
        # it; this pins the outcome, and the early timeOrigin read guards engines that do not wait.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "kit"
        with self.assertRaisesRegex(MeasureError, "navigated during its capture"):
            write_measure(
                f"{self.base}/kit-slow-replace-during-settle.html",
                out,
                allow_loopback=True,
                scroll=True,
            )
        self.assertFalse((out / "scroll-samples.json").exists())
        self.assertEqual(list((out / "scroll").glob("frame-*.png")), [])

    def test_a_denied_request_during_scroll_is_recorded_as_blocked(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "kit"
        write_measure(
            f"{self.base}/kit-denied-on-scroll.html", out, allow_loopback=True, scroll=True
        )
        fingerprint = json.loads((out / "fingerprint.json").read_text(encoding="utf-8"))
        self.assertIn("http://10.0.0.1/kit-probe.png", fingerprint["blocked_requests"])

    def test_craft_marks_the_stop_where_the_aside_animates_in(self):
        self.require_plug("PIGGYBACK_CRAFT", "craft-anything-cli")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "kit"
        kit.make(f"{self.base}/kit-motion.html", out, "a landing page", allow_loopback=True)
        data = json.loads((out / "kit.json").read_text(encoding="utf-8"))
        self.assertEqual(data["stages"]["craft"]["state"], "done", data["stages"]["craft"])
        samples = json.loads((out / "scroll-samples.json").read_text(encoding="utf-8"))
        entry = next(step["step"] for step in samples["steps"] if step["scroll_y"] > 300)
        self.assertIn(entry, data["stages"]["craft"]["changed_steps"])

    def test_rea_counts_the_named_scroll_callback_in_the_script_that_carries_the_marker(self):
        self.require_plug("PIGGYBACK_REA", "rea")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "kit"
        kit.make(f"{self.base}/kit-motion.html", out, "a landing page", allow_loopback=True)
        data = json.loads((out / "kit.json").read_text(encoding="utf-8"))
        self.assertEqual(data["stages"]["rea"]["state"], "captured", data["stages"]["rea"])
        observed = json.loads((out / "rea-observation.json").read_text(encoding="utf-8"))
        self.assertFalse(observed["truncated"])
        receipt = script_receipt("kit-motion.html")
        holders = [s for s in observed["scripts"] if s["source"] == receipt]
        self.assertEqual(len(holders), 1)
        callbacks = [f for f in holders[0]["functions"] if f["name"] == "onScroll"]
        self.assertTrue(callbacks, "onScroll is not in the observed functions")
        self.assertGreater(callbacks[0]["count"], 0)

    def test_the_rea_pass_blocks_a_denied_host_and_counts_it_in_the_rea_stage(self):
        self.require_plug("PIGGYBACK_REA", "rea")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "kit"
        kit.make(
            f"{self.base}/kit-denied-on-scroll.html", out, "a landing page", allow_loopback=True
        )
        data = json.loads((out / "kit.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(data["stages"]["rea"].get("blocked", 0), 1)

    def test_the_main_browser_has_no_debugging_port_during_the_dense_pass(self):
        self.require_plug("PIGGYBACK_REA", "rea")
        # The capture runs in a worker process, so watch the real browser processes from outside.
        seen, done = [], threading.Event()

        def watch():
            while not done.is_set():
                seen.extend(browser_processes(os.getpid()))
                time.sleep(0.05)

        watcher = threading.Thread(target=watch)
        watcher.start()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "kit"
        try:
            kit.make(f"{self.base}/kit-motion.html", out, "a landing page", allow_loopback=True)
        finally:
            done.set()
            watcher.join()
        debug = [cmd for cmd in seen if b"--remote-debugging-port=" in cmd]
        self.assertTrue([cmd for cmd in seen if cmd not in debug], "the capture browser was seen")
        self.assertTrue(debug, "the REA browser was seen")
        # Only the REA browser, with its own private profile, ever has a debugging port.
        self.assertEqual([cmd for cmd in debug if b"piggyback-rea-" not in cmd], [])

    def test_samples_carry_no_page_text_html_or_urls(self):
        for name in ("kit-motion.html", "kit-static.html"):
            with self.subTest(page=name):
                out, _ = self.capture(name)
                raw = (out / "scroll-samples.json").read_text(encoding="utf-8")
                self.assertNotIn(MARKER, raw)
                self.assertNotIn("<", raw)
                self.assertNotIn("http", raw)

    def test_page_data_stays_inside_the_kit_output_boundary(self):
        self.require_plug("PIGGYBACK_REA", "rea")
        self.require_plug("PIGGYBACK_CRAFT", "craft-anything-cli")
        self.require_plug("PIGGYBACK_IMPECCABLE", "impeccable")
        name = PAGE_FILE
        url = f"{self.base}/{name}?{PAGE_MARK}url=" + "x" * 140
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kit"
            workspace = Path(tmp) / "build"
            workspace.mkdir()
            shutil.copyfile(FIXTURES / name, workspace / "index.html")
            args = ["--out", str(out), "--request", "Build the fixture", "--allow-loopback"]
            self.assertEqual(main(["kit", url, *args]), 0)
            stages = json.loads((out / "kit.json").read_text())["stages"]
            self.assertEqual(stages["rea"]["state"], "captured", stages["rea"])
            observed = json.loads((out / "rea-observation.json").read_text())
            self.assertIn(script_receipt(name), [s["source"] for s in observed["scripts"]])
            self.assertEqual(stages["craft"]["state"], "done", stages["craft"])
            self.assertEqual([p.name for p in (out / "craft").iterdir()], ["HANDOFF.md"])
            self.assertEqual(stages["impeccable"]["state"], "done", stages["impeccable"])
            args = ["--kit", str(out), "--build", url, "--workspace", str(workspace)]
            run = tools.run
            staged = []

            def observe(argv, **kwargs):
                if argv[1:3] == ["detect", "--json"]:
                    staged.append((Path(argv[-1]) / "DESIGN.md").read_bytes())
                return run(argv, **kwargs)

            with mock.patch.object(tools, "run", observe):
                self.assertEqual(main(["kit", "check", *args, "--allow-loopback"]), 0)
            self.assertEqual(len(staged), 1)
            staged_text = staged[0].decode("utf-8")
            kit_text = (out / "DESIGN.md").read_text(encoding="utf-8")
            self.assertIn("fontFamily:", staged_text)
            self.assertNotIn("fontFamily:", kit_text)
            # Staging rebuilds only the front matter; Impeccable reads the kit's body unchanged.
            body = "\n---\n"
            self.assertEqual(staged_text.split(body, 1)[1], kit_text.split(body, 1)[1])
            self.assertFalse((out / "rea").exists())
            self.assertFalse((out / "impeccable").exists())
            self.assertIn(
                "Impeccable's own findings, a separate tool from Piggyback's reference check.",
                (out / "CHECK.md").read_text(),
            )
            fingerprint = json.loads((out / "fingerprint.json").read_text())
            heading = (
                "pb7f3a-heading This owned fixture deliberately has more than eighty characters "
                "in its heading to exercise the text cap."
            )
            self.assertGreater(len(heading), 80)
            self.assertEqual(fingerprint["anchors"]["heading"]["text"], heading[:80])
            # Impeccable's own findings quote page text as Impeccable read it, script text included,
            # inside page-data fences in the kit's own CHECK.md, in its Impeccable sections only.
            # Piggyback's own text, there and in every other file, must never hold the canaries.
            kit_bytes = b""
            for path in out.rglob("*"):
                data = path.read_bytes() if path.is_file() else b""
                if path == out / "CHECK.md":
                    data = without_detector_page_data(data)
                kit_bytes += data
            self.assertNotIn(b"PIGGYBACK_SCRIPT_CANARY", kit_bytes)
            self.assertNotIn(b"PIGGYBACK_STYLE_CANARY", kit_bytes)
            self.assertNotIn(b"PIGGYBACK_NAV_SCRIPT_CANARY", kit_bytes)
            self.assertNotIn(b"PIGGYBACK_NAV_STYLE_CANARY", kit_bytes)
            blocks = {}
            for path in out.rglob("*"):
                if path.is_file():
                    with self.subTest(file=path.relative_to(out)):
                        blocks[path.name] = check_kit_file(self, path)
            for page in ("BRIEF.md", "DESIGN.md"):
                self.assertIn(url[:120], blocks[page].splitlines())
                self.assertNotIn(url[:121], blocks[page])
                self.assertIn(PAGE_MARK + "font", blocks[page])
            self.assertIn(DETECT_SNIPPET, blocks["CHECK.md"])
            recon = blocks["MOTION.md"]
            self.assertIn(".pb7f3a-panel duration: 1.375 s", recon)
            self.assertIn(script_receipt(name)["sha256"], recon)
            self.assertRegex(recon, r"capture [0-9a-f]{32}.*span \[\d+, \d+\)")


if __name__ == "__main__":
    unittest.main()
