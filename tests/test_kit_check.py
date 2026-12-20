import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from piggyback import __version__, kit, tools
from piggyback import fingerprint as fp
from piggyback.cli import main
from piggyback.measure import MeasureError
from tests import test_gap
from tests.test_tool_fakes import impeccable_engine, impeccable_engine_key, verify_fake

FIXTURES = Path(__file__).parent / "fixtures" / "fingerprints"
URL = "https://93.184.216.34/"
BUILD = "https://93.184.216.35/"

# A stand-in for `impeccable detect --json`: it reports DESIGN.md's presence and a finding with an
# absolute file path, the way the real tool does. Exit 2 means primary findings.
FAKE_DETECT = """\
import json, os, sys
target = sys.argv[-1]
seen = os.path.isfile(os.path.join(target, "DESIGN.md"))
count = int(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "count")).read() or 0)
found = [{
    "antipattern": "side-tab", "name": "Side-tab accent border /home/brodey/secret",
    "description": "d", "severity": "warning", "category": "slop", "line": 0,
    "file": os.path.join(target, "index.html"),
    "snippet": f"border-left | `x` {target}" if seen else "none",
} for _ in range(count)] if seen else []
for root, _, names in os.walk(target):
    for name in names:
        if "s3cret" in open(os.path.join(root, name), errors="ignore").read():
            found.append({"name": "LEAK", "severity": "warning", "file": root, "snippet": ""})
print(json.dumps(found))
sys.exit(2 if found else 0)
"""


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def write_data(data):
    def write(url, out_dir, **_):
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        result = json.loads(json.dumps(data))
        requested_width, requested_height = _.get("viewport", (1440, 900))
        page_width, page_height = result["viewport"]["width"], result["viewport"]["height"]
        result["capture"] = {
            "viewport": {"width": requested_width, "height": requested_height},
            "effective_viewport": {
                "window": [page_width, page_height],
                "layout_width": page_width,
                "dpr": 1,
            },
        }
        (out / "fingerprint.json").write_text(json.dumps(result), encoding="utf-8")
        (out / "screenshot.png").write_bytes(b"\x89PNG")
        return out / "fingerprint.json", out / "screenshot.png"

    return write


def write_build(name):
    return write_data(load(name))


def kit_build_digest(url):
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


fake_write_measure = write_build("build.json")


