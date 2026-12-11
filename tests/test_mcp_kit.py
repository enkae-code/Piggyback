"""`piggyback mcp --kit`: the read-only kit mode, with measure stubbed through the Session seam.

The startup cases run the real CLI in a subprocess. The tool cases build the session in-process
with a fake measure, so no browser is needed.
"""

import copy
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from piggyback import __version__, mcp
from piggyback import fingerprint as fp
from piggyback import kit as kit_mod
from piggyback.measure import MeasureError
from tests.test_mcp import BUILD_URL, REF_URL, FakeMeasure, call, cli, exchange, load

FIXTURES = Path(__file__).parent / "fixtures" / "fingerprints"
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
BUILD = "https://93.184.216.35/"  # public: measured without loopback


def kit_session(kit, build, measure_page):
    return mcp.Session([], build, measure_page, kit=kit)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rewrite(kit, name, text):
    """Change a kit file and its kit.json digest together: a kit an agent rewrote whole."""
    (kit / name).write_text(text, encoding="utf-8")
    data = json.loads((kit / "kit.json").read_text(encoding="utf-8"))
    data["artifacts"][name] = digest(kit / name)
    (kit / "kit.json").write_text(json.dumps(data), encoding="utf-8")


def check_record(*attempts):
    previous = [
        {
            "n": n,
            "open": opened,
            "fixed": fixed,
            "uncomparable": [],
            "warnings": 0,
            "anchors": {},
        }
        for n, opened, fixed in attempts[:-1]
    ]
    n, opened, fixed = attempts[-1]
    current = {
        "n": n,
        "open": opened,
        "fixed": fixed,
        "uncomparable": [],
        "warnings": [],
        "warning_total": 0,
        "anchors": {},
        "diffs": "",
        "impeccable": "not run",
    }
    return kit_mod._check_text("0" * 64, previous, current, "", "example.com")


def with_fingerprint(kit, change):
    """The kit's frozen fingerprint with change(data) applied, its digests kept consistent."""
    data = load("ref.json")
    change(data)
    rewrite(kit, "fingerprint.json", json.dumps(data))


def write_kit(root):
    kit = Path(root) / "kit"
    kit.mkdir()
    shutil.copy(FIXTURES / "ref.json", kit / "fingerprint.json")
    texts = {
        "DESIGN.md": "---\nname: x\n---\n",
        "BRIEF.md": "# Brief\n\nHeading type: 40px\n",
        "MOTION.md": "# Motion\n\n| Name |\n|---|\n| M1 | a |\n| M2 | b |\n",
    }
    for name, text in texts.items():
        (kit / name).write_text(text, encoding="utf-8")
    artifacts = {name: digest(kit / name) for name in ("fingerprint.json", *texts)}
    kit_json = {"schema": 1, "piggyback": __version__, "artifacts": artifacts}
    (kit / "kit.json").write_text(json.dumps(kit_json), encoding="utf-8")
    return kit


class KitStartup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.kit = write_kit(self.root)

    def test_kit_and_ref_are_mutually_exclusive(self):
        done = cli("--kit", str(self.kit), "--ref", REF_URL)
        self.assertEqual(done.returncode, 2, done.stderr)

    def test_a_kit_from_another_version_refuses_to_start_without_echoing_it(self):
        message = b"kit made by another Piggyback version; make a new kit"
        for version in ("0.0.0", None, "/home/brodey/0.2"):
            with self.subTest(version=version):
                data = json.loads((self.kit / "kit.json").read_text(encoding="utf-8"))
                if version is None:
                    data.pop("piggyback", None)
                else:
                    data["piggyback"] = version
                (self.kit / "kit.json").write_text(json.dumps(data), encoding="utf-8")
                done = cli("--kit", str(self.kit))
                self.assertEqual(done.returncode, 1)
                self.assertIn(message, done.stderr)
                self.assertNotIn(b"/home/brodey/0.2", done.stderr)
                self.assertEqual(done.stdout, b"")

    def test_a_clean_kit_serves_and_lists_get_kit(self):
        done = cli("--kit", str(self.kit), "--build", BUILD_URL, stdin=json.dumps(LIST).encode())
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(b'"name": "get_kit"', done.stdout)

    def test_a_changed_frozen_file_refuses_to_start(self):
        (self.kit / "DESIGN.md").write_text("tampered\n", encoding="utf-8")
        done = cli("--kit", str(self.kit))
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"DESIGN.md changed since the kit was made", done.stderr)
        self.assertEqual(done.stdout, b"")

    def test_a_missing_brief_refuses_to_start_without_a_path_in_the_message(self):
        (self.kit / "BRIEF.md").unlink()
        done = cli("--kit", str(self.kit))
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"BRIEF.md is missing or unreadable", done.stderr)
        self.assertNotIn(str(self.root).encode(), done.stderr)

    def test_a_kit_without_kit_json_refuses_to_start(self):
        (self.kit / "kit.json").unlink()
        done = cli("--kit", str(self.kit))
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"kit.json is missing or unreadable", done.stderr)

    def test_a_build_that_is_not_allowed_refuses_to_start(self):
        done = cli("--kit", str(self.kit), "--build", "http://10.0.0.1/")
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"mcp failed", done.stderr)

    @unittest.skipUnless(os.name == "posix", "POSIX only: symbolic links")
    def test_a_symlinked_kit_dir_refuses_to_start(self):
        link = self.root / "link"
        os.symlink(self.kit, link)
        done = cli("--kit", str(link))
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"the kit must be a real folder, not a link", done.stderr)

    def test_an_out_of_range_viewport_refuses_to_start(self):
        with_fingerprint(self.kit, lambda d: d["capture"]["viewport"].update(width=10**6))
        done = cli("--kit", str(self.kit))
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"the reference viewport is out of range", done.stderr)
        self.assertEqual(done.stdout, b"")

    def test_a_reference_without_a_viewport_refuses_to_start(self):
        with_fingerprint(self.kit, lambda d: d["capture"].pop("viewport"))
        done = cli("--kit", str(self.kit))
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"the reference has no viewport size", done.stderr)

    def test_a_brief_that_is_not_utf8_refuses_to_start(self):
        (self.kit / "BRIEF.md").write_bytes(b"# Brief\n\n\xff\xfe\n")
        data = json.loads((self.kit / "kit.json").read_text(encoding="utf-8"))
        data["artifacts"]["BRIEF.md"] = digest(self.kit / "BRIEF.md")
        (self.kit / "kit.json").write_text(json.dumps(data), encoding="utf-8")
        done = cli("--kit", str(self.kit))
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"BRIEF.md is not UTF-8", done.stderr)

    def test_a_design_md_that_is_not_utf8_refuses_to_start(self):
        (self.kit / "DESIGN.md").write_bytes(b"---\nname: \xff\n---\n")
        data = json.loads((self.kit / "kit.json").read_text(encoding="utf-8"))
        data["artifacts"]["DESIGN.md"] = digest(self.kit / "DESIGN.md")
        (self.kit / "kit.json").write_text(json.dumps(data), encoding="utf-8")
        done = cli("--kit", str(self.kit))
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"DESIGN.md is not UTF-8", done.stderr)
        self.assertEqual(done.stdout, b"")


def snapshot(kit):
    return {name: (kit / name).read_bytes() for name in (*kit_mod.FROZEN, "kit.json")}