@unittest.skipUnless(os.name == "posix", "POSIX only: fake #! script and symlinks")
class KitCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.kit = self.root / "kit"
        self.kit.mkdir()
        shutil.copy(FIXTURES / "ref.json", self.kit / "fingerprint.json")
        (self.kit / "DESIGN.md").write_text("---\nname: x\n---\n", encoding="utf-8")
        (self.kit / "BRIEF.md").write_text("# Brief\n", encoding="utf-8")
        (self.kit / "MOTION.md").write_text("# Motion\n", encoding="utf-8")
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests}), encoding="utf-8"
        )
        self.workspace = self.root / "site"
        self.workspace.mkdir()
        (self.workspace / "index.html").write_text("<h1>Hi</h1>", encoding="utf-8")
        self.fake = self.root / "node_modules" / "impeccable" / "cli.js"
        self.fake.parent.mkdir(parents=True)
        (self.fake.parent / "package.json").write_text(
            json.dumps({"name": "impeccable", "version": "4.11.1"}), encoding="utf-8"
        )
        engine = impeccable_engine(self.fake.parent)
        self.engine = engine
        engine.parent.mkdir(parents=True)
        engine.write_text(
            f"#!{sys.executable}\nfrom pathlib import Path\n"
            f"Path({str(self.root / 'engine-marker')!r}).touch()\n{FAKE_DETECT}",
            encoding="utf-8",
        )
        engine.chmod(0o755)
        identity_patch = verify_fake("impeccable", self.fake, engine=engine)
        identity_patch.start()
        self.addCleanup(identity_patch.stop)
        self.fake.write_text(
            f"#!{sys.executable}\nfrom pathlib import Path\n"
            f"Path({str(self.root / 'shim-marker')!r}).touch()\n",
            encoding="utf-8",
        )
        self.fake.chmod(0o755)
        (engine.parent / "count").write_text("1", encoding="utf-8")
        env = mock.patch.dict(os.environ, {"PIGGYBACK_IMPECCABLE": str(self.fake)})
        env.start()
        self.addCleanup(env.stop)

    def write_engine(self, script, **kwargs):
        self.engine.write_text(script, **kwargs)
        key = impeccable_engine_key()
        tools.PINS["impeccable"]["hashes"][key] = hashlib.sha256(
            self.engine.read_bytes()
        ).hexdigest()

    def check(self, build=BUILD, workspace=None):
        with mock.patch("piggyback.kit.write_measure", side_effect=fake_write_measure):
            return kit.check(
                self.kit, build, workspace=workspace or self.workspace, allow_loopback=True
            )

    def test_check_refuses_a_kit_from_another_version_without_echoing_it(self):
        for version in ("0.0.0", None, "/home/brodey/0.2"):
            with self.subTest(version=version):
                data = json.loads((self.kit / "kit.json").read_text(encoding="utf-8"))
                if version is None:
                    data.pop("piggyback", None)
                else:
                    data["piggyback"] = version
                (self.kit / "kit.json").write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaisesRegex(
                    ValueError, "^kit made by another Piggyback version; make a new kit$"
                ) as caught:
                    self.check()
                self.assertNotIn("/home/brodey/0.2", str(caught.exception))

    def test_check_accepts_a_020_shaped_kit_json(self):
        data = json.loads((self.kit / "kit.json").read_text(encoding="utf-8"))
        data["browser"] = {"viewport": {"width": 1440, "height": 900}}
        data.pop("viewport", None)
        (self.kit / "kit.json").write_text(json.dumps(data), encoding="utf-8")

        path = self.check()

        self.assertIn("## Attempt 1", path.read_text(encoding="utf-8"))
        saved = json.loads((self.kit / "kit.json").read_text(encoding="utf-8"))
        self.assertNotIn("viewport", saved)
        self.assertEqual(saved["browser"]["viewport"], {"width": 1440, "height": 900})

    def test_verified_refuses_directory_reparse_tag(self):
        # plain_directory calls Path.lstat, which skips os.lstat before Python 3.14.
        original = Path.lstat

        def reparse_tag(path):
            info = original(path)
            if path == self.kit:
                return type("Stat", (), {"st_mode": info.st_mode, "st_reparse_tag": 0xA0000003})()
            return info

        with mock.patch.object(Path, "lstat", reparse_tag):
            with self.assertRaisesRegex(ValueError, "the kit must be a real folder, not a link"):
                kit.verified(self.kit, ())

    def test_verified_refuses_directory_reparse_attribute(self):
        # plain_directory calls Path.lstat, which skips os.lstat before Python 3.14.
        original = Path.lstat

        def reparse_attribute(path):
            info = original(path)
            if path == self.kit:
                return type("Stat", (), {"st_mode": info.st_mode, "st_file_attributes": 0x400})()
            return info

        with mock.patch.object(Path, "lstat", reparse_attribute):
            with self.assertRaisesRegex(ValueError, "the kit must be a real folder, not a link"):
                kit.verified(self.kit, ())

    def test_verified_accepts_plain_directory(self):
        self.assertIn("kit.json", kit.verified(self.kit, ()))

    def test_verified_accepts_non_surrogate_reparse_tag(self):
        original = Path.lstat

        def cloud_tag(path):
            info = original(path)
            if path == self.kit:
                return type(
                    "Stat",
                    (),
                    {
                        "st_mode": info.st_mode,
                        "st_reparse_tag": 0x9000301A,
                        "st_file_attributes": 0x400,
                    },
                )()
            return info

        with mock.patch.object(Path, "lstat", cloud_tag):
            self.assertIn("kit.json", kit.verified(self.kit, ()))

    def test_verified_reports_missing_kit_as_unreadable(self):
        with mock.patch.object(Path, "lstat", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(
                ValueError, "^the kit folder can't be read: this kit can't be checked$"
            ):
                kit.verified(self.kit, ())

    def test_workspace_junction_root_is_refused(self):
        original = Path.lstat

        def junction(path):
            info = original(path)
            if path == self.workspace:
                return type(
                    "Stat",
                    (),
                    {
                        "st_mode": info.st_mode,
                        "st_reparse_tag": 0xA0000003,
                        "st_file_attributes": 0x400,
                    },
                )()
            return info

        target = self.root / "stage"
        target.mkdir()
        with mock.patch.object(Path, "lstat", junction):
            with self.assertRaisesRegex(
                ValueError, "^the workspace must be a real folder, not a link$"
            ):
                kit._copy_tree(self.workspace, target)

    def test_workspace_junction_child_is_skipped_and_counted(self):
        child = self.workspace / "junction"
        child.mkdir()
        (child / "outside.txt").write_text("outside", encoding="utf-8")
        original = Path.lstat

        def junction(path):
            info = original(path)
            if path == child:
                return type(
                    "Stat",
                    (),
                    {
                        "st_mode": info.st_mode,
                        "st_reparse_tag": 0xA0000003,
                        "st_file_attributes": 0x400,
                    },
                )()
            return info

        target = self.root / "stage"
        target.mkdir()
        with mock.patch.object(Path, "lstat", junction):
            notes = kit._copy_tree(self.workspace, target)
        self.assertEqual(notes, "1 workspace files skipped (links, special, unreadable).")
        self.assertFalse((target / "junction" / "outside.txt").exists())

    def test_check_runs_the_verified_engine_not_the_shim(self):
        self.check()
        self.assertTrue((self.root / "engine-marker").exists())
        self.assertFalse((self.root / "shim-marker").exists())

    def test_check_writes_check_md_with_an_attempt_and_the_detect_findings(self):
        path = self.check()
        text = path.read_text(encoding="utf-8")
        self.assertIn("## Attempt 1", text)
        self.assertIn("Side-tab accent border", text)

    def test_projected_invalid_tag_still_writes_a_gap_and_fenced_fallback_label(self):
        reference = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        anchor = build["anchors"]["heading"]
        anchor.update(tag="h1", font_size="20px", text="Build heading")
        projected_valid = fp.page_fields(anchor, fp.ANCHOR_FIELDS)
        self.assertEqual(projected_valid["tag"], "h1")
        anchor.update(tag="x:" + "a" * 70)
        build["anchors"]["heading"] = fp.page_fields(anchor, fp.ANCHOR_FIELDS)
        self.assertIsNone(build["anchors"]["heading"]["tag"])
        reference["anchors"]["heading"]["font_size"] = "14px"
        compared = kit.compare(reference, build, set())
        self.assertIn("heading_type", compared["open"])
        label = 'unknown tag "Build heading"'
        self.assertEqual(compared["diffs"].count(label), 1)
        diff_fences = re.findall(r"(?m)^```page-data\n.*?^```$", compared["diffs"], re.DOTALL)
        self.assertEqual(sum(block.count(label) for block in diff_fences), 1)
        self.assertNotIn(
            label, re.sub(r"(?m)^```page-data\n.*?^```$", "", compared["diffs"], flags=re.DOTALL)
        )
        (self.kit / "fingerprint.json").write_text(json.dumps(reference), encoding="utf-8")
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests}), encoding="utf-8"
        )

        with mock.patch("piggyback.kit.write_measure", side_effect=write_data(build)):
            result = kit.check(self.kit, BUILD, workspace=self.workspace, allow_loopback=True)

        text = result.read_text(encoding="utf-8")
        self.assertEqual(text.count(label), 1)
        check_fences = re.findall(r"(?m)^```page-data\n.*?^```$", text, re.DOTALL)
        self.assertEqual(sum(block.count(label) for block in check_fences), 1)
        self.assertNotIn(label, re.sub(r"(?m)^```page-data\n.*?^```$", "", text, flags=re.DOTALL))
        self.assertEqual(text.count('unknown tag "Build heading"'), 1)
        self.assertIn("Still open: accent, container, heading_type, motion_only_one_page", text)

    def test_design_md_is_visible_to_impeccable_during_the_check(self):
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("Side-tab accent border", text)

    def test_impeccable_receives_frozen_reference_fonts_but_kit_design_does_not(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": "Mona Sans", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        seen = self.engine.parent / "seen-design.md"
        self.write_engine(
            f"#!{sys.executable}\nimport json, os, shutil, sys\n"
            "shutil.copyfile(os.path.join(sys.argv[-1], 'DESIGN.md'), "
            "os.path.join(os.path.dirname(os.path.abspath(__file__)), 'seen-design.md'))\n"
            "print(json.dumps([]))\n",
            encoding="utf-8",
        )
        self.check()
        staged = seen.read_text(encoding="utf-8")
        own = (self.kit / "DESIGN.md").read_text(encoding="utf-8")
        self.assertIn('fontFamily: "Mona Sans"', staged)
        self.assertNotIn("fontFamily:", own)

    def test_detect_findings_are_literal_in_page_data_and_carry_no_absolute_path(self):
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("border-left | `x`", text)
        self.assertNotIn(str(self.root), text)

    def test_kit_mode_error_redaction_still_escapes_inline_markdown(self):
        self.assertEqual(kit.redact("bad #fff and a_b"), "bad \\#fff and a\\_b")

    def test_impeccable_page_text_is_literal_inside_page_data(self):
        self.write_engine(
            f"#!{sys.executable}\nimport json\n"
            "print(json.dumps([{'name':'literal', 'severity':'warning', "
            "'file':'index.html', 'snippet':'#fff <div class=\\\"a_b\\\"> *'}]))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        line = 'literal (warning) at index.html: #fff <div class="a_b"> *'
        self.assertIn(f"```page-data\n{line}\n```", text)
        self.assertEqual(text.count("#fff <div"), 1)

    def test_check_marks_the_full_accepted_long_font_family(self):
        family = "A" * 60 + "Two"
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": family, "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        item = {
            "name": f"Overused font: {family}",
            "severity": "warning",
            "file": "index.html",
            "snippet": family,
        }
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps([{json.dumps(item)}]))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        finding = f"{item['name']} (warning) at index.html: {family}"
        fence = f"```page-data\n{finding}\n```"
        mark = (
            "Borrow conflict: the reference's frozen fingerprint.json uses this font:\n"
            f"```page-data\n{family}\n```"
        )
        self.assertIn(fence, text)
        self.assertIn(mark, text)

    def test_check_marks_distinct_fonts_with_a_shared_sixty_character_prefix(self):
        families = ["A" * 60 + suffix for suffix in ("One", "Two")]
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": family, "share": 0.5} for family in families]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        items = [
            {
                "name": f"Overused font: {family}",
                "severity": "warning",
                "file": "index.html",
                "snippet": family,
            }
            for family in families
        ]
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps({json.dumps(items)}))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        for family in families:
            finding = f"Overused font: {family} (warning) at index.html: {family}"
            mark = (
                "Borrow conflict: the reference's frozen fingerprint.json uses this font:\n"
                f"```page-data\n{family}\n```"
            )
            self.assertIn(f"```page-data\n{finding}\n```\n{mark}", text)
        self.assertEqual(
            text.count("Borrow conflict: the reference's frozen fingerprint.json uses this font:"),
            2,
        )

    def test_colour_spellings_get_borrow_marks_only_when_opaque_and_complete(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["palette"] = {
            "text": [],
            "background": [{"value": "#ffffff", "share": 1}],
        }
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        spellings = (
            "rgb(255 255 255)",
            "rgb(255 255 255 / 1)",
            "rgba(255 255 255 / 100%)",
            "#ffffffff",
            "#ffff",
            "rgb(255, 255, 255)",
            "rgb(255 255 255 / 0.5)",
            "#ffffff80",
            "rgb(256 0 0)",
        )
        items = [
            {
                "name": f"Colour {value}",
                "severity": "warning",
                "file": "index.html",
                "snippet": value,
            }
            for value in spellings
        ]
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps({json.dumps(items)}))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        mark = (
            "Possible borrow conflict: the reference's frozen fingerprint.json uses this colour:\n"
            "```page-data\n#ffffff\n```"
        )
        for value in spellings[:6]:
            finding = f"Colour {value} (warning) at index.html: {value}"
            self.assertIn(f"```page-data\n{finding}\n```\n{mark}", text)
        for value in spellings[6:]:
            finding = f"Colour {value} (warning) at index.html: {value}"
            fence = f"```page-data\n{finding}\n```"
            self.assertIn(fence, text)
            self.assertNotIn(f"{fence}\n{mark}", text)
        self.assertEqual(
            text.count(
                "Possible borrow conflict: the reference's frozen fingerprint.json "
                "uses this colour:"
            ),
            6,
        )

    def test_colour_alpha_spellings_mark_snippet_only_findings_and_keep_range_guard(self):
        self.assertIsNone(kit._colour("rgb(256 255 255)"))
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["palette"] = {
            "text": [],
            "background": [{"value": "#ffffff", "share": 1}],
        }
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        marked = (
            "rgb(255 255 255 / 1)",
            "rgb(255 255 255 / 1.0)",
            "rgb(255 255 255 / 1.00)",
            "rgb(255 255 255 / 01)",
            "rgba(255,255,255,+1)",
            "rgb(255 255 255 / 1e0)",
            "rgb(255 255 255 / 100%)",
            "rgb(255 255 255 / 100.0%)",
            "rgb(100% 100% 100%)",
            "rgb(255.0 255 255)",
            "rgba(255, 255, 255, 1)",
            "rgba(255, 255, 255, 1.0)",
            "rgba(255, 255, 255, 1.00)",
            "rgba(255, 255, 255, 100%)",
            "rgba(255, 255, 255, 100.0%)",
            "rgba(255 255 255 / 100%)",
        )
        controls = (
            "rgb(255 255 255 / 1.)",
            "rgba(255,255,255,100.%)",
            "rgb(255 255 255 / .)",
            "rgb(255 255 255 / 1e)",
            "rgb(254.5 255 255)",
            "rgb(100% 255 255)",
            "rgba(100%,255,255,1)",
            "rgb(50% 50% 50%)",
            "rgb(255 255 255 / 0.5)",
            "rgb(255 255 255 / 99%)",
            "#ffffff80",
            "rgba(255, 255, 255, 0.99)",
            "rgb(256 0 0)",
        )
        items = [
            {
                "name": "Neutral detector finding",
                "severity": "warning",
                "file": "index.html",
                "snippet": value,
            }
            for value in (*marked, *controls)
        ] + [
            {
                "name": "Colour #ffffff",
                "severity": "warning",
                "file": "index.html",
                "snippet": "neutral snippet",
            }
        ]
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps({json.dumps(items)}))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        mark = (
            "Possible borrow conflict: the reference's frozen fingerprint.json uses this colour:\n"
            "```page-data\n#ffffff\n```"
        )
        for value in marked:
            fence = f"```page-data\nNeutral detector finding (warning) at index.html: {value}\n```"
            self.assertIn(f"{fence}\n{mark}", text)
        for value in controls:
            fence = f"```page-data\nNeutral detector finding (warning) at index.html: {value}\n```"
            self.assertIn(fence, text)
            self.assertNotIn(f"{fence}\n{mark}", text)
        self.assertEqual(text.count(mark), len(marked) + 1)
        self.assertIn(
            f"```page-data\nColour #ffffff (warning) at index.html: neutral snippet\n```\n{mark}",
            text,
        )

        fingerprint["palette"]["background"] = [{"value": "#808080", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests["fingerprint.json"] = hashlib.sha256(
            (self.kit / "fingerprint.json").read_bytes()
        ).hexdigest()
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        item = [
            {
                "name": "Neutral detector finding",
                "severity": "warning",
                "file": "index.html",
                "snippet": "rgb(50% 50% 50%)",
            }
        ]
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps({json.dumps(item)}))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        gray_fence = (
            "```page-data\nNeutral detector finding (warning) at index.html: rgb(50% 50% 50%)\n```"
        )
        gray_mark = (
            "Possible borrow conflict: the reference's frozen fingerprint.json uses this colour:"
        )
        self.assertIn(gray_fence, text)
        self.assertNotIn(gray_mark, text)

    def test_decimal_refusals_are_not_colours_or_finding_marks(self):
        cases = (
            ("rgb(1 255 255)", "rgb(1e999999999999999999999 255 255)"),
            ("rgb(1 255 255)", "rgb(1e-999999999999999999999 255 255)"),
            ("rgb(0 0 0)", "rgb(0e999999999999999999999 0 0)"),
            ("rgb(100% 100% 100%)", "rgb(1e999999999999999999999% 100% 100%)"),
            ("rgb(100% 100% 100%)", "rgb(1e-999999999999999999999% 100% 100%)"),
            ("rgb(100% 100% 100%)", "rgb(0e999999999999999999999% 0% 0%)"),
            ("rgb(100% 100% 100%)", "rgb(100% 1e999999999999999999999% 100%)"),
            ("rgb(100% 100% 100%)", "rgb(100% 100% 1e999999999999999999999%)"),
            ("rgb(255 255 255 / 1)", "rgb(255 255 255 / 1e999999999999999999999)"),
            ("rgb(255 255 255 / 1)", "rgb(255 255 255 / 1e-999999999999999999999)"),
            ("rgb(255 255 255 / 1)", "rgb(255 255 255 / 0e999999999999999999999)"),
            ("rgba(255,255,255,1)", "rgba(255,255,255,1e999999999999999999999)"),
        )
        for accepted, value in cases:
            with self.subTest(value=value):
                self.assertIsNotNone(kit._colour(accepted))
                self.assertIsNone(kit._colour(value))
                output = kit._finding(
                    {
                        "name": "Neutral",
                        "severity": "warning",
                        "file": "index.html",
                        "snippet": value,
                    },
                    self.workspace,
                    {"palette": {"text": [{"value": "#ffffff", "share": 1}]}},
                )
                self.assertNotIn("Possible borrow conflict", output)

    def test_check_writes_report_when_detector_has_decimal_refusals(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["palette"] = {"text": [], "background": [{"value": "#ffffff", "share": 1}]}
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        values = (
            "rgb(1e999999999999999999999 0 0)",
            "rgb(1e-999999999999999999999 0 0)",
            "rgb(0e999999999999999999999 0 0)",
            "rgb(255 255 255 / 1e999999999999999999999)",
            "rgb(255 255 255 / 1e-999999999999999999999)",
            "rgb(255 255 255 / 0e999999999999999999999)",
            "rgb(255 255 255 / 1)",
            "#ffffff",
        )
        items = [
            {
                "name": "Neutral detector finding",
                "severity": "warning",
                "file": "index.html",
                "snippet": value,
            }
            for value in values
        ]
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps({json.dumps(items)}))\n"
        )
        report_path = self.check()
        self.assertTrue(report_path.is_file())
        report = report_path.read_text(encoding="utf-8")
        self.assertEqual(report.count("Neutral detector finding (warning)"), len(values))
        mark = (
            "Possible borrow conflict: the reference's frozen fingerprint.json uses this colour:\n"
            "```page-data\n#ffffff\n```"
        )
        self.assertEqual(report.count(mark), 2)
        for index, value in enumerate(values):
            finding = f"Neutral detector finding (warning) at index.html: {value}"
            block = report.split(finding, 1)[1].split("\n```", 1)[0]
            self.assertEqual(block, "")
            following = report.split(finding, 1)[1].split("\n```", 1)[1]
            carries_mark = following.startswith("\nPossible borrow conflict:")
            self.assertEqual(carries_mark, index in (6, 7))
            if index in (6, 7):
                self.assertTrue(following.startswith("\n" + mark))

    def test_check_does_not_mark_a_colour_cut_off_by_trailing_whitespace(self):
        reference = {"palette": {"text": [], "background": [{"value": "#ffffff", "share": 1}]}}
        cases = (
            ("x" * 117 + "#fff\n", False),
            ("x" * 117 + "#fff   ", False),
            ("x" * 200 + "#fff" + " " * 200, False),
            ("x" * 116 + "#fff\n", True),
            (" " * 8 + "x" * 108 + "#fff" + "   ", True),
            ("x" * 117 + "#fff", False),
        )
        for snippet, marked in cases:
            with self.subTest(snippet=snippet):
                item = {
                    "name": "Colour",
                    "severity": "warning",
                    "file": "index.html",
                    "snippet": snippet,
                }
                output = kit._finding(item, self.workspace, reference)
                self.assertIn("```page-data", output)
                self.assertEqual("Possible borrow conflict" in output, marked)

    def test_check_does_not_mark_colour_cut_off_by_trailing_space(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["palette"] = {"text": [], "background": [{"value": "#ffffff", "share": 1}]}
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        snippet = "x" * 117 + "#fff "
        item = {
            "name": "Colour",
            "severity": "warning",
            "file": "index.html",
            "snippet": snippet,
        }
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps([{json.dumps(item)}]))\n"
        )

        report = self.check().read_text(encoding="utf-8")

        self.assertIn("Colour (warning)", report)
        self.assertNotIn("Possible borrow conflict", report)

    def test_check_marks_leading_whitespace_colours_at_display_offset(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["palette"] = {"text": [], "background": [{"value": "#ffffff", "share": 1}]}
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        tokens = (
            " " * 118 + "#fff",
            "\t" * 118 + "rgb(255 255 255)",
            "\n\t #fff",
            "x" * (kit.TEXT_MAX - 4) + "#fff",
            "x" * (kit.TEXT_MAX - 3) + "#fff",
            "\n" + "a" * 110 + " " + "a" * 6 + "#fff",
        )
        items = [
            {
                "name": "Colour",
                "severity": "warning",
                "file": "index.html",
                "snippet": value,
            }
            for value in tokens
        ]
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps({json.dumps(items)}))\n"
        )
        report = self.check().read_text(encoding="utf-8")
        self.assertEqual(report.count("Possible borrow conflict:"), 4)
        for token in tokens[:4]:
            self.assertIn(token.lstrip(), report)
        self.assertNotIn(tokens[4], report)

    def test_rgb_marks_require_ascii_css_numbers_whitespace_and_exact_values(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["palette"] = {"text": [], "background": [{"value": "#ffffff", "share": 1}]}
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        rejected = (
            "rgb(255 255 255 / \u0661)",
            "rgb(255 255 255 / 0.99999999999999999)",
            "rgba(255,255,255,99.999999999999999%)",
            "rgb(254.999999999999999 255 255)",
            "rgb(\u0662\u0665\u0665 \u0662\u0665\u0665 \u0662\u0665\u0665)",
            "rgb(\uff12\uff15\uff15,\uff12\uff15\uff15,\uff12\uff15\uff15)",
            "rgb(255\u00a0255\u00a0255)",
            "rgb(255\u200b255\u200b255)",
            "rgb(255\v255\v255)",
        )
        accepted = (
            "rgb(255 255 255)",
            "rgb(255\t255\t255)",
            "rgb(255\r255\r255)",
            "rgb(255\n255\n255)",
            "rgb(255\f255\f255)",
            "rgb(255 255 255 / 1.000000000000000000)",
            "rgba(255,255,255,100.0000000000%)",
            "rgb(255.000000000000000000 255 255)",
        )
        items = [
            {
                "name": f"CSS case {index}",
                "severity": "warning",
                "file": "index.html",
                "snippet": value,
            }
            for index, value in enumerate((*rejected, *accepted))
        ]
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps({json.dumps(items)}))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        mark = "Possible borrow conflict: the reference's frozen fingerprint.json uses this colour:"
        for index, value in enumerate(rejected):
            with self.subTest(value=value):
                shown = fp.page_text(value, preserve_spaces=True)
                fence = f"```page-data\nCSS case {index} (warning) at index.html: {shown}\n```"
                self.assertIn(fence, text)
                self.assertNotIn(f"{fence}\n{mark}", text)
        for index, value in enumerate(accepted, start=len(rejected)):
            with self.subTest(value=value):
                shown = fp.page_text(value, preserve_spaces=True)
                fence = f"```page-data\nCSS case {index} (warning) at index.html: {shown}\n```"
                self.assertIn(f"{fence}\n{mark}", text)
        self.assertEqual(text.count(mark), len(accepted))

    def test_font_family_acceptance_and_borrow_mark_share_the_sixty_four_character_limit(self):
        accepted = "A" * 63 + "B"
        rejected = "A" * 64 + "B"
        self.assertEqual(fp.primary_font(accepted), accepted)
        self.assertIsNone(fp.primary_font(rejected))

        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": accepted, "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        item = {"name": accepted, "severity": "warning", "file": "index.html", "snippet": accepted}
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps([{json.dumps(item)}]))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        self.assertIn(f"```page-data\n{accepted} (warning) at index.html: {accepted}\n```", text)
        self.assertIn(
            "Borrow conflict: the reference's frozen fingerprint.json uses this font:\n"
            f"```page-data\n{accepted}\n```",
            text,
        )

    def test_the_frozen_reference_is_never_refreshed(self):
        before = (self.kit / "fingerprint.json").read_bytes()
        self.check()
        self.assertEqual((self.kit / "fingerprint.json").read_bytes(), before)

    def test_a_second_check_of_the_same_build_appends_attempt_two(self):
        self.check()
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("## Attempt 2", text)
        self.assertEqual(text.count("## Attempt 2"), 1)
        self.assertIn("Attempt 1 (earlier):", text)

    def test_check_path_keeps_moved_anchor_uncomparable_until_same_element_returns(self):
        ref = load("ref.json")
        first = load("build.json")
        b = json.loads(json.dumps(ref))
        b["anchors"]["heading"].update(path="html:1>body:1>main:1>h1:1", text="B")
        c = json.loads(json.dumps(ref))
        c["anchors"]["heading"].update(path="html:1>body:1>aside:1>h2:1", text="C")
        pages = iter((first, b, c))

        with mock.patch(
            "piggyback.kit.write_measure",
            side_effect=lambda *_a, **_k: write_data(next(pages))(BUILD, self.root),
        ):
            for _ in range(3):
                kit.check(self.kit, BUILD, workspace=self.workspace, allow_loopback=True)
        text = (self.kit / "CHECK.md").read_text(encoding="utf-8")
        third = text.split("## Attempt 3", 1)[1]
        self.assertIn("Uncomparable: heading_type", third)
        self.assertNotIn("Fixed: heading_type", third)
        self.assertNotIn("Stop: no actionable gaps remain.", third)

    def test_check_path_carries_missing_anchor_until_unique_match(self):
        ref = load("ref.json")
        first = load("build.json")
        missing = json.loads(json.dumps(ref))
        missing["anchors"].pop("heading", None)
        repeated = json.loads(json.dumps(ref))
        repeated["anchors"]["heading"].update(
            path="html:1>body:1>main:1>h1:1", text="B", repeated=True
        )
        unique = json.loads(json.dumps(repeated))
        unique["anchors"]["heading"].pop("repeated")
        pages = iter((first, missing, repeated, unique))

        def capture(*_args, **_kwargs):
            return write_data(next(pages))(BUILD, self.root)

        with mock.patch("piggyback.kit.write_measure", side_effect=capture):
            for _ in range(3):
                kit.check(self.kit, BUILD, workspace=self.workspace, allow_loopback=True)
        text = (self.kit / "CHECK.md").read_text(encoding="utf-8")
        third = text.split("## Attempt 3", 1)[1]
        self.assertIn("Uncomparable: heading_type", third)
        self.assertNotIn("Fixed: heading_type", third)

    def test_a_difference_that_closes_is_listed_as_fixed_and_the_stop_line_says_so(self):
        self.check()
        reference_build = load("ref.json")
        first_build_anchors = load("build.json")["anchors"]
        for name, anchor in reference_build["anchors"].items():
            if anchor is not None and first_build_anchors.get(name) is not None:
                anchor["tag"] = first_build_anchors[name].get("tag")
                anchor["text"] = first_build_anchors[name].get("text")
        with mock.patch("piggyback.kit.write_measure", side_effect=write_data(reference_build)):
            kit.check(self.kit, BUILD, workspace=self.workspace, allow_loopback=True)
        text = (self.kit / "CHECK.md").read_text(encoding="utf-8")
        self.assertIn("Still open: none", text)
        self.assertIn("Fixed: accent", text)
        self.assertIn("no actionable gaps remain", text)

    def test_reach_is_uncomparable_when_build_drops_signature_from_capped_list(self):
        reference = load("ref.json")
        signature = {
            "kind": "fade_in",
            "duration": 100,
            "delay": 0,
            "props": ["opacity"],
            "easing": "linear",
            "count": 1,
        }
        reference["motion"] = [signature]
        reference["motion_types"] = 21
        (self.kit / "fingerprint.json").write_text(json.dumps(reference), encoding="utf-8")
        artifacts = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": artifacts}), encoding="utf-8"
        )

        first = json.loads(json.dumps(reference))
        first["motion"][0]["count"] = 2
        with mock.patch("piggyback.kit.write_measure", side_effect=write_data(first)):
            kit.check(self.kit, BUILD, allow_loopback=True)
        self.assertIn(
            "Still open: motion_reach",
            (self.kit / "CHECK.md").read_text(encoding="utf-8").split("## Attempt 1", 1)[1],
        )

        second = json.loads(json.dumps(reference))
        second["motion"] = [{**signature, "kind": f"other_{index}"} for index in range(20)]
        with mock.patch("piggyback.kit.write_measure", side_effect=write_data(second)):
            kit.check(self.kit, BUILD, allow_loopback=True)
        attempt_two = (
            (self.kit / "CHECK.md").read_text(encoding="utf-8").split("## Attempt 2", 1)[1]
        )
        self.assertIn("Still open: none", attempt_two)
        self.assertIn(
            "Stop: nothing open, but some items could not be compared. Check them by hand.",
            attempt_two,
        )
        self.assertNotIn("Fixed: motion_reach", attempt_two)
        self.assertIn("Uncomparable: motion_only_one_page, motion_reach", attempt_two)

    def clerk_attempts(self, *builds):
        """CHECK.md's current attempt after each build, checked in turn against Clerk's motion."""
        reference = load("ref.json")
        reference["motion"] = test_gap.motion(test_gap.CLERK_MOTION)["motion"]
        (self.kit / "fingerprint.json").write_text(json.dumps(reference), encoding="utf-8")
        artifacts = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": artifacts}), encoding="utf-8"
        )
        attempts = []
        for changes in builds:
            build = json.loads(json.dumps(reference))
            for index, change in changes.items():
                build["motion"][index].update(change)
            with mock.patch("piggyback.kit.write_measure", side_effect=write_data(build)):
                kit.check(self.kit, BUILD, allow_loopback=True)
            text = (self.kit / "CHECK.md").read_text(encoding="utf-8")
            attempts.append(text.split(f"## Attempt {len(attempts) + 1}", 1)[1])
        return attempts

    def test_a_skipped_motion_signature_never_gives_the_all_clear(self):
        # Round 46, B21: the reference's cut row skips the signature whose count changed.
        (attempt,) = self.clerk_attempts({0: {"count": 2}})
        self.assertIn("Still open: none", attempt)
        self.assertIn("Uncomparable: motion_only_one_page, motion_reach", attempt)
        self.assertNotIn("Stop: no actionable gaps remain.", attempt)
        self.assertIn(
            "Stop: nothing open, but some items could not be compared. Check them by hand.",
            attempt,
        )

    def test_a_motion_fix_next_to_a_skipped_signature_is_credited_once_without_all_clear(self):
        first, second, third = self.clerk_attempts({1: {"count": 2}}, {}, {})
        self.assertIn("Still open: motion_reach", first)
        self.assertIn(
            "Next: fix the open differences, then rerun this check against the same kit.", first
        )
        for attempt in (second, third):
            self.assertIn("Still open: none", attempt)
            self.assertIn("Uncomparable: motion_only_one_page, motion_reach", attempt)
            self.assertNotIn("Stop: no actionable gaps remain.", attempt)
            self.assertIn("by hand.", attempt)  # attempt 3 is the cap's by-hand stop line
        self.assertIn("Fixed: motion_reach", second)
        self.assertIn("could not be compared. Check them by hand.", second)
        self.assertIn("Fixed: none", third)

    def test_identical_capped_motion_rows_through_check_require_manual_review(self):
        reference = load("ref.json")
        rows = [
            {
                "kind": f"type_{index}",
                "duration": 100,
                "delay": 0,
                "props": ["opacity"],
                "easing": "linear",
                "count": 1,
            }
            for index in range(20)
        ]
        reference["motion"] = rows
        reference["motion_types"] = 21
        (self.kit / "fingerprint.json").write_text(json.dumps(reference), encoding="utf-8")
        artifacts = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": artifacts}), encoding="utf-8"
        )
        with mock.patch(
            "piggyback.kit.write_measure", side_effect=write_data(json.loads(json.dumps(reference)))
        ):
            kit.check(self.kit, BUILD, allow_loopback=True)
        attempt = (self.kit / "CHECK.md").read_text(encoding="utf-8").split("## Attempt 1", 1)[1]
        self.assertIn("Still open: none", attempt)
        self.assertIn("Uncomparable: motion_only_one_page", attempt)
        self.assertIn(
            "Stop: nothing open, but some items could not be compared. Check them by hand.", attempt
        )

    def test_reach_is_uncomparable_when_reference_capped_list_omits_build_signature(self):
        def row(kind, count=1):
            return {
                "kind": kind,
                "duration": 100,
                "delay": 0,
                "props": ["opacity"],
                "easing": "linear",
                "count": count,
            }

        # One frozen reference for both attempts: it lists 20 of its 21 motion types.
        reference = load("ref.json")
        reference["motion"] = [row("fade_in"), *(row(f"other_{n}") for n in range(19))]
        reference["motion_types"] = 21
        (self.kit / "fingerprint.json").write_text(json.dumps(reference), encoding="utf-8")
        (self.kit / "kit.json").write_text(
            json.dumps(
                {
                    "piggyback": __version__,
                    "artifacts": {
                        name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
                        for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
                    },
                }
            ),
            encoding="utf-8",
        )
        first = json.loads(json.dumps(reference))
        first["motion"][0]["count"] = 2
        with mock.patch("piggyback.kit.write_measure", side_effect=write_data(first)):
            kit.check(self.kit, BUILD, allow_loopback=True)
        self.assertIn(
            "Still open: motion_reach",
            (self.kit / "CHECK.md").read_text(encoding="utf-8").split("## Attempt 1", 1)[1],
        )

        # The build lists all of its motion types: only the reference's cap can hide the
        # build's extra signature, so only that cap keeps reach from reading as fixed.
        build = json.loads(json.dumps(reference))
        build["motion"].append(row("build_only"))
        build["motion_types"] = 21
        with mock.patch("piggyback.kit.write_measure", side_effect=write_data(build)):
            kit.check(self.kit, BUILD, allow_loopback=True)

        text = (self.kit / "CHECK.md").read_text(encoding="utf-8")
        attempt_two = text.split("## Attempt 2", 1)[1]
        self.assertIn("Still open: none", attempt_two)
        self.assertIn("Uncomparable: motion_only_one_page, motion_reach", attempt_two)
        self.assertNotIn("Fixed: motion_reach", attempt_two)
        self.assertIn(
            "Stop: nothing open, but some items could not be compared. Check them by hand.",
            attempt_two,
        )

    def test_distinct_long_easings_are_uncomparable_through_kit_check(self):
        reference = load("ref.json")
        # 1,001 stops each: still too long to record, so both project to None.
        long_easings = [
            "linear(" + ", ".join(f"{i / 40:g} {i * 2.5:g}%" for i in range(1001)) + ")",
            "linear(" + ", ".join(f"{i / 40:g} {i * 2.5 + 1:g}%" for i in range(1001)) + ")",
        ]
        reference["motion"] = fp.page_fields(
            [
                {
                    "kind": "animation",
                    "duration": 100,
                    "delay": 0,
                    "props": ["opacity"],
                    "easing": long_easings[0],
                    "count": 1,
                }
            ],
            fp.CAPTURE_FIELDS["motion"],
        )
        reference["motion_types"] = 1
        (self.kit / "fingerprint.json").write_text(json.dumps(reference), encoding="utf-8")
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests}), encoding="utf-8"
        )
        build = json.loads(json.dumps(reference))
        build["motion"] = fp.page_fields(
            [
                {
                    "kind": "animation",
                    "duration": 100,
                    "delay": 0,
                    "props": ["opacity"],
                    "easing": long_easings[1],
                    "count": 1,
                }
            ],
            fp.CAPTURE_FIELDS["motion"],
        )

        text, measure = self.make_build(build)

        measure.assert_called_once()
        self.assertIn("Still open: none", text)
        self.assertIn("Uncomparable: motion_only_one_page", text)
        self.assertRegex(text, r"Uncomparable: [^\n]*motion_reach")
        self.assertIn(
            "Stop: nothing open, but some items could not be compared. Check them by hand.",
            text,
        )

    def test_uncapped_one_page_signature_is_still_compared_as_absent(self):
        build = load("build.json")
        build["motion"] = [
            {
                "kind": "fade_in",
                "duration": 100,
                "delay": 0,
                "props": ["opacity"],
                "easing": "linear",
                "count": 1,
            }
        ]
        build["motion_types"] = 1
        text, _ = self.make_build(build)
        fields = {
            name: value.split(", ")
            for name, _, value in (line.partition(": ") for line in text.splitlines())
            if name in ("Still open", "Uncomparable")
        }
        self.assertIn("motion_only_one_page", fields["Still open"])
        self.assertNotIn("motion_only_one_page", fields["Uncomparable"])
        self.assertNotIn("motion_reach", fields["Uncomparable"])
        self.assertIn(
            "present in build, absent in reference: fade_in, opacity, 100ms duration", text
        )

    def test_a_new_build_url_starts_a_new_history(self):
        self.check()
        text = self.check(build="https://93.184.216.36/").read_text(encoding="utf-8")
        self.assertIn("## Attempt 1", text)
        self.assertNotIn("## Attempt 2", text)

    def test_an_out_of_range_viewport_refuses_before_measuring(self):
        data = json.loads((self.kit / "fingerprint.json").read_text(encoding="utf-8"))
        data["capture"]["viewport"]["width"] = 10**6
        (self.kit / "fingerprint.json").write_text(json.dumps(data), encoding="utf-8")
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests}), encoding="utf-8"
        )
        # kit.check directly: self.check() would patch write_measure again inside this patch.
        with mock.patch("piggyback.kit.write_measure") as measure:
            with self.assertRaisesRegex(ValueError, "the reference viewport is out of range"):
                kit.check(self.kit, BUILD, workspace=self.workspace, allow_loopback=True)
        measure.assert_not_called()

    def test_ref_viewport_uses_the_bounded_capture_request(self):
        cases = (
            (
                {
                    "viewport": {"width": 1100, "height": 900},
                    "capture": {"viewport": {"width": 1440, "height": 900}},
                },
                (1440, 900),
            ),
            ({"viewport": {"width": 1440, "height": 900}}, "the reference has no viewport size"),
            ({"capture": {"viewport": {"width": 1440, "height": 900}}}, (1440, 900)),
            (
                {
                    "viewport": {"width": 1440, "height": 900},
                    "capture": {"viewport": {"width": 100000, "height": 900}},
                },
                "the reference viewport is out of range",
            ),
            (
                {
                    "viewport": {"width": 1440, "height": 900},
                    "capture": {"viewport": {"width": 1440, "height": 900}},
                },
                (1440, 900),
            ),
            ({}, "the reference has no viewport size"),
        )
        for fingerprint, expected in cases:
            with self.subTest(fingerprint=fingerprint):
                if isinstance(expected, str):
                    with self.assertRaisesRegex(ValueError, f"^{expected}$"):
                        kit.ref_viewport(fingerprint)
                else:
                    self.assertEqual(kit.ref_viewport(fingerprint), expected)

    def test_check_launches_at_the_capture_viewport_not_the_layout_width(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text(encoding="utf-8"))
        fingerprint["viewport"]["width"] = 1100
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint), encoding="utf-8")
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests}), encoding="utf-8"
        )
        with mock.patch(
            "piggyback.kit.write_measure", side_effect=write_data(load("build.json"))
        ) as measure:
            path = kit.check(self.kit, BUILD, allow_loopback=True)
        self.assertEqual(measure.call_args.kwargs["viewport"], (1440, 900))
        self.assertTrue(path.is_file())

    def test_the_third_attempt_stops_and_a_fourth_is_refused(self):
        for _ in range(3):
            self.check()
        text = (self.kit / "CHECK.md").read_text(encoding="utf-8")
        self.assertIn("correction cap", text)
        with self.assertRaises(ValueError):
            self.check()

    def test_a_workspace_that_is_a_symlink_is_refused(self):
        link = self.root / "link"
        link.symlink_to(self.workspace, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.check(workspace=link)

    def test_a_symlink_inside_the_workspace_is_skipped(self):
        (self.root / "secret.txt").write_text("s3cret", encoding="utf-8")
        (self.workspace / "leak.html").symlink_to(self.root / "secret.txt")
        text = self.check().read_text(encoding="utf-8")
        self.assertNotIn("LEAK", text)

    def test_without_a_workspace_the_detect_stage_is_not_run(self):
        with mock.patch("piggyback.kit.write_measure", side_effect=fake_write_measure):
            path = kit.check(self.kit, BUILD, allow_loopback=True)
        self.assertIn("not run", path.read_text(encoding="utf-8"))

    def test_a_kit_file_that_is_a_symlink_is_refused_and_nothing_is_measured(self):
        (self.kit / "DESIGN.md").unlink()
        (self.kit / "DESIGN.md").symlink_to(self.root / "secret.txt")
        (self.root / "secret.txt").write_text("x", encoding="utf-8")
        with mock.patch("piggyback.kit.write_measure") as measure:
            with self.assertRaises(ValueError):
                kit.check(self.kit, BUILD, workspace=self.workspace)
        measure.assert_not_called()

    def test_a_build_url_that_is_not_public_is_refused_before_any_measure(self):
        with mock.patch("piggyback.kit.write_measure") as measure:
            with self.assertRaises(MeasureError):
                kit.check(self.kit, "http://127.0.0.1:9/", workspace=self.workspace)
        measure.assert_not_called()

    def test_the_cli_runs_kit_check(self):
        with mock.patch("piggyback.kit.write_measure", side_effect=fake_write_measure):
            code = main(
                [
                    "kit",
                    "check",
                    "--kit",
                    str(self.kit),
                    "--build",
                    BUILD,
                    "--workspace",
                    str(self.workspace),
                    "--allow-loopback",
                ]
            )
        self.assertEqual(code, 0)
        self.assertTrue((self.kit / "CHECK.md").is_file())

    def test_check_refuses_a_build_with_a_different_window_width_before_writing(self):
        data = load("build.json")
        data["viewport"]["width"] = 1280
        with mock.patch("piggyback.kit.write_measure", side_effect=write_data(data)):
            with self.assertRaisesRegex(
                ValueError,
                "The page rendered at a window width of 1280 px, not the requested "
                "1440 px. Nothing was saved\\.",
            ):
                kit.check(self.kit, BUILD, allow_loopback=True)
        self.assertFalse((self.kit / "CHECK.md").exists())

    def make_build(self, data, **kwargs):
        with mock.patch("piggyback.kit.write_measure", side_effect=write_data(data)) as measure:
            path = kit.check(self.kit, BUILD, allow_loopback=True, **kwargs)
        return path.read_text(encoding="utf-8"), measure

    def test_a_reference_that_changed_after_the_kit_is_refused_before_measuring(self):
        (self.kit / "fingerprint.json").write_text("{}", encoding="utf-8")
        with mock.patch("piggyback.kit.write_measure") as measure:
            with self.assertRaisesRegex(ValueError, "changed since the kit was made"):
                kit.check(self.kit, BUILD, workspace=self.workspace)
        measure.assert_not_called()

    def test_a_symlinked_kit_folder_is_refused(self):
        link = self.root / "kitlink"
        link.symlink_to(self.kit, target_is_directory=True)
        with self.assertRaises(ValueError):
            kit.check(link, BUILD, workspace=self.workspace)

    def test_a_fifo_in_the_kit_is_refused_without_hanging(self):
        (self.kit / "DESIGN.md").unlink()
        os.mkfifo(self.kit / "DESIGN.md")
        outcome = {}

        def run_check():
            try:
                kit.check(self.kit, BUILD, workspace=self.workspace)
            except ValueError as exc:
                outcome["error"] = exc

        reader = threading.Thread(target=run_check, daemon=True)
        reader.start()
        reader.join(5)
        self.assertFalse(reader.is_alive())
        self.assertIn("error", outcome)

    def test_a_hard_linked_workspace_file_is_skipped(self):
        (self.root / "secret.txt").write_text("s3cret", encoding="utf-8")
        os.link(self.root / "secret.txt", self.workspace / "leak.html")
        text = self.check().read_text(encoding="utf-8")
        self.assertNotIn("LEAK", text)

    def test_a_workspace_over_the_byte_bound_is_skipped_and_the_gap_still_runs(self):
        with mock.patch.object(kit, "WORKSPACE_MAX", 4):
            text, measure = self.make_build(load("build.json"), workspace=self.workspace)
        self.assertIn("Impeccable: skipped: workspace too large", text)
        self.assertIn("## Differences", text)
        measure.assert_called_once()

    def test_the_byte_bound_counts_every_file_together(self):
        (self.workspace / "index.html").unlink()
        for name in ("a.html", "b.html"):
            (self.workspace / name).write_text("abc", encoding="utf-8")
        with mock.patch.object(kit, "WORKSPACE_MAX", 4):
            text, _ = self.make_build(load("build.json"), workspace=self.workspace)
        self.assertIn("Impeccable: skipped: workspace too large", text)

    def test_a_workspace_with_too_many_entries_is_skipped(self):
        for i in range(3):
            (self.workspace / f"p{i}.html").write_text("x", encoding="utf-8")
        with mock.patch.object(kit, "WORKSPACE_ENTRIES", 2):
            text, _ = self.make_build(load("build.json"), workspace=self.workspace)
        self.assertIn("Impeccable: skipped: workspace too large", text)

    def test_a_workspace_nested_too_deep_is_skipped(self):
        deep = self.workspace / "a" / "b" / "c"
        deep.mkdir(parents=True)
        (deep / "x.html").write_text("x", encoding="utf-8")
        with mock.patch.object(kit, "WORKSPACE_DEPTH", 2):
            text, _ = self.make_build(load("build.json"), workspace=self.workspace)
        self.assertIn("Impeccable: skipped: workspace too large", text)

    def test_detect_lists_at_most_detect_max_findings(self):
        (self.engine.parent / "count").write_text("5", encoding="utf-8")
        with mock.patch.object(kit, "DETECT_MAX", 2):
            text, _ = self.make_build(load("build.json"), workspace=self.workspace)
        self.assertEqual(text.count("```page-data\nSide-tab accent border"), 2)

    def test_detect_section_reports_listed_and_total_findings(self):
        (self.engine.parent / "count").write_text("88", encoding="utf-8")
        with mock.patch.object(kit, "DETECT_MAX", 64):
            text, _ = self.make_build(load("build.json"), workspace=self.workspace)
        self.assertIn(
            "Impeccable's own findings, a separate tool from Piggyback's reference check. "
            "64 of 88 listed.",
            text,
        )
        self.assertEqual(text.count("```page-data\nSide-tab accent border"), 64)

    def test_detect_not_run_has_its_status_in_the_labelled_section(self):
        with mock.patch("piggyback.kit.write_measure", side_effect=fake_write_measure):
            text = kit.check(self.kit, BUILD, allow_loopback=True).read_text(encoding="utf-8")
        self.assertIn("## Impeccable detect\n\nImpeccable: not run: no --workspace", text)

    def test_attempt_stores_the_total_and_accepts_legacy_count(self):
        (self.engine.parent / "count").write_text("88", encoding="utf-8")
        self.check()
        state = json.loads(
            (self.kit / "CHECK.md").read_text().split("<!-- piggyback-check ")[1].split(" -->")[0]
        )
        self.assertEqual(state["attempts"][0]["warnings"], 88)
        old = {"n": 1, "open": [], "fixed": [], "uncomparable": [], "warnings": 64}
        parsed = kit._stored_attempt(old, 1)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["warnings"], 64)

    def test_font_and_colour_borrow_conflicts_are_marked_from_frozen_reference(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": "Mona Sans", "share": 1}]
        fingerprint["palette"]["text"] = [{"value": "rgb(255, 255, 255)", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        self.write_engine(
            f"#!{sys.executable}\nimport json\n"
            "print(json.dumps(["
            "{'name':'Overused font: mona sans', 'severity':'warning', 'file':'index.html'},"
            "{'name':'Colour', 'severity':'warning', 'file':'index.html', "
            "'snippet':'#ffffff and rgb(255, 255, 255)'}]))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        self.assertIn(
            "Borrow conflict: the reference's frozen fingerprint.json uses this font:", text
        )
        self.assertIn(
            "Possible borrow conflict: the reference's frozen fingerprint.json uses this colour:",
            text,
        )
        self.assertIn("```page-data\nMona Sans\n```", text)
        self.assertIn("```page-data\n#ffffff\n```", text)

    def test_check_preserves_exact_font_family_spacing_in_findings(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": "Source  Sans", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        self.write_engine(
            f"#!{sys.executable}\nimport json\n"
            "print(json.dumps([{'name':'Overused font: Source  Sans', "
            "'severity':'warning', 'file':'index.html', 'snippet':'Source  Sans'}]))\n"
        )

        text = self.check().read_text(encoding="utf-8")

        self.assertIn("All 1 listed.", text)
        self.assertIn(
            "Borrow conflict: the reference's frozen fingerprint.json uses this font:", text
        )
        finding_line = "Overused font: Source  Sans (warning) at index.html: Source  Sans"
        self.assertIn(f"```page-data\n{finding_line}\n```", text)
        self.assertIn(
            "Borrow conflict: the reference's frozen fingerprint.json uses this font:\n"
            "```page-data\nSource  Sans\n```",
            text,
        )

    def test_check_abstains_on_space_padded_projected_font_name(self):
        accepted = fp.page_fields(
            [{"value": '"Source Sans"', "share": 1}],
            fp.CAPTURE_FIELDS["type"]["families"],
        )
        padded = fp.page_fields(
            [{"value": '" Source Sans ", Arial', "share": 1}],
            fp.CAPTURE_FIELDS["type"]["families"],
        )
        self.assertEqual(accepted, [{"value": "Source Sans", "share": 1}])
        self.assertEqual(padded, [{"value": None, "share": 1}])
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = accepted
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        findings = self.root / "findings.json"
        self.write_engine(
            f"#!{sys.executable}\nfrom pathlib import Path\nimport json\n"
            f"Path({str(self.root / 'detector-ran')!r}).touch()\n"
            f"print(Path({str(findings)!r}).read_text())\n"
        )
        accepted_item = {
            "name": "Overused font: Source Sans",
            "severity": "warning",
            "file": "index.html",
            "snippet": "font-family: 'Source Sans', serif",
        }
        findings.write_text(json.dumps([accepted_item]), encoding="utf-8")
        text = self.check().read_text(encoding="utf-8")
        mark = "Borrow conflict: the reference's frozen fingerprint.json uses this font:"
        self.assertEqual(text.count(mark), 1)
        self.assertIn("```page-data\nSource Sans\n```", text)

        padded_item = {
            **accepted_item,
            "name": "Font report",
            "snippet": "font-family: ' Source Sans ', serif",
        }
        findings.write_text(json.dumps([padded_item]), encoding="utf-8")
        text = self.check().read_text(encoding="utf-8")

        self.assertTrue((self.root / "detector-ran").is_file())
        second_attempt = text.split("## Attempt 2", 1)[1].split("## Impeccable detect", 1)[1]
        self.assertIn("Font report", second_attempt)
        self.assertNotIn(
            "Borrow conflict: the reference's frozen fingerprint.json uses this font:",
            second_attempt,
        )

    def test_check_does_not_mark_a_different_font_spacing_as_borrowed(self):
        item = {
            "name": "Font report",
            "severity": "warning",
            "file": "index.html",
            "snippet": "font-family: Source Sans, serif",
        }
        findings = self.root / "findings.json"
        findings.write_text(json.dumps([item]), encoding="utf-8")
        self.write_engine(
            f"#!{sys.executable}\nfrom pathlib import Path\nimport json\n"
            f"print(Path({str(findings)!r}).read_text())\n"
        )
        projections = (
            fp.page_fields(
                [{"value": '" Source Sans ", Arial', "share": 1}],
                fp.CAPTURE_FIELDS["type"]["families"],
            ),
            fp.page_fields(
                [{"value": '"Source Sans", Arial', "share": 1}],
                fp.CAPTURE_FIELDS["type"]["families"],
            ),
        )
        expected = (0, 1)
        for families, mark_count in zip(projections, expected, strict=True):
            reference = json.loads((self.kit / "fingerprint.json").read_text())
            reference["type"]["families"] = families
            (self.kit / "fingerprint.json").write_text(json.dumps(reference), encoding="utf-8")
            digests = {
                name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
                for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
            }
            (self.kit / "kit.json").write_text(
                json.dumps({"piggyback": __version__, "artifacts": digests}), encoding="utf-8"
            )
            text = self.check().read_text(encoding="utf-8")
            self.assertEqual(text.count("Borrow conflict:"), mark_count)
            self.assertEqual(text.count("Font report (warning) at index.html:"), 1)

        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": "Source Sans", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        self.write_engine(
            f"#!{sys.executable}\nimport json\n"
            "print(json.dumps([{'name':'Overused font: Source  Sans', "
            "'severity':'warning', 'file':'index.html', 'snippet':'Source  Sans'}]))\n"
        )

        text = self.check().read_text(encoding="utf-8")

        self.assertIn("All 1 listed.", text)
        self.assertNotIn(
            "Borrow conflict: the reference's frozen fingerprint.json uses this font:", text
        )

    def test_check_marks_only_exact_complete_source_sans_tokens(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": "Source Sans", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        accepted = (
            "font-family: 'Source Sans', serif",
            'font-family: "Source Sans", serif',
            "font-family: Source Sans, serif",
            "font-family: source sans, serif",
        )
        rejected = (
            "font-family: ' Source Sans ', serif",
            "font-family: 'Source\u00a0Sans', serif",
            "font-family: 'Source\u200bSans', serif",
            "font-family: 'Source  Sans', serif",
            "font-family: 'Source Sans Pro', serif",
            "font-family: 'Source Sans",
            "font-family: 'Source Sans'.fallback, serif",
        )
        items = [
            {"name": f"Font {i}", "severity": "warning", "file": "index.html", "snippet": value}
            for i, value in enumerate((*accepted, *rejected))
        ]
        self.write_engine(
            f"#!{sys.executable}{chr(10)}import json{chr(10)}"
            f"print(json.dumps({json.dumps(items)})){chr(10)}"
        )
        text = self.check().read_text(encoding="utf-8")
        mark = "Borrow conflict: the reference's frozen fingerprint.json uses this font:"
        self.assertEqual(text.count(mark), len(accepted))
        for index, _value in enumerate((*accepted, *rejected)):
            section = text.split(f"Font {index} (warning)", 1)[1].split("\n```", 1)[1]
            self.assertEqual(section.startswith(f"\n{mark}"), index < len(accepted))

    def test_check_does_not_mark_colour_beyond_display_cut_after_spaces(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["palette"]["text"] = [{"value": "#ffffff", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        snippet = "a" * 110 + " " * 10 + "#fff"
        finding = {
            "name": "Colour",
            "severity": "warning",
            "file": "index.html",
            "snippet": snippet,
        }
        self.write_engine(
            f"#!{sys.executable}{chr(10)}import json{chr(10)}"
            f"print(json.dumps([{finding!r}])){chr(10)}"
        )

        text = self.check().read_text(encoding="utf-8")

        self.assertIn("All 1 listed.", text)
        self.assertIn(
            "```page-data"
            + chr(10)
            + "Colour (warning) at index.html: "
            + snippet[: kit.TEXT_MAX].rstrip()
            + chr(10)
            + "```",
            text,
        )
        self.assertNotIn("#fff", text.split("## Impeccable detect", 1)[1].split("## ", 1)[0])
        self.assertNotIn("Possible borrow conflict", text)

    def test_check_marks_colour_ending_at_display_cut_after_spaces(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["palette"]["text"] = [{"value": "#ffffff", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        visible_length = kit.TEXT_MAX
        prefix = "a" * (visible_length - 8) + " " * 4
        snippet = prefix + "#fff"
        shown = kit._page_text(snippet, kit.TEXT_MAX, preserve_spaces=True)
        lookahead = kit._page_text(snippet, kit.TEXT_MAX + 32, preserve_spaces=True)
        self.assertEqual(shown, lookahead[: len(shown)])
        finding = {
            "name": "Colour",
            "severity": "warning",
            "file": "index.html",
            "snippet": snippet,
        }
        self.write_engine(
            f"#!{sys.executable}{chr(10)}import json{chr(10)}"
            f"print(json.dumps([{finding!r}])){chr(10)}"
        )

        text = self.check().read_text(encoding="utf-8")

        self.assertEqual(len(prefix + "#fff"), visible_length)
        self.assertIn(
            "```page-data"
            + chr(10)
            + "Colour (warning) at index.html: "
            + snippet
            + chr(10)
            + "```",
            text,
        )
        self.assertIn(
            "Possible borrow conflict: the reference's frozen fingerprint.json uses this colour:",
            text,
        )
        self.assertIn("```page-data" + chr(10) + "#ffffff" + chr(10) + "```", text)
        self.assertIn("#fff", text)

    def test_colour_window_starts_after_the_displayed_leading_trim(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["palette"]["text"] = [{"value": "#ffffff", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        cases = (
            ("spaces_hex_after_116", " " * 60 + "x" * 116 + "#fff", True),
            ("spaces_hex_after_60", " " * 118 + "x" * 60 + "#fff", True),
            ("spaces_hex", " " * 300 + "#fff", True),
            ("tabs_rgb", "\t" * 300 + "rgb(255 255 255)", True),
            ("spaces_hex_at_cut", " " * 300 + "x" * 116 + "#fff", True),
            ("spaces_hex_past_cut", " " * 300 + "x" * 117 + "#fff", False),
        )
        findings = [
            {"name": name, "severity": "warning", "file": "index.html", "snippet": snippet}
            for name, snippet, _ in cases
        ]
        (self.engine.parent / "count").write_text(str(len(findings)))
        self.write_engine(
            f"#!{sys.executable}{chr(10)}import json{chr(10)}"
            f"print(json.dumps({findings!r})){chr(10)}"
        )

        text = self.check().read_text(encoding="utf-8")
        self.assertEqual(text.count("Possible borrow conflict:"), 5)
        for index, (name, snippet, marked) in enumerate(cases):
            with self.subTest(name=name):
                block = text.split(f"{name} (warning) at index.html: ", 1)[1].split("\n```", 1)[0]
                self.assertEqual(
                    block,
                    kit._page_text(snippet, kit.TEXT_MAX, preserve_spaces=True),
                )
                section = text.split(f"{name} (warning)", 1)[1]
                if index + 1 < len(cases):
                    section = section.split(f"{cases[index + 1][0]} (warning)", 1)[0]
                self.assertEqual("Possible borrow conflict:" in section, marked)
                self.assertEqual(section.count("```page-data\n#ffffff\n```"), int(marked))

    def test_projected_quoted_font_stack_does_not_create_borrow_conflict(self):
        finding = {"name": "Primary font: Inter", "severity": "x"}
        for stack, marked in (
            ('"Acme, Inter, Display", Arial', False),
            ("Inter, Arial", True),
            ('Inter, "O\\"Brien", Arial', True),
        ):
            with self.subTest(stack=stack):
                reference = {
                    "type": {
                        "families": fp.page_fields(
                            [{"value": stack, "share": 1}], fp.CAPTURE_FIELDS["type"]["families"]
                        )
                    }
                }
                output = kit._finding(finding, Path("."), reference)
                self.assertEqual("Borrow conflict" in output, marked)

    def test_each_opaque_colour_and_primary_font_form_is_matched(self):
        family = "Source Sans"
        reference = {"type": {"families": [{"value": family, "share": 1}]}}
        abstain = (
            "Source Sans\u200bPro",
            "Source Sans\u2060Pro",
            "Source Sans\u00adPro",
            "Source Sans\ufeffPro",
            "Adobe\u200bSource Sans",
            "untrusted\u200bprefix: Source Sans, serif",
            "Source Sans" + chr(92) + "-Pro",
            '"A\\" Source Sans"',
            "it's here; font-family: ' Source Sans ', serif",
            "it's here; font-family: 'Source Sans', serif",
            "Source Sans\u00a0Pro",
            "Source Sans\tPro",
            "Overused font: mona sans #FFF",
            "x " + " " * (kit.TEXT_MAX - len(family) - 2) + family,
            "x," + " " * (kit.TEXT_MAX - len(family) - 2) + family,
            "x" * 93 + ", Source Sans" + " " * 34 + "Pro, serif",
        )
        for text in abstain:
            with self.subTest(text=text):
                item = {"name": "Font report", "severity": "warning", "snippet": text}
                output = kit._finding(item, self.root, reference)
                self.assertEqual(output.count("Borrow conflict:"), 0)

        for text in (
            "font-family: Source Sans, serif",
            "font-family: 'Source Sans', serif",
            'font-family: "Source Sans", Arial',
        ):
            with self.subTest(text=text):
                item = {"name": "Font report", "severity": "warning", "snippet": text}
                output = kit._finding(item, self.root, reference)
                self.assertEqual(output.count("Borrow conflict:"), 1)

        item = {"name": "Font report", "severity": "warning", "snippet": "Source Sans Pro"}
        self.assertEqual(kit._finding(item, self.root, reference).count("Borrow conflict:"), 0)

        reference = {
            "type": {"families": [{"value": "Mona Sans, Arial, sans-serif", "share": 1}]},
            "palette": {"text": [{"value": "#ffffff", "share": 1}]},
        }
        cases = (
            ("selector: #fff-panel", False),
            ("id: #fffffficon", False),
            ("selector: #fff_x", False),
            ("id: #ffffff\u00e9", False),
            # A backslash starts an escape, so the token goes on: the old IE hack isn't #fff.
            ("color: #fff\\9;", False),
            ("color: RGB(255, 255, 255)", True),
            ("color: Rgba(255, 255, 255, 1)", True),
            ("color: rgb(255, 255, 255)", True),
            ("color: notrgb(255, 255, 255)", False),
            ("color: --rgb(255, 255, 255)", False),
            ("color: --myrgb(255,255,255)", False),
            ("color: x_rgb(255, 255, 255)", False),
            ("color: \u00e9rgb(255, 255, 255)", False),
            ("color:rgb(255, 255, 255)", True),
            ("border: 1px solid rgb(255,255,255)", True),
            ("(rgb(255, 255, 255))", True),
            ("border: 1px solid#fff", True),
            ("background: url(a.png)#fff", True),
            ("color: #ffffff;", True),
            ("color: #fff;", True),
            ("color: #FFF)", True),
            ("#FFF", True),
            ("#ffffff", True),
            ("rgb(255, 255, 255)", True),
            ("rgba(255, 255, 255, 1)", True),
            ("Overused font: mona sans", True),
            ("rgba(255, 255, 255, 0)", False),
            ("#ffffff80", False),
            ("Overused font: arial", False),
            ("color: #rgb(255, 255, 255)", False),
            ("--\\!rgb(255, 255, 255)", False),
            ("color: \\rgb(255, 255, 255)", False),
        )
        for value, marked in cases:
            with self.subTest(value=value):
                output = kit._finding(
                    {"name": value, "severity": "warning", "file": "index.html", "snippet": ""},
                    self.root,
                    reference,
                )
                marks = sum(
                    output.count(label)
                    for label in ("Borrow conflict:", "Possible borrow conflict:")
                )
                self.assertEqual(marks, int(marked))

    def test_font_borrow_marks_require_plain_complete_family_items(self):
        family = "Source Sans"
        reference = {"type": {"families": [{"value": family, "share": 1}]}}
        abstain = (
            "Source Sans" + chr(0x200B) + "Pro",
            "Source Sans" + chr(0x2060) + "Pro",
            "Source Sans" + chr(0x00AD) + "Pro",
            "Source Sans" + chr(0xFEFF) + "Pro",
            "Adobe" + chr(0x200B) + "Source Sans",
            "untrusted" + chr(0x200B) + "prefix: Source Sans, serif",
            "Source Sans" + chr(92) + "-Pro",
            '"A\\" Source Sans"',
            "it's here; font-family: ' Source Sans ', serif",
            "it's here; font-family: 'Source Sans', serif",
            "Source Sans" + chr(0x00A0) + "Pro",
            "Source Sans\tPro",
            "Overused font: mona sans #FFF",
            "x," + " " * (kit.TEXT_MAX - len(family) - 2) + family,
            "x" * 93 + ", Source Sans" + " " * 34 + "Pro, serif",
        )
        for text in abstain:
            with self.subTest(text=text):
                item = {"name": "Font report", "severity": "warning", "snippet": text}
                self.assertEqual(
                    kit._finding(item, self.root, reference).count("Borrow conflict:"), 0
                )
        for text in (
            "font-family: Source Sans, serif",
            "font-family: 'Source Sans', serif",
            'font-family: "Source Sans", Arial',
        ):
            with self.subTest(text=text):
                item = {"name": "Font report", "severity": "warning", "snippet": text}
                self.assertEqual(
                    kit._finding(item, self.root, reference).count("Borrow conflict:"), 1
                )
        item = {"name": "Font report", "severity": "warning", "snippet": "Source Sans Pro"}
        self.assertEqual(kit._finding(item, self.root, reference).count("Borrow conflict:"), 0)

        # A negative begins from the same accepted frozen family and changes only the name.
        reference["type"]["families"] = [{"value": "Mona Sans", "share": 1}]
        positive = {"name": "Overused font: mona sans", "severity": "warning", "snippet": ""}
        self.assertEqual(kit._finding(positive, self.root, reference).count("Borrow conflict:"), 1)
        negative = {**positive, "name": "Overused font: mona sans #FFF"}
        self.assertEqual(kit._finding(negative, self.root, reference).count("Borrow conflict:"), 0)

        reference["type"]["families"] = [{"value": "Source Sans", "share": 1}]
        self.assertEqual(
            kit._finding(
                {**positive, "name": "Overused font: Source Sans. Pro"},
                self.root,
                {"type": {"families": [{"value": "Source Sans", "share": 1}]}},
            ).count("Borrow conflict:"),
            0,
        )
        self.assertEqual(
            kit._finding(
                {**positive, "name": "Overused font: Source Sans: Pro"},
                self.root,
                {"type": {"families": [{"value": "Source Sans", "share": 1}]}},
            ).count("Borrow conflict:"),
            0,
        )
        reference["type"]["families"] = [{"value": "Mona Sans", "share": 1}]
        quoted = "Overused font: " + "x" * 90 + ", 'Mona Sans'"
        self.assertLess(len(quoted), kit.TEXT_MAX)
        self.assertEqual(
            kit._finding({**positive, "name": quoted}, self.root, reference).count(
                "Borrow conflict:"
            ),
            1,
        )
        cut = "Overused font: " + "x" * 90 + ", 'Mona Sans'" + " " * 30
        self.assertEqual(len(kit._page_text(cut, kit.TEXT_MAX, preserve_spaces=True)), 118)
        # The rule says "padding is not a cut": this visible item is complete.
        self.assertEqual(
            kit._finding({**positive, "name": cut}, self.root, reference).count("Borrow conflict:"),
            1,
        )
        # The whole item, closing quote included, must end inside the displayed text.
        for closing_column, expected in ((119, 1), (120, 1), (121, 0)):
            name = "Overused font: " + "x" * (closing_column - 28) + ", 'Mona Sans', "
            name += "x" * (kit.TEXT_MAX + 5)
            with self.subTest(closing_column=closing_column):
                self.assertTrue(name[:closing_column].endswith("'Mona Sans'"))
                self.assertEqual(
                    kit._finding({**positive, "name": name}, self.root, reference).count(
                        "Borrow conflict:"
                    ),
                    expected,
                )

    def test_font_marks_keep_each_existing_family_list_source(self):
        reference = {"type": {"families": [{"value": "Inter", "share": 1}]}}
        cases = (
            ({"name": "inter display", "snippet": ""}, "Inter Display", 1),
            ({"name": "Primary font: Inter", "snippet": ""}, "Inter", 1),
            ({"name": "Font report", "snippet": "Primary font: Inter"}, "Inter", 1),
            ({"name": "Font report", "snippet": "font-family: Inter, serif"}, "Inter", 1),
        )
        for item, family, expected in cases:
            with self.subTest(item=item, expected=expected):
                output = kit._finding(
                    {"severity": "warning", "file": "index.html", **item},
                    self.root,
                    {"type": {"families": [{"value": family, "share": 1}]}},
                )
                self.assertEqual(output.count("Borrow conflict:"), expected)

        inside_string = {
            "name": "Font report",
            "severity": "warning",
            "file": "index.html",
            "snippet": "it's here; font-family: Inter, serif",
        }
        self.assertEqual(
            kit._finding(inside_string, self.root, reference).count("Borrow conflict:"), 0
        )

    def test_font_lists_use_strict_quote_aware_item_grammar(self):
        reference = {"type": {"families": [{"value": "Inter", "share": 1}]}}
        accepted = "font-family: Inter, serif"
        self.assertEqual(
            kit._finding({"name": "Font report", "snippet": accepted}, self.root, reference).count(
                "Borrow conflict:"
            ),
            1,
        )
        for snippet in (
            'font-family: Inter, "Display',
            'font-family: "Display; Text", Inter',
            'font-family: Inter, foo"bar, serif',
            "font-family: Inter, @serif",
        ):
            with self.subTest(snippet=snippet):
                self.assertEqual(
                    kit._finding(
                        {"name": "Font report", "snippet": snippet}, self.root, reference
                    ).count("Borrow conflict:"),
                    0,
                )

        for label in (
            "  font-family: Inter, serif",
            "Primary font: Inter ",
            " Overused font: Inter",
        ):
            with self.subTest(label=label):
                self.assertEqual(
                    kit._finding(
                        {"name": "Font report", "snippet": label}, self.root, reference
                    ).count("Borrow conflict:"),
                    1,
                )

    def test_font_parser_work_is_linear_per_field(self):
        reference = {"type": {"families": [{"value": "Inter", "share": 1}]}}
        text = ";font-family: Inter" * 64
        with (
            mock.patch("piggyback.kit._displayed_offset", wraps=kit._displayed_offset) as offset,
            mock.patch("piggyback.kit._page_text", wraps=kit._page_text) as page_text,
        ):
            output = kit._finding({"name": "Font report", "snippet": text}, self.root, reference)
        self.assertEqual(output.count("Borrow conflict:"), 1)
        self.assertEqual(offset.call_count, 2)
        self.assertEqual(page_text.call_count, 2)

    def test_font_display_helpers_run_once_per_field_with_800_matching_items(self):
        reference = {"type": {"families": [{"value": "Inter", "share": 1}]}}
        name = "Overused font: " + "x" * kit.TEXT_MAX + ", Inter" * 800
        snippet = ";font-family: Inter" * 800
        with (
            mock.patch("piggyback.kit._displayed_offset", wraps=kit._displayed_offset) as offset,
            mock.patch("piggyback.kit._page_text", wraps=kit._page_text) as page_text,
        ):
            output = kit._finding({"name": name, "snippet": snippet}, self.root, reference)
        # Only the snippet's first list is inside the display; all 800 name items are past the cut.
        self.assertEqual(output.count("Borrow conflict:"), 1)
        self.assertEqual(offset.call_count, 2)
        self.assertEqual(page_text.call_count, 2)

    def test_font_quote_scan_visits_linear_characters(self):
        class Counted(str):
            visits = 0

            def __getitem__(self, key):
                part = str.__getitem__(self, key)
                Counted.visits += len(part)
                return part

        text = ";font:x" * 8000
        original = kit._scan_family_snippet
        reference = {"type": {"families": [{"value": "Inter", "share": 1}]}}
        with mock.patch.object(
            kit,
            "_scan_family_snippet",
            side_effect=lambda snippet, leading: original(Counted(snippet), leading),
        ):
            lists = kit._snippet_family_lists(text)
            output = kit._finding({"name": "Font report", "snippet": text}, self.root, reference)
        self.assertEqual([item[1:] for item in lists], [("x", 7 * n + 6) for n in range(8000)])
        self.assertEqual(output.count("Borrow conflict:"), 0)
        # Every character read or sliced counts; a prefix rescan or suffix copy per label is n**2.
        # Two scans ran (the lists above, then _finding): at most 4 x the field length each.
        self.assertLessEqual(Counted.visits, 2 * 4 * len(text))

    def test_check_font_marks_table_through_the_detector(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": "Inter", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )

        def closing_quote_at(column):
            name = "Overused font: " + "x" * (column - 24) + ", 'Inter', " + "y" * kit.TEXT_MAX
            self.assertEqual(name.index("'Inter'") + len("'Inter'"), column)
            return name

        limit = kit.TEXT_MAX
        cases = (
            # Sol S2-R34-01: an unclosed quote or `;` inside quotes abstains; the control marks.
            ("Font report", 'font-family: Inter, "Display', 0),
            ("Font report", 'font-family: "Display; Text", Inter', 0),
            ("Font report", "font-family: Inter, serif", 1),
            # Sol S2-R34-03 / Opus S2-R34-L01: padding is not a cut.
            ("Font report", "  font-family: Inter, serif", 1),
            ("Primary font: Inter ", "", 1),
            (" Overused font: Inter", "", 1),
            # A real cut: the item marks only when its closing quote is displayed.
            (closing_quote_at(limit - 1), "", 1),
            (closing_quote_at(limit), "", 1),
            (closing_quote_at(limit + 1), "", 0),
            # Round 33, unchanged (the full set is in
            # test_font_borrow_marks_require_plain_complete_family_items).
            ("Overused font: Inter. Pro", "", 0),
            ("Font report", "font-family: 'Inter', serif", 1),
        )
        items = [
            {"name": name, "severity": "warning", "file": f"case-{n:02d}.html", "snippet": snippet}
            for n, (name, snippet, _) in enumerate(cases)
        ]
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps({json.dumps(items)}))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        starts = [text.find(f" at case-{n:02d}.html:") for n in range(len(cases))]
        mark = (
            "Borrow conflict: the reference's frozen fingerprint.json uses this font:\n"
            "```page-data\nInter\n```"
        )
        for n, (name, snippet, expected) in enumerate(cases):
            with self.subTest(name=name, snippet=snippet):
                self.assertEqual(text.count(f" at case-{n:02d}.html:"), 1)
                block = text[starts[n] : starts[n + 1] if n + 1 < len(cases) else len(text)]
                self.assertEqual(block.count("Borrow conflict:"), expected)
                self.assertEqual(block.count(mark), expected)
        self.assertEqual(text.count("Borrow conflict:"), 7)

    def test_check_reads_a_family_label_after_a_spaced_semicolon_or_brace(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": "Inter", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        cases = (
            # Round 35 B3: a space after `;` or `{` is ordinary CSS; 1eade27 read `[;{][ ]*`.
            ("h1 { font-family: Inter, sans-serif; font-weight: 700; }", 1),
            ("color: red; font-family: Inter, serif", 1),
            ("body { font-family: Inter; }", 1),
            ("a;  font: Inter", 1),
            ("color: red;font-family: Inter", 1),
            # Opus S2-R35-02: a `;` inside an open quote is not a separator, spaced or not.
            ("it's here;font-family: Inter, serif", 0),
            ("its here;font-family: Inter, serif", 1),
            ("it's here; font-family: Inter, serif", 0),
            ("its here; font-family: Inter, serif", 1),
        )
        items = [
            {
                "name": "Font report",
                "severity": "warning",
                "file": f"case-{n:02d}.html",
                "snippet": s,
            }
            for n, (s, _) in enumerate(cases)
        ]
        self.write_engine(
            f"#!{sys.executable}\nimport json\nprint(json.dumps({json.dumps(items)}))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        starts = [text.find(f" at case-{n:02d}.html:") for n in range(len(cases))]
        for n, (snippet, expected) in enumerate(cases):
            with self.subTest(snippet=snippet):
                self.assertEqual(text.count(f" at case-{n:02d}.html:"), 1)
                block = text[starts[n] : starts[n + 1] if n + 1 < len(cases) else len(text)]
                self.assertEqual(block.count("Borrow conflict:"), expected)
        self.assertEqual(text.count("Borrow conflict:"), 7)

    def test_same_tag_and_text_at_different_paths_is_not_a_fixed_pin(self):
        shared = (
            "Ship faster with one design kit for every page you build, "
            "measured against the reference page"
        )[:80]
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        first = json.loads(json.dumps(build))
        first["anchors"]["heading"].update(
            text=shared,
            path="html:1>body:1>header:1>h1:1",
            box={"x": 80, "y": 80, "width": 520, "height": 44},
        )
        second = json.loads(json.dumps(first))
        second["anchors"]["heading"] = {
            **json.loads(json.dumps(ref["anchors"]["heading"])),
            "text": shared,
            "path": "html:1>body:1>main:1>h1:1",
        }
        one = kit.compare(ref, first, set())
        moved = kit.compare(ref, second, set(one["open"]), one["anchors"])
        self.assertIn("heading_type", moved["uncomparable"])
        self.assertNotIn("heading_type", moved["fixed"])
        same_build = json.loads(json.dumps(second))
        same_build["anchors"]["heading"]["path"] = first["anchors"]["heading"]["path"]
        same = kit.compare(ref, same_build, set(one["open"]), one["anchors"])
        self.assertIn("heading_type", same["fixed"])

    def _deep_anchor_attempt(self, path, prior=True):
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        build["anchors"]["heading"].update(
            text="Ship faster with one design kit for every page you build, "
            "measured against the reference page"[:80],
            path=path,
        )
        first = kit.compare(ref, build, set())
        current = json.loads(json.dumps(ref))
        current["anchors"]["heading"].update(text=build["anchors"]["heading"]["text"], path=path)
        history = first["anchors"] if prior else None
        return kit.compare(ref, current, set(first["open"]), history)

    def test_repeated_anchor_is_uncomparable(self):
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        first = kit.compare(ref, build, set())
        current = json.loads(json.dumps(ref))
        anchor = current["anchors"]["heading"]
        anchor["text"] = build["anchors"]["heading"]["text"]
        prior = kit._anchor_digests(current)
        unflagged_digest = prior["heading_type"]
        anchor["repeated"] = True

        result = kit.compare(ref, current, set(first["open"]), prior)

        self.assertEqual(result["anchors"]["heading_type"], unflagged_digest)
        self.assertNotIn("heading_type", result["fixed"])
        self.assertIn("heading_type", result["uncomparable"])
        self.assertIn(
            "- Heading: can't compare. Another build element has the same tag and text, "
            "so the check can't tell it is the same element.\n",
            result["diffs"],
        )

    def test_repeated_anchor_with_unchanged_digest_is_uncomparable(self):
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        first = kit.compare(ref, build, set())
        current = json.loads(json.dumps(ref))
        anchor = current["anchors"]["heading"]
        anchor["text"] = build["anchors"]["heading"]["text"]
        anchor["repeated"] = True
        prior = kit._anchor_digests(current)

        result = kit.compare(ref, current, set(first["open"]), prior)

        self.assertEqual(result["anchors"]["heading_type"], prior["heading_type"])
        self.assertNotIn("heading_type", result["fixed"])
        self.assertIn("heading_type", result["uncomparable"])
        self.assertIn("same tag and text", result["diffs"])

    def test_repeated_anchor_on_a_never_open_pin_adds_no_note(self):
        ref = fp.load(FIXTURES / "ref.json")
        build = json.loads(json.dumps(ref))
        build["anchors"]["heading"]["repeated"] = True

        result = kit.compare(ref, build, set())

        self.assertNotIn("heading_type", result["fixed"])
        self.assertNotIn("heading_type", result["uncomparable"])
        self.assertNotIn("same tag and text", result["diffs"])

    def test_unflagged_anchor_still_counts_as_fixed(self):
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        first = kit.compare(ref, build, set())
        current = json.loads(json.dumps(ref))
        current["anchors"]["heading"]["text"] = build["anchors"]["heading"]["text"]

        result = kit.compare(ref, current, set(first["open"]), kit._anchor_digests(current))

        self.assertIn("heading_type", result["fixed"])
        self.assertNotIn("heading_type", result["uncomparable"])

    def test_normalized_eighty_code_point_label_keeps_anchor_comparable(self):
        label = "a" * 40 + " " + "b" * 40 + "tail"
        changed = label.replace(" ", " \u200b", 1)
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        visible = " ".join(label.split())[:80]
        ref["anchors"]["heading"].update(text=label, kept=visible)
        ref["anchors"]["heading"] = fp.page_fields(ref["anchors"]["heading"], fp.ANCHOR_FIELDS)
        build["anchors"]["heading"].update(text=label, kept=visible)
        build["anchors"]["heading"] = fp.page_fields(build["anchors"]["heading"], fp.ANCHOR_FIELDS)
        first = kit.compare(ref, build, set())
        self.assertIn("heading_type", first["open"])
        current = json.loads(json.dumps(ref))
        current["anchors"]["heading"].update(
            text=changed, kept=" ".join(changed.replace("\u200b", " ").split())[:80]
        )
        current["anchors"]["heading"] = fp.page_fields(
            current["anchors"]["heading"], fp.ANCHOR_FIELDS
        )
        self.assertNotIn("repeated", current["anchors"]["heading"])
        prior = kit._anchor_digests(build)
        result = kit.compare(ref, current, set(first["open"]), prior)
        self.assertEqual(result["anchors"]["heading_type"], prior["heading_type"])
        self.assertIn("heading_type", result["fixed"])
        self.assertNotIn("heading_type", result["uncomparable"])

    def test_normalized_label_digest_tracks_eightieth_visible_character(self):
        first_label = "a" * 39 + " " + "b" * 39 + "X" + "tail"
        changed_label = first_label.replace(" ", " \u200b", 1).replace("X", "Y", 1)
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        visible = " ".join(first_label.split())[:80]
        ref["anchors"]["heading"].update(text=first_label, kept=visible)
        ref["anchors"]["heading"] = fp.page_fields(ref["anchors"]["heading"], fp.ANCHOR_FIELDS)
        build["anchors"]["heading"].update(text=first_label, kept=visible)
        build["anchors"]["heading"] = fp.page_fields(build["anchors"]["heading"], fp.ANCHOR_FIELDS)
        first = kit.compare(ref, build, set())
        self.assertIn("heading_type", first["open"])
        current = json.loads(json.dumps(ref))
        current["anchors"]["heading"].update(
            text=changed_label,
            kept=" ".join(changed_label.replace("\u200b", " ").split())[:80],
        )
        current["anchors"]["heading"] = fp.page_fields(
            current["anchors"]["heading"], fp.ANCHOR_FIELDS
        )
        result = kit.compare(ref, current, set(first["open"]), kit._anchor_digests(build))
        self.assertNotEqual(
            ref["anchors"]["heading"]["text_digest"],
            current["anchors"]["heading"]["text_digest"],
        )
        self.assertNotIn("heading_type", result["fixed"])
        self.assertIn("heading_type", result["uncomparable"])

    def test_anchor_uncomparable_stays_tracked_until_a_later_check_compares_it(self):
        builds = [load("build.json")]
        builds[0]["anchors"]["heading"]["repeated"] = True
        repeated = json.loads(json.dumps(load("ref.json")))
        repeated["anchors"]["heading"]["repeated"] = True
        second = json.loads(json.dumps(load("build.json")))
        second["anchors"]["heading"] = json.loads(json.dumps(repeated["anchors"]["heading"]))
        builds.extend((second, load("ref.json"), load("ref.json")))
        outputs = []
        with mock.patch.object(kit, "CAP", 4):
            for build in builds:
                with mock.patch("piggyback.kit.write_measure", side_effect=write_data(build)):
                    kit.check(self.kit, BUILD, allow_loopback=True)
                outputs.append(
                    (self.kit / "CHECK.md").read_text(encoding="utf-8").split("## Attempt ")[-1]
                )

        self.assertRegex(outputs[0], r"Still open: [^\n]*\bheading_type\b")
        self.assertIn("Uncomparable: heading_type", outputs[1])
        self.assertIn("Uncomparable: heading_type", outputs[2])
        self.assertNotIn("Fixed: heading_type", outputs[2])
        self.assertNotIn("Stop: no actionable gaps remain.", outputs[2])
        self.assertIn("can't compare this round", outputs[2])
        self.assertIn("Fixed: heading_type", outputs[3])
        self.assertIn("Stop: no actionable gaps remain.", outputs[3])

    def test_missing_anchor_after_repetition_keeps_first_unique_match_uncomparable(self):
        builds = [load("build.json"), load("ref.json"), load("ref.json"), load("ref.json")]
        path = "html:1>body:1>main:1>h1:1"
        label = builds[1]["anchors"]["heading"]["text"]
        builds[0]["anchors"]["heading"].update(path=path, text=label, repeated=True)
        builds[1]["anchors"]["heading"].update(path=path)
        builds[2]["anchors"]["heading"].update(path=path)
        builds[3]["anchors"]["heading"].update(path=path)
        builds[1]["anchors"].pop("heading")
        outputs = []
        with mock.patch.object(kit, "CAP", 4):
            for build in builds:
                with mock.patch("piggyback.kit.write_measure", side_effect=write_data(build)):
                    kit.check(self.kit, BUILD, allow_loopback=True)
                outputs.append(
                    (self.kit / "CHECK.md").read_text(encoding="utf-8").split("## Attempt ")[-1]
                )

        self.assertIn("heading_type", outputs[0])
        self.assertIn("Uncomparable: heading_type", outputs[1])
        self.assertIn("Uncomparable: heading_type", outputs[2])
        self.assertNotIn("Fixed: heading_type", outputs[2])
        self.assertIn("can't compare this round", outputs[2])
        self.assertIn("Fixed: heading_type", outputs[3])

    def test_formerly_repeated_anchor_becomes_baseline_before_it_can_be_fixed(self):
        builds = [load("build.json"), load("ref.json"), load("ref.json")]
        builds[0]["anchors"]["heading"].update(
            text=builds[1]["anchors"]["heading"]["text"], repeated=True
        )
        outputs = []
        with mock.patch.object(kit, "CAP", 3):
            for build in builds:
                with mock.patch("piggyback.kit.write_measure", side_effect=write_data(build)):
                    kit.check(self.kit, BUILD, allow_loopback=True)
                outputs.append(
                    (self.kit / "CHECK.md").read_text(encoding="utf-8").split("## Attempt ")[-1]
                )

        self.assertIn("Still open:", outputs[0])
        self.assertIn("heading_type", outputs[0])
        history, _ = kit._history(self.kit, kit_build_digest(BUILD))
        self.assertEqual(history[0].get("anchor_repeated"), ["heading_type"])
        self.assertIn("Uncomparable: heading_type", outputs[1])
        self.assertNotIn("Fixed: heading_type", outputs[1])
        self.assertNotIn("Stop: no actionable gaps remain.", outputs[1])
        self.assertIn("can't compare this round", outputs[1])
        self.assertIn("Fixed: heading_type", outputs[2])
        self.assertIn("Stop: no actionable gaps remain.", outputs[2])

    def test_tracked_anchor_compares_identity_on_every_candidate_fix(self):
        ref = load("ref.json")
        pages = []
        for index, (path, text) in enumerate(
            (
                ("html:1>body:1>header:1>h1:1", "Element A heading"),
                ("html:1>body:1>main:1>h1:1", "Element B heading"),
                ("html:1>body:1>aside:1>h2:1", "Element C heading"),
            )
        ):
            page = json.loads(json.dumps(load("build.json") if index == 0 else ref))
            page["anchors"]["heading"].update(path=path, text=text)
            pages.append(page)
        before, prior = set(), None
        results = []
        for page in pages:
            found = kit.compare(ref, page, before, prior)
            results.append(found)
            before = kit.tracked_differences(found)
            prior = found["anchors"]
        self.assertIn("heading_type", results[2]["uncomparable"])
        self.assertNotIn("heading_type", results[2]["fixed"])

    def test_missing_and_repeated_anchor_stays_tracked_until_same_element_returns(self):
        ref = load("ref.json")
        pages = []
        for data, path, text, repeated in (
            (load("build.json"), "html:1>body:1>header:1>h1:1", "A", False),
            (load("ref.json"), None, None, False),
            (load("ref.json"), "html:1>body:1>main:1>h1:1", "B", True),
            (load("ref.json"), "html:1>body:1>main:1>h1:1", "B", False),
            (load("ref.json"), "html:1>body:1>main:1>h1:1", "B", False),
        ):
            if path is None:
                data["anchors"].pop("heading", None)
            else:
                data["anchors"]["heading"].update(path=path, text=text, repeated=repeated)
            pages.append(data)
        before, prior, anchor_repeated = set(), None, set()
        results = []
        for page in pages:
            found = kit.compare(ref, page, before, prior, anchor_repeated)
            results.append(found)
            before = kit.tracked_differences(found)
            prior = found["anchors"]
            anchor_repeated = found["anchor_repeated"]
        self.assertIn("heading_type", results[1]["tracked"])
        self.assertIn("heading_type", results[2]["uncomparable"])
        self.assertNotIn("heading_type", results[3]["fixed"])
        self.assertIn("heading_type", results[3]["uncomparable"])
        self.assertIn("heading_type", results[4]["fixed"])

    def _projected_heading_attempt(self, extra):
        """A second attempt whose heading label, as the browser sent it, carries extra after its
        space. The prior attempt stored the same label without it, unflagged."""
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        first = kit.compare(ref, build, set())
        current = json.loads(json.dumps(ref))
        current["anchors"]["heading"]["text"] = build["anchors"]["heading"]["text"]
        current["anchors"]["heading"] = fp.page_fields(
            current["anchors"]["heading"], fp.ANCHOR_FIELDS
        )
        prior = kit._anchor_digests(current)
        sent = current["anchors"]["heading"]["text"].replace(" ", " " + extra, 1)
        kept = " ".join(sent.replace("\u200b", " ").split()) if extra == "\u200b" else sent
        raw = dict(current["anchors"]["heading"], text=sent, kept=kept)
        current["anchors"]["heading"] = fp.page_fields(raw, fp.ANCHOR_FIELDS)
        self.assertNotEqual(sent, build["anchors"]["heading"]["text"])
        return current["anchors"]["heading"], kit.compare(ref, current, set(first["open"]), prior)

    def test_anchor_digest_accepts_lone_surrogate_and_publishes_json(self):
        import tempfile

        from piggyback.measure import publish_json

        anchor = {"text": "before\ud83dafter"}
        projected = fp.page_fields(anchor, fp.ANCHOR_FIELDS)
        self.assertRegex(projected["text_digest"], r"^[0-9a-f]{16}$")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fingerprint.json"
            publish_json(path, {"anchors": {"heading": projected}})
            self.assertEqual(
                json.loads(path.read_text(encoding="utf-8")), {"anchors": {"heading": projected}}
            )

    def test_label_with_a_character_python_reads_as_unassigned_stays_a_different_label(self):
        # The browser's repeat check hides characters by its own Unicode version. One it kept and
        # this Python reads as unassigned must keep the two labels apart here too, so it becomes
        # U+FFFD, not a space. U+FDD0 is unassigned in every Unicode version: it stands in for one.
        anchor, result = self._projected_heading_attempt("\ufdd0")

        self.assertEqual(anchor["text"], "Build \ufffdfaster")
        self.assertNotIn("repeated", anchor)
        self.assertNotIn("heading_type", result["fixed"])
        self.assertIn("heading_type", result["uncomparable"])
        self.assertNotIn("same tag and text", result["diffs"])

    def test_unassigned_character_on_either_attempt_keeps_the_labels_apart(self):
        # Sol S2-R15-01: each label selected in turn. A label carrying the character never
        # matches the plain one, whichever attempt stored it.
        plain = {"tag": "h1", "text": "Buy now", "path": "html:1>body:1>h1:1"}
        marked = dict(plain, text="Buy now\ufdd0")
        stored = [fp.page_fields(anchor, fp.ANCHOR_FIELDS)["text"] for anchor in (plain, marked)]
        self.assertEqual(stored, ["Buy now", "Buy now\ufffd"])

    def test_newer_unicode_label_identity_survives_display_sanitization(self):
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        first = kit.compare(ref, build, set())
        raw_values = ("Buy now\U00010940", "Buy now\ufffd")

        for prior_index, current_index in ((0, 1), (1, 0)):
            with self.subTest(prior=raw_values[prior_index], current=raw_values[current_index]):
                prior_build = json.loads(json.dumps(ref))
                prior_build["anchors"]["heading"]["text"] = raw_values[prior_index]
                prior_digest = kit._anchor_digests(
                    {
                        "anchors": {
                            "heading": fp.page_fields(
                                prior_build["anchors"]["heading"], fp.ANCHOR_FIELDS
                            )
                        }
                    }
                )
                current = json.loads(json.dumps(ref))
                current["anchors"]["heading"]["text"] = raw_values[current_index]
                current["anchors"]["heading"] = fp.page_fields(
                    current["anchors"]["heading"], fp.ANCHOR_FIELDS
                )
                result = kit.compare(ref, current, set(first["open"]), prior_digest)

                self.assertEqual(current["anchors"]["heading"]["text"], "Buy now\ufffd")
                self.assertNotEqual(result["anchors"]["heading_type"], prior_digest["heading_type"])
                self.assertIn("heading_type", result["uncomparable"])
                self.assertNotIn("heading_type", result["fixed"])

    def test_unchanged_newer_unicode_label_identity_stays_equal(self):
        raw = "Buy now\U00010940"
        anchor = fp.page_fields(
            {"tag": "h1", "text": raw, "path": "html:1>body:1>h1:1"}, fp.ANCHOR_FIELDS
        )
        self.assertEqual(anchor["text"], "Buy now\ufffd")
        prior = kit._anchor_digests({"anchors": {"heading": anchor}})
        current = json.loads(json.dumps(anchor))
        self.assertEqual(kit._anchor_digests({"anchors": {"heading": current}}), prior)

    def test_display_unicode_version_does_not_change_digest_when_kept_label_matches(self):
        anchors = [
            {"tag": "h1", "path": "html:1>h1:1", "text": text, "text_digest": "0123456789abcdef"}
            for text in ("Buy now\ufffd", "Buy now\U0001fae8")
        ]
        digests = [kit._anchor_digests({"anchors": {"heading": anchor}}) for anchor in anchors]
        self.assertEqual(digests[0], digests[1])

    def test_distinct_text_digests_keep_anchor_identities_distinct(self):
        labels = ("Buy now\U0001fae8", "Buy now\U0001fae9")
        anchors = [
            {
                "tag": "h1",
                "path": "html:1>h1:1",
                "text": label,
                "text_digest": fp._anchor_text_digest({"text": label, "kept": label}),
            }
            for label in labels
        ]
        digests = [kit._anchor_digests({"anchors": {"heading": anchor}}) for anchor in anchors]
        self.assertNotEqual(digests[0], digests[1])

    def test_label_with_a_format_character_keeps_its_comparison(self):
        # A zero-width space is a format character in every Unicode version: the browser hides
        # it too, so its own repeat check stands and the label is the stored one.
        anchor, result = self._projected_heading_attempt("\u200b")

        self.assertEqual(anchor["text"], "Build faster")
        self.assertNotIn("repeated", anchor)
        self.assertIn("heading_type", result["fixed"])
        self.assertNotIn("heading_type", result["uncomparable"])

    def test_cut_anchor_path_is_uncomparable_with_prior_digest(self):
        path = "#cut>" + ">".join(["div:1"] * 30 + ["h1:1"])
        result = self._deep_anchor_attempt(path)
        self.assertNotIn("heading_type", result["fixed"])
        self.assertIn("heading_type", result["uncomparable"])
        self.assertIn(
            "- Heading: can't compare. The matched build element sits more than 32 levels deep, "
            "so the check can't tell it is the same element.\n",
            result["diffs"],
        )

    def test_cut_anchor_path_is_uncomparable_without_prior_digest(self):
        path = "#cut>" + ">".join(["div:1"] * 30 + ["h1:1"])
        result = self._deep_anchor_attempt(path, prior=False)
        self.assertNotIn("heading_type", result["fixed"])
        self.assertIn("heading_type", result["uncomparable"])
        self.assertIn(
            "can't compare. The matched build element sits more than 32 levels deep",
            result["diffs"],
        )

    def test_full_rooted_anchor_path_is_comparable(self):
        for path in ("html:1>body:1>main:1>h1:1", "html:1"):
            with self.subTest(path=path):
                result = self._deep_anchor_attempt(path)
                self.assertIn("heading_type", result["fixed"])

    def test_cut_marker_path_is_uncomparable_even_when_it_starts_at_html(self):
        path = "#cut>html:1>" + ">".join(["div:1"] * 29) + ">h1:1"
        result = self._deep_anchor_attempt(path)
        self.assertNotIn("heading_type", result["fixed"])
        self.assertIn("heading_type", result["uncomparable"])
        self.assertIn("more than 32 levels deep", result["diffs"])

    def test_32_step_rooted_path_without_marker_stays_comparable(self):
        path = "html:1>" + ">".join(["div:1"] * 30) + ">h1:1"
        self.assertIn("heading_type", self._deep_anchor_attempt(path)["fixed"])

    def test_pathless_anchor_remains_comparable(self):
        result = self._deep_anchor_attempt(None)
        self.assertIn("heading_type", result["fixed"])

    def test_cut_anchor_path_on_an_open_pin_stays_open_only(self):
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        build["anchors"]["heading"]["path"] = "#cut>" + ">".join(["div:1"] * 30 + ["h1:1"])
        anchor = fp.page_fields(build["anchors"]["heading"], fp.ANCHOR_FIELDS)
        self.assertIsNotNone(anchor["path"])
        self.assertIn("heading_type", kit._cut_anchor_concepts(build))

        result = kit.compare(ref, build, set())

        self.assertIn("heading_type", result["open"])
        self.assertNotIn("heading_type", result["uncomparable"])
        self.assertNotIn("32 levels deep", result["diffs"])

    def test_cut_anchor_path_on_a_never_open_pin_adds_no_note(self):
        ref = fp.load(FIXTURES / "ref.json")
        build = json.loads(json.dumps(ref))
        build["anchors"]["heading"]["path"] = "#cut>" + ">".join(["div:1"] * 30 + ["h1:1"])
        anchor = fp.page_fields(build["anchors"]["heading"], fp.ANCHOR_FIELDS)
        self.assertIsNotNone(anchor["path"])
        self.assertIn("heading_type", kit._cut_anchor_concepts(build))

        result = kit.compare(ref, build, set())

        self.assertNotIn("heading_type", result["open"])
        self.assertNotIn("heading_type", result["fixed"])
        self.assertNotIn("heading_type", result["uncomparable"])
        self.assertNotIn("32 levels deep", result["diffs"])

    def test_unnamed_step_anchor_path_is_uncomparable(self):
        path = "html:1>body:1>*:1>h1:1"
        for prior in (True, False):
            with self.subTest(prior=prior):
                result = self._deep_anchor_attempt(path, prior=prior)
                self.assertNotIn("heading_type", result["fixed"])
                self.assertIn("heading_type", result["uncomparable"])
                self.assertIn("too long or unusual to record", result["diffs"])

    def test_shadow_step_anchor_path_stays_comparable(self):
        path = "html:1>body:1>my-card:1>#shadow>h1:1"
        result = self._deep_anchor_attempt(path)
        self.assertIn("heading_type", result["fixed"])

    def test_colour_marks_require_a_complete_token_inside_the_snippet_cut(self):
        reference = {"palette": {"text": [{"value": "#ffffff", "share": 1}]}}
        for n in range(111, 118):
            with self.subTest(n=n):
                output = kit._finding(
                    {
                        "name": "Low contrast",
                        "severity": "low",
                        "file": "a.css",
                        "snippet": "x" * n + "#ffffff80",
                    },
                    self.root,
                    reference,
                )
                self.assertNotIn("Possible borrow conflict:", output)

        for snippet, marked in (
            ("x" * 113 + "#ffffff", True),
            ("#ffffff80", False),
            ("x" * 101 + " rgb(255, 255, 255)", True),
            ("x" * 102 + " rgb(255, 255, 255)", False),
        ):
            with self.subTest(snippet=snippet):
                output = kit._finding(
                    {
                        "name": "Low contrast",
                        "severity": "low",
                        "file": "a.css",
                        "snippet": snippet,
                    },
                    self.root,
                    reference,
                )
                self.assertEqual("Possible borrow conflict:" in output, marked)

    def test_font_marks_match_complete_case_insensitive_family_names(self):
        reference = {"type": {"families": [{"value": "serif", "share": 1}]}}
        for name, marked in (("sans-serif", False), ("inter display", False)):
            with self.subTest(name=name):
                output = kit._finding(
                    {"name": name, "severity": "warning", "file": "index.html", "snippet": ""},
                    self.root,
                    reference,
                )
                self.assertEqual("Borrow conflict:" in output, marked)
        reference["type"]["families"] = [{"value": "Inter Display", "share": 1}]
        output = kit._finding(
            {"name": "inter display", "severity": "warning", "file": "index.html", "snippet": ""},
            self.root,
            reference,
        )
        self.assertIn("Borrow conflict:", output)

    def test_font_mark_does_not_split_at_a_dot_followed_by_space(self):
        reference = {"type": {"families": [{"value": "Arial", "share": 1}]}}
        output = kit._finding(
            {
                "name": "Font finding",
                "severity": "warning",
                "file": "index.html",
                "snippet": "Primary font: Arial. Inter",
            },
            self.root,
            reference,
        )
        self.assertNotIn("Borrow conflict:", output)

    def test_borrow_marks_use_redacted_finding_text(self):
        reference = {
            "type": {"families": [{"value": "Inter", "share": 1}]},
            "palette": {"text": [{"value": "#ffffff", "share": 1}]},
        }
        cases = (
            ("see /srv/theme/#ffffff/x.css", False, False),
            ("see /srv/Inter/x.css", False, False),
            ("/srv/" + "a" * 118 + " #ffffff", True, False),
        )
        for snippet, colour, font in cases:
            with self.subTest(snippet=snippet):
                output = kit._finding(
                    {
                        "name": "Finding",
                        "severity": "warning",
                        "file": "index.html",
                        "snippet": snippet,
                    },
                    self.root,
                    reference,
                )
                self.assertEqual("Possible borrow conflict:" in output, colour)
                self.assertEqual("Borrow conflict:" in output, font)
                self.assertIn("[path]", output)

    def test_font_marks_require_a_complete_name_before_dots_and_cuts(self):
        reference = {"type": {"families": [{"value": "Inter", "share": 1}]}}
        cases = (
            ("Primary font: Inter.Display", False),
            ("Primary font: Foo.Inter", False),
            ("a" * 113 + ": Inter Display", False),
            ("a" * 112 + ": Inter.Display", False),
            ("Primary font: Inter", True),
            ("Primary font: Inter.", False),
            ("Primary font: Inter. Body: Arial", False),
            ("Primary font: Inter Display", False),
            ("Primary font is Inter", False),
        )
        for snippet, marked in cases:
            with self.subTest(snippet=snippet):
                output = kit._finding(
                    {
                        "name": "Font finding",
                        "severity": "warning",
                        "file": "index.html",
                        "snippet": snippet,
                    },
                    self.root,
                    reference,
                )
                self.assertEqual("Borrow conflict:" in output, marked)

    def test_font_marks_match_only_the_capped_snippet(self):
        reference = {"type": {"families": [{"value": "Inter", "share": 1}]}}
        finding = {
            "name": "Overused font",
            "severity": "warning",
            "file": "index.html",
            "snippet": "x " * (kit.TEXT_MAX // 2) + "Primary font: inter",
        }
        output = kit._finding(finding, self.root, reference)
        self.assertNotIn("Borrow conflict:", output)

        finding["snippet"] = "Primary font: inter"
        output = kit._finding(finding, self.root, reference)
        self.assertIn("Borrow conflict:", output)

    def test_font_marks_match_complete_families_in_name_or_snippet(self):
        reference = {"type": {"families": [{"value": "Inter", "share": 1}]}}
        cases = (
            ("Overused font", "Primary font: inter display", False),
            ("Overused font", "Primary font: google inter", False),
            ("Overused font", "Primary font: inter", True),
            ("Overused font", 'font-family: "Inter", sans-serif', True),
            ("Overused font: inter", "body text", True),
        )
        for name, snippet, marked in cases:
            with self.subTest(name=name, snippet=snippet):
                output = kit._finding(
                    {"name": name, "severity": "warning", "file": "index.html", "snippet": snippet},
                    self.root,
                    reference,
                )
                self.assertEqual("Borrow conflict:" in output, marked)

        reference["type"]["families"] = [{"value": "serif", "share": 1}]
        output = kit._finding(
            {
                "name": "Overused font",
                "severity": "warning",
                "file": "index.html",
                "snippet": "Primary font: sans-serif",
            },
            self.root,
            reference,
        )
        self.assertNotIn("Borrow conflict:", output)

        reference["type"]["families"] = [{"value": "Roboto", "share": 1}]
        output = kit._finding(
            {
                "name": "Overused font",
                "severity": "warning",
                "file": "index.html",
                "snippet": "Primary font: roboto",
            },
            self.root,
            reference,
        )
        self.assertIn("Borrow conflict:", output)

    def test_repeated_reference_font_stacks_get_one_mark(self):
        reference = {
            "type": {
                "families": [
                    {"value": "Mona Sans, sans-serif", "share": 1},
                    {"value": "Mona Sans, Arial", "share": 1},
                ]
            },
            "palette": {},
        }
        output = kit._finding(
            {
                "name": "Overused font: Mona Sans",
                "severity": "warning",
                "file": "index.html",
                "snippet": "",
            },
            self.root,
            reference,
        )
        self.assertEqual(output.count("Borrow conflict:"), 1)

    def test_large_warning_total_is_stored_within_history_bound(self):
        (self.engine.parent / "count").write_text("6", encoding="utf-8")
        with mock.patch.object(kit, "WARNINGS_TOTAL_MAX", 5):
            self.check()
            text = self.check().read_text(encoding="utf-8")
        self.assertIn("## Attempt 2", text)
        self.assertNotIn("could not be read", text)

    def test_canary_family_name_is_only_emitted_inside_page_data(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": "Canary Typeface", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        self.write_engine(
            f"#!{sys.executable}\nimport json\n"
            "print(json.dumps([{'name':'Overused font: canary typeface', "
            "'severity':'warning', 'file':'index.html', 'snippet':''}]))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        self.assertEqual(text.count("Canary Typeface"), 1)
        self.assertIn(
            "Borrow conflict: the reference's frozen fingerprint.json uses this font:", text
        )
        self.assertIn("```page-data\nOverused font: canary typeface", text)
        lines = text.splitlines()
        inside = False
        page_data = []
        outside = []
        for line in lines:
            if line.endswith("page-data") and line.startswith("```"):
                inside = True
                continue
            if inside and line.startswith("```"):
                inside = False
                continue
            (page_data if inside else outside).append(line)
        self.assertIn("Canary Typeface", "\n".join(page_data))
        self.assertNotIn("Canary Typeface", "\n".join(outside))
        self.assertIn("Borrow conflict", "\n".join(outside))
        self.assertNotIn("Borrow conflict", "\n".join(page_data))

    def test_marked_findings_keep_each_page_data_fence_on_a_whole_line(self):
        fingerprint = json.loads((self.kit / "fingerprint.json").read_text())
        fingerprint["type"]["families"] = [{"value": "Mona Sans", "share": 1}]
        (self.kit / "fingerprint.json").write_text(json.dumps(fingerprint))
        digests = {
            name: hashlib.sha256((self.kit / name).read_bytes()).hexdigest()
            for name in ("fingerprint.json", "DESIGN.md", "BRIEF.md", "MOTION.md")
        }
        (self.kit / "kit.json").write_text(
            json.dumps({"piggyback": __version__, "artifacts": digests})
        )
        self.write_engine(
            f"#!{sys.executable}\nimport json\n"
            "print(json.dumps([{'name':'Overused font: Mona Sans', 'severity':'warning', "
            "'file':'index.html', 'snippet':''}]))\n"
        )
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("matched in the build:", text)
        self.assertIn("Borrow conflict", text)
        for line in text.splitlines():
            if "page-data" in line:
                self.assertRegex(line, r"^`{3,}page-data$")

    def test_detect_text_never_shows_an_absolute_path(self):
        text = self.check().read_text(encoding="utf-8")
        self.assertNotIn("/home/brodey", text)
        self.assertNotIn(tempfile.gettempdir(), text)

    def test_a_finding_is_shown_by_its_path_relative_to_the_workspace(self):
        self.assertIn("at index.html", self.check().read_text(encoding="utf-8"))

    def test_a_malformed_history_starts_attempt_one_with_a_note(self):
        (self.kit / "CHECK.md").write_text(
            '# Check\n<!-- piggyback-check {"build": "%s", "attempts": "bad"} -->\n'
            % kit_build_digest(BUILD),
            encoding="utf-8",
        )
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("## Attempt 1", text)
        self.assertIn("could not be read", text)

    def test_a_history_naming_an_unknown_concept_is_malformed(self):
        state = {
            "build": kit_build_digest(BUILD),
            "attempts": [
                {"n": 1, "open": ["nope"], "fixed": [], "uncomparable": [], "warnings": 0}
            ],
        }
        (self.kit / "CHECK.md").write_text(
            f"# Check\n<!-- piggyback-check {json.dumps(state)} -->\n", encoding="utf-8"
        )
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("## Attempt 1", text)
        self.assertIn("could not be read", text)

    def test_uncomparable_items_are_named_and_block_the_all_clear(self):
        ref = load("ref.json")
        ref_without_nav = json.loads(json.dumps(ref))
        del ref_without_nav["anchors"]["nav"]
        text, _ = self.make_build(ref_without_nav)
        self.assertIn("Uncomparable: nav_type", text)
        self.assertNotIn("no actionable gaps remain", text)

    def test_an_open_difference_is_not_also_listed_as_uncomparable(self):
        build = load("ref.json")
        build["anchors"]["heading"].update(font_size="72px", line_height="normal")
        text, _ = self.make_build(build)
        self.assertRegex(text, r"Still open: [^\n]*heading_type")
        self.assertNotRegex(text, r"Uncomparable: [^\n]*heading_type")

    def test_the_all_clear_needs_no_open_and_no_uncomparable_items(self):
        text, _ = self.make_build(load("ref.json"))
        self.assertIn("Stop: no actionable gaps remain.", text)

    def test_kit_help_names_the_check_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            main(["kit", "--help"])
        self.assertIn("kit check", out.getvalue())

    def test_allow_loopback_help_says_what_it_lets_through(self):
        sentence = (
            "let this local URL be measured; the page may reach only its own address and port"
        )
        for argv in (["measure"], ["measure-list"], ["kit"], ["kit", "check"]):
            with self.subTest(argv=argv):
                done = subprocess.run(
                    [sys.executable, "-m", "piggyback", *argv, "--help"],
                    capture_output=True,
                    text=True,
                    cwd=Path(__file__).resolve().parent.parent,
                    timeout=60,
                )
                self.assertIn(sentence, " ".join(done.stdout.split()))

    def test_a_check_writes_no_home_path(self):
        self.check()
        for path in self.kit.rglob("*"):
            if path.is_file():
                self.assertNotIn(str(Path.home()), path.read_text(errors="ignore"))

    def write_history(self, attempts):
        state = {"build": kit_build_digest(BUILD), "attempts": attempts}
        (self.kit / "CHECK.md").write_text(
            f"# Check\n<!-- piggyback-check {json.dumps(state)} -->\n", encoding="utf-8"
        )

    def test_a_workspace_with_its_own_design_md_uses_the_kit_copy(self):
        (self.workspace / "DESIGN.md").write_text("workspace design", encoding="utf-8")
        self.write_engine(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "design = open(os.path.join(sys.argv[-1], 'DESIGN.md')).read()\n"
            "item = {'name': design, 'severity': 'warning', 'file': '', 'snippet': ''}\n"
            "print(json.dumps([item]))\n",
            encoding="utf-8",
        )
        text = self.check().read_text(encoding="utf-8")
        self.assertIn('name: "Reference"', text)
        self.assertNotIn("workspace design", text)
        self.assertIn("workspace DESIGN.md ignored; the kit's frozen DESIGN.md is used.", text)

    def test_a_workspace_that_is_the_kit_folder_itself_is_checked(self):
        text = self.check(workspace=self.kit).read_text(encoding="utf-8")
        self.assertIn("## Attempt 1", text)

    def test_a_write_error_names_the_file_and_no_temp_path(self):
        real_write = kit.tools.write_new_bytes

        def fail_for_index(path, data):
            if Path(path).name == "index.html":
                raise OSError(28, "No space left", str(path))
            return real_write(path, data)

        with mock.patch.object(kit.tools, "write_new_bytes", side_effect=fail_for_index):
            with self.assertRaises(ValueError) as caught:
                self.check()
        self.assertEqual(
            str(caught.exception), "index.html could not be written: this check can't run"
        )

    @unittest.skipIf(getattr(os, "geteuid", lambda: 1)() == 0, "root reads mode-0 files")
    def test_an_unreadable_workspace_file_is_skipped_and_counted(self):
        locked = self.workspace / "locked.html"
        locked.write_text("x", encoding="utf-8")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o600)
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("1 workspace files skipped", text)
        self.assertIn("## Attempt 1", text)

    def test_the_workspace_walk_stops_at_the_entry_bound(self):
        for i in range(50):
            (self.workspace / f"p{i}.html").write_text("x", encoding="utf-8")
        seen = []
        real_scandir = os.scandir

        class Counting:
            def __init__(self, listing):
                self.listing = listing

            def __enter__(self):
                self.listing.__enter__()
                return self

            def __exit__(self, *exc):
                return self.listing.__exit__(*exc)

            def __iter__(self):
                for entry in self.listing:
                    seen.append(entry.name)
                    yield entry

        def spy(path):  # counts only the workspace's listing; other scans (cleanup) pass through
            listing = real_scandir(path)
            if isinstance(path, (str, os.PathLike)) and Path(path) == self.workspace:
                return Counting(listing)
            return listing

        with (
            mock.patch.object(kit, "WORKSPACE_ENTRIES", 10),
            mock.patch.object(kit.os, "scandir", side_effect=spy),
        ):
            text = self.check().read_text(encoding="utf-8")
        self.assertIn("Impeccable: skipped: workspace too large", text)
        self.assertTrue(seen, "the spy must observe the workspace listing")
        self.assertLessEqual(len(seen), 11)

    def test_a_finding_that_names_the_staging_folder_shows_no_stage_path(self):
        self.write_engine(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            "item = {'name': 'n', 'severity': 'warning', 'file': '',\n"
            "        'snippet': '(' + sys.argv[-1] + '/a.html)'}\n"
            "print(json.dumps([item]))\n",
            encoding="utf-8",
        )
        text = self.check().read_text(encoding="utf-8")
        self.assertNotIn("a.html", text)
        self.assertIn("[path]", text)

    def test_a_root_design_md_folder_is_ignored_not_a_collision(self):
        (self.workspace / "DESIGN.md").mkdir()
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("workspace DESIGN.md ignored", text)
        self.assertIn("## Attempt 1", text)

    def test_a_root_design_md_over_the_byte_budget_is_ignored_and_impeccable_still_runs(self):
        (self.workspace / "DESIGN.md").write_text("x" * 100, encoding="utf-8")
        with mock.patch.object(kit, "WORKSPACE_MAX", 20):
            text = self.check().read_text(encoding="utf-8")
        self.assertIn("workspace DESIGN.md ignored", text)
        self.assertNotIn("skipped: workspace too large", text)
        self.assertIn(
            "Impeccable's own findings, a separate tool from Piggyback's reference check.", text
        )

    def test_the_cli_error_names_no_absolute_temp_path(self):
        full = OSError(28, "No space left", str(self.root / "stage" / "DESIGN.md"))
        err = io.StringIO()
        with mock.patch("piggyback.kit.write_measure", side_effect=fake_write_measure):
            with mock.patch.object(kit.tools, "write_new_bytes", side_effect=full):
                with contextlib.redirect_stderr(err):
                    code = main(
                        [
                            "kit",
                            "check",
                            "--kit",
                            str(self.kit),
                            "--build",
                            BUILD,
                            "--workspace",
                            str(self.workspace),
                            "--allow-loopback",
                        ]
                    )
        self.assertEqual(code, 1)
        self.assertIn("DESIGN.md could not be written", err.getvalue())
        self.assertNotIn(str(self.root), err.getvalue())

    def test_an_unreadable_workspace_subfolder_is_skipped_and_counted(self):
        locked = self.workspace / "locked"
        locked.mkdir()
        (locked / "a.html").write_text("x", encoding="utf-8")
        real_scandir = os.scandir

        def deny(path):
            if isinstance(path, (str, os.PathLike)) and Path(path) == locked:
                raise PermissionError(13, "denied", str(path))
            return real_scandir(path)

        with mock.patch.object(kit.os, "scandir", side_effect=deny):
            text = self.check().read_text(encoding="utf-8")
        self.assertIn("1 workspace files skipped", text)
        self.assertIn("## Attempt 1", text)

    def test_a_finding_outside_the_stage_shows_only_its_last_name(self):
        self.write_engine(
            f"#!{sys.executable}\n"
            "import json\n"
            "item = {'name': 'n', 'severity': 'warning', 'snippet': ''}\n"
            "item['file'] = '/elsewhere/deep/outside.html'\n"
            "print(json.dumps([item]))\n",
            encoding="utf-8",
        )
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("at outside.html", text)
        self.assertNotIn("/elsewhere", text)

    def test_relative_impeccable_file_names_render_as_stage_relative_paths(self):
        self.write_engine(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            "item = {'name': 'n', 'severity': 'warning', 'snippet': ''}\n"
            "item['file'] = 'pages/index.html'\n"
            "print(json.dumps([item]))\n",
            encoding="utf-8",
        )
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("at pages/index.html", text)
        self.assertNotIn("at ?", text)

    def test_a_changed_brief_refuses_before_writing_check_md(self):
        (self.kit / "BRIEF.md").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "BRIEF.md changed since the kit was made"):
            self.check()
        self.assertFalse((self.kit / "CHECK.md").exists())

    def test_a_changed_motion_refuses_before_writing_check_md(self):
        (self.kit / "MOTION.md").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "MOTION.md changed since the kit was made"):
            self.check()
        self.assertFalse((self.kit / "CHECK.md").exists())

    def test_an_unpinned_notes_file_does_not_refuse_check(self):
        (self.kit / "notes.md").write_text("unfrozen", encoding="utf-8")
        path = self.check()
        self.assertIn("## Attempt 1", path.read_text(encoding="utf-8"))

    def test_a_changed_design_md_refuses_the_check_before_measuring(self):
        (self.kit / "DESIGN.md").write_text("edited", encoding="utf-8")
        with mock.patch("piggyback.kit.write_measure") as measure:
            with self.assertRaisesRegex(ValueError, "DESIGN.md changed since the kit was made"):
                kit.check(self.kit, BUILD, workspace=self.workspace)
        measure.assert_not_called()

    def test_a_history_attempt_with_the_wrong_number_is_malformed(self):
        self.write_history([{"n": 2, "open": [], "fixed": [], "uncomparable": [], "warnings": 0}])
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("could not be read", text)
        self.assertIn("## Attempt 1", text)

    def test_a_history_warning_count_must_be_a_small_int(self):
        for bad in (-1, kit.WARNINGS_TOTAL_MAX + 1, True, "1"):
            with self.subTest(warnings=bad):
                self.write_history(
                    [{"n": 1, "open": [], "fixed": [], "uncomparable": [], "warnings": bad}]
                )
                text = self.check().read_text(encoding="utf-8")
                self.assertIn("could not be read", text)

    def test_a_history_longer_than_the_cap_is_malformed(self):
        empty = {"open": [], "fixed": [], "uncomparable": [], "warnings": 0}
        self.write_history([{"n": n, **empty} for n in range(1, kit.CAP + 2)])
        text = self.check().read_text(encoding="utf-8")
        self.assertIn("could not be read", text)
        self.assertIn("## Attempt 1", text)

    def test_a_footer_with_an_invalid_build_digest_is_unreadable(self):
        attempt = {
            "n": 1,
            "open": [],
            "fixed": ["motion_reach"],
            "uncomparable": [],
            "warnings": 0,
            "anchors": {},
        }
        for build in (None, ["a" * 64], "x" * 64, "A" * 64, "a" * 63):
            with self.subTest(build=build):
                state = {"attempts": [attempt]}
                if build is not None:
                    state["build"] = build
                (self.kit / "CHECK.md").write_text(
                    f"# Check\n\n{kit.MARKER}{json.dumps(state)} -->\n", encoding="utf-8"
                )
                summary = kit._check_summary(self.kit)
                history = kit._history(self.kit, "a" * 64)
                with self.subTest(check="summary"):
                    self.assertEqual(summary, kit.UNSUMMARISED)
                with self.subTest(check="history"):
                    self.assertEqual(history, ([], kit.HISTORY_UNREADABLE))

        for build, expected_history in (("b" * 64, ([], "")), ("a" * 64, None)):
            with self.subTest(build=build):
                state = {"build": build, "attempts": [attempt]}
                (self.kit / "CHECK.md").write_text(
                    f"# Check\n\n{kit.MARKER}{json.dumps(state)} -->\n", encoding="utf-8"
                )
                self.assertEqual(
                    kit._check_summary(self.kit),
                    "Attempt 1: open 0, fixed 1, uncomparable 0",
                )
                history, note = kit._history(self.kit, "a" * 64)
                if expected_history is None:
                    self.assertEqual(len(history), 1)
                    self.assertEqual(note, "")
                else:
                    self.assertEqual((history, note), expected_history)


@unittest.skipUnless(sys.platform == "win32", "Windows junction integration test")
class WindowsWorkspaceJunctionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.workspace = self.root / "site"
        self.workspace.mkdir()

    def test_windows_workspace_junction_is_not_copied(self):
        import _winapi

        outside = self.root / "outside"
        outside.mkdir()
        (outside / "outside.txt").write_text("outside", encoding="utf-8")
        junction = self.workspace / "junction"
        _winapi.CreateJunction(str(outside), str(junction))
        target = self.root / "stage"
        target.mkdir()
        notes = kit._copy_tree(self.workspace, target)
        self.assertIn("1 workspace files skipped", notes)
        self.assertFalse((target / "junction" / "outside.txt").exists())


@unittest.skipUnless(os.name == "posix", "POSIX only: the staging and home paths")
class TextRedactionTests(unittest.TestCase):
    def test_markup_and_urls_are_not_treated_as_paths(self):
        self.assertNotIn("\\[path\\]", kit._text("</div>"))
        self.assertIn("div", kit._text("</div>"))
        self.assertIn("x.com/a.png", kit._text("https://x.com/a.png"))
        self.assertNotIn("\\[path\\]", kit._text("url(/img/a.png)"))

    def test_a_quoted_path_with_spaces_is_removed_through_its_closing_quote(self):
        out = kit._text('bad "/home/user/My Site/index.html" here')
        self.assertNotIn("Site", out)
        self.assertNotIn("/home", out)
        self.assertIn("here", out)

    def test_an_apostrophe_inside_a_double_quoted_path_is_removed(self):
        out = kit._text('bad "/home/u/Bob\'s Site/x.html" here')
        self.assertNotIn("Bob", out)
        self.assertNotIn("x.html", out)
        self.assertIn("here", out)

    def test_a_double_quote_inside_a_single_quoted_path_is_removed(self):
        out = kit._text("bad '/home/u/Say \"hi\"/x.html' here")
        self.assertNotIn("Say", out)
        self.assertNotIn("x.html", out)
        self.assertIn("here", out)

    def test_an_unquoted_path_stops_at_whitespace(self):
        self.assertEqual(kit._text("see /etc/passwd here"), r"see \[path\] here")

    def test_slash_numbers_and_comments_are_not_paths(self):
        self.assertEqual(kit._text("see /etc/passwd here and more"), r"see \[path\] here and more")
        self.assertEqual(kit._text("grid-area: 1 /2 / 3"), "grid-area: 1 /2 / 3")
        self.assertEqual(kit._text("calc(100% /3)"), "calc(100% /3)")
        self.assertEqual(kit._text("a // comment"), "a // comment")

    def test_a_bare_windows_path_is_removed(self):
        for text in ("err at D:\\Work\\Client\\x.html here", "C:\\Users\\Bob\\site\\x.html"):
            out = kit._text(text)
            for leak in ("Work", "Client", "Users", "Bob", "x.html"):
                self.assertNotIn(leak, out)
        self.assertEqual(kit._text("err at D:\\Work\\x.html here"), r"err at \[path\] here")

    def test_a_quoted_windows_path_with_spaces_is_removed(self):
        # ponytail: an unquoted Windows path with spaces is cut at the first space; quote it.
        out = kit._text('bad "C:\\Users\\A B\\x.html" here')
        for leak in ("Users", "A B", "x.html"):
            self.assertNotIn(leak, out)
        self.assertIn("here", out)

    def test_the_home_and_staging_folders_are_removed_literally(self):
        # After "(" the regex sees no path, so only the literal roots can remove these.
        home = str(Path.home())
        out = kit._text(f"({home}/notes.txt) (/var/x/stage/a.html)", roots=(home, "/var/x/stage"))
        self.assertNotIn(home, out)
        self.assertNotIn("/var/x", out)
        self.assertNotIn("notes", out)

    def test_colour_scan_computes_one_offset_and_bounds_each_field(self):
        field = "#fff " * 400
        offset = kit._displayed_offset(field)
        colour_text = [(field, field)] * 19
        scanned = []
        original_finditer = re.finditer

        def record_scan(pattern, text, *args, **kwargs):
            scanned.append(text)
            return original_finditer(pattern, text, *args, **kwargs)

        with (
            mock.patch.object(kit, "_displayed_offset", wraps=kit._displayed_offset) as displayed,
            mock.patch.object(kit.re, "finditer", side_effect=record_scan),
        ):
            kit._colour_marks(colour_text, {"#fff": "#fff"})
        self.assertEqual(displayed.call_count, 1)
        self.assertEqual(len(scanned), 19)
        self.assertTrue(
            all(len(text) <= min(len(field), offset + kit.TEXT_MAX + 64) for text in scanned)
        )