class SingleRead(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.kit = write_kit(self.root)

    def test_startup_and_get_kit_use_only_the_first_verified_snapshot(self):
        later = self.root / "later"
        later.mkdir()
        other = write_kit(later)
        rewrite(other, "BRIEF.md", "# Brief\n\nHeading type: 99px\n")
        first, second = snapshot(self.kit), snapshot(other)
        reads = []

        def sequenced(_folder, name, _cap):  # the first verified pass gets the first snapshot
            reads.append(name)
            return (first if len(reads) <= len(first) else second)[name]

        with mock.patch("piggyback.kit._read", side_effect=sequenced):
            session = kit_session(self.kit, BUILD_URL, None)
            self.assertEqual(len(reads), len(first))  # one read per frozen file at startup
            reply = exchange(session, call("get_kit"))[0]
        self.assertTrue(reply["result"]["isError"])
        self.assertIn(
            "kit.json changed since the session started", reply["result"]["content"][0]["text"]
        )
        self.assertNotIn("99px", json.dumps(reply))


class KitMode(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.kit = write_kit(self.root)
        self.fake = FakeMeasure(load("ref.json"), load("build.json"))
        self.session = kit_session(self.kit, BUILD_URL, self.fake)

    def replies(self, *lines):
        return exchange(self.session, *lines)

    def text(self, reply):
        return reply["result"]["content"][0]["text"]

    def test_tools_list_adds_get_kit_only_in_kit_mode(self):
        names = {t["name"] for t in self.replies(LIST)[0]["result"]["tools"]}
        self.assertEqual(names, {"get_brief", "check", "get_design_md", "list_starters", "get_kit"})
        plain = exchange(mcp.Session([], None), LIST)[0]["result"]["tools"]
        self.assertNotIn("get_kit", {t["name"] for t in plain})

    def test_get_brief_is_the_frozen_brief_and_refresh_is_refused(self):
        reply, refused = self.replies(call("get_brief"), call("get_brief", {"refresh": True}, 2))
        self.assertTrue(self.text(reply).startswith(mcp.FRAMING))
        self.assertIn("Heading type: 40px", self.text(reply))
        self.assertTrue(refused["result"]["isError"])
        self.assertIn("frozen in kit mode", self.text(refused))

    def test_get_design_md_is_the_kit_design_md(self):
        reply = self.replies(call("get_design_md"))[0]
        self.assertIn("name: x", self.text(reply))

    def test_every_call_rechecks_the_frozen_digests_before_measuring(self):
        (self.kit / "BRIEF.md").write_text("changed\n", encoding="utf-8")
        brief, check = self.replies(call("get_brief"), call("check", rid=2))
        for reply in (brief, check):
            self.assertTrue(reply["result"]["isError"])
            self.assertIn("BRIEF.md changed since the kit was made", self.text(reply))
        self.assertEqual(self.fake.calls, [])

    def test_a_change_after_a_good_call_is_refused_by_the_next_call(self):
        self.assertFalse(self.replies(call("get_brief"))[0]["result"]["isError"])
        (self.kit / "BRIEF.md").write_text("changed\n", encoding="utf-8")
        reply = self.replies(call("get_brief", rid=2))[0]
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("BRIEF.md changed since the kit was made", self.text(reply))

    def test_a_manifest_rewritten_during_the_session_is_refused(self):
        self.assertFalse(self.replies(call("check"))[0]["result"]["isError"])
        with_fingerprint(self.kit, lambda d: d.update(note="rewritten"))
        brief, check, kit_info = self.replies(
            call("get_brief", rid=2), call("check", rid=3), call("get_kit", rid=4)
        )
        for reply in (brief, check, kit_info):
            self.assertTrue(reply["result"]["isError"])
            self.assertIn("kit.json changed since the session started", self.text(reply))
        self.assertEqual(len(self.fake.calls), 1)

    def test_check_without_a_build_is_refused(self):
        session = kit_session(self.kit, None, self.fake)
        reply = exchange(session, call("check"))[0]
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("no build configured", self.text(reply))

    def test_check_measures_the_build_at_the_kit_viewport_and_loopback_only_when_local(self):
        seen = []

        def measure(url, *, allow_loopback=False, viewport=None, **_):
            seen.append((url, allow_loopback, viewport))
            data = copy.deepcopy(load("build.json"))
            data["capture"] = {
                "viewport": {"width": viewport[0], "height": viewport[1]},
                "effective_viewport": {
                    "window": list(viewport),
                    "layout_width": viewport[0],
                    "dpr": 1,
                },
            }
            return data

        exchange(kit_session(self.kit, BUILD, measure), call("check"))
        exchange(kit_session(self.kit, BUILD_URL, measure), call("check"))
        self.assertEqual(
            seen,
            [(BUILD, False, (1440, 900)), (BUILD_URL, True, (1440, 900))],
        )

    def test_check_refuses_a_wrong_window_width_without_using_an_attempt(self):
        builds = iter((1280, 1440))

        def measure(url, *, viewport=None, **_):
            window = next(builds)
            data = copy.deepcopy(load("build.json"))
            data["capture"] = {
                "viewport": {"width": viewport[0], "height": viewport[1]},
                "effective_viewport": {
                    "window": [window, viewport[1]],
                    "layout_width": window,
                    "dpr": 1,
                },
            }
            return data

        session = kit_session(self.kit, BUILD_URL, measure)
        session.differing = {"prior"}
        session.anchor_digests = {"prior": "digest"}
        refused = exchange(session, call("check"))[0]
        self.assertTrue(refused["result"]["isError"])
        self.assertIn("window width of 1280 px", self.text(refused))
        self.assertIn("Nothing was saved.", self.text(refused))
        self.assertEqual(session.kit_attempts, 0)
        self.assertEqual(session.differing, {"prior"})
        self.assertEqual(session.anchor_digests, {"prior": "digest"})
        accepted = exchange(session, call("check", rid=2))[0]
        self.assertEqual(session.kit_attempts, 1)
        self.assertIn("Attempt 1", self.text(accepted))

    def test_check_accepts_layout_width_below_the_requested_window(self):
        def measure(url, *, viewport=None, **_):
            data = copy.deepcopy(load("build.json"))
            data["capture"] = {
                "viewport": {"width": viewport[0], "height": viewport[1]},
                "effective_viewport": {
                    "window": list(viewport),
                    "layout_width": viewport[0] - 15,
                    "dpr": 1,
                },
            }
            return data

        session = kit_session(self.kit, BUILD_URL, measure)
        reply = exchange(session, call("check"))[0]
        self.assertFalse(reply["result"]["isError"])
        self.assertIn("Attempt 1", self.text(reply))
        self.assertEqual(session.kit_attempts, 1)

    def test_check_refuses_an_out_of_range_viewport_without_measuring(self):
        with_fingerprint(self.kit, lambda d: d["capture"]["viewport"].update(height=10**6))
        # Startup refuses this kit; check must refuse it again on its own, without measuring.
        with mock.patch("piggyback.kit.readiness"):
            session = kit_session(self.kit, BUILD_URL, self.fake)
        reply = exchange(session, call("check"))[0]
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("the reference viewport is out of range", self.text(reply))
        self.assertEqual(self.fake.calls, [])

    def test_the_fourth_check_is_refused_without_measuring(self):
        replies = self.replies(*(call("check", rid=n) for n in range(1, 5)))
        self.assertFalse(any(r["result"]["isError"] for r in replies[:3]))
        self.assertTrue(replies[3]["result"]["isError"])
        self.assertIn(
            "correction cap reached (3 attempts): restart with a new build", self.text(replies[3])
        )
        self.assertEqual(len(self.fake.calls), 3)

    def test_check_lists_open_fixed_and_uncomparable_and_writes_no_check_md(self):
        before = sorted(p.name for p in self.kit.iterdir())
        first = self.text(self.replies(call("check"))[0])
        self.assertIn("Attempt 1", first)
        self.assertIn("Fixed: none", first)
        self.assertIn("Next: fix the open differences", first)
        self.assertNotIn("Still open: none", first)
        self.assertEqual(sorted(p.name for p in self.kit.iterdir()), before)

    def test_check_marks_a_fix_on_the_next_check(self):
        self.replies(call("check"))
        self.fake.build = copy.deepcopy(self.fake.ref)
        second = self.text(self.replies(call("check", rid=2))[0])
        self.assertIn("Still open: none", second)
        self.assertNotIn("Fixed: none", second)

    def test_check_keeps_moved_anchor_uncomparable_but_fixes_unchanged_text(self):
        for moved in (True, False):
            with self.subTest(moved=moved):
                first_build = copy.deepcopy(self.fake.ref)
                fp.anchor(first_build, "body")["font_size"] = "12px"
                second_build = copy.deepcopy(self.fake.ref)
                if moved:
                    fp.anchor(second_build, "body")["text"] = "A different paragraph entirely"
                builds = iter((first_build, second_build))
                session = kit_session(
                    self.kit, BUILD_URL, lambda *_, builds=builds, **__: next(builds)
                )

                first = self.text(exchange(session, call("check"))[0])
                self.assertIn("Body text", first)
                self.assertIn("body_type", first)
                second = self.text(exchange(session, call("check", rid=2))[0])
                if moved:
                    self.assertNotIn("Fixed: body_type", second)
                    self.assertNotIn("Stop: no actionable gaps remain.", second)
                    self.assertIn("- Body text: can't compare this round.", second)
                else:
                    self.assertIn("Fixed: body_type", second)

    def test_check_newly_unique_formerly_repeated_anchor_is_baseline(self):
        builds = [copy.deepcopy(self.fake.ref) for _ in range(3)]
        builds[0]["anchors"]["heading"]["font_size"] = "12px"
        builds[0]["anchors"]["heading"]["repeated"] = True
        outputs = iter(builds)
        session = kit_session(self.kit, BUILD_URL, lambda *_, **__: next(outputs))

        first = self.text(exchange(session, call("check"))[0])
        second = self.text(exchange(session, call("check", rid=2))[0])
        third = self.text(exchange(session, call("check", rid=3))[0])

        self.assertIn("heading_type", first)
        self.assertIn("Uncomparable: heading_type", second)
        self.assertNotIn("Fixed: heading_type", second)
        self.assertNotIn("Stop: no actionable gaps remain.", second)
        self.assertIn("Fixed: heading_type", third)

    def test_get_kit_reports_readiness_names_and_summaries_without_paths(self):
        (self.kit / "screenshot.png").write_bytes(b"\x89PNG")
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn("Kit ready", text)
        self.assertIn("screenshot.png", text)
        self.assertIn("BRIEF.md", text)
        self.assertNotIn("scroll/frame-0.png", text)
        self.assertIn("MOTION.md: 2 rows", text)
        self.assertIn("BRIEF.md: 3 lines", text)
        self.assertNotIn("Heading type", text)
        self.assertNotIn(str(self.root), text)

    def test_get_kit_renders_structured_fields_only(self):
        rewrite(self.kit, "BRIEF.md", "# Brief\n\nSee /home/brodey/notes.md\n")
        brief = (self.kit / "BRIEF.md").read_bytes()
        session = kit_session(self.kit, BUILD_URL, self.fake)
        text = self.text(exchange(session, call("get_kit"))[0])
        self.assertTrue(text.startswith(mcp.FRAMING + "\n\n"))
        body = text[len(mcp.FRAMING) + 2 :]
        self.assertEqual(
            body.splitlines(),
            [
                "Kit ready: fingerprint.json, DESIGN.md, BRIEF.md and MOTION.md match kit.json.",
                f"Piggyback {__version__}, kit schema 1.",
                "Other files present: none.",
                f"BRIEF.md: 3 lines, {len(brief)} bytes.",
                "MOTION.md: 2 rows.",
                "Latest CHECK.md: none yet.",
            ],
        )

    def test_get_kit_shows_a_schema_that_is_not_an_int_as_unknown(self):
        data = json.loads((self.kit / "kit.json").read_text(encoding="utf-8"))
        data["schema"] = "/home/brodey/x"
        (self.kit / "kit.json").write_text(json.dumps(data), encoding="utf-8")
        session = kit_session(self.kit, BUILD_URL, self.fake)
        text = self.text(exchange(session, call("get_kit"))[0])
        self.assertIn(f"Piggyback {__version__}, kit schema unknown.", text)

    def test_a_measure_failure_is_one_fixed_sentence_whatever_its_text(self):
        def boom(url, **_):
            raise MeasureError(f"browser failed in {self.root}/tmp/run")

        reply = exchange(kit_session(self.kit, BUILD_URL, boom), call("check"))[0]
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(self.text(reply), f"{mcp.FRAMING}\n\nthe build could not be measured")

    def test_each_measure_kind_has_its_own_fixed_sentence(self):
        sentences = {
            "timeout": "the build measurement timed out",
            "address": "the build address is not allowed",
            "data": "the build produced too much measurement data",
            "load": "the build page could not be loaded",
        }

        def failing(kind):
            def fail(url, **_):
                raise MeasureError(f"raw text in {self.root}", kind=kind)

            return fail

        for kind, sentence in sentences.items():
            with self.subTest(kind=kind):
                reply = exchange(kit_session(self.kit, BUILD_URL, failing(kind)), call("check"))[0]
                self.assertEqual(self.text(reply), f"{mcp.FRAMING}\n\n{sentence}")

    def test_get_kit_claims_only_the_four_frozen_files_and_names_the_rest_as_present(self):
        (self.kit / "screenshot.png").write_bytes(b"\x89PNG")
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn(
            "Kit ready: fingerprint.json, DESIGN.md, BRIEF.md and MOTION.md match kit.json.", text
        )
        self.assertIn("Other files present: screenshot.png", text)

    def test_a_tampered_unfrozen_artifact_digest_is_not_claimed_as_frozen(self):
        (self.kit / "screenshot.png").write_bytes(b"\x89PNG")
        data = json.loads((self.kit / "kit.json").read_text(encoding="utf-8"))
        data["artifacts"]["screenshot.png"] = "0" * 64
        (self.kit / "kit.json").write_text(json.dumps(data), encoding="utf-8")
        # Startup sees the tampered manifest: the pin is taken from it, as a fresh session would.
        session = kit_session(self.kit, BUILD_URL, self.fake)
        text = self.text(exchange(session, call("get_kit"))[0])
        self.assertIn("Kit ready", text)
        self.assertNotIn("every frozen file", text)

    def test_get_kit_summaries_are_capped(self):
        rewrite(self.kit, "BRIEF.md", "\n".join("x" * 500 for _ in range(300)))
        session = kit_session(self.kit, BUILD_URL, self.fake)
        text = self.text(exchange(session, call("get_kit"))[0])
        self.assertLess(len(text), 2000)

    def test_a_long_valid_looking_version_is_refused(self):
        data = json.loads((self.kit / "kit.json").read_text(encoding="utf-8"))
        data["piggyback"] = "1.2.3-" + "a" * 8192
        (self.kit / "kit.json").write_text(json.dumps(data), encoding="utf-8")
        done = cli("--kit", str(self.kit))
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"kit made by another Piggyback version; make a new kit", done.stderr)
        self.assertNotIn(b"a" * 7, done.stderr)
        self.assertLess(len(done.stderr), 2000)

    def test_a_huge_integer_schema_is_shown_as_unknown(self):
        data = json.loads((self.kit / "kit.json").read_text(encoding="utf-8"))
        data["schema"] = int("9" * 3000)
        (self.kit / "kit.json").write_text(json.dumps(data), encoding="utf-8")
        session = kit_session(self.kit, BUILD_URL, self.fake)
        text = self.text(exchange(session, call("get_kit"))[0])
        self.assertIn("kit schema unknown.", text)
        self.assertLess(len(text), 2000)

    def test_a_long_attempt_number_is_not_echoed(self):
        (self.kit / "CHECK.md").write_text(
            f"## Attempt {'9' * 8192}\n\nFixed: none\nStill open: none\nUncomparable: none\n",
            encoding="utf-8",
        )
        session = kit_session(self.kit, BUILD_URL, self.fake)
        text = self.text(exchange(session, call("get_kit"))[0])
        self.assertNotIn("9" * 7, text)
        self.assertLess(len(text), 2000)

    def test_get_kit_shows_the_latest_check_md_attempt_as_counts(self):
        (self.kit / "CHECK.md").write_text(
            check_record((1, ["accent"], []), (2, ["heading_type"], ["accent"])),
            encoding="utf-8",
        )
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn("Attempt 2: open 1, fixed 1, uncomparable 0", text)
        self.assertNotIn("heading type", text)

    def test_get_kit_summary_ignores_attempt_heading_in_detector_quote(self):
        check = check_record((1, ["accent"], []))
        marker = check.rfind(kit_mod.MARKER)
        check = check[:marker] + "```\n## Attempt sample\n```\n\n" + check[marker:]
        (self.kit / "CHECK.md").write_text(check, encoding="utf-8")
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn("Attempt 1: open 1, fixed 0, uncomparable 0", text)
        self.assertNotIn("present (not summarised)", text)

    def test_get_kit_does_not_summarise_a_footer_with_a_non_digest_build(self):
        attempt = {
            "n": 1,
            "open": [],
            "fixed": ["motion_reach"],
            "uncomparable": [],
            "warnings": 0,
            "anchors": {},
        }
        state = {"build": ["a" * 64], "attempts": [attempt]}
        (self.kit / "CHECK.md").write_text(
            f"# Check\n\n{kit_mod.MARKER}{json.dumps(state)} -->\n",
            encoding="utf-8",
        )
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn("Latest CHECK.md: present (not summarised).", text)

    def test_an_unparseable_check_md_is_only_present(self):
        (self.kit / "CHECK.md").write_text("## Attempt 3\n\njunk\n", encoding="utf-8")
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn("present (not summarised)", text)

    def test_get_kit_reports_the_new_kit_check_placeholder_as_none_yet(self):
        (self.kit / "CHECK.md").write_bytes(kit_mod.CHECK_NOT_RUN.encode("utf-8"))
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn("Latest CHECK.md: none yet.", text)

    def test_get_kit_does_not_treat_a_near_miss_placeholder_as_not_run(self):
        (self.kit / "CHECK.md").write_bytes((kit_mod.CHECK_NOT_RUN + "x").encode("utf-8"))
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn("Latest CHECK.md: present (not summarised).", text)

    def test_get_kit_reports_crlf_check_placeholder_as_none_yet(self):
        placeholder = kit_mod.CHECK_NOT_RUN.replace("\n", "\r\n")
        (self.kit / "CHECK.md").write_bytes(placeholder.encode("utf-8"))
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn("Latest CHECK.md: none yet.", text)

    def test_get_kit_reports_writer_check_placeholder_as_none_yet(self):
        (self.kit / "CHECK.md").unlink(missing_ok=True)
        kit_mod.write_new(self.kit / "CHECK.md", kit_mod.CHECK_NOT_RUN)
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn("Latest CHECK.md: none yet.", text)

    def test_get_kit_rejects_crlf_placeholder_with_extra_character(self):
        placeholder = kit_mod.CHECK_NOT_RUN.replace("\n", "\r\n") + "x"
        (self.kit / "CHECK.md").write_bytes(placeholder.encode("utf-8"))
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn("Latest CHECK.md: present (not summarised).", text)

    def test_kit_mode_errors_and_check_md_carry_no_absolute_path(self):
        check = check_record((1, ["accent"], []))
        marker = check.rfind(kit_mod.MARKER)
        check = check[:marker] + f"- found at {self.root}/site/x.html\n" + check[marker:]
        (self.kit / "CHECK.md").write_text(check, encoding="utf-8")

        def boom(url, **_):
            raise MeasureError(f"browser failed in {self.root}/tmp/run")

        session = kit_session(self.kit, BUILD_URL, boom)
        replies = exchange(session, call("check"), call("get_kit", rid=2))
        self.assertTrue(replies[0]["result"]["isError"])
        for reply in replies:
            self.assertNotIn(str(self.root), json.dumps(reply))

    def test_get_kit_rechecks_the_digests(self):
        (self.kit / "BRIEF.md").write_text("changed\n", encoding="utf-8")
        reply = self.replies(call("get_kit"))[0]
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("BRIEF.md changed since the kit was made", self.text(reply))

    def test_get_kit_refuses_arguments(self):
        reply = self.replies(call("get_kit", {"path": str(self.kit)}))[0]
        self.assertEqual(reply["error"]["code"], -32602)

    def test_get_kit_is_an_unknown_tool_outside_kit_mode(self):
        reply = exchange(mcp.Session([], None), call("get_kit"))[0]
        self.assertEqual(reply["error"]["code"], -32602)
        self.assertEqual(reply["error"]["message"], "unknown tool")

    @unittest.skipUnless(os.name == "posix", "POSIX only: symbolic links")
    def test_a_linked_scroll_folder_is_not_advertised(self):
        real = self.root / "elsewhere"
        real.mkdir()
        (real / "frame-0.png").write_bytes(b"\x89PNG")
        os.symlink(real, self.kit / "scroll")
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertNotIn("frame-0.png", text)

    @unittest.skipUnless(os.name == "posix", "POSIX only: symbolic links")
    def test_a_real_scroll_folder_is_advertised(self):
        (self.kit / "scroll").mkdir()
        (self.kit / "scroll" / "frame-0.png").write_bytes(b"\x89PNG")
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertIn("scroll/frame-0.png", text)

    @unittest.skipUnless(os.name == "posix", "POSIX only: symbolic links")
    def test_a_linked_impeccable_folder_is_not_advertised(self):
        real = self.root / "skills"
        real.mkdir()
        (real / "SKILL.md").write_text("skill\n", encoding="utf-8")
        os.symlink(real, self.kit / "impeccable")
        text = self.text(self.replies(call("get_kit"))[0])
        self.assertNotIn("impeccable/SKILL.md", text)

    @unittest.skipUnless(os.name == "posix", "POSIX only: symbolic links")
    def test_a_kit_root_replaced_by_a_link_mid_session_is_refused(self):
        self.assertFalse(self.replies(call("get_kit"))[0]["result"]["isError"])
        moved = self.root / "moved"
        os.rename(self.kit, moved)
        os.symlink(moved, self.kit)
        brief, info = self.replies(call("get_brief"), call("get_kit", rid=2))
        for reply in (brief, info):
            self.assertTrue(reply["result"]["isError"])
            self.assertIn("the kit must be a real folder, not a link", self.text(reply))
        self.assertEqual(self.fake.calls, [])

    def test_anchor_uncomparable_stays_tracked_until_a_later_check_compares_it(self):
        with mock.patch.object(kit_mod, "CAP", 4):
            self.fake.build = copy.deepcopy(self.fake.build)
            self.fake.build["anchors"]["heading"]["repeated"] = True
            first = self.text(self.replies(call("check"))[0])
            repeated = copy.deepcopy(self.fake.ref)
            repeated["anchors"]["heading"]["repeated"] = True
            second_build = copy.deepcopy(self.fake.build)
            second_build["anchors"]["heading"] = copy.deepcopy(repeated["anchors"]["heading"])
            self.fake.build = second_build
            second = self.text(self.replies(call("check", rid=2))[0])
            self.fake.build = copy.deepcopy(self.fake.ref)
            third = self.text(self.replies(call("check", rid=3))[0])
            fourth = self.text(self.replies(call("check", rid=4))[0])

        self.assertRegex(first, r"Still open: [^\n]*\bheading_type\b")
        self.assertIn("Uncomparable: heading_type", second)
        self.assertIn("Uncomparable: heading_type", third)
        self.assertNotIn("Fixed: heading_type", third)
        self.assertNotIn("Stop: no actionable gaps remain.", third)
        self.assertIn("Fixed: heading_type", fourth)
        self.assertIn("Stop: no actionable gaps remain.", fourth)

    def test_check_keeps_a_second_moved_anchor_uncomparable(self):
        first = self.text(self.replies(call("check"))[0])
        for path, text in (
            ("html:1>body:1>main:1>h1:1", "B"),
            ("html:1>body:1>aside:1>h2:1", "C"),
        ):
            build = copy.deepcopy(self.fake.ref)
            build["anchors"]["heading"].update(path=path, text=text)
            self.fake.build = build
            third = self.text(self.replies(call("check", rid=2 if text == "B" else 3))[0])
        self.assertRegex(first, r"Still open: [^\n]*\bheading_type\b")
        self.assertIn("Uncomparable: heading_type", third)
        self.assertNotIn("Fixed: heading_type", third)
        self.assertNotIn("Stop: no actionable gaps remain.", third)

    def test_check_marks_same_moved_anchor_fixed(self):
        first = self.text(self.replies(call("check"))[0])
        build = copy.deepcopy(self.fake.ref)
        build["anchors"]["heading"].update(path="html:1>body:1>main:1>h1:1", text="B")
        self.fake.build = build
        self.text(self.replies(call("check", rid=2))[0])
        third = self.text(self.replies(call("check", rid=3))[0])
        self.assertTrue(first)
        self.assertIn("Fixed: heading_type", third)

    def test_check_keeps_missing_then_repeated_anchor_tracked(self):
        with mock.patch.object(kit_mod, "CAP", 5):
            first = self.text(self.replies(call("check"))[0])
            missing = copy.deepcopy(self.fake.build)
            missing["anchors"].pop("heading")
            self.fake.build = missing
            second = self.text(self.replies(call("check", rid=2))[0])
            repeated = copy.deepcopy(self.fake.ref)
            repeated["anchors"]["heading"].update(
                path="html:1>body:1>main:1>h1:1", text="B", repeated=True
            )
            self.fake.build = repeated
            third = self.text(self.replies(call("check", rid=3))[0])
            unique = copy.deepcopy(repeated)
            unique["anchors"]["heading"]["repeated"] = False
            self.fake.build = unique
            fourth = self.text(self.replies(call("check", rid=4))[0])
            fifth = self.text(self.replies(call("check", rid=5))[0])
        self.assertTrue(first)
        self.assertIn("Uncomparable: heading_type", second)
        self.assertIn("Uncomparable: heading_type", third)
        self.assertNotIn("Stop: no actionable gaps remain.", third)
        self.assertIn("Uncomparable: heading_type", fourth)
        self.assertNotIn("Fixed: heading_type", fourth)
        self.assertIn("Fixed: heading_type", fifth)

    def test_live_reference_check_rejects_a_second_moved_anchor(self):
        ref = load("ref.json")
        builds = []
        for data, path, text in (
            (load("build.json"), "html:1>body:1>header:1>h1:1", "A"),
            (load("ref.json"), "html:1>body:1>main:1>h1:1", "B"),
            (load("ref.json"), "html:1>body:1>aside:1>h2:1", "C"),
        ):
            data["anchors"]["heading"].update(path=path, text=text)
            builds.append(data)
        remaining = iter(builds)

        def measure(url, **_):
            return copy.deepcopy(ref if url == REF_URL else next(remaining))

        session = mcp.Session([REF_URL], BUILD, measure)
        replies = [self.text(exchange(session, call("check", rid=n))[0]) for n in (1, 2, 3)]
        self.assertIn("can't compare this round", replies[1])
        self.assertIn("can't compare this round", replies[2])
        for reply in replies[1:]:
            fixed_section = reply.split("## Fixed since the last check", 1)[-1]
            self.assertNotIn(
                "Heading type (size and line spacing of the main heading)", fixed_section
            )
        control_builds = iter((builds[0], builds[1], builds[1]))
        control = mcp.Session(
            [REF_URL],
            BUILD,
            lambda url, **_: copy.deepcopy(ref if url == REF_URL else next(control_builds)),
        )
        control_replies = [self.text(exchange(control, call("check", rid=n))[0]) for n in (1, 2, 3)]
        self.assertIn("## Fixed since the last check", control_replies[2])
        self.assertIn(
            "Heading type (size and line spacing of the main heading)", control_replies[2]
        )


if __name__ == "__main__":
    unittest.main()
