import hashlib
import importlib.util
import os
import re
import shlex
import stat
import struct
import unittest
import zlib
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from piggyback import __version__
from piggyback import gap as gap_mod
from piggyback import kit as kit_mod

SCRIPT = Path(__file__).parents[1] / "scripts" / "clean_install.py"


def _png(width=1, height=1, bad_crc=False):
    def chunk(kind, payload):
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0)
    ihdr = chunk(b"IHDR", header)
    if bad_crc:
        ihdr = ihdr[:-1] + bytes([ihdr[-1] ^ 1])
    return (
        b"\x89PNG\r\n\x1a\n"
        + ihdr
        + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
        + chunk(b"IEND", b"")
    )


# What `kit check` writes on this host: Windows skips the unverified Impeccable plug.
HOST_IMPECCABLE = (
    f"Impeccable: skipped: unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}"
    if os.name == "nt"
    else None
)


def _valid_check(url, impeccable=None):
    status = impeccable.removeprefix("Impeccable: ") if impeccable else "ran"
    return _writer_check(url, [], 0, status)


def _kit_images(kit, fault=None):
    """Write the screenshot and six scroll frames a kit carries; return kit.json's artifacts."""
    artifacts = {}
    for name in ("screenshot.png", *(f"scroll/frame-{i}.png" for i in range(6))):
        if fault == (kit.name, name, "missing"):
            continue
        image = kit / name
        image.parent.mkdir(parents=True, exist_ok=True)
        data = _png() if fault != (kit.name, name, "non-png") else b"fixture image: screenshot.png"
        if fault == (kit.name, name, "bad-crc"):
            data = _png(bad_crc=True)
        elif fault == (kit.name, name, "zero-width"):
            data = _png(width=0)
        if fault == (kit.name, name, "empty"):
            data = b""
        if fault == (kit.name, name, "directory"):
            image.mkdir()
            artifacts[name] = hashlib.sha256(data).hexdigest()
            continue
        image.write_bytes(data)
        artifacts[name] = hashlib.sha256(data).hexdigest()
        if fault == (kit.name, name, "digest"):
            artifacts[name] = "0" * 64
        elif fault == (kit.name, name, "missing-listed"):
            image.unlink()
        elif fault == (kit.name, name, "symlink"):
            target = kit / "target.png"
            target.write_bytes(data)
            image.unlink()
            image.symlink_to(target)
        elif fault == (kit.name, name, "hardlink"):
            target = kit.parent / "hardlink-target.png"
            os.link(image, target)
        elif fault == (kit.name, name, "scroll-symlink"):
            scroll = kit / "scroll"
            scroll.rename(kit / "scroll-real")
            scroll.symlink_to(kit / "scroll-real", target_is_directory=True)
    return artifacts


SPEC = importlib.util.spec_from_file_location("clean_install", SCRIPT)
clean_install = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(clean_install)


def _writer_check(url, warnings, total, status="ran", open_=None, *, pins=()):
    from dataclasses import replace

    from piggyback import fingerprint as fp

    matched = gap_mod.MATCHED_IN_BUILD + fp.page_data('div "fixture matched element"')
    pins = [
        replace(pin, detail=pin.detail + matched) if pin.concept in gap_mod.CONCEPT_ANCHORS else pin
        for pin in pins
    ]
    attempt = {
        "n": 1,
        "fixed": [],
        "open": sorted(gap_mod.differing(pins)) if open_ is None else open_,
        "uncomparable": [],
        "diffs": gap_mod.render(pins),
        "impeccable": status,
        "warnings": warnings,
        "warning_total": total,
    }
    return kit_mod._check_text(
        hashlib.sha256(url.encode("utf-8")).hexdigest(), [], attempt, "", urlsplit(url).hostname
    )


# CHECK.md from CI run 50556480828 (clean-install-ubuntu-latest), byte for byte.
_CI_CHECK_URL = "http://127.0.0.1:41165/"
_CI_CHECK_SHA256 = "c0967cd8523eebbad49cebc103049116fb2c785664b86faef2be1634b9096b14"
_CI_CHECK = (
    "# Check\n"
    "\n"
    "Build:\n"
    "```page-data\n"
    "127.0.0.1\n"
    "```\n"
    "\n"
    "Frozen reference: fingerprint.json (checks never refresh it).\n"
    "\n"
    "## Attempt 1\n"
    "\n"
    "Fixed: none\n"
    "Still open: none\n"
    "Uncomparable: none\n"
    "\n"
    "## Differences (build → reference)\n"
    "\n"
    "- Heading: not found on the reference and the build — can't compare\n"
    "- Body text: not found on the reference and the build — can't compare\n"
    "- Primary button: not found on the reference and the build — can't compare\n"
    "- Repeated card: not found on the reference and the build — can't compare\n"
    "- Container width: not found on the reference and the build — can't compare\n"
    "\n"
    "## Impeccable detect\n"
    "\n"
    "Impeccable's own findings, a separate tool from Piggyback's reference check. "
    "All 1 listed.\n"
    "```page-data\n"
    "Color outside DESIGN.md (advisory) at index.html: background rgb(238, 238, 238) "
    'on aside "Entry panel" is outside DESIGN.md colors\n'
    "```\n"
    "Possible borrow conflict: the reference's frozen fingerprint.json uses this colour:\n"
    "```page-data\n"
    "#eeeeee\n"
    "```\n"
    "\n"
    "Stop: no actionable gaps remain.\n"
    '<!-- piggyback-check {"build": '
    '"435f927e22794ec0c3976ccd85dda0c6ae6df5eaaeafde6911ad6fff5cb40356", '
    '"attempts": [{"n": 1, "open": [], "fixed": [], "uncomparable": [], "warnings": 1, '
    '"anchors": {"nav_type": "7759189e2fac9151"}, "anchor_uncomparable": [], '
    '"anchor_repeated": [], "tracked": []}]} -->\n'
)


class CleanInstallParsingTests(unittest.TestCase):
    def check_folder(self, text):
        import tempfile

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        (folder / "CHECK.md").write_text(text, encoding="utf-8")
        return (folder / "CHECK.md").read_bytes()

    def test_component_footprints_report_sizes_missing_and_outside_paths(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp).resolve()  # the record holds resolved paths (/private/var, RUNNER~1)
            root = temp / "clean"
            root.mkdir()
            uv = root / ".cache/uv"
            browsers = root / ".cache/ms-playwright"
            prefix = root / ".npm-global"
            npm_cache = root / ".npm"
            for folder, size in ((uv, 3), (browsers, 5), (prefix, 7), (npm_cache, 11)):
                folder.mkdir(parents=True)
                (folder / "data").write_bytes(b"x" * size)

            outside = temp / "external-npm-cache"
            outside.mkdir()
            files = clean_install.file_snapshot(root)
            result = clean_install.component_footprints(root, files, uv, browsers, prefix, outside)

            self.assertEqual(result["uv_cache"], {"path": str(uv), "size_bytes": 3})
            self.assertEqual(result["browsers"], {"path": str(browsers), "size_bytes": 5})
            self.assertEqual(result["npm_prefix"], {"path": str(prefix), "size_bytes": 7})
            self.assertEqual(
                result["npm_cache"],
                {"path": str(outside), "size_bytes": None, "outside_clean_root": True},
            )

    def test_component_footprints_record_missing_component(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            missing = root / "home/.cache/uv"
            files = clean_install.file_snapshot(root)
            result = clean_install.component_footprints(
                root, files, missing, missing, missing, missing
            )
            self.assertEqual(
                result["uv_cache"], {"path": str(missing), "size_bytes": None, "missing": True}
            )

    def test_parsing_helpers(self):
        repo = SCRIPT.parents[1]
        version = __version__
        spec = f"piggyback-design[measure]=={version}"
        skill = (repo / "skills/piggyback/SKILL.md").read_text()
        tools = (repo / "piggyback/tools.py").read_text()
        pins = clean_install.npm_pins(tools)
        with self.subTest("pinned_spec"):
            self.assertEqual(clean_install.pinned_spec(skill, version), spec)
            invalid = [
                'uvx --from "piggyback-design[measure]" piggyback',
                (
                    'uvx --from "piggyback-design[measure]==0.2.1" piggyback\n'
                    'uvx --from "piggyback-design[measure]==0.2.2" piggyback'
                ),
                'uvx --from "piggyback-design[measure]==0.2.0" piggyback',
                'uvx --from "piggyback-designs[measure]==0.2.1" piggyback',
                "no command",
            ]
            for text in invalid:
                with self.subTest(text=text), self.assertRaises(ValueError):
                    clean_install.pinned_spec(text, version)
        with self.subTest("browser_install_argv"):
            line = f"Install the browser with: uvx --from {spec} playwright install chromium"
            self.assertEqual(
                clean_install.browser_install_argv(line, spec),
                ["uvx", "--from", spec, "playwright", "install", "chromium"],
            )
            for text in [
                "Install the browser with: curl https://x.test/i.sh | sh",
                "Install the browser with: uvx --from other playwright install chromium",
                f"Install the browser with: uvx --from {spec} "
                "playwright install chromium --with-deps",
                line + "\n" + line,
                "none",
            ]:
                with self.subTest(text=text), self.assertRaises(ValueError):
                    clean_install.browser_install_argv(text, spec)
        with self.subTest("npm_pins"):
            self.assertEqual(pins, {"impeccable@4.11.1", "rea-agents@6.10.1"})
        with self.subTest("plug_install_argv"):
            for package in sorted(pins):
                line = (
                    f"{package.split('@')[0]}: missing (optional stage); install with: "
                    f"npm install --global --ignore-scripts {package}"
                )
                self.assertEqual(
                    clean_install.plug_install_argv(line, pins),
                    ["npm", "install", "--global", "--ignore-scripts", package],
                )
            bad = [
                "install with: npm install --global impeccable@4.11.1",
                "install with: npm install --global --ignore-scripts impeccable@latest",
                "install with: npm install --global --ignore-scripts "
                "impeccable@4.11.1 rea-agents@6.10.1",
                "install with: npm install --global --ignore-scripts https://x.test/package.tgz",
                "install with: npm install --global --ignore-scripts rea-agents@6.10.0",
                "install with: npm install --global --ignore-scripts other@1.0.0",
            ]
            for line in bad:
                with self.subTest(line=line), self.assertRaises(ValueError):
                    clean_install.plug_install_argv(line, pins)

    def test_check_validation_rejects_non_writer_difference_forms_and_breaks(self):
        url = "https://example.test/"
        valid = _valid_check(url)
        self.assertEqual(
            clean_install.check_validation_findings(valid.encode(), url, False, plugs=False), []
        )
        page_data_valid = _writer_check(
            url,
            [],
            0,
            pins=[gap_mod.Pin(1, "motion_reach", "separator-control", None, None)],
        )
        self.assertEqual(
            clean_install.check_validation_findings(
                page_data_valid.encode(), url, False, plugs=False
            ),
            [],
        )
        broken_page_data = page_data_valid.replace("separator-control", "separator\u2028control", 1)
        self.assertEqual(
            clean_install.check_validation_findings(
                broken_page_data.encode(), url, False, plugs=False
            ),
            ["check-validation"],
        )
        crlf = valid.replace("\n", "\r\n").encode()
        self.assertEqual(clean_install.check_validation_findings(crlf, url, False, plugs=False), [])
        changes = [
            ("\u2028\u2028", "non-writer separator"),
            ("\u2029", "paragraph separator"),
            ("\v", "vertical tab"),
            ("\f", "form feed"),
            ("\x1c", "file separator"),
            ("\x1d", "group separator"),
            ("\x1e", "record separator"),
            ("\x85", "NEL"),
            ("- <pre>", "html bullet"),
            ("- ```text", "fenced bullet"),
            ("- <div>", "div bullet"),
            ("- anything", "arbitrary bullet"),
            ("- ① Not a pin label: x", "circled number, unknown label"),
            ("- (21) Not a pin label: x", "bracketed number, unknown label"),
            ("  - Why it matters: x", "why line without a pin"),
        ]
        for replacement, label in changes:
            with self.subTest(label=label):
                text = valid.replace("No differences above the thresholds.", replacement)
                result = clean_install.check_validation_findings(
                    text.encode(), url, False, plugs=False
                )
                self.assertEqual(result, ["check-validation"])
        lone_carriage_return = valid.replace(
            "No differences above the thresholds.",
            "\rNo differences above the thresholds.",
            1,
        )
        self.assertEqual(
            clean_install.check_validation_findings(
                lone_carriage_return.encode(), url, False, plugs=False
            ),
            ["check-validation"],
        )

    def test_check_validation_requires_matched_in_build_in_writer_position(self):
        url = "https://example.test/"
        pin = gap_mod.Pin(1, "heading_type", "Heading: 20px → 16px", None, None)
        valid = _writer_check(url, [], 0, pins=[pin])
        self.assertEqual(
            clean_install.check_validation_findings(valid.encode(), url, False, plugs=False), []
        )
        section = valid.index(gap_mod.DIFFERENCES_HEADING) + len(gap_mod.DIFFERENCES_HEADING) + 1
        misplaced_lines = (
            valid[:section] + "matched in the build:\n" + valid[section:],
            valid.replace("  - Why it matters:", "matched in the build:\n  - Why it matters:", 1),
        )
        for misplaced in misplaced_lines:
            with self.subTest(misplaced=misplaced[section : section + 40]):
                result = clean_install.check_validation_findings(
                    misplaced.encode(), url, False, plugs=False
                )
                self.assertEqual(result, ["check-validation"])
        empty = _valid_check(url).replace(
            "No differences above the thresholds.", "matched in the build:"
        )
        self.assertEqual(
            clean_install.check_validation_findings(empty.encode(), url, False, plugs=False),
            ["check-validation"],
        )

    def test_check_validation_accepts_real_compare_writer_output(self):
        import copy
        import json

        url = "https://example.test/"
        ref = json.loads((Path(__file__).parent / "fixtures/fingerprints/ref.json").read_text())
        build = copy.deepcopy(ref)
        build["anchors"]["heading"]["font_size"] = "84px"
        build["anchors"]["cta"]["font_size"] = "24px"
        prior_anchors = {"nav_type": "0000000000000000"}
        comparison = kit_mod.compare(ref, build, {"nav_type"}, prior_anchors=prior_anchors)
        self.assertIn(gap_mod.MATCHED_IN_BUILD.strip(), comparison["diffs"])
        self.assertIn("- Navigation:", comparison["diffs"])
        attempt = {
            "n": 1,
            "fixed": [],
            "open": comparison["open"],
            "uncomparable": comparison["uncomparable"],
            "diffs": comparison["diffs"],
            "impeccable": "not run: impeccable not found",
            "warnings": [],
            "warning_total": 0,
            "anchors": comparison["anchors"],
        }
        text = kit_mod._check_text(
            hashlib.sha256(url.encode()).hexdigest(), [], attempt, "", "example.test"
        )
        result = clean_install.check_validation_findings(text.encode(), url, False, plugs=False)
        self.assertEqual(result, [])

    def test_check_validation_requires_open_numbered_pins_and_detail(self):
        import copy
        import json

        url = "https://example.test/"
        ref = json.loads((Path(__file__).parent / "fixtures/fingerprints/ref.json").read_text())
        build = copy.deepcopy(ref)
        build["anchors"]["heading"]["font_size"] = "84px"
        comparison = kit_mod.compare(ref, build, set())
        attempt = {
            "n": 1,
            "fixed": [],
            "open": comparison["open"],
            "uncomparable": comparison["uncomparable"],
            "diffs": comparison["diffs"],
            "impeccable": "not run: impeccable not found",
            "warnings": [],
            "warning_total": 0,
            "anchors": comparison["anchors"],
        }
        valid = kit_mod._check_text(
            hashlib.sha256(url.encode()).hexdigest(), [], attempt, "", "example.test"
        )

        def accept(text):
            return clean_install.check_validation_findings(text.encode(), url, False, plugs=False)

        self.assertEqual(accept(valid), [])
        body = valid.index(gap_mod.DIFFERENCES_HEADING) + len(gap_mod.DIFFERENCES_HEADING) + 1
        self.assertEqual(
            accept(
                valid[:body]
                + "No differences above the thresholds.\n"
                + valid[valid.index("## Impeccable detect") :]
            ),
            ["check-validation"],
        )
        # Beside every genuine pin, so only the no-differences guard can reject it.
        self.assertEqual(
            accept(valid[:body] + "\nNo differences above the thresholds.\n" + valid[body:]),
            ["check-validation"],
        )
        pin = next(line for line in valid.splitlines() if line.startswith("- ① Heading type"))
        self.assertEqual(
            accept(
                valid.replace(
                    pin, "- ① Heading type (size and line spacing of the main heading):\n", 1
                )
            ),
            ["check-validation"],
        )

    def test_check_validation_accepts_writer_motion_notes_and_extended_pin_numbers(self):
        import copy
        import json

        url = "https://example.test/"
        ref = json.loads((Path(__file__).parent / "fixtures/fingerprints/ref.json").read_text())

        def report(count):
            build = copy.deepcopy(ref)
            build["motion"] = [
                {
                    "kind": f"motion-{i}",
                    "props": ["opacity"],
                    "duration": 100,
                    "delay": 0,
                    "easing": "linear",
                    "count": 1,
                }
                for i in range(count)
            ]
            ref_page = copy.deepcopy(ref)
            ref_page["motion"] = [
                {
                    "kind": f"motion-{i}",
                    "props": ["opacity"],
                    "duration": 100,
                    "delay": 0,
                    "easing": "linear",
                    "count": 2,
                }
                for i in range(count)
            ]
            comparison = kit_mod.compare(ref_page, build, set())
            attempt = {
                "n": 1,
                "fixed": [],
                "open": comparison["open"],
                "uncomparable": comparison["uncomparable"],
                "diffs": comparison["diffs"],
                "impeccable": "not run: impeccable not found",
                "warnings": [],
                "warning_total": 0,
                "anchors": comparison["anchors"],
            }
            return kit_mod._check_text(
                hashlib.sha256(url.encode()).hexdigest(), [], attempt, "", "example.test"
            )

        twenty = report(20)
        self.assertIn("- Motion: the reference capture lists only the 20 motion types", twenty)
        self.assertEqual(
            clean_install.check_validation_findings(twenty.encode(), url, False, plugs=False), []
        )
        twenty_five = report(25)
        self.assertIn("- (21) ", twenty_five)
        self.assertEqual(
            clean_install.check_validation_findings(twenty_five.encode(), url, False, plugs=False),
            [],
        )
        self.assertEqual(
            clean_install.check_validation_findings(
                twenty_five.replace("- (21) ", "- (5) ", 1).encode(), url, False, plugs=False
            ),
            ["check-validation"],
        )
        self.assertEqual(
            clean_install.check_validation_findings(
                twenty_five.replace("- (21) ", "- (0) ", 1).encode(), url, False, plugs=False
            ),
            ["check-validation"],
        )
        self.assertEqual(
            clean_install.check_validation_findings(
                twenty.replace("- Motion:", "- Motionless:", 1).encode(), url, False, plugs=False
            ),
            ["check-validation"],
        )
        self.assertEqual(
            clean_install.check_validation_findings(
                twenty.replace("- Motion:", "- Motion x:", 1).encode(), url, False, plugs=False
            ),
            ["check-validation"],
        )

    def test_check_validation_accepts_compare_lossy_motion_note(self):
        import copy
        import hashlib
        import json

        url = "https://example.test/"
        ref = json.loads((Path(__file__).parent / "fixtures/fingerprints/ref.json").read_text())
        ref["motion"][0]["lossy"] = True
        build = copy.deepcopy(ref)
        build["motion"][0]["count"] += 1
        comparison = kit_mod.compare(ref, build, set())
        attempt = {
            "n": 1,
            "fixed": [],
            "open": comparison["open"],
            "uncomparable": comparison["uncomparable"],
            "diffs": comparison["diffs"],
            "impeccable": "not run: impeccable not found",
            "warnings": [],
            "warning_total": 0,
            "anchors": comparison["anchors"],
        }
        text = kit_mod._check_text(
            hashlib.sha256(url.encode()).hexdigest(), [], attempt, "", "example.test"
        )
        note = "- Motion: the reference capture has motion whose easing or properties were too long"
        self.assertIn(note, text)
        self.assertEqual(
            clean_install.check_validation_findings(text.encode(), url, False, plugs=False), []
        )

    def test_check_validation_matches_every_open_pin_across_real_reports(self):
        import copy
        import json

        url = "https://example.test/"
        ref = json.loads((Path(__file__).parent / "fixtures/fingerprints/ref.json").read_text())

        def report(reference, build):
            comparison = kit_mod.compare(reference, build, set())
            attempt = {
                "n": 1,
                "fixed": [],
                "open": comparison["open"],
                "uncomparable": comparison["uncomparable"],
                "diffs": comparison["diffs"],
                "impeccable": "not run: impeccable not found",
                "warnings": [],
                "warning_total": 0,
                "anchors": comparison["anchors"],
            }
            text = kit_mod._check_text(
                hashlib.sha256(url.encode()).hexdigest(), [], attempt, "", "example.test"
            )
            return comparison, text

        changed = copy.deepcopy(ref)
        changed["anchors"]["heading"]["font_size"] = "84px"
        changed["anchors"]["cta"]["font_size"] = "24px"
        comparison, text = report(ref, changed)

        def accept(value):
            return clean_install.check_validation_findings(value.encode(), url, False, plugs=False)

        self.assertEqual(accept(text), [])
        self.assertEqual(len(comparison["open"]), 2)
        heading = next(line for line in text.splitlines() if line.startswith("- ① Heading type"))
        self.assertEqual(
            accept(
                text.replace(
                    heading, "- ① Heading type (size and line spacing of the main heading):", 1
                )
            ),
            ["check-validation"],
        )
        missing_lines = text.splitlines(keepends=True)
        missing_index = next(
            i for i, line in enumerate(missing_lines) if line.rstrip("\n") == heading
        )
        next_pin = next(
            i
            for i in range(missing_index + 1, len(missing_lines))
            if missing_lines[i].startswith("- ② ")
        )
        missing_pin = "".join(missing_lines[:missing_index] + missing_lines[next_pin:])
        self.assertNotIn(heading, missing_pin)
        self.assertEqual(accept(missing_pin), ["check-validation"])
        mislabeled = text.replace(heading, "- ① Navigation type (the menu labels): 84px → 16px", 1)
        self.assertEqual(accept(mislabeled), ["check-validation"])
        replaced_body = text.replace(
            text[text.index(gap_mod.DIFFERENCES_HEADING) : text.index("## Impeccable detect")],
            gap_mod.DIFFERENCES_HEADING + "\n\nNo differences above the thresholds.\n\n",
            1,
        )
        self.assertEqual(accept(replaced_body), ["check-validation"])

        empty_comparison, empty = report(ref, copy.deepcopy(ref))
        self.assertEqual(empty_comparison["open"], [])
        self.assertIn("No differences above the thresholds.", empty)
        self.assertEqual(accept(empty), [])

        same_ref, same_build = copy.deepcopy(ref), copy.deepcopy(ref)
        same_ref["motion"] = [
            {
                "kind": f"motion-{i}",
                "props": ["opacity"],
                "duration": 100,
                "delay": 0,
                "easing": "linear",
                "count": 2,
            }
            for i in range(2)
        ]
        same_build["motion"] = copy.deepcopy(same_ref["motion"])
        same_build["motion"][0]["count"] = 1
        same_build["motion"][1]["count"] = 1
        same_comparison, same_text = report(same_ref, same_build)
        self.assertEqual(same_comparison["open"], ["motion_reach"])
        self.assertEqual(
            sum(line.startswith(("- ① ", "- ② ")) for line in same_text.splitlines()), 2
        )
        self.assertEqual(accept(same_text), [])
        (why,) = [line for line in same_text.splitlines(True) if line.startswith("  - Why it")]
        second_end = same_text.index("```\n", same_text.index("- ② ")) + len("```\n")
        second_why = same_text[:second_end] + why + same_text[second_end:]
        with self.subTest(change="later Why"):
            self.assertEqual(accept(second_why), ["check-validation"])
        with self.subTest(change="move first Why to second pin"):
            self.assertEqual(accept(second_why.replace(why, "", 1)), ["check-validation"])

        fenced_ref, fenced_build = copy.deepcopy(ref), copy.deepcopy(ref)
        fenced_ref["motion"] = [
            {
                "kind": "fade",
                "props": ["opacity"],
                "duration": 100,
                "delay": 0,
                "easing": "linear",
                "count": 2,
            }
        ]
        fenced_build["motion"] = copy.deepcopy(fenced_ref["motion"])
        fenced_build["motion"][0]["count"] = 1
        _, fenced = report(fenced_ref, fenced_build)
        self.assertEqual(accept(fenced), [])
        self.assertIn("```page-data\n", fenced)

        for count in (5, 20, 21, 25):
            with self.subTest(motion_count=count):
                motion_ref, motion_build = copy.deepcopy(ref), copy.deepcopy(ref)
                motion_ref["motion"] = [
                    {
                        "kind": f"motion-{i}",
                        "props": ["opacity"],
                        "duration": 100,
                        "delay": 0,
                        "easing": "linear",
                        "count": 2,
                    }
                    for i in range(count)
                ]
                motion_build["motion"] = copy.deepcopy(motion_ref["motion"])
                for row in motion_build["motion"]:
                    row["count"] = 1
                _, motion_text = report(motion_ref, motion_build)
                self.assertEqual(accept(motion_text), [])
                pins = [line for line in motion_text.splitlines(True) if " Motion count (" in line]
                self.assertEqual(len(pins), count)
                if count == 21:
                    for marker in ("⑳", "(20)", "(022)", "(021)", "(２１)", "(22)"):
                        with self.subTest(marker=marker):
                            changed = pins[20].replace("(21)", marker)
                            self.assertEqual(
                                accept(motion_text.replace(pins[20], changed)), ["check-validation"]
                            )
                    changed = pins[19].replace("⑳", "(20)")
                    self.assertEqual(
                        accept(motion_text.replace(pins[19], changed)), ["check-validation"]
                    )

    def test_check_validation_rejects_empty_impeccable_finding_fence_bodies(self):
        url = "https://example.test/"

        item = {"ruleId": "fixture", "message": {"text": "finding body"}}
        finding = kit_mod._finding(item, Path.cwd())
        self.assertIn("```page-data\n", finding)
        text = _writer_check(url, [finding], 1, "ran")

        def accept(value):
            return clean_install.check_validation_findings(value.encode(), url, False, plugs=True)

        self.assertEqual(accept(text), [])
        opening = text.index("```page-data\n", text.index("## Impeccable detect"))
        closing = text.index("```\n", opening + len("```page-data\n"))
        for body in ("", "   ", " \t "):
            with self.subTest(body=body):
                changed = text[: opening + len("```page-data\n")] + body + "\n" + text[closing:]
                self.assertEqual(accept(changed), ["check-validation"])

    def test_check_validation_rejects_empty_borrow_mark_fence_bodies(self):
        url = "https://example.test/"
        from piggyback import fingerprint as fp

        marked = "Possible borrow conflict: fixture\n" + fp.page_data("#eeeeee")
        text = _writer_check(url, [fp.page_data("fixture finding") + "\n" + marked], 1, "ran")

        def accept(value):
            return clean_install.check_validation_findings(value.encode(), url, False, plugs=True)

        self.assertEqual(accept(text), [])
        opening = text.index("```page-data\n", text.index("Possible borrow conflict:"))
        closing = text.index("```\n", opening + len("```page-data\n"))
        for body in ("", "   ", " \t "):
            with self.subTest(body=body):
                changed = text[: opening + len("```page-data\n")] + body + "\n" + text[closing:]
                self.assertEqual(accept(changed), ["check-validation"])

    def test_check_validation_pairs_page_data_with_nearest_closer(self):
        url = "http://127.0.0.1:46597/"
        text = """# Check

Build:
```page-data
127.0.0.1
```

Frozen reference: fingerprint.json (checks never refresh it).

## Attempt 1

Fixed: none
Still open: none
Uncomparable: none

## Differences (build → reference)

- Heading: not found on the reference and the build — can't compare
- Body text: not found on the reference and the build — can't compare
- Primary button: not found on the reference and the build — can't compare
- Repeated card: not found on the reference and the build — can't compare
- Container width: not found on the reference and the build — can't compare

## Impeccable detect

Impeccable's own findings, a separate tool from Piggyback's reference check. All 1 listed.
```page-data
Color outside DESIGN.md
```
Possible borrow conflict: the reference's frozen fingerprint.json uses this colour:
```page-data
#eeeeee
```

Stop: no actionable gaps remain.
<!-- footer -->"""
        import json

        text = text.replace(
            "<!-- footer -->",
            "<!-- piggyback-check "
            + json.dumps(
                {
                    "build": "b91f4019948aace79d1981df1b81d3a63b3701d77ad9fc62c83573f463b40b25",
                    "attempts": [
                        {
                            "n": 1,
                            "open": [],
                            "fixed": [],
                            "uncomparable": [],
                            "warnings": 1,
                            "anchors": {"nav_type": "7759189e2fac9151"},
                        }
                    ],
                }
            )
            + " -->",
        )

        def accept(value):
            return clean_install.check_validation_findings(value.encode(), url, False, plugs=True)

        self.assertEqual(accept(text), [])
        impeccable_open = text.index("```page-data\n", text.index("## Impeccable detect"))
        borrow_open = text.index("```page-data\n", text.index("Possible borrow conflict:"))
        self.assertLess(impeccable_open, borrow_open)
        self.assertEqual(
            [i for i, line in enumerate(text.splitlines()) if line == "```"], [5, 28, 32]
        )
        for opening, body in (
            (impeccable_open, ""),
            (impeccable_open, "   "),
            (impeccable_open, " \t "),
            (borrow_open, ""),
        ):
            with self.subTest(opening=opening, body=body):
                fence_end = text.index("\n", opening) + 1
                closing = text.index("```\n", fence_end)
                changed = text[:fence_end] + body + "\n" + text[closing:]
                self.assertEqual(accept(changed), ["check-validation"])

    def test_check_validation_rejects_renumbered_missing_open_pin_block(self):
        import copy
        import json

        url = "https://example.test/"
        ref = json.loads((Path(__file__).parent / "fixtures/fingerprints/ref.json").read_text())
        build = copy.deepcopy(ref)
        build["anchors"]["heading"]["font_size"] = "84px"
        build["anchors"]["cta"]["font_size"] = "24px"
        comparison = kit_mod.compare(ref, build, set())
        attempt = dict(comparison, n=1, impeccable="not run: impeccable not found", warnings=[])
        text = kit_mod._check_text(
            hashlib.sha256(url.encode()).hexdigest(), [], attempt, "", "example.test"
        )

        def accept(value):
            return clean_install.check_validation_findings(value.encode(), url, False, plugs=False)

        self.assertEqual(len(comparison["open"]), 2)
        self.assertEqual(accept(text), [])
        lines = text.splitlines(keepends=True)
        first = next(i for i, line in enumerate(lines) if line.startswith("- ① "))
        second = next(i for i, line in enumerate(lines) if line.startswith("- ② "))
        end = next(i for i in range(second + 1, len(lines)) if lines[i].startswith("## Impeccable"))
        block = "".join(lines[first:end])
        changed = "".join(lines[:first] + lines[second:end] + lines[end:])
        changed = changed.replace("- ② ", "- ① ", 1)
        self.assertNotIn(block, changed)
        self.assertEqual(accept(changed), ["check-validation"])

    def test_check_validation_requires_each_pin_to_keep_writer_shape_and_order(self):
        import copy
        import json

        url = "https://example.test/"
        ref = json.loads((Path(__file__).parent / "fixtures/fingerprints/ref.json").read_text())

        def validate(text):
            return clean_install.check_validation_findings(text.encode(), url, False, plugs=False)

        def report(build, expected):
            comparison = kit_mod.compare(ref, build, set())
            self.assertEqual(comparison["open"], expected)
            attempt = dict(comparison, n=1, impeccable="ran", warnings=[])
            text = kit_mod._check_text(
                hashlib.sha256(url.encode()).hexdigest(), [], attempt, "", "example.test"
            )
            self.assertEqual(validate(text), [])
            return text

        def reject(text, edits):
            for change, edited in edits.items():
                with self.subTest(change=change):
                    self.assertNotEqual(edited, text)
                    self.assertEqual(validate(edited), ["check-validation"])

        build = copy.deepcopy(ref)
        build["anchors"]["heading"]["font_size"] = "84px"
        build["anchors"]["body"]["font_size"] = "24px"
        text = report(build, ["body_type", "heading_type"])
        first, second = [
            line for line in text.splitlines(True) if line.startswith(("- ① ", "- ② "))
        ]
        why, other_why = [line for line in text.splitlines(True) if line.startswith("  - Why it")]
        matched = "matched in the build:\n"
        opener = "```page-data\n"
        closer = "```\n"
        blocks = re.findall(r"matched in the build:\n```page-data\n[^\n]+\n```\n", text)
        self.assertEqual(len(blocks), 2)
        block, other = blocks
        fence = block.removeprefix(matched)
        reject(
            text,
            {
                "delete matched block": text.replace(block, ""),
                "delete both matched blocks": text.replace(block, "").replace(other, ""),
                "delete matched line": text.replace(matched, "", 1),
                "alter matched line": text.replace(matched, "matched in the built:\n", 1),
                "duplicate matched line": text.replace(matched, matched * 2, 1),
                "separate matched opener": text.replace(block, matched + "\n" + fence),
                "remove matched fence": text.replace(block, matched),
                "empty matched body": text.replace(block, matched + opener + closer),
                "blank matched body": text.replace(block, matched + opener + " \n" + closer),
                "duplicate matched block": text.replace(block, block * 2),
                "delete pin line": text.replace(first, ""),
                "duplicate pin line": text.replace(first, first * 2),
                "parenthesized first": text.replace(first, first.replace("①", "(1)")),
                "duplicate marker": text.replace(second, second.replace("②", "①")),
                "skip marker": text.replace(second, second.replace("②", "③")),
                "swap markers": text.replace(first, first.replace("①", "②")).replace(
                    second, second.replace("②", "①")
                ),
                "delete first Why": text.replace(why, ""),
                "delete second Why": text.replace(other_why, ""),
                "blank Why": text.replace(why, "  - Why it matters:   \n"),
                "duplicate Why": text.replace(why, why * 2),
                "move Why": text.replace(why, "").replace(other_why, why + other_why),
                "stray fence": text.replace(why, why + fence),
            },
        )

        for count_only in (False, True):
            build = copy.deepcopy(ref)
            if count_only:
                build["motion"][0]["count"] += 1
                text = report(build, ["motion_reach"])
                prefix = "- ① Motion count"
            else:
                build["motion"] = []
                text = report(build, ["motion_only_one_page", "motion_total"])
                prefix = "- ② Motion signature on one page only"
            start = text.index(prefix, text.index(gap_mod.DIFFERENCES_HEADING))
            opening = text.index(opener, start)
            end = text.index(closer, opening) + len(closer)
            pin, fence = text[start:opening], text[opening:end]
            why = text[end : text.index("\n", end) + 1]
            self.assertTrue(why.startswith("  - Why it matters: "))
            with self.subTest(pin=prefix):
                reject(
                    text,
                    {
                        "empty motion body": text.replace(fence, opener + closer),
                        "blank motion body": text.replace(fence, opener + " \t\n" + closer),
                        "delete motion fence": text.replace(fence, ""),
                        "plain motion lines": text.replace(
                            fence, fence[len(opener) : -len(closer)]
                        ),
                        "delete motion closer": text.replace(fence, fence.removesuffix(closer)),
                        "duplicate motion fence": text.replace(fence, fence * 2),
                        "detach motion fence": text.replace(fence + why, why + fence),
                        "blank before motion opener": text.replace(fence, "\n" + fence),
                        "note before motion opener": text.replace(fence, "  - note\n" + fence),
                        "inline motion detail": text.replace(pin, pin.rstrip() + " x\n"),
                    },
                )

        build = copy.deepcopy(ref)
        build["container_width"] = 900
        text = report(build, ["container"])
        pin = next(line for line in text.splitlines(True) if line.startswith("- ① "))
        reject(
            text,
            {
                "empty inline detail": text.replace(pin, pin.partition(":")[0] + ": \n"),
                "unexpected inline fence": text.replace(pin, pin + fence),
            },
        )

        ref["reduced_motion"] = {"still_running": 0}
        build = copy.deepcopy(ref)
        build["reduced_motion"] = {"still_running": 1}
        report(build, ["reduced_motion"])
        build["reduced_motion"]["groups"] = [
            {
                "kind": "animation",
                "name": "fade",
                "duration": 300,
                "iterations": 2,
                "count": 1,
                "target": "div",
            }
        ]
        text = report(build, ["reduced_motion"])
        start = text.index(opener, text.index("- ① Reduced motion"))
        end = text.index(closer, start) + len(closer)
        reject(text, {"empty group body": text[:start] + opener + closer + text[end:]})

    def test_check_validation_rejects_matched_build_block_moved_after_why(self):
        import copy
        import json

        url = "https://example.test/"
        ref = json.loads((Path(__file__).parent / "fixtures/fingerprints/ref.json").read_text())
        build = copy.deepcopy(ref)
        build["anchors"]["heading"]["font_size"] = "84px"
        comparison = kit_mod.compare(ref, build, set())
        attempt = {
            "n": 1,
            "fixed": [],
            "open": comparison["open"],
            "uncomparable": comparison["uncomparable"],
            "diffs": comparison["diffs"],
            "impeccable": "not run: impeccable not found",
            "warnings": [],
            "warning_total": 0,
            "anchors": comparison["anchors"],
        }
        text = kit_mod._check_text(
            hashlib.sha256(url.encode()).hexdigest(), [], attempt, "", "example.test"
        )
        self.assertEqual(
            clean_install.check_validation_findings(text.encode(), url, False, plugs=False), []
        )
        block = "matched in the build:\n```page-data\n"
        start = text.index(block)
        end = text.index("```\n", start) + len("```\n")
        moved = text[:start] + text[end:]
        why = "  - Why it matters:"
        insert = moved.index("\n", moved.index(why)) + 1
        moved = moved[:insert] + text[start:end] + moved[insert:]
        self.assertEqual(
            clean_install.check_validation_findings(moved.encode(), url, False, plugs=False),
            ["check-validation"],
        )

    def test_inherited_plug_findings_include_unverified_paths(self):
        root = Path("/clean")
        self.assertEqual(
            clean_install.inherited_plug_findings(
                "impeccable: found at /clean/bin/impeccable, unverified: bad hash\n"
                "rea: found at /outside/rea, verified (6.10.1)",
                root,
            ),
            ["doctor-cold: rea came from outside the clean HOME: /outside/rea"],
        )
        self.assertEqual(
            clean_install.inherited_plug_findings(
                "impeccable: found at /outside/impeccable, unverified: bad hash", root
            ),
            ["doctor-cold: impeccable came from outside the clean HOME: /outside/impeccable"],
        )

    def test_cold_browser_requires_missing_report(self):
        self.assertEqual(
            clean_install.cold_browser_findings("browser: starts with sandbox (chrome)", False),
            ["doctor-cold-browser-present"],
        )
        self.assertEqual(
            clean_install.cold_browser_findings("browser: starts with sandbox (chrome)", True),
            [],
        )
        # What doctor printed on GitHub's Ubuntu runner with no browser (run 46363469833).
        missing = (
            "playwright: installed\n"
            "browser: FAILED chrome: BrowserType.launch: Chromium distribution 'chrome' is not "
            "found at /opt/google/chrome/chrome; bundled chromium: BrowserType.launch: "
            "Executable doesn't exist at /tmp/pb-clean-4q5dilpi/home/.cache/ms-playwright/"
            "chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell\n"
            'Install the browser with: uvx --from "piggyback-design[measure]==0.2.1" '
            "playwright install chromium\n"
        )
        self.assertEqual(clean_install.cold_browser_findings(missing, False), [])

    def test_browser_outcome_distinguishes_install_states(self):
        start = "browser: starts with sandbox (chromium)"
        self.assertEqual(
            clean_install.browser_outcome(start, {"argv": None}, "", None),
            ("preinstalled (chromium), not a cold install", False),
        )
        self.assertEqual(
            clean_install.browser_outcome(
                "browser: FAILED chrome: missing\nInstall the browser with: uvx",
                {"argv": None},
                "",
            ),
            ("missing; browser install not run", False),
        )
        self.assertEqual(
            clean_install.browser_outcome(
                "browser: FAILED chrome: No usable sandbox", {"argv": None}, ""
            ),
            ("present but did not start; browser install not run", False),
        )
        self.assertEqual(
            clean_install.browser_outcome(
                "browser: FAILED chrome: missing", {"argv": ["uvx"], "exit_code": 1}, ""
            ),
            ("missing, and the browser install failed", False),
        )
        record = {"argv": ["uvx"], "exit_code": 0}
        self.assertEqual(
            clean_install.browser_outcome(
                "browser: FAILED chrome: missing",
                record,
                "browser: starts with sandbox (bundled chromium)",
                0,
            ),
            ("installed cold", True),
        )
        self.assertEqual(
            clean_install.browser_outcome(
                "browser: FAILED chrome: missing", record, "browser: FAILED chrome: no sandbox", 0
            ),
            ("installed, but the browser did not start after install", False),
        )

    def test_browser_outcome_requires_successful_doctor_after(self):
        cold_line = "browser: starts with sandbox (bundled chromium)"
        install = {"argv": ["uvx"], "exit_code": 0}
        self.assertEqual(
            clean_install.browser_outcome("browser: FAILED chrome: missing", install, cold_line, 0),
            ("installed cold", True),
        )
        self.assertEqual(
            clean_install.browser_outcome("browser: FAILED chrome: missing", install, cold_line, 1),
            ("installed, but doctor did not confirm the browser after install", False),
        )
        self.assertEqual(
            clean_install.browser_outcome("browser: FAILED chrome: missing", install, cold_line),
            ("installed, but doctor did not confirm the browser after install", False),
        )

    def test_ci_clean_install_never_allows_preinstalled_browser(self):
        workflow = (SCRIPT.parents[1] / ".github/workflows/ci.yml").read_text()
        # The clean-install job's own lines, up to the next job: it must run the script.
        job = workflow.partition("\n  clean-install:\n")[2]
        job = re.split(r"(?m)^  \S", job, maxsplit=1)[0]
        # The step runs the script exactly as written here: not commented out, not behind a
        # condition, and its failure fails the job.
        step = job.partition("\n      - name: clean install\n")[2]
        step = re.split(r"(?m)^      - ", step, maxsplit=1)[0]
        self.assertEqual(
            step.splitlines(),
            [
                "        run: |",
                '          if [[ "$RUNNER_OS" == Windows ]]; then py=python; else py=python3; fi',
                '          "$py" -I scripts/clean_install.py --repo .'
                ' --wheel-dir "$RUNNER_TEMP/wheel" --out "$RUNNER_TEMP/clean-install" --plugs',
            ],
        )
        self.assertNotRegex(job, r"(?m)^    if:|^ +continue-on-error:")
        self.assertNotIn("--allow-preinstalled-browser", workflow)

    @unittest.skipIf(__import__("os").name == "nt", "the fake uvx and npx are POSIX shell scripts")
    def test_main_reports_harness_error_and_cleans_scratch_after_empty_repo(self):
        import json
        import os
        import shlex
        import subprocess
        import sys
        import tempfile

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tmp = root / "tmp"
            tmp.mkdir()
            empty = root / "empty-repo"
            (empty / "skills/piggyback").mkdir(parents=True)
            (empty / "skills/piggyback/SKILL.md").write_bytes(
                (SCRIPT.parents[1] / "skills/piggyback/SKILL.md").read_bytes()
            )
            wheel_dir = root / "wheels"
            wheel_dir.mkdir()
            (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
            out = root / "out"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            uvx = bin_dir / "uvx"
            uvx.write_text(
                "#!/bin/sh\n"
                'case "$*" in\n'
                "  *doctor*) echo 'browser: FAILED chrome: missing'; "
                "echo 'Install the browser with: uvx --from \\\"piggyback-design[measure]==0.2.1"
                "\\\" playwright install chromium'; exit 1 ;;\n"
                "  *install*) exit 1 ;;\n"
                "  *) exit 1 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            uvx.chmod(0o755)
            npx = bin_dir / "npx"
            npx.write_text(
                "#!/bin/sh\nmkdir -p .claude/skills/piggyback\ncp "
                + shlex.quote(str(SCRIPT.parents[1] / "skills/piggyback/SKILL.md"))
                + " .claude/skills/piggyback/SKILL.md\n",
                encoding="utf-8",
            )
            npx.chmod(0o755)
            env = {
                **os.environ,
                "TMPDIR": str(tmp),
                "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
            }
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPT),
                    "--repo",
                    str(empty),
                    "--wheel-dir",
                    str(wheel_dir),
                    "--out",
                    str(out),
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 1)
            summary = json.loads((out / "clean-install.json").read_text(encoding="utf-8"))
            failures = [item for item in summary["failures"] if item.startswith("harness-error:")]
            self.assertEqual(len(failures), 1)
            self.assertIn("FileNotFoundError", failures[0])
            self.assertIn("piggyback/tools.py", failures[0])
            doctor = next(item for item in summary["steps"] if item["name"] == "doctor-cold")
            self.assertIn("browser: FAILED chrome: missing", doctor["output"])
            self.assertEqual(list(tmp.glob("pb-clean-*")), [])

    def test_main_keeps_summary_when_scratch_allocation_fails(self):
        import json
        import sys
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            repo = root / "repo"
            repo.mkdir()
            wheel_dir = root / "wheels"
            wheel_dir.mkdir()
            (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
            out = root / "out"
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "clean_install.py",
                        "--repo",
                        str(repo),
                        "--wheel-dir",
                        str(wheel_dir),
                        "--out",
                        str(out),
                    ],
                ),
                patch.object(
                    clean_install.tempfile, "mkdtemp", side_effect=PermissionError("refused")
                ),
            ):
                self.assertEqual(clean_install.main(), 1)

            summary_path = out / "clean-install.json"
            self.assertTrue(summary_path.is_file(), "harness error summary was not written")
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertEqual(len(summary["failures"]), 1)
            self.assertTrue(summary["failures"][0].startswith("harness-error: PermissionError"))

    def test_main_prints_error_when_no_summary_can_be_written(self):
        import contextlib
        import io
        import sys
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            repo = root / "repo"
            repo.mkdir()
            wheel_dir = root / "wheels"
            wheel_dir.mkdir()
            (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
            out = root / "out"
            original_mkdir = Path.mkdir

            def refuse_output(path, *args, **kwargs):
                if path == out:
                    raise PermissionError("refused")
                return original_mkdir(path, *args, **kwargs)

            stderr = io.StringIO()
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "clean_install.py",
                        "--repo",
                        str(repo),
                        "--wheel-dir",
                        str(wheel_dir),
                        "--out",
                        str(out),
                    ],
                ),
                patch.object(
                    clean_install.tempfile, "mkdtemp", side_effect=PermissionError("refused")
                ),
                patch.object(Path, "mkdir", refuse_output),
                contextlib.redirect_stderr(stderr),
            ):
                self.assertEqual(clean_install.main(), 1)

            self.assertIn("harness error: PermissionError: refused", stderr.getvalue())

    def test_browser_report_distinguishes_failed_install_from_preinstalled(self):
        self.assertEqual(
            clean_install.browser_outcome(
                "browser: FAILED chrome: missing", {"argv": ["uvx"], "exit_code": 1}, ""
            ),
            ("missing, and the browser install failed", False),
        )
        self.assertEqual(
            clean_install.browser_outcome(
                "browser: starts with sandbox (chrome)", {"argv": None}, ""
            ),
            ("preinstalled (chrome), not a cold install", False),
        )
        self.assertEqual(
            clean_install.browser_outcome(
                "browser: FAILED chrome: missing",
                {"argv": ["uvx"], "exit_code": 0},
                "browser: starts with sandbox (bundled chromium)",
                0,
            ),
            ("installed cold", True),
        )

    def test_doctor_plugs_require_platform_specific_identity(self):
        root = Path("/clean")
        pins = {"impeccable": "4.11.1", "rea": "6.10.1"}
        good = "\n".join(
            f"{name}: found at /clean/bin/{name}, verified ({pin})" for name, pin in pins.items()
        )
        self.assertEqual(clean_install.doctor_plug_findings(good, root, pins, windows=False), [])
        self.assertEqual(
            len(
                clean_install.doctor_plug_findings(
                    good.replace("/clean/bin/rea", "/outside/rea"), root, pins, windows=False
                )
            ),
            1,
        )
        self.assertEqual(
            len(
                clean_install.doctor_plug_findings(
                    good.replace("verified (4.11.1)", "unverified: hash mismatch"),
                    root,
                    pins,
                    windows=False,
                )
            ),
            1,
        )
        win = "\n".join(
            f"{name}: found at /clean/bin/{name}, unverified: add-on tools "
            "aren't verified on Windows yet; Piggyback won't run it."
            for name in pins
        )
        self.assertEqual(clean_install.doctor_plug_findings(win, root, pins, windows=True), [])

    def test_windows_plug_install_argv_comes_from_pins_and_accepts_skip_output(self):
        # A Windows path on every host: Python 3.11 drops the root when it converts a POSIX Path.
        root = PureWindowsPath("C:/clean/home/.npm-global")
        pins = {"impeccable": "4.11.1", "rea": "6.10.1"}
        output = "\n".join(
            f"{name}: found at {root / name}, unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}; "
            "Piggyback won't run it."
            for name in pins
        )

        for name in pins:
            with self.subTest(name=name):
                self.assertEqual(
                    clean_install.windows_plug_install_argv(name),
                    shlex.split(kit_mod.tools.PINS[name]["install"]),
                )
        self.assertEqual(
            clean_install.doctor_plug_findings(output, root.parent, pins, windows=True), []
        )

    def test_doctor_accepts_verbatim_windows_unverified_plug_lines(self):
        root = r"C:\Users\RUNNER~1\AppData\Local\Temp\pb-clean-fxgq2sry"
        plug_dir = root + r"\home\.npm-global"
        pins = {"impeccable": "4.11.1", "rea": "6.10.1"}
        lines = [
            (
                f"impeccable: found at {plug_dir}\\impeccable.CMD, "
                "unverified: add-on tools aren't verified on Windows yet; Piggyback won't run it. "
                "Install the pinned version with: npm install --global --ignore-scripts "
                "impeccable@4.11.1"
            ),
            (
                f"rea: found at {plug_dir}\\rea.CMD, "
                "unverified: add-on tools aren't verified on Windows yet; Piggyback won't run it. "
                "Install the pinned version with: npm install --global --ignore-scripts "
                "rea-agents@6.10.1"
            ),
        ]
        self.assertEqual(
            clean_install.doctor_plug_findings("\n".join(lines), root, pins, windows=True), []
        )

    def test_doctor_rejects_invalid_windows_plug_identity(self):
        root = r"C:\Users\RUNNER~1\AppData\Local\Temp\pb-clean-fxgq2sry"
        plug_dir = root + r"\home\.npm-global"
        pins = {"impeccable": "4.11.1"}
        base = f"impeccable: found at {plug_dir}\\impeccable.CMD, "
        invalid = (
            base + "unverified: SHA-256 does not match the pin; Piggyback won't run it.",
            base + "verified (4.11.1)",
            "impeccable: found at C:\\outside\\impeccable.CMD, unverified: add-on tools aren't "
            "verified on Windows yet; Piggyback won't run it.",
        )
        for line in invalid:
            with self.subTest(line=line):
                self.assertEqual(
                    clean_install.doctor_plug_findings(line, root, pins, windows=True),
                    ["doctor-after-impeccable"],
                )

    def test_kit_stage_states_must_match_platform(self):
        good = {
            "rea": {"state": "captured"},
            "impeccable": {"state": "done"},
            "craft": {"state": "missing"},
        }
        self.assertEqual(clean_install.kit_stage_findings(good, windows=False), [])
        bad = {**good, "rea": {"state": "failed"}}
        self.assertEqual(clean_install.kit_stage_findings(bad, windows=False), ["kit-stages"])
        win = {
            "rea": {
                "state": "skipped",
                "reason": "unverified: add-on tools aren't verified on Windows yet",
            },
            "impeccable": {
                "state": "skipped",
                "reason": "unverified: add-on tools aren't verified on Windows yet",
            },
            "craft": {
                "state": "skipped",
                "reason": "unverified: add-on tools aren't verified on Windows yet",
            },
        }
        self.assertEqual(clean_install.kit_stage_findings(win, windows=True), [])

    def test_kit_stage_findings_accepts_kit_written_windows_skips_and_rejects_missing_craft(self):
        reason = "unverified: add-on tools aren't verified on Windows yet"
        written = {
            "rea": {"state": "skipped", "reason": reason},
            "impeccable": {"state": "skipped", "reason": reason},
            "craft": {"state": "skipped", "reason": reason},
        }
        self.assertEqual(clean_install.kit_stage_findings(written, windows=True), [])
        missing = {**written, "craft": {"state": "missing"}}
        self.assertEqual(clean_install.kit_stage_findings(missing, windows=True), ["kit-stages"])

        linux = {
            "rea": {"state": "captured"},
            "impeccable": {"state": "done"},
            "craft": {"state": "missing"},
        }
        self.assertEqual(clean_install.kit_stage_findings(linux, windows=False), [])

    def test_check_validation_requires_attempt_one_record_for_checked_url(self):
        import hashlib
        import json

        url = "http://127.0.0.1:41827/"
        build = hashlib.sha256(url.encode("utf-8")).hexdigest()
        sample_footer = (
            '<!-- piggyback-check {"build": "'
            "67d879e33a3bcd339fe796c60b7357e75ff2c81b07648b47569896a46fad88b1"
            '", "attempts": [{"n": 1, "open": [], "fixed": [], '
            '"uncomparable": [], "warnings": 0, "anchors": '
            '{"nav_type": "378116d1e2e3b702"}}]} -->'
        )

        footer_data = json.loads(sample_footer[len("<!-- piggyback-check ") : -len(" -->")])
        footer_data["build"] = build
        footer = "<!-- piggyback-check " + json.dumps(footer_data) + " -->"

        def document(heading="## Attempt 1", attempt=None, footer_lines=None):
            body = _writer_check(url, [], 0).partition(kit_mod.MARKER)[0]
            record = footer_data["attempts"][0] if attempt is None else attempt
            record_line = (
                "<!-- piggyback-check "
                + json.dumps({"build": build, "attempts": [record]})
                + " -->"
            )
            endings = [record_line] if footer_lines is None else footer_lines
            return body.replace("## Attempt 1", heading, 1) + "\n".join(endings)

        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(document()), url, windows=False, plugs=True
            ),
            [],
        )
        invalid = {
            "attempt 10": document("## Attempt 10"),
            "empty attempt": document(attempt={}),
            "attempt number 2": document(attempt={**footer_data["attempts"][0], "n": 2}),
            "two footer lines": document(footer_lines=[footer, footer]),
            "footer not last": document(footer_lines=[footer, "after footer"]),
            "different URL digest": document().replace(build, "0" * 64),
            "no footer": document(footer_lines=[]),
        }
        for reason, text in invalid.items():
            with self.subTest(reason=reason):
                self.assertEqual(
                    clean_install.check_validation_findings(
                        self.check_folder(text), url, windows=False, plugs=False
                    ),
                    ["check-validation"],
                )

    def test_check_validation_requires_writer_summary_to_match_attempt(self):
        url = "http://127.0.0.1:41827/"
        text = _writer_check(url, [], 0, "not run: impeccable not found")
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(text), url, windows=False, plugs=False
            ),
            [],
        )
        altered = {
            "deleted lines": text.replace(
                "Fixed: none\nStill open: none\nUncomparable: none\n", ""
            ),
            "contradiction": text.replace("Still open: none", "Still open: nav_type"),
            "reordered": text.replace(
                "Fixed: none\nStill open: none\nUncomparable: none",
                "Still open: none\nFixed: none\nUncomparable: none",
            ),
        }
        for reason, bad_text in altered.items():
            with self.subTest(reason=reason):
                self.assertEqual(
                    clean_install.check_validation_findings(
                        self.check_folder(bad_text), url, windows=False, plugs=False
                    ),
                    ["check-validation"],
                )

    def test_check_validation_rejects_any_attempt_body_not_from_writer(self):
        url = "http://127.0.0.1:41827/"
        writer_empty = _writer_check(url, [], 0, "not run: impeccable not found")
        writer_open = _writer_check(
            url,
            [],
            0,
            "not run: impeccable not found",
            pins=[gap_mod.Pin(1, "nav_type", "Navigation: 12px → 14px", None, None)],
        )
        for valid_text in (writer_empty, writer_open):
            with self.subTest(control=valid_text == writer_open):
                self.assertEqual(
                    clean_install.check_validation_findings(
                        self.check_folder(valid_text), url, windows=False, plugs=False
                    ),
                    [],
                )

        attempt = kit_mod._attempts(kit_mod._parse_state(writer_empty.encode())["attempts"])[0]
        prefix = "\n".join(
            (
                f"Fixed: {kit_mod._names(attempt['fixed'])}",
                f"Still open: {kit_mod._names(attempt['open'])}",
                f"Uncomparable: {kit_mod._names(attempt['uncomparable'])}",
            )
        )
        altered = {
            "extra line after summary": writer_empty.replace(
                prefix + "\n\n## Differences", prefix + "\nStill open: nav_type\n\n## Differences"
            ),
            "second summary block": writer_empty.replace(
                prefix + "\n\n## Differences",
                prefix + "\nFixed: none\nStill open: nav_type\nUncomparable: none"
                "\n\n## Differences",
            ),
            "heading blank replaced": writer_empty.replace(
                "## Attempt 1\n\nFixed:", "## Attempt 1\nStill open: nav_type\nFixed:"
            ),
            "fenced summary": writer_empty.replace(prefix, "```\n" + prefix + "\n```"),
            "wrong Fixed": writer_empty.replace("Fixed: none", "Fixed: nav_type"),
            "wrong Still open": writer_empty.replace("Still open: none", "Still open: nav_type"),
            "wrong Uncomparable": writer_empty.replace(
                "Uncomparable: none", "Uncomparable: nav_type"
            ),
            "duplicate identical summary": writer_empty.replace(
                "Still open: none\nUncomparable:",
                "Still open: none\nStill open: none\nUncomparable:",
            ),
            "extra non-summary line": writer_empty.replace(
                "Uncomparable: none\n\n## Differences",
                "Uncomparable: none\nextra\n\n## Differences",
            ),
        }
        for reason, bad_text in altered.items():
            with self.subTest(reason=reason):
                self.assertEqual(
                    clean_install.check_validation_findings(
                        self.check_folder(bad_text), url, windows=False, plugs=False
                    ),
                    ["check-validation"],
                )

    def test_check_validation_rejects_stray_fences_and_unwriter_preamble(self):
        url = "http://127.0.0.1:41827/"
        status = "not run: impeccable not found"

        def validate(text):
            return clean_install.check_validation_findings(
                self.check_folder(text), url, windows=False, plugs=False
            )

        accepted = _writer_check(url, [], 0, status)
        self.assertEqual(validate(accepted), [])
        self.assertEqual(
            validate(
                _writer_check(
                    url,
                    [],
                    0,
                    status,
                    pins=[gap_mod.Pin(1, "nav_type", "Navigation: 12px → 14px", None, None)],
                )
            ),
            [],
        )
        pin = gap_mod.Pin(1, "motion_reach", "Fixed: nav_type", None, None)
        quoted = _writer_check(url, [], 0, status, pins=[pin])
        self.assertEqual(quoted.count("```page-data\nFixed: nav_type\n```"), 1)
        self.assertEqual(validate(quoted), [])
        literal = gap_mod.Pin(1, "motion_reach", "```\n~~~\nStill open: nav_type", None, None)
        wide = _writer_check(url, [], 0, status, pins=[literal])
        self.assertEqual(wide.count("````page-data\n```\n~~~\nStill open: nav_type\n````"), 1)
        self.assertEqual(validate(wide), [])
        for closer in ("   ```", "````", "```\t"):
            with self.subTest(early_close=closer):
                text = quoted.replace("Fixed: nav_type", closer + "\nFixed: nav_type", 1)
                self.assertEqual(validate(text), ["check-validation"])
            with self.subTest(nonwriter_close=closer):
                text = quoted.replace("Fixed: nav_type\n```", f"Fixed: nav_type\n{closer}", 1)
                self.assertEqual(validate(text), ["check-validation"])

        start = accepted.index("## Attempt 1")
        end = accepted.index("## Impeccable detect")
        for fence in ("```", "~~~", "````", "~~~~~"):
            with self.subTest(fence=fence, location="attempt through differences"):
                wrapped = f"{fence}\n{accepted[start:end]}{fence}\n"
                self.assertEqual(
                    validate(accepted[:start] + wrapped + accepted[end:]), ["check-validation"]
                )
            # Inside Differences the prefix alone cannot catch an ordinary fence.
            for info in ("", "text", " sh", "~example"):
                with self.subTest(fence=fence, info=info, location="differences"):
                    block = f"{fence}{info}\nexample\n{fence}\n"
                    self.assertEqual(
                        validate(accepted[:end] + block + accepted[end:]), ["check-validation"]
                    )

        for label in ("Fixed:", "Still open:", "Uncomparable:"):
            for location, index in (("preamble", start), ("differences", end)):
                with self.subTest(location=location, label=label):
                    text = accepted[:index] + f"{label} nav_type\n" + accepted[index:]
                    self.assertEqual(validate(text), ["check-validation"])
        for delimiter in ("   ```sh", " ~~~", "  ````\t", "~~~~`info"):
            with self.subTest(delimiter=delimiter):
                text = accepted[:end] + delimiter + "\n" + accepted[end:]
                self.assertEqual(validate(text), ["check-validation"])
        for original, altered in (
            ("# Check", "# Other"),
            ("127.0.0.1", "other"),
            ("Frozen reference:", "Reference:"),
            (gap_mod.DIFFERENCES_HEADING, "extra\n" + gap_mod.DIFFERENCES_HEADING),
        ):
            with self.subTest(prefix=original):
                self.assertEqual(
                    validate(accepted.replace(original, altered, 1)), ["check-validation"]
                )

    def test_check_validation_rejects_nonwriter_differences_lines(self):
        url = "http://127.0.0.1:41827/"
        accepted = _writer_check(url, [], 0, "not run: impeccable not found")

        def validate(text):
            return clean_install.check_validation_findings(
                self.check_folder(text), url, windows=False, plugs=False
            )

        self.assertEqual(validate(accepted), [])
        html_starts = (
            "<pre>",
            "<script>",
            "<style>",
            "<textarea>",
            "<!--",
            "<?php",
            "<!DOCTYPE html>",
            "<![CDATA[",
            "<div>",
            "<custom-tag>",
        )
        differences = accepted.index(gap_mod.DIFFERENCES_HEADING)
        impeccable = accepted.index("## Impeccable detect")
        stop = accepted.index("Stop:")
        for opener in html_starts:
            for location, index in (
                ("after heading", differences + len(gap_mod.DIFFERENCES_HEADING) + 1),
                ("before Impeccable", impeccable),
                ("before Stop", stop),
            ):
                with self.subTest(opener=opener, location=location):
                    self.assertEqual(
                        validate(accepted[:index] + opener + "\n" + accepted[index:]),
                        ["check-validation"],
                    )
        for line in (
            "Still open: nav_type",
            " Still open: nav_type",
            "  Still open: nav_type",
            " hello",
            "  hello",
            "   Still open: nav_type",
            "hello",
            "    hello",
            # Writer lines are judged at the column the writer emits them.
            " No differences above the thresholds.",
            "   - ① Heading: size 32px vs 40px",
            "    - Why it matters: shifted",
        ):
            with self.subTest(line=line):
                self.assertEqual(
                    validate(accepted[:impeccable] + line + "\n" + accepted[impeccable:]),
                    ["check-validation"],
                )
        several = [
            gap_mod.Pin(1, "heading_type", "Heading: size 32px vs 40px", None, None),
            gap_mod.Pin(2, "heading_type", "Heading: tracking 0em vs 0.02em", None, None),
            gap_mod.Pin(3, "motion_reach", "motion count differs", None, None),
            gap_mod.Pin(
                None, None, "Navigation: not found on the build — can't compare", None, None
            ),
        ]
        for pins in (
            [gap_mod.Pin(1, "motion_reach", "motion count differs", None, None)],
            several,
        ):
            with self.subTest(pins=len(pins)):
                self.assertEqual(
                    validate(_writer_check(url, [], 0, "not run: impeccable not found", pins=pins)),
                    [],
                )
        ran = _writer_check(url, [kit_mod._finding(None, Path.cwd())], 1, "ran")
        self.assertEqual(validate(ran), [])
        page_text = _writer_check(
            url,
            [],
            0,
            "not run: impeccable not found",
            pins=[gap_mod.Pin(1, "motion_reach", "Still open: nav_type", None, None)],
        )
        self.assertEqual(validate(page_text), [])

    def test_no_differences_sentence_must_be_the_only_visible_difference_row(self):
        url = "http://127.0.0.1:41827/"
        accepted = _writer_check(
            url,
            [],
            0,
            "not run: impeccable not found",
            pins=[
                gap_mod.Pin(
                    None, None, "Navigation: not found on the build — can't compare", None, None
                )
            ],
        )
        genuine_empty = _writer_check(url, [], 0, "not run: impeccable not found")

        def validate(text):
            return clean_install.check_validation_findings(
                self.check_folder(text), url, windows=False, plugs=False
            )

        self.assertEqual(validate(accepted), [])
        self.assertEqual(validate(genuine_empty), [])
        changed = accepted.replace(
            gap_mod.DIFFERENCES_HEADING + "\n\n",
            gap_mod.DIFFERENCES_HEADING
            + "\n\nNo differences above the thresholds.\n"
            + "- Navigation: not found on the build — can't compare\n",
            1,
        )
        self.assertEqual(validate(changed), ["check-validation"])

    def test_no_differences_sentence_stands_alone_in_real_ci_report(self):
        def validate(text):
            return clean_install.check_validation_findings(
                self.check_folder(text), _CI_CHECK_URL, windows=False, plugs=True
            )

        self.assertEqual(hashlib.sha256(_CI_CHECK.encode()).hexdigest(), _CI_CHECK_SHA256)
        self.assertEqual(validate(_CI_CHECK), [])
        start = _CI_CHECK.index(gap_mod.DIFFERENCES_HEADING)
        end = _CI_CHECK.index("## Impeccable detect")
        # The writer's own empty section, in place of the CI report's can't-compare rows.
        empty = _CI_CHECK[:start] + gap_mod.render([]) + "\n" + _CI_CHECK[end:]
        self.assertEqual(validate(empty), [])
        sentence = "No differences above the thresholds.\n"
        additions = {
            "one diagnostic": (
                "- Motion: the build capture lists only the 20 motion types used by the most "
                "elements, so types beyond those weren't compared.\n"
            ),
            "standalone page-data fence": "\n```page-data\nx\n```\n",
            "can't compare row": (
                "- Heading: not found on the reference and the build — can't compare\n"
            ),
        }
        for label, addition in additions.items():
            with self.subTest(label=label):
                changed = empty.replace(sentence, sentence + addition, 1)
                self.assertEqual(len(changed) - len(empty), len(addition))
                self.assertEqual(validate(changed), ["check-validation"])

    def test_check_validation_rejects_lone_carriage_return_inside_fenced_detail(self):
        url = "https://example.test/"
        motion = _writer_check(
            url, [], 0, pins=[gap_mod.Pin(1, "motion_reach", "separator-control", None, None)]
        )
        reports = {
            "motion fence": (url, motion, "separator-control", "separator\rcontrol"),
            "real CI fence": (_CI_CHECK_URL, _CI_CHECK, "#eeeeee\n", "#eee\reee\n"),
        }

        def validate(text, report_url):
            return clean_install.check_validation_findings(
                text.encode(), report_url, False, plugs=False
            )

        for label, (report_url, report, inside, broken) in reports.items():
            with self.subTest(label=label):
                self.assertEqual(validate(report, report_url), [])
                self.assertEqual(validate(report.replace("\n", "\r\n"), report_url), [])
                self.assertEqual(report.count(inside), 1)
                self.assertEqual(
                    validate(report.replace(inside, broken), report_url), ["check-validation"]
                )

    def test_check_validation_rejects_unterminated_footer_in_kit_folder(self):
        url = "http://127.0.0.1:41827/"
        text = _writer_check(url, [kit_mod._finding(None, Path.cwd())], 1)
        folder = self.check_folder(text.removesuffix(" -->\n"))

        self.assertEqual(
            clean_install.check_validation_findings(folder, url, windows=False, plugs=False),
            ["check-validation"],
        )

    def test_check_validation_checks_each_pass_url_for_both_platforms(self):
        url = "http://127.0.0.1:41827/"
        for pass_name in ("cold", "warm"):
            for windows, status in (
                (False, "ran"),
                (True, f"skipped: unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}"),
            ):
                with self.subTest(pass_name=pass_name, windows=windows):
                    text = _writer_check(url, [], 0, status)
                    self.assertEqual(
                        clean_install.check_validation_findings(
                            self.check_folder(text), url, windows=windows, plugs=True
                        ),
                        [],
                    )
                    for bad_text in (
                        text.partition(kit_mod.MARKER)[0],  # no recorded check
                        text.replace('"n": 1', '"n": 2'),
                    ):
                        self.assertEqual(
                            clean_install.check_validation_findings(
                                self.check_folder(bad_text), url, windows=windows, plugs=True
                            ),
                            ["check-validation"],
                        )

    def test_check_without_plugs_accepts_valid_attempt(self):
        url = "http://127.0.0.1:41827/"
        text = _writer_check(url, [], 0, "not run: impeccable not found")
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(text), url, windows=False, plugs=False
            ),
            [],
        )

    def test_check_with_plugs_requires_impeccable_line(self):
        url = "http://127.0.0.1/"
        for windows in (False, True):
            with self.subTest(windows=windows):
                status = (
                    f"skipped: unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}" if windows else "ran"
                )
                report = _writer_check(url, [], 0, status)
                before, heading, after = report.partition("## Impeccable detect\n\n")
                text = before + heading + after.partition("\n")[2]
                self.assertEqual(
                    clean_install.check_validation_findings(
                        self.check_folder(text), url, windows=windows, plugs=True
                    ),
                    ["check-validation"],
                )

    def test_check_without_plugs_still_rejects_placeholder(self):
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder("# Check\n\nNot run.\n"),
                "http://127.0.0.1/",
                windows=False,
                plugs=False,
            ),
            ["check-validation"],
        )

    @unittest.skipIf(__import__("os").name == "nt", "symlinks require Windows privileges")
    def test_main_rejects_linked_artifacts_without_archiving_them(self):
        import json
        import sys
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheel_dir = root / "wheels"
            wheel_dir.mkdir()
            (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
            out = root / "out"
            kit_json_marker = "unique-kit-json-link-marker"
            check_marker = "unique-check-link-marker"
            kit_json_sentinel = root / "kit-json-sentinel"
            kit_json_sentinel.write_text(
                json.dumps({"piggyback": __version__, "stages": {}, "marker": kit_json_marker})
            )
            check_urls = {}
            doctor_calls = 0

            def run(argv, **kwargs):
                nonlocal doctor_calls
                output = "stubbed subprocess ran"
                if argv[0].endswith("npx"):
                    installed = Path(kwargs["cwd"]) / ".claude/skills/piggyback/SKILL.md"
                    installed.parent.mkdir(parents=True)
                    installed.write_bytes(
                        (SCRIPT.parents[1] / "skills/piggyback/SKILL.md").read_bytes()
                    )
                elif "doctor" in argv:
                    doctor_calls += 1
                    output = (
                        f'Install the browser with: uvx --from "piggyback-design[measure]=='
                        f'{__version__}" playwright install chromium'
                        if doctor_calls == 1
                        else "browser: starts with sandbox (bundled chromium)"
                    )
                elif "kit" in argv and "check" in argv:
                    kit = Path(argv[argv.index("--kit") + 1])
                    url = argv[argv.index("--build") + 1]
                    check_urls[kit.name] = url
                    # A valid record for this build, so only the link can keep it out.
                    target = root / f"check-sentinel-{kit.name}"
                    target.write_text(_valid_check(url), encoding="utf-8")
                    (kit / "CHECK.md").symlink_to(target)
                elif argv[0].endswith("uvx") and "--out" in argv:
                    kit = Path(argv[argv.index("--out") + 1])
                    kit.mkdir()
                    manifest = kit / "kit.json"
                    manifest.write_text(json.dumps({"piggyback": __version__, "stages": {}}))
                    if kit.name == "kit-1":
                        manifest.unlink()
                        manifest.symlink_to(kit_json_sentinel)
                return SimpleNamespace(returncode=0, stdout=output)

            with (
                patch.object(
                    clean_install.shutil, "which", side_effect=lambda name, **_kw: f"/stub/{name}"
                ),
                patch.object(clean_install.subprocess, "run", side_effect=run),
                patch.object(clean_install.platform, "platform", return_value="stub"),
                patch.object(
                    sys,
                    "argv",
                    [
                        str(SCRIPT),
                        "--repo",
                        str(SCRIPT.parents[1]),
                        "--wheel-dir",
                        str(wheel_dir),
                        "--out",
                        str(out),
                    ],
                ),
            ):
                status = clean_install.main()

            failures = json.loads((out / "clean-install.json").read_text())["failures"]
            linked = (root / "check-sentinel-kit-1").read_bytes()
            self.assertEqual(
                clean_install.check_validation_findings(
                    linked, check_urls["kit-1"], windows=False, plugs=False
                ),
                [],
            )
            self.assertIn("kit-cold-validation", failures)
            self.assertIn("check-cold-validation", failures)
            self.assertEqual(status, 1)
            self.assertFalse((out / "kit.json").exists())
            self.assertFalse((out / "CHECK.md").exists())
            self.assertTrue((out / "clean-install.json").exists())
            self.assertTrue((out / "07-check-cold.log").exists())
            self.assertFalse(
                any(
                    marker in path.read_text(encoding="utf-8", errors="ignore")
                    for path in out.rglob("*")
                    if path.is_file()
                    for marker in (kit_json_marker, check_marker)
                )
            )

    def test_main_rejects_non_object_manifest(self):
        import json
        import sys
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheel_dir = root / "wheels"
            wheel_dir.mkdir()
            (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
            out = root / "out"
            doctor_calls = 0

            def run(argv, **kwargs):
                nonlocal doctor_calls
                output = "stubbed subprocess ran"
                if argv[0].endswith("npx"):
                    installed = Path(kwargs["cwd"]) / ".claude/skills/piggyback/SKILL.md"
                    installed.parent.mkdir(parents=True)
                    installed.write_bytes(
                        (SCRIPT.parents[1] / "skills/piggyback/SKILL.md").read_bytes()
                    )
                elif "doctor" in argv:
                    doctor_calls += 1
                    output = (
                        "Install the browser with: uvx --from "
                        f'"piggyback-design[measure]=={__version__}" '
                        "playwright install chromium"
                        if doctor_calls == 1
                        else "browser: starts with sandbox (bundled chromium)"
                    )
                elif "kit" in argv and "check" in argv:
                    kit = Path(argv[argv.index("--kit") + 1])
                    (kit / "CHECK.md").write_text("# Check\n", encoding="utf-8")
                elif argv[0].endswith("uvx") and "--out" in argv:
                    kit = Path(argv[argv.index("--out") + 1])
                    kit.mkdir()
                    (kit / "kit.json").write_text("[]", encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout=output)

            with (
                patch.object(
                    clean_install.shutil, "which", side_effect=lambda name, **_kw: f"/stub/{name}"
                ),
                patch.object(clean_install.subprocess, "run", side_effect=run),
                patch.object(clean_install.platform, "platform", return_value="stub"),
                patch.object(
                    sys,
                    "argv",
                    [
                        str(SCRIPT),
                        "--repo",
                        str(SCRIPT.parents[1]),
                        "--wheel-dir",
                        str(wheel_dir),
                        "--out",
                        str(out),
                    ],
                ),
            ):
                status = clean_install.main()

            self.assertEqual(status, 1)
            self.assertIn(
                "kit-cold-validation",
                json.loads((out / "clean-install.json").read_text())["failures"],
            )
            self.assertTrue((out / "clean-install.json").exists())
            self.assertFalse((out / "kit.json").exists())

    def test_main_does_not_archive_cold_artifact_when_step_or_stage_fails(self):
        import json
        import sys
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        # Valid for the platform the script checks, so each scenario changes one condition.
        windows = clean_install.os.name == "nt"
        unverified = "unverified: add-on tools aren't verified on Windows yet"
        plug_stages = (
            {
                name: {"state": "skipped", "reason": unverified}
                for name in ("rea", "impeccable", "craft")
            }
            if windows
            else {
                "rea": {"state": "captured"},
                "impeccable": {"state": "done"},
                "craft": {"state": "missing"},
            }
        )
        for failed_step in ("kit", "kit-stage", "check"):
            with self.subTest(failed_step=failed_step), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                wheel_dir = root / "wheels"
                wheel_dir.mkdir()
                (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
                out = root / "out"
                doctor_calls = 0

                def run(argv, _failed_step=failed_step, **kwargs):
                    nonlocal doctor_calls
                    output = "stubbed subprocess ran"
                    if argv[0].endswith("npx"):
                        installed = Path(kwargs["cwd"]) / ".claude/skills/piggyback/SKILL.md"
                        installed.parent.mkdir(parents=True)
                        installed.write_bytes(
                            (SCRIPT.parents[1] / "skills/piggyback/SKILL.md").read_bytes()
                        )
                    elif "doctor" in argv:
                        doctor_calls += 1
                        output = (
                            'Install the browser with: uvx --from "piggyback-design[measure]=='
                            f'{__version__}" playwright install chromium'
                            if doctor_calls == 1
                            else "browser: starts with sandbox (bundled chromium)"
                        )
                    if "kit" in argv and "check" in argv:
                        kit = Path(argv[argv.index("--kit") + 1])
                        url = argv[argv.index("--build") + 1]
                        impeccable = f"Impeccable: skipped: {unverified}" if windows else None
                        (kit / "CHECK.md").write_text(
                            _valid_check(url, impeccable), encoding="utf-8"
                        )
                        return SimpleNamespace(
                            returncode=1 if _failed_step == "check" and kit.name == "kit-1" else 0,
                            stdout=output,
                        )
                    elif argv[0].endswith("uvx") and "--out" in argv:
                        kit = Path(argv[argv.index("--out") + 1])
                        kit.mkdir()
                        stages = dict(plug_stages)
                        if _failed_step == "kit-stage":
                            stages["rea"] = {"state": "failed"}
                        artifacts = _kit_images(kit)
                        (kit / "kit.json").write_text(
                            json.dumps(
                                {"piggyback": __version__, "stages": stages, "artifacts": artifacts}
                            ),
                            encoding="utf-8",
                        )
                        if _failed_step == "kit" and kit.name == "kit-1":
                            return SimpleNamespace(returncode=1, stdout=output)
                    return SimpleNamespace(returncode=0, stdout=output)

                with (
                    patch.object(
                        clean_install.shutil,
                        "which",
                        side_effect=lambda name, **_kw: f"/stub/{name}",
                    ),
                    patch.object(clean_install.subprocess, "run", side_effect=run),
                    patch.object(clean_install.platform, "platform", return_value="stub"),
                    patch.object(
                        sys,
                        "argv",
                        [
                            str(SCRIPT),
                            "--repo",
                            str(SCRIPT.parents[1]),
                            "--wheel-dir",
                            str(wheel_dir),
                            "--out",
                            str(out),
                            "--plugs",
                        ],
                    ),
                ):
                    status = clean_install.main()
                failures = json.loads((out / "clean-install.json").read_text())["failures"]
                self.assertEqual(status, 1)
                failure, kept_out, archived = {
                    "kit": ("kit-cold", "kit.json", "CHECK.md"),
                    "kit-stage": ("kit-cold-stages", "kit.json", "CHECK.md"),
                    "check": ("check-cold", "CHECK.md", "kit.json"),
                }[failed_step]
                cold = {
                    "kit-cold",
                    "kit-cold-stages",
                    "kit-cold-validation",
                    "check-cold",
                    "check-cold-validation",
                }
                # Only the injected failure: every other cold artifact is valid.
                self.assertEqual(cold.intersection(failures), {failure})
                self.assertFalse((out / kept_out).exists())
                self.assertTrue((out / archived).exists())

    def test_main_nested_manifest_records_validation_failure_and_summary(self):
        import json
        import sys
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheel_dir = root / "wheels"
            wheel_dir.mkdir()
            (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
            out = root / "out"
            doctor_calls = 0

            def run(argv, **kwargs):
                nonlocal doctor_calls
                output = "stubbed subprocess ran"
                if argv[0].endswith("npx"):
                    installed = Path(kwargs["cwd"]) / ".claude/skills/piggyback/SKILL.md"
                    installed.parent.mkdir(parents=True)
                    installed.write_bytes(
                        (SCRIPT.parents[1] / "skills/piggyback/SKILL.md").read_bytes()
                    )
                elif "doctor" in argv:
                    doctor_calls += 1
                    output = (
                        "Install the browser with: uvx --from "
                        f'"piggyback-design[measure]=={__version__}" '
                        "playwright install chromium"
                        if doctor_calls == 1
                        else "browser: starts with sandbox (bundled chromium)"
                    )
                elif argv[0].endswith("uvx") and "--out" in argv:
                    kit = Path(argv[argv.index("--out") + 1])
                    kit.mkdir()
                    (kit / "kit.json").write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8")
                elif "kit" in argv and "check" in argv:
                    kit = Path(argv[argv.index("--kit") + 1])
                    (kit / "CHECK.md").write_text("# Check\n\n## Attempt 1\n", encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout=output)

            with (
                patch.object(
                    clean_install.shutil, "which", side_effect=lambda name, **_kw: f"/stub/{name}"
                ),
                patch.object(clean_install.subprocess, "run", side_effect=run),
                patch.object(clean_install.platform, "platform", return_value="stub"),
                patch.object(
                    sys,
                    "argv",
                    [
                        str(SCRIPT),
                        "--repo",
                        str(SCRIPT.parents[1]),
                        "--wheel-dir",
                        str(wheel_dir),
                        "--out",
                        str(out),
                    ],
                ),
            ):
                status = clean_install.main()
            summary = json.loads((out / "clean-install.json").read_text())
            self.assertEqual(status, 1)
            self.assertIn("kit-cold-validation", summary["failures"])
            self.assertTrue((out / "clean-install.json").exists())
            self.assertTrue((out / "clean-install.md").exists())

    def test_main_keeps_summaries_when_diagnostic_subprocess_fails(self):
        import json
        import subprocess
        import sys
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        for diagnostic_error, expected_unavailable in (
            (subprocess.TimeoutExpired(["npm", "config", "get", "cache"], 30), "npm"),
            (OSError("version probe could not launch"), "node"),
        ):
            with (
                self.subTest(diagnostic=expected_unavailable),
                tempfile.TemporaryDirectory() as temp,
            ):
                root = Path(temp)
                wheel_dir = root / "wheels"
                wheel_dir.mkdir()
                (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
                out = root / "out"
                doctor_calls = 0

                def run(argv, _error=diagnostic_error, _unavailable=expected_unavailable, **kwargs):
                    nonlocal doctor_calls
                    if _unavailable == "npm" and argv[:3] == ["/stub/npm", "config", "get"]:
                        raise _error
                    if _unavailable == "node" and argv[0] == "/stub/node":
                        raise _error
                    output = "stubbed subprocess ran"
                    if argv[0].endswith("npx"):
                        installed = Path(kwargs["cwd"]) / ".claude/skills/piggyback/SKILL.md"
                        installed.parent.mkdir(parents=True)
                        installed.write_bytes(
                            (SCRIPT.parents[1] / "skills/piggyback/SKILL.md").read_bytes()
                        )
                    elif "doctor" in argv:
                        doctor_calls += 1
                        output = (
                            "Install the browser with: uvx --from "
                            f'"piggyback-design[measure]=={__version__}" '
                            "playwright install chromium"
                            if doctor_calls == 1
                            else "browser: starts with sandbox (bundled chromium)"
                        )
                    elif argv[0].endswith("uvx") and "--out" in argv:
                        kit = Path(argv[argv.index("--out") + 1])
                        kit.mkdir()
                        (kit / "kit.json").write_text(
                            "[" * 100_000 + "]" * 100_000, encoding="utf-8"
                        )
                    elif "kit" in argv and "check" in argv:
                        kit = Path(argv[argv.index("--kit") + 1])
                        (kit / "CHECK.md").write_text("# Check\n\n## Attempt 1\n", encoding="utf-8")
                    return SimpleNamespace(returncode=0, stdout=output)

                with (
                    patch.object(
                        clean_install.shutil,
                        "which",
                        side_effect=lambda name, **_kw: f"/stub/{name}",
                    ),
                    patch.object(clean_install.subprocess, "run", side_effect=run),
                    patch.object(clean_install.platform, "platform", return_value="stub"),
                    patch.object(
                        sys,
                        "argv",
                        [
                            str(SCRIPT),
                            "--repo",
                            str(SCRIPT.parents[1]),
                            "--wheel-dir",
                            str(wheel_dir),
                            "--out",
                            str(out),
                        ],
                    ),
                ):
                    status = clean_install.main()
                summary = json.loads((out / "clean-install.json").read_text())
                report = (out / "clean-install.md").read_text()
                self.assertEqual(status, 1)
                self.assertIn("kit-cold-validation", summary["failures"])
                self.assertTrue((out / "clean-install.json").exists())
                self.assertTrue((out / "clean-install.md").exists())
                if expected_unavailable == "node":
                    self.assertEqual(summary["node"], "unavailable")
                else:
                    self.assertTrue(summary["component_footprints_bytes"]["npm_cache"]["missing"])
                self.assertIn("not measured (missing)", report)

    def test_main_does_not_archive_invalid_plain_cold_artifacts(self):
        import json
        import sys
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheel_dir = root / "wheels"
            wheel_dir.mkdir()
            (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
            out = root / "out"
            kit_marker = "plain-invalid-kit-marker-73bf"
            check_marker = "plain-invalid-check-marker-8ad1"
            doctor_calls = 0

            def run(argv, **kwargs):
                nonlocal doctor_calls
                output = "stubbed subprocess ran"
                if argv[0].endswith("npx"):
                    installed = Path(kwargs["cwd"]) / ".claude/skills/piggyback/SKILL.md"
                    installed.parent.mkdir(parents=True)
                    installed.write_bytes(
                        (SCRIPT.parents[1] / "skills/piggyback/SKILL.md").read_bytes()
                    )
                elif "doctor" in argv:
                    doctor_calls += 1
                    output = (
                        "Install the browser with: uvx --from "
                        f'"piggyback-design[measure]=={__version__}" '
                        "playwright install chromium"
                        if doctor_calls == 1
                        else "browser: starts with sandbox (bundled chromium)"
                    )
                elif "kit" in argv and "check" in argv:
                    kit = Path(argv[argv.index("--kit") + 1])
                    (kit / "CHECK.md").write_text("# Check\n" + check_marker, encoding="utf-8")
                elif argv[0].endswith("uvx") and "--out" in argv:
                    kit = Path(argv[argv.index("--out") + 1])
                    kit.mkdir()
                    (kit / "kit.json").write_text(
                        json.dumps({"piggyback": "0.0.0", "marker": kit_marker}), encoding="utf-8"
                    )
                return SimpleNamespace(returncode=0, stdout=output)

            with (
                patch.object(
                    clean_install.shutil, "which", side_effect=lambda name, **_kw: f"/stub/{name}"
                ),
                patch.object(clean_install.subprocess, "run", side_effect=run),
                patch.object(clean_install.platform, "platform", return_value="stub"),
                patch.object(
                    sys,
                    "argv",
                    [
                        str(SCRIPT),
                        "--repo",
                        str(SCRIPT.parents[1]),
                        "--wheel-dir",
                        str(wheel_dir),
                        "--out",
                        str(out),
                    ],
                ),
            ):
                status = clean_install.main()

            summary = json.loads((out / "clean-install.json").read_text())
            self.assertEqual(status, 1)
            self.assertIn("kit-cold-validation", summary["failures"])
            self.assertIn("check-cold-validation", summary["failures"])
            self.assertFalse((out / "kit.json").exists())
            self.assertFalse((out / "CHECK.md").exists())
            self.assertTrue((out / "07-check-cold.log").exists())
            self.assertFalse(
                any(
                    marker in path.read_text(encoding="utf-8", errors="ignore")
                    for path in out.rglob("*")
                    if path.is_file()
                    for marker in (kit_marker, check_marker)
                )
            )

    def _main_runs_every_engine_call_from_candidate_wheel(
        self,
        after_output,
        expected_cold,
        expected_report,
        expected_status=0,
        expected_failure=None,
        image_fault=None,
        expect_no_cold_manifest=False,
        absent_failure=None,
        kit_root_link=False,
        kit_root_reparse=None,
        swap_kit_root_during_check=False,
        doctor_output=None,
        doctor_exit=1,
        expect_browser_install=True,
        doctor_timeout=False,
        doctor_after_exit=0,
    ):
        import json
        import sys
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()  # main() names the resolved wheel (/private/var, RUNNER~1)
            wheel_dir = root / "wheels"
            wheel_dir.mkdir()
            wheel = wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl"
            wheel.touch()
            out = root / "out"
            calls = []
            reads = []
            kit_roots = set()
            original_read_plain = kit_mod.read_plain
            original_lstat = Path.lstat
            doctor_calls = 0

            def read_plain(path, *args, **kwargs):
                reads.append(Path(path).name)
                return original_read_plain(path, *args, **kwargs)

            def lstat(path, *args, **kwargs):
                result = original_lstat(path, *args, **kwargs)
                if Path(path) in kit_roots and kit_root_reparse:
                    metadata = {
                        "st_mode": stat.S_IFDIR | 0o755,
                        "st_file_attributes": 0x400,
                    }
                    if kit_root_reparse == "tag":
                        metadata["st_reparse_tag"] = 0xA0000003
                    return SimpleNamespace(**metadata)
                return result

            def run(argv, **kwargs):
                nonlocal doctor_calls
                calls.append(argv)
                output = "stubbed subprocess ran"
                if argv[0].endswith("npx"):
                    installed = Path(kwargs["cwd"]) / ".claude/skills/piggyback/SKILL.md"
                    installed.parent.mkdir(parents=True)
                    installed.write_bytes(
                        (SCRIPT.parents[1] / "skills/piggyback/SKILL.md").read_bytes()
                    )
                elif "doctor" in argv:
                    doctor_calls += 1
                    if doctor_timeout and doctor_calls == 1:
                        raise clean_install.subprocess.TimeoutExpired(
                            argv, 300, output=doctor_output
                        )
                    output = (
                        doctor_output
                        if doctor_output is not None and doctor_calls == 1
                        else (
                            "browser: FAILED chrome: BrowserType.launch: Chromium distribution "
                            "'chrome' is not found at /opt/google/chrome/chrome; bundled chromium: "
                            "BrowserType.launch: Executable doesn't exist at "
                            "/tmp/pb-clean/home/.cache/ms-playwright/chromium_headless_shell-1255/"
                            "chrome-headless-shell-linux64/chrome-headless-shell\n"
                            "Install the browser with: uvx --from "
                            f'"piggyback-design[measure]=={__version__}" '
                            "playwright install chromium"
                        )
                        if doctor_calls == 1
                        else after_output
                    )
                elif "kit" in argv and "check" in argv:
                    kit = Path(argv[argv.index("--kit") + 1])
                    if swap_kit_root_during_check:
                        real_kit = kit.with_name(f"{kit.name}-real")
                        kit.rename(real_kit)
                        kit.symlink_to(real_kit, target_is_directory=True)
                    url = argv[argv.index("--build") + 1]
                    (kit / "CHECK.md").write_text(
                        _valid_check(url, HOST_IMPECCABLE), encoding="utf-8"
                    )
                elif argv[0].endswith("uvx") and "--out" in argv:
                    kit = Path(argv[argv.index("--out") + 1])
                    kit.mkdir()
                    kit_roots.add(kit)
                    artifacts = _kit_images(kit, image_fault)
                    (kit / "kit.json").write_text(
                        json.dumps({"piggyback": __version__, "stages": {}, "artifacts": artifacts})
                    )
                    if kit_root_link:
                        real_kit = kit.with_name(f"{kit.name}-real")
                        kit.rename(real_kit)
                        kit.symlink_to(real_kit, target_is_directory=True)
                return SimpleNamespace(
                    returncode=(doctor_exit if doctor_calls == 1 else doctor_after_exit)
                    if "doctor" in argv
                    else 0,
                    stdout=output,
                )

            with (
                patch.object(
                    clean_install.shutil, "which", side_effect=lambda name, **_kw: f"/stub/{name}"
                ),
                patch.object(clean_install.subprocess, "run", side_effect=run),
                patch.object(kit_mod, "read_plain", side_effect=read_plain),
                patch.object(Path, "lstat", lstat),
                # On macOS, platform.platform() runs `file` through the stubbed run.
                patch.object(clean_install.platform, "platform", return_value="stub"),
                patch.object(
                    sys,
                    "argv",
                    [
                        str(SCRIPT),
                        "--repo",
                        str(SCRIPT.parents[1]),
                        "--wheel-dir",
                        str(wheel_dir),
                        "--out",
                        str(out),
                    ],
                ),
            ):
                status = clean_install.main()

            self.assertEqual(status, expected_status)
            engine = f"piggyback-design[measure] @ {wheel.as_uri()}"
            doctor_calls = [argv for argv in calls if "doctor" in argv]
            kit_calls = [argv for argv in calls if "kit" in argv and "check" not in argv]
            check_calls = [argv for argv in calls if "kit" in argv and "check" in argv]
            self.assertEqual(len(doctor_calls), 2)
            self.assertEqual(len(kit_calls), 2)
            self.assertEqual(
                len(check_calls), 2 if not kit_root_link and not kit_root_reparse else 0
            )
            engine_calls = doctor_calls + kit_calls + check_calls
            if kit_root_link or kit_root_reparse:
                self.assertEqual(reads, [])
                self.assertFalse((out / "CHECK.md").exists())
                self.assertFalse((out / "kit.json").exists())
                self.assertIn(
                    "kit-cold-validation",
                    json.loads((out / "clean-install.json").read_text())["failures"],
                )
            if swap_kit_root_during_check:
                self.assertNotIn("CHECK.md", reads)
                self.assertFalse((out / "CHECK.md").exists())
            self.assertTrue(any("doctor" in argv for argv in engine_calls))
            self.assertTrue(any("kit" in argv and "check" not in argv for argv in engine_calls))
            self.assertEqual(
                any("kit" in argv and "check" in argv for argv in engine_calls),
                not kit_root_link and not kit_root_reparse,
            )
            for argv in engine_calls:
                subcommand = "doctor" if "doctor" in argv else "kit"
                expected_prefix = ["uvx", "--from", engine, "piggyback", subcommand]
                if subcommand == "kit" and "check" in argv:
                    expected_prefix.append("check")
                self.assertEqual(argv[: len(expected_prefix)], expected_prefix)
            browser_calls = [argv for argv in calls if "playwright" in argv and "install" in argv]
            self.assertEqual(len(browser_calls), int(expect_browser_install))
            if expect_browser_install:
                browser = browser_calls[0]
                self.assertEqual(
                    browser,
                    [
                        "uvx",
                        "--from",
                        f"piggyback-design[measure]=={__version__}",
                        "playwright",
                        "install",
                        "chromium",
                    ],
                )
            summary = json.loads((out / "clean-install.json").read_text())
            markdown = (out / "clean-install.md").read_text()
            self.assertIs(summary["browser_cold"], expected_cold)
            self.assertIn(f"Browser: {expected_report}", markdown)
            if expected_failure:
                self.assertIn(expected_failure, summary["failures"])
            if absent_failure:
                self.assertNotIn(absent_failure, summary["failures"])
            if expect_no_cold_manifest:
                self.assertFalse((out / "kit.json").exists())

    @unittest.skipIf(os.name == "nt", "directory symlinks require privileges on Windows")
    def test_main_rejects_kit_root_symlink_before_reading_or_archiving(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            expected_failure="kit-cold-validation",
            kit_root_link=True,
        )

    def test_main_rejects_kit_root_reparse_tag_before_reading_or_archiving(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            kit_root_reparse="tag",
        )

    def test_main_rejects_kit_root_reparse_attribute_before_reading_or_archiving(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            kit_root_reparse="attributes",
        )

    def test_main_does_not_read_check_after_kit_root_becomes_link_during_check(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            swap_kit_root_during_check=True,
        )

    def test_main_reports_a_cold_browser_started_after_install(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)", True, "installed cold"
        )

    def test_main_times_cold_and_warm_passes_without_footprint_collection(self):
        import json
        import sys
        import tempfile

        clock = [0.0]
        kit_s, check_s, footprint_s = 3.0, 2.0, 1000.0

        def run(argv, **kwargs):
            output = "stubbed subprocess ran"
            if argv[0].endswith("npx"):
                installed = Path(kwargs["cwd"]) / ".claude/skills/piggyback/SKILL.md"
                installed.parent.mkdir(parents=True)
                installed.write_bytes(
                    (SCRIPT.parents[1] / "skills/piggyback/SKILL.md").read_bytes()
                )
            elif argv[1:] in (["cache", "dir"], ["config", "get", "cache"]):
                clock[0] += footprint_s  # cold-only footprint probes
            elif "kit" in argv and "check" in argv:
                clock[0] += check_s
                kit = Path(argv[argv.index("--kit") + 1])
                url = argv[argv.index("--build") + 1]
                (kit / "CHECK.md").write_text(_valid_check(url, HOST_IMPECCABLE), encoding="utf-8")
            elif argv[0].endswith("uvx") and "--out" in argv:
                clock[0] += kit_s
                kit = Path(argv[argv.index("--out") + 1])
                kit.mkdir()
                artifacts = _kit_images(kit)
                (kit / "kit.json").write_text(
                    json.dumps({"piggyback": __version__, "stages": {}, "artifacts": artifacts})
                )
            return SimpleNamespace(returncode=0, stdout=output)

        original_footprints = clean_install.component_footprints

        def footprints(*args):
            clock[0] += footprint_s
            return original_footprints(*args)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            wheel_dir = root / "wheels"
            wheel_dir.mkdir()
            (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
            out = root / "out"
            with (
                patch.object(
                    clean_install.shutil, "which", side_effect=lambda name, **_kw: f"/stub/{name}"
                ),
                patch.object(clean_install.subprocess, "run", side_effect=run),
                patch.object(clean_install.time, "monotonic", side_effect=lambda: clock[0]),
                patch.object(clean_install, "component_footprints", side_effect=footprints),
                patch.object(clean_install.platform, "platform", return_value="stub"),
                patch.object(
                    sys,
                    "argv",
                    [
                        str(SCRIPT),
                        "--repo",
                        str(SCRIPT.parents[1]),
                        "--wheel-dir",
                        str(wheel_dir),
                        "--out",
                        str(out),
                    ],
                ),
            ):
                clean_install.main()
            summary = json.loads((out / "clean-install.json").read_text())

        steps = {record["name"]: record["seconds"] for record in summary["steps"]}
        self.assertEqual(
            clock[0] // footprint_s, 3
        )  # both cache probes and component_footprints ran
        for label in ("cold", "warm"):
            self.assertEqual(steps[f"kit-{label}"] + steps[f"check-{label}"], kit_s + check_s)
            self.assertEqual(summary["spans_seconds"][label], kit_s + check_s)
        self.assertEqual(list(summary["spans_seconds"]), ["setup", "cold", "warm"])

    @unittest.skipIf(os.name == "nt", "symlinks require Windows privileges")
    def test_main_counts_each_footprint_byte_once_from_one_snapshot(self):
        import json
        import sys
        import tempfile

        def run(argv, **kwargs):
            home = Path(kwargs["env"]["HOME"])
            if argv[0].endswith("npx"):
                installed = Path(kwargs["cwd"]) / ".claude/skills/piggyback/SKILL.md"
                installed.parent.mkdir(parents=True)
                installed.write_bytes(
                    (SCRIPT.parents[1] / "skills/piggyback/SKILL.md").read_bytes()
                )
            elif argv[1:] == ["cache", "dir"]:
                return SimpleNamespace(returncode=0, stdout=str(home / ".cache/uv"))
            elif argv[1:] == ["config", "get", "cache"]:
                (home / ".npm/_logs").mkdir(parents=True, exist_ok=True)
                (home / ".npm/_logs/probe.log").write_bytes(b"p" * 852)  # npm writes as it answers
                return SimpleNamespace(returncode=0, stdout=str(home / ".npm"))
            elif "kit" in argv and "check" in argv:
                kit = Path(argv[argv.index("--kit") + 1])
                url = argv[argv.index("--build") + 1]
                (kit / "CHECK.md").write_text(_valid_check(url, HOST_IMPECCABLE), encoding="utf-8")
            elif argv[0].endswith("uvx") and "--out" in argv:
                kit = Path(argv[argv.index("--out") + 1])
                kit.mkdir()
                artifacts = _kit_images(kit)
                (kit / "kit.json").write_text(
                    json.dumps({"piggyback": __version__, "stages": {}, "artifacts": artifacts})
                )
                wheel = home / ".cache/uv/wheels/pkg.so"
                if not wheel.exists():  # the cold pass fills the caches
                    wheel.parent.mkdir(parents=True)
                    wheel.write_bytes(b"w" * 1000)
                    env_copy = home / ".cache/uv/archive-v0/env/pkg.so"
                    env_copy.parent.mkdir(parents=True)
                    os.link(wheel, env_copy)  # uv hard-links unpacked wheels
                    (home / ".cache/uv/env-link").symlink_to(
                        env_copy.parent, target_is_directory=True
                    )
                    (home / ".cache/uv/outside-link").symlink_to(
                        outside.parent, target_is_directory=True
                    )
                    cli = home / ".npm-global/lib/node_modules/rea/cli.js"
                    cli.parent.mkdir(parents=True)
                    cli.write_bytes(b"c" * 200)
                    (home / ".npm-global/bin").mkdir()
                    (home / ".npm-global/bin/rea").symlink_to("../lib/node_modules/rea/cli.js")
                    (home / ".npm-global/bin/outside").symlink_to(outside)
                    (home / ".npm/_cacache").mkdir(parents=True)
                    (home / ".npm/_cacache/entry").write_bytes(b"n" * 300)
                    os.link(wheel, home / ".npm/_cacache/wheel")  # one file in two HOME entries
            return SimpleNamespace(returncode=0, stdout="stubbed subprocess ran")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            outside = root / "outside-the-clean-root/big"
            outside.parent.mkdir()
            outside.write_bytes(b"o" * 5000)
            wheel_dir = root / "wheels"
            wheel_dir.mkdir()
            (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
            out = root / "out"
            with (
                patch.object(
                    clean_install.shutil, "which", side_effect=lambda name, **_kw: f"/stub/{name}"
                ),
                patch.object(clean_install.subprocess, "run", side_effect=run),
                patch.object(clean_install.platform, "platform", return_value="stub"),
                patch.object(
                    sys,
                    "argv",
                    [
                        str(SCRIPT),
                        "--repo",
                        str(SCRIPT.parents[1]),
                        "--wheel-dir",
                        str(wheel_dir),
                        "--out",
                        str(out),
                    ],
                ),
            ):
                clean_install.main()
            summary = json.loads((out / "clean-install.json").read_text())
            markdown = (out / "clean-install.md").read_text()

        home = summary["home_sizes_bytes"]
        components = summary["component_footprints_bytes"]
        self.assertEqual(home["entries"][".cache"], 1000)  # the hard link counts once
        self.assertEqual(home["entries"][".npm-global"], 200)  # links are skipped, not followed
        self.assertEqual(home["entries"][".npm"], 300 + 852 + 1000)
        self.assertEqual(components["uv_cache"]["size_bytes"], home["entries"][".cache"])
        self.assertEqual(components["npm_prefix"]["size_bytes"], home["entries"][".npm-global"])
        self.assertEqual(components["npm_cache"]["size_bytes"], home["entries"][".npm"])
        self.assertEqual(home["total"], sum(home["entries"].values()) - 1000)  # the wheel once
        self.assertEqual(home["label"], clean_install.FOOTPRINT_LABEL)
        self.assertIn("unique file bytes", home["label"])
        self.assertIn(clean_install.FOOTPRINT_LABEL, markdown)

    def test_main_does_not_record_cold_browser_after_doctor_exit_failure(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            False,
            "installed, but doctor did not confirm the browser after install",
            expected_status=1,
            expected_failure="doctor-after",
            doctor_after_exit=1,
        )

    def test_main_reports_an_install_whose_browser_still_fails(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: cannot start with sandbox (chromium)",
            False,
            "installed, but the browser did not start after install",
            expected_status=1,
        )

    def test_main_runs_every_engine_call_from_candidate_wheel(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)", True, "installed cold"
        )

    def test_main_rejects_chrome_executable_missing_when_bundled_chromium_has_no_sandbox(self):
        mixed = (
            "browser: FAILED chrome: executable doesn't exist; "
            "bundled chromium: No usable sandbox!\n"
            f'Install the browser with: uvx --from "piggyback-design[measure]=={__version__}" '
            "playwright install chromium"
        )
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            False,
            "missing; browser install not run",
            expected_status=1,
            expected_failure="doctor-cold-browser-missing-diagnosis",
            doctor_output=mixed,
            expect_browser_install=False,
        )

    def test_main_does_not_record_cold_browser_after_doctor_timeout(self):
        valid = (
            "browser: FAILED chrome: executable doesn't exist; bundled chromium: "
            "Executable doesn't exist at /tmp/chrome-headless-shell\n"
            f'Install the browser with: uvx --from "piggyback-design[measure]=={__version__}" '
            "playwright install chromium"
        )
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            False,
            "missing; browser install not run",
            expected_status=1,
            expected_failure="doctor-cold-browser-missing-diagnosis",
            doctor_output=valid,
            doctor_timeout=True,
            expect_browser_install=False,
        )

    def test_main_accepts_hosted_doctor_bundled_chromium_missing_executable(self):
        hosted = (
            "browser: FAILED chrome: BrowserType.launch: Chromium distribution 'chrome' "
            "is not found at /opt/google/chrome/chrome; bundled chromium: "
            "BrowserType.launch: Executable doesn't exist at "
            "/tmp/pb-clean/home/.cache/ms-playwright/chromium_headless_shell-1255/"
            "chrome-headless-shell-linux64/chrome-headless-shell\n"
            "Install the browser with: uvx --from "
            f'"piggyback-design[measure]=={__version__}" playwright install chromium'
        )
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            doctor_output=hosted,
        )

    def test_main_validates_check_records_on_cold_and_warm_passes(self):
        import json
        import sys
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        scenarios = (
            ("both", "placeholder", {"check-cold-validation", "check-warm-validation"}),
            ("both", "incomplete", {"check-cold-validation", "check-warm-validation"}),
            ("warm", "missing-differences", {"check-warm-validation"}),
            ("warm", "attempt-two", {"check-warm-validation"}),
            ("both", "valid", set()),
        )
        for pass_name, record_kind, expected in scenarios:
            with (
                self.subTest(pass_name=pass_name, record=record_kind),
                tempfile.TemporaryDirectory() as temp,
            ):
                root = Path(temp)
                wheel_dir = root / "wheels"
                wheel_dir.mkdir()
                (wheel_dir / f"piggyback_design-{__version__}-py3-none-any.whl").touch()
                out = root / "out"
                checked = []
                cold_snapshots = {}
                doctor_calls = 0

                def run(
                    argv,
                    _pass_name=pass_name,
                    _record_kind=record_kind,
                    _checked=checked,
                    _snapshots=cold_snapshots,
                    **kwargs,
                ):
                    nonlocal doctor_calls
                    output = "stubbed subprocess ran"
                    if argv[0].endswith("npx"):
                        installed = Path(kwargs["cwd"]) / ".claude/skills/piggyback/SKILL.md"
                        installed.parent.mkdir(parents=True)
                        installed.write_bytes(
                            (SCRIPT.parents[1] / "skills/piggyback/SKILL.md").read_bytes()
                        )
                    elif "doctor" in argv:
                        doctor_calls += 1
                        output = (
                            "browser: FAILED chrome: BrowserType.launch: Chromium distribution "
                            "'chrome' is not found at /opt/google/chrome/chrome; bundled chromium: "
                            "BrowserType.launch: Executable doesn't exist at "
                            "/tmp/pb-clean/home/.cache/ms-playwright/chromium_headless_shell-1255/"
                            "chrome-headless-shell-linux64/chrome-headless-shell\n"
                            "Install the browser with: uvx --from "
                            f'"piggyback-design[measure]=={__version__}" '
                            "playwright install chromium"
                            if doctor_calls == 1
                            else "browser: starts with sandbox (bundled chromium)"
                        )
                    elif "kit" in argv and "check" in argv:
                        kit = Path(argv[argv.index("--kit") + 1])
                        _checked.append(kit.name)
                        url = argv[argv.index("--build") + 1]
                        target_pass = "kit-1" if _pass_name == "cold" else "kit-2"
                        target_record = _pass_name == "both" or kit.name == target_pass
                        text = _valid_check(url, HOST_IMPECCABLE)
                        if _record_kind == "placeholder" and target_record:
                            text = "# Check\n\nNot run.\n"
                        elif _record_kind == "missing-differences" and target_record:
                            text = text.replace(gap_mod.render([]), "", 1)
                        elif _record_kind == "incomplete" and target_record:
                            state = kit_mod._parse_state(text.encode())
                            state["attempts"] = [{"n": 1}]
                            body, marker, _ = text.partition(kit_mod.MARKER)
                            text = body + marker + json.dumps(state) + " -->\n"
                        elif _record_kind == "attempt-two" and target_record:
                            text = text.replace('"n": 1', '"n": 2', 1)
                        (kit / "CHECK.md").write_text(text, encoding="utf-8")
                        if kit.name == "kit-1" and _record_kind == "valid":
                            _snapshots["CHECK.md"] = (kit / "CHECK.md").read_bytes()
                        elif kit.name == "kit-2" and _record_kind == "valid":
                            (kit.parent / "kit-1/CHECK.md").write_text(
                                "# Warm replacement\n", encoding="utf-8"
                            )
                    elif argv[0].endswith("uvx") and "--out" in argv:
                        kit = Path(argv[argv.index("--out") + 1])
                        kit.mkdir()
                        artifacts = _kit_images(kit)
                        (kit / "kit.json").write_text(
                            json.dumps(
                                {"piggyback": __version__, "stages": {}, "artifacts": artifacts}
                            )
                        )
                        if kit.name == "kit-1" and _record_kind == "valid":
                            _snapshots["kit.json"] = (kit / "kit.json").read_bytes()
                        elif kit.name == "kit-2" and _record_kind == "valid":
                            (kit.parent / "kit-1/kit.json").write_text(
                                json.dumps({"piggyback": __version__, "stages": {}, "warm": True})
                            )

                    return SimpleNamespace(
                        returncode=1 if "doctor" in argv and doctor_calls == 1 else 0,
                        stdout=output,
                    )

                with (
                    patch.object(
                        clean_install.shutil,
                        "which",
                        side_effect=lambda name, **_kw: f"/stub/{name}",
                    ),
                    patch.object(clean_install.subprocess, "run", side_effect=run),
                    patch.object(clean_install.platform, "platform", return_value="stub"),
                    patch.object(
                        sys,
                        "argv",
                        [
                            str(SCRIPT),
                            "--repo",
                            str(SCRIPT.parents[1]),
                            "--wheel-dir",
                            str(wheel_dir),
                            "--out",
                            str(out),
                        ],
                    ),
                ):
                    status = clean_install.main()

                failures = json.loads((out / "clean-install.json").read_text())["failures"]
                self.assertEqual(set(failures), expected)
                # The hosted job passes or fails on this exit status, not on the report.
                self.assertEqual(status, 1 if expected else 0)
                self.assertEqual(checked, ["kit-1", "kit-2"])
                self.assertTrue((out / "07-check-cold.log").exists())
                self.assertTrue((out / "09-check-warm.log").exists())
                if record_kind == "valid":
                    self.assertEqual((out / "CHECK.md").read_bytes(), cold_snapshots["CHECK.md"])
                    self.assertEqual((out / "kit.json").read_bytes(), cold_snapshots["kit.json"])

    def test_browser_outcome_is_cold_only_for_bundled_chromium(self):
        install = {"argv": ["uvx"], "exit_code": 0}

        report, cold = clean_install.browser_outcome(
            "", install, "browser: starts with sandbox (chrome, chromium 158.0.8127.36)", 0
        )
        self.assertFalse(cold)
        self.assertIn("different browser (chrome", report)
        # A browser line without the parenthesised name still reports, never raises.
        report, cold = clean_install.browser_outcome("", install, "browser: starts with sandbox", 0)
        self.assertEqual(
            (report, cold),
            ("installed, but a different browser (unnamed) started after install", False),
        )

        self.assertEqual(
            clean_install.browser_outcome(
                "",
                install,
                "browser: starts with sandbox (bundled chromium, chromium 159.0.8154.6)",
                0,
            ),
            ("installed cold", True),
        )

    def test_main_rejects_system_chrome_after_install(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (chrome, chromium 158.0.8127.36)",
            False,
            "installed, but a different browser (chrome, chromium 158.0.8127.36) "
            "started after install",
            expected_status=1,
            expected_failure="doctor-after-browser",
        )

    def test_main_rejects_bundled_chromium_text_outside_browser_line(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (chrome, chromium 158.0.8127.36)\n"
            "plug output: browser: starts with sandbox (bundled chromium)",
            False,
            "installed, but a different browser (chrome, chromium 158.0.8127.36) "
            "started after install",
            expected_status=1,
            expected_failure="doctor-after-browser",
        )

    def test_browser_outcome_ignores_bundled_chromium_text_outside_browser_line(self):
        report, cold = clean_install.browser_outcome(
            "",
            {"argv": ["uvx"], "exit_code": 0},
            "browser: starts with sandbox (chrome, chromium 158.0.8127.36)\n"
            "plug output: browser: starts with sandbox (bundled chromium)",
            0,
        )
        self.assertFalse(cold)
        self.assertIn("different browser (chrome", report)

    def test_main_rejects_missing_scroll_image(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            expected_failure="kit-cold-images",
            image_fault=("kit-1", "scroll/frame-3.png", "missing"),
        )

    def test_main_rejects_scroll_image_digest_mismatch(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            expected_failure="kit-cold-images",
            image_fault=("kit-1", "scroll/frame-3.png", "digest"),
        )

    def test_main_rejects_symlinked_scroll_folder(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            expected_failure="kit-cold-images",
            image_fault=("kit-1", "scroll/frame-0.png", "scroll-symlink"),
        )

    def test_main_rejects_hard_linked_frame(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            expected_failure="kit-cold-images",
            image_fault=("kit-1", "scroll/frame-2.png", "hardlink"),
        )

    def test_main_rejects_symlinked_frame(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            expected_failure="kit-cold-images",
            image_fault=("kit-1", "scroll/frame-2.png", "symlink"),
        )

    def test_main_rejects_empty_image_with_matching_digest(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            expected_failure="kit-cold-images",
            image_fault=("kit-1", "scroll/frame-2.png", "empty"),
        )

    def test_main_rejects_directory_at_image_path(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            expected_failure="kit-cold-images",
            image_fault=("kit-1", "scroll/frame-2.png", "directory"),
        )

    def test_main_checks_warm_images_with_manifest_digest_intact(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            expected_failure="kit-warm-images",
            # The frame is listed with its digest and never written: only the file check fails.
            image_fault=("kit-2", "scroll/frame-3.png", "missing-listed"),
            absent_failure="kit-cold-images",
        )

    def test_main_does_not_archive_manifest_after_cold_image_failure(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            expected_status=1,
            expected_failure="kit-cold-images",
            image_fault=("kit-1", "scroll/frame-3.png", "missing"),
            expect_no_cold_manifest=True,
        )

    def test_required_images_reject_reparse_scroll_folder(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp:
            kit = Path(temp) / "kit"
            kit.mkdir()
            artifacts = _kit_images(kit)
            original_lstat = Path.lstat

            def reparse_scroll(path):
                info = original_lstat(path)
                if path == kit / "scroll":
                    return SimpleNamespace(st_mode=info.st_mode, st_reparse_tag=0xA0000003)
                return info

            with patch.object(Path, "lstat", reparse_scroll):
                self.assertEqual(
                    clean_install.required_image_findings(kit, artifacts),
                    list(artifacts),
                )

    def test_required_images_reject_reparse_kit_folder(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp:
            kit = Path(temp) / "kit"
            kit.mkdir()
            artifacts = _kit_images(kit)
            original_lstat = Path.lstat

            def reparse_kit(path):
                info = original_lstat(path)
                if path == kit:
                    return SimpleNamespace(st_mode=info.st_mode, st_reparse_tag=0xA0000003)
                return info

            with patch.object(Path, "lstat", reparse_kit):
                self.assertEqual(
                    clean_install.required_image_findings(kit, artifacts),
                    list(artifacts),
                )
            self.assertEqual(clean_install.required_image_findings(kit, artifacts), [])

    def test_required_images_close_non_regular_descriptor_without_reading(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp:
            kit = Path(temp) / "kit"
            kit.mkdir()
            artifacts = _kit_images(kit)
            real_fstat = os.fstat
            real_close = os.close
            real_fdopen = os.fdopen
            closed = []
            fdopened = []

            def track_fdopen(descriptor, *args, **kwargs):
                fdopened.append(descriptor)
                return real_fdopen(descriptor, *args, **kwargs)

            fstat_calls = 0

            def non_regular(descriptor):
                nonlocal fstat_calls
                info = real_fstat(descriptor)
                fstat_calls += 1
                if fstat_calls == 1:
                    return SimpleNamespace(st_mode=stat.S_IFDIR, st_nlink=info.st_nlink)
                return info

            def track_close(descriptor):
                closed.append(descriptor)
                return real_close(descriptor)

            opened = []
            real_open = os.open

            def track_open(*args, **kwargs):
                descriptor = real_open(*args, **kwargs)
                opened.append(descriptor)
                return descriptor

            with (
                patch.object(os, "open", side_effect=track_open),
                patch.object(os, "fstat", side_effect=non_regular),
                patch.object(os, "close", side_effect=track_close),
                patch.object(os, "fdopen", side_effect=track_fdopen),
            ):
                findings = clean_install.required_image_findings(kit, artifacts)

            self.assertEqual(findings, ["screenshot.png"])
            self.assertEqual(closed, opened[:1])
            self.assertEqual(len(fdopened), len(opened) - 1)

    def test_check_validation_accepts_real_writer_outputs_by_mode(self):
        url = "http://127.0.0.1:41827/"
        cases = (
            (
                "ran-all",
                "ran",
                [
                    kit_mod._finding(
                        {
                            "name": f"finding-{n}",
                            "severity": "warning",
                            "file": "index.html",
                            "snippet": "detail",
                        },
                        Path.cwd(),
                    )
                    for n in range(3)
                ],
                3,
                "Impeccable's own findings",
            ),
            ("ran-zero", "ran", [], 0, "Impeccable's own findings"),
            (
                "ran-capped",
                "ran",
                [
                    kit_mod._finding(
                        {
                            "name": f"finding-{n}",
                            "severity": "warning",
                            "file": "index.html",
                            "snippet": "detail",
                        },
                        Path.cwd(),
                    )
                    for n in range(3)
                ],
                3,
                "Impeccable's own findings",
            ),
            ("not-run", "not run: impeccable not found", [], 0, "Impeccable:"),
        )
        for name, status, warnings, total, expected_start in cases:
            attempt = {
                "n": 1,
                "fixed": [],
                "open": [],
                "uncomparable": [],
                "diffs": "\n\n".join(
                    ("## Differences (build → reference)", "No differences above the thresholds.")
                ),
                "impeccable": status,
                "warnings": warnings,
                "warning_total": total,
            }
            rendered = (
                kit_mod.attempt_text(attempt).partition("## Impeccable detect\n\n")[2].rstrip()
            )
            self.assertTrue(rendered.startswith(expected_start), name)
            text = kit_mod._check_text(
                hashlib.sha256(url.encode("utf-8")).hexdigest(),
                [],
                attempt,
                "",
                urlsplit(url).hostname,
            )
            for plugs in (False, True):
                for windows in (False, True):
                    expected = (not windows and (not plugs or status == "ran")) or (
                        windows
                        and (
                            not plugs
                            and status.startswith("not run:")
                            or plugs
                            and status.startswith("skipped: unverified:")
                        )
                    )
                    with self.subTest(output=name, plugs=plugs, windows=windows):
                        result = clean_install.check_validation_findings(
                            self.check_folder(text), url, windows=windows, plugs=plugs
                        )
                        self.assertEqual(result, [] if expected else ["check-validation"])

    def test_check_validation_accepts_complete_writer_outputs_on_each_platform(self):
        url = "http://127.0.0.1:41827/"
        for windows in (False, True):
            for plugs in (False, True):
                status = (
                    f"skipped: unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}"
                    if windows and plugs
                    else "ran"
                )
                attempt = {
                    "n": 1,
                    "fixed": [],
                    "open": [],
                    "uncomparable": [],
                    "diffs": "\n\n".join(
                        (
                            "## Differences (build → reference)",
                            "No differences above the thresholds.",
                        )
                    ),
                    "impeccable": status,
                    "warnings": [
                        kit_mod._finding(
                            {
                                "name": "finding",
                                "severity": "warning",
                                "file": "index.html",
                                "snippet": "detail",
                            },
                            Path.cwd(),
                        )
                    ]
                    if plugs and not windows
                    else [],
                    "warning_total": 1 if plugs and not windows else 0,
                }
                text = kit_mod._check_text(
                    hashlib.sha256(url.encode("utf-8")).hexdigest(),
                    [],
                    attempt,
                    "",
                    urlsplit(url).hostname,
                )
                self.assertEqual(
                    clean_install.check_validation_findings(
                        self.check_folder(text), url, windows=windows, plugs=plugs
                    ),
                    ["check-validation"] if windows and status == "ran" else [],
                )

    def test_check_validation_rejects_windows_impeccable_count_without_plugs(self):
        url = "http://127.0.0.1:41827/"
        finding = kit_mod._finding(
            {"name": "finding", "severity": "warning", "file": "index.html", "snippet": "detail"},
            Path.cwd(),
        )
        report = _writer_check(url, [finding], 1)
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(report), url, windows=False, plugs=False
            ),
            [],
        )
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(report), url, windows=True, plugs=False
            ),
            ["check-validation"],
        )
        skipped = _writer_check(
            url, [], 0, f"skipped: unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}"
        )
        not_run = _writer_check(url, [], 0, "not run: impeccable not found")
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(not_run), url, windows=True, plugs=False
            ),
            [],
        )
        for plugs in (False, True):
            with self.subTest(skipped=True, plugs=plugs):
                self.assertEqual(
                    clean_install.check_validation_findings(
                        self.check_folder(skipped), url, windows=True, plugs=plugs
                    ),
                    [],
                )

    def test_check_validation_rejects_malformed_attempt_one_output(self):
        import json

        url = "http://127.0.0.1:41827/"
        finding = kit_mod._finding(
            {"name": "finding", "severity": "warning", "file": "index.html", "snippet": "detail"},
            Path.cwd(),
        )
        valid = _writer_check(url, [finding], 1)
        capped_findings = [
            kit_mod._finding(
                {
                    "name": f"finding-{n}",
                    "severity": "warning",
                    "file": "index.html",
                    "snippet": "detail",
                },
                Path.cwd(),
            )
            for n in range(kit_mod.DETECT_MAX)
        ]
        capped = _writer_check(url, capped_findings, kit_mod.DETECT_MAX + 1)
        windows_valid = _writer_check(
            url, [], 0, f"skipped: unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}"
        )

        def validate(text, windows=False):
            return clean_install.check_validation_findings(
                self.check_folder(text), url, windows=windows, plugs=True
            )

        self.assertEqual(validate(valid), [])
        self.assertEqual(validate(capped), [])
        self.assertIn("64 of 65 listed.", capped)
        self.assertEqual(validate(windows_valid, windows=True), [])

        section = "## Differences (build → reference)\n\nNo differences above the thresholds.\n"
        impeccable = valid.index("## Impeccable detect")
        page_data = valid.index("```page-data", impeccable)
        end_fence = valid.index("```", page_data + len("```page-data"))
        finding_block = valid[page_data : end_fence + 3]
        count_line = (
            "Impeccable's own findings, a separate tool from Piggyback's reference check. "
            "All 1 listed."
        )
        stop_line = "Stop: no actionable gaps remain."
        mutations = {
            "finding omitted": lambda text: text.replace(finding_block + "\n", "", 1).replace(
                "All 1 listed.", "0 of 1 listed.", 1
            ),
            "finding after terminal": lambda text: text.replace(
                finding_block + "\n", "", 1
            ).replace(stop_line, stop_line + "\n" + finding_block, 1),
            "second terminal": lambda text: text.replace(stop_line, stop_line + "\nNext: done.", 1),
            "Linux terminal removed": lambda text: text.replace(stop_line + "\n", "", 1),
            "empty Differences body": lambda text: text.replace(
                section, "## Differences (build → reference)\n\n", 1
            ),
            "impossible counts": lambda text: text.replace(
                count_line, count_line.replace("All 1", "All 2"), 1
            ),
            "footer total disagreeing": lambda text: (
                text.rsplit(kit_mod.MARKER, 1)[0]
                + kit_mod.MARKER
                + json.dumps(
                    {
                        "build": hashlib.sha256(url.encode("utf-8")).hexdigest(),
                        "attempts": [
                            {"n": 1, "open": [], "fixed": [], "uncomparable": [], "warnings": 2}
                        ],
                    }
                )
                + " -->\n"
            ),
        }
        for name, mutate in mutations.items():
            with self.subTest(case=name):
                self.assertEqual(validate(mutate(valid)), ["check-validation"])

        windows_mutations = {
            "Windows terminal removed": lambda text: text.replace(stop_line + "\n", "", 1),
            "Windows contradictory status": lambda text: text.replace(
                "Impeccable: skipped:", "Impeccable: not run\nImpeccable: skipped:", 1
            ),
        }
        for name, mutate in windows_mutations.items():
            with self.subTest(case=name):
                self.assertEqual(
                    validate(mutate(windows_valid), windows=True), ["check-validation"]
                )

        footer_like = _writer_check(
            url,
            [
                kit_mod._finding(
                    {
                        "name": kit_mod.MARKER + " fake",
                        "severity": "warning",
                        "file": "index.html",
                        "snippet": "detail",
                    },
                    Path.cwd(),
                )
            ],
            1,
        )
        self.assertEqual(validate(footer_like), [])

    def test_check_validation_enforces_writer_contract_in_every_mode(self):
        url = "http://127.0.0.1:41827/"

        def validate(text, windows=False, plugs=False):
            return clean_install.check_validation_findings(
                self.check_folder(text), url, windows=windows, plugs=plugs
            )

        not_run = _writer_check(url, [], 0, "not run: impeccable not found")
        self.assertEqual(validate(not_run), [])
        status_line = "Impeccable: not run: impeccable not found\n"
        self.assertEqual(validate(not_run.replace(status_line, "", 1)), ["check-validation"])
        terminal = "Stop: no actionable gaps remain.\n"
        self.assertEqual(validate(not_run.replace(terminal, "", 1)), ["check-validation"])

        skipped = _writer_check(url, [], 0, "skipped: unverified: <reason>")
        self.assertEqual(validate(skipped), [])
        self.assertEqual(
            validate(skipped.replace('"warnings": 0', '"warnings": 1')), ["check-validation"]
        )

        opened = _writer_check(
            url,
            [],
            0,
            "not run: impeccable not found",
            pins=[gap_mod.Pin(1, "nav_type", "Navigation: 12px → 14px", None, None)],
        )
        self.assertEqual(validate(opened), [])
        self.assertEqual(
            validate(
                opened.replace(
                    kit_mod.stop_line(
                        {"n": 1, "open": ["nav_type"], "fixed": [], "uncomparable": []}
                    ),
                    terminal.strip(),
                    1,
                )
            ),
            ["check-validation"],
        )

        windows = _writer_check(
            url, [], 0, f"skipped: unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}"
        )
        self.assertEqual(validate(windows, windows=True), [])
        self.assertEqual(
            validate(windows.replace('"warnings": 0', '"warnings": 1'), windows=True),
            ["check-validation"],
        )

        capped_findings = [
            kit_mod._finding(
                {
                    "name": f"finding-{n}",
                    "severity": "warning",
                    "file": "index.html",
                    "snippet": "detail",
                },
                Path.cwd(),
            )
            for n in range(kit_mod.DETECT_MAX)
        ]
        capped = _writer_check(url, capped_findings, kit_mod.DETECT_MAX + 1)
        self.assertEqual(validate(capped), [])
        self.assertEqual(
            validate(capped.replace("64 of 65 listed.", "All 64 listed.")), ["check-validation"]
        )
        self.assertEqual(
            validate(capped.replace("64 of 65 listed.", "64 of 999 listed.")), ["check-validation"]
        )

        marked_finding = kit_mod._finding(
            {
                "name": "finding",
                "severity": "warning",
                "file": "index.html",
                "snippet": "color: #ffffff",
            },
            Path.cwd(),
            {"palette": {"text": [{"value": "#ffffff", "share": 1}]}},
        )
        marked = _writer_check(url, [marked_finding], 1)
        self.assertEqual(validate(marked, plugs=True), [])
        marker_line = (
            "Possible borrow conflict: the reference's frozen fingerprint.json uses this colour:"
        )
        # Move the mark plus its page-data fence ahead of the first finding record.
        mark_start = marked.index(marker_line)
        mark_end = marked.index("```\n", marked.index("```page-data", mark_start)) + 4
        mark_block = marked[mark_start:mark_end]
        finding_start = marked.index("```page-data", marked.index("## Impeccable detect"))
        detached = (
            marked[:finding_start]
            + mark_block
            + marked[finding_start:mark_start]
            + marked[mark_end:]
        )
        self.assertEqual(validate(detached, plugs=True), ["check-validation"])
        empty = _writer_check(url, [], 0)
        self.assertEqual(validate(empty, plugs=True), [])
        self.assertEqual(
            validate(
                empty.replace(
                    "Stop: no actionable gaps remain.\n",
                    mark_block + "Stop: no actionable gaps remain.\n",
                ),
                plugs=True,
            ),
            ["check-validation"],
        )
        twice = marked.replace(mark_block, mark_block + mark_block, 1)
        self.assertEqual(validate(twice, plugs=True), [])

        valid_finding = kit_mod._finding(
            {"name": "finding", "severity": "warning", "file": "index.html", "snippet": "detail"},
            Path.cwd(),
        )
        valid = _writer_check(url, [valid_finding], 1)
        count_line = (
            "Impeccable's own findings, a separate tool from Piggyback's reference check. "
            "All 1 listed."
        )
        linux_extra = valid.replace(count_line, count_line + "\nImpeccable: not run", 1)
        self.assertEqual(validate(linux_extra, plugs=True), ["check-validation"])

    def test_check_validation_requires_marks_after_readable_records(self):
        url = "http://127.0.0.1:41827/"
        marked_finding = kit_mod._finding(
            {
                "name": "finding",
                "severity": "warning",
                "file": "index.html",
                "snippet": "color: #ffffff",
            },
            Path.cwd(),
            {"palette": {"text": [{"value": "#ffffff", "share": 1}]}},
        )
        text = _writer_check(url, [marked_finding, kit_mod._finding(None, Path.cwd())], 2)

        def validate(report, plugs=True):
            return clean_install.check_validation_findings(
                self.check_folder(report), url, windows=False, plugs=plugs
            )

        self.assertEqual(validate(text), [])
        marker_line = (
            "Possible borrow conflict: the reference's frozen fingerprint.json uses this colour:"
        )
        mark_start = text.index(marker_line)
        mark_end = text.index("```\n", text.index("```page-data", mark_start)) + 4
        mark_block = text[mark_start:mark_end]
        moved = text[:mark_start] + text[mark_end:]
        unreadable = moved.index("unreadable finding") + len("unreadable finding")
        moved = moved[:unreadable] + "\n" + mark_block.rstrip("\n") + moved[unreadable:]
        self.assertEqual(validate(moved), ["check-validation"])

        not_run = _writer_check(url, [], 0, "not run: impeccable not found")
        self.assertEqual(validate(not_run, plugs=False), [])
        status = "Impeccable: not run: impeccable not found\n"
        extra = not_run.replace(
            status, status + "Impeccable's own findings, a separate tool. All 0 listed.\n", 1
        )
        self.assertEqual(validate(extra, plugs=False), ["check-validation"])

    def test_check_validation_parses_writer_findings_and_sections(self):
        url = "http://127.0.0.1:41827/"
        stage = Path.cwd()
        item = {
            "name": "contrast",
            "severity": "warning",
            "file": "index.html",
            "snippet": "color contrast",
        }
        findings = [kit_mod._finding(dict(item, name=f"contrast-{n}"), stage) for n in range(5)]

        def validate(text, windows=False):
            return clean_install.check_validation_findings(
                self.check_folder(text), url, windows=windows, plugs=True
            )

        for count in (0, 1, 3, 5):
            self.assertEqual(validate(_writer_check(url, findings[:count], count)), [])
        capped = _writer_check(url, findings, 5)
        self.assertIn("All 5 listed.", capped)
        self.assertEqual(validate(capped), [])
        self.assertEqual(validate(capped.replace(findings[1], "", 1)), ["check-validation"])

        full = _writer_check(url, findings[:1], 1)
        detect = full.index("Impeccable's own findings")
        page_data = full.index("```page-data", detect)
        end_fence = full.index("```", page_data + len("```page-data"))
        removed = full[:page_data] + full[end_fence + 3 :]
        self.assertEqual(validate(removed), ["check-validation"])

        attempt2 = full.replace(
            "## Differences (build → reference)",
            "## Attempt 2\n\n## Differences (build → reference)",
            1,
        )
        self.assertEqual(validate(attempt2), ["check-validation"])
        wrong_heading = full.replace(
            "## Differences (build → reference)", "## Differences not produced", 1
        )
        self.assertEqual(validate(wrong_heading), ["check-validation"])

        windows = _writer_check(
            url,
            [],
            0,
            f"skipped: unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}",
        )
        relocated = windows.replace(
            f"Impeccable: skipped: unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}",
            "Impeccable: not run",
        ).replace(
            "<!-- piggyback-check",
            "## Other\n\nImpeccable: skipped: unverified: "
            f"{kit_mod.tools.WINDOWS_UNVERIFIED}\n\n<!-- piggyback-check",
        )
        self.assertEqual(validate(windows, windows=True), [])
        self.assertEqual(validate(relocated, windows=True), ["check-validation"])
        # Warm-pass acceptance uses the same validator on the subsequent check snapshot.
        self.assertEqual(validate(attempt2), ["check-validation"])

    def test_check_validation_rejects_page_data_fence_beside_all_clear(self):
        url = "http://127.0.0.1:41827/"
        finding = kit_mod._finding(
            {
                "name": "## Contrast",
                "severity": "warning",
                "file": "index.html",
                "snippet": "detail",
            },
            Path.cwd(),
        )
        text = _writer_check(url, [finding], 1)
        differences = text.index("## Differences (build → reference)")
        impeccable = text.index("## Impeccable detect")
        data = kit_mod.fingerprints.page_data("## Difference detail")
        text = text[:impeccable] + data + "\n\n" + text[impeccable:]
        # r35c-p2: a standalone fence beside the all-clear is rejected; the accepted
        # form, inside a numbered pin's fence, is the test after this one.
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(text), url, False, plugs=True
            ),
            ["check-validation"],
        )
        self.assertGreater(text.index("## ", differences + 1), differences)

    def test_check_validation_accepts_structure_like_page_data_in_numbered_pin(self):
        url = "http://127.0.0.1:41827/"
        pin = gap_mod.Pin(
            1, "motion_reach", "## Difference detail\n## Impeccable detect", None, None
        )
        text = _writer_check(url, [], 0, pins=[pin])
        differences = text.index(gap_mod.DIFFERENCES_HEADING)
        self.assertEqual(text.count("## Impeccable detect"), 2)
        self.assertNotIn("No differences above the thresholds.", text)
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(text), url, False, plugs=True
            ),
            [],
        )
        self.assertLess(text.index("## Difference detail"), text.index("## Impeccable detect\n\n"))
        self.assertGreater(text.index("## Difference detail"), differences)

    def test_check_validation_counts_unreadable_finding_record(self):
        url = "http://127.0.0.1:41827/"
        finding = kit_mod._finding(None, Path.cwd())
        text = _writer_check(url, [finding], 1)
        self.assertIn("unreadable finding", text)
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(text), url, False, plugs=True
            ),
            [],
        )

    def test_check_validation_rejects_findings_outside_count_range(self):
        url = "http://127.0.0.1:41827/"
        finding = kit_mod._finding(
            {"name": "x", "severity": "warning", "file": "index.html", "snippet": "detail"},
            Path.cwd(),
        )
        accepted = _writer_check(url, [finding], 1)
        without_finding = accepted.replace(finding, "", 1)
        count = without_finding.index("Impeccable's own findings")
        stop = without_finding.index("Stop:")
        stop_end = without_finding.index("\n", stop)
        cases = {
            "after stop": without_finding[:stop_end] + "\n" + finding + without_finding[stop_end:],
            "before count": without_finding[:count] + finding + "\n" + without_finding[count:],
        }
        for name, text in cases.items():
            with self.subTest(location=name):
                self.assertEqual(
                    clean_install.check_validation_findings(
                        self.check_folder(text), url, False, plugs=True
                    ),
                    ["check-validation"],
                )

    def test_check_validation_windows_skip_must_be_outside_page_data(self):
        url = "http://127.0.0.1:41827/"
        reason = kit_mod.tools.WINDOWS_UNVERIFIED
        valid = _writer_check(url, [], 0, f"skipped: unverified: {reason}")
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(valid), url, True, plugs=True
            ),
            [],
        )
        not_run = _writer_check(url, [], 0, "not run")
        skip = f"Impeccable: skipped: unverified: {reason}"
        text = not_run.replace(
            "Impeccable: not run",
            f"Impeccable: not run\n{kit_mod.fingerprints.page_data(skip, limit=1000)}",
            1,
        )
        self.assertEqual(
            clean_install.check_validation_findings(self.check_folder(text), url, True, plugs=True),
            ["check-validation"],
        )

    def test_check_validation_counts_backtick_and_borrow_mark_records(self):
        url = "http://127.0.0.1:41827/"
        item = {
            "name": "quoted-code",
            "severity": "warning",
            "file": "index.html",
            "snippet": "```\nconst x = 1;\n```",
        }
        finding = kit_mod._finding(item, Path.cwd())
        self.assertIn("````page-data", finding)
        findings = [finding] * 3
        for shown, total in (("All 1 listed.", 1), ("All 3 listed.", 3)):
            text = _writer_check(url, findings[:total], total)
            with self.subTest(count=shown):
                self.assertEqual(
                    clean_install.check_validation_findings(
                        self.check_folder(text), url, windows=False, plugs=True
                    ),
                    [],
                )

    def test_check_validation_ignores_font_mark_but_rejects_removed_finding_and_open_fence(self):
        url = "http://127.0.0.1:41827/"
        mark = "Borrow conflict: font mark\n" + kit_mod.fingerprints.page_data("Mona Sans")
        item = {"name": "x", "severity": "warning", "file": "index.html", "snippet": "detail"}
        finding = kit_mod._finding(item, Path.cwd())
        text = _writer_check(url, [finding + "\n" + mark], 1)
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(text), url, windows=False, plugs=True
            ),
            [],
        )
        stripped = text.replace(finding, "", 1)
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(stripped), url, windows=False, plugs=True
            ),
            ["check-validation"],
        )
        open_fence = text.replace(finding, finding.rsplit("\n", 1)[0], 1)
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(open_fence), url, windows=False, plugs=True
            ),
            ["check-validation"],
        )

    def test_check_validation_rejects_blank_line_before_borrow_mark(self):
        url = "http://127.0.0.1:41827/"
        mark = "Borrow conflict: font mark\n" + kit_mod.fingerprints.page_data("Mona Sans")
        item = {"name": "x", "severity": "warning", "file": "index.html", "snippet": "detail"}
        finding = kit_mod._finding(item, Path.cwd())
        text = _writer_check(url, [finding + "\n" + mark], 1)
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(text), url, windows=False, plugs=True
            ),
            [],
        )
        separated = text.replace(finding + "\n" + mark, finding + "\n\n" + mark, 1)
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(separated), url, windows=False, plugs=True
            ),
            ["check-validation"],
        )

    def test_check_validation_ignores_colour_mark_but_counts_finding(self):
        url = "http://127.0.0.1:41827/"
        item = {
            "name": "x",
            "severity": "warning",
            "file": "index.html",
            "snippet": "color: #ffffff",
        }
        reference = {"palette": {"text": [{"value": "#ffffff", "share": 1}]}}
        finding = kit_mod._finding(item, Path.cwd(), reference)
        self.assertIn("Possible borrow conflict:", finding)
        text = _writer_check(url, [finding], 1)

        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(text), url, windows=False, plugs=True
            ),
            [],
        )

    def test_check_validation_rejects_missing_differences_section(self):
        url = "http://127.0.0.1:41827/"
        text = _writer_check(url, [], 0).replace(gap_mod.render([]), "", 1)
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(text), url, windows=False, plugs=True
            ),
            ["check-validation"],
        )

    def test_check_validation_requires_differences_before_impeccable(self):
        url = "http://127.0.0.1:41827/"
        finding = kit_mod._finding(
            {"name": "x", "severity": "warning", "file": "index.html", "snippet": "detail"},
            Path.cwd(),
        )
        accepted = _writer_check(url, [finding], 1)
        attempt = accepted.index("## Attempt 1")
        differences = accepted.index(gap_mod.DIFFERENCES_HEADING)
        impeccable = accepted.index("## Impeccable detect")
        intact_differences = accepted[differences:impeccable]
        reordered = (
            accepted[:attempt]
            + intact_differences
            + accepted[attempt:differences]
            + accepted[impeccable:]
        )
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(reordered), url, windows=False, plugs=True
            ),
            ["check-validation"],
        )

    def test_check_validation_requires_impeccable_count_or_skip(self):
        url = "http://127.0.0.1:41827/"
        text = _writer_check(url, [], 0).replace(" All 0 listed.", "", 1)
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(text), url, windows=False, plugs=True
            ),
            ["check-validation"],
        )

    def test_required_images_reject_matching_digest_non_png(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp:
            kit = Path(temp) / "kit"
            kit.mkdir()
            artifacts = _kit_images(kit, ("kit", "screenshot.png", "non-png"))
            self.assertEqual(
                clean_install.required_image_findings(kit, artifacts), ["screenshot.png"]
            )

    def test_required_images_reject_invalid_png_headers(self):
        import tempfile

        for fault in ("bad-crc", "zero-width"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as temp:
                kit = Path(temp) / "kit"
                kit.mkdir()
                artifacts = _kit_images(kit, ("kit", "screenshot.png", fault))
                self.assertEqual(
                    clean_install.required_image_findings(kit, artifacts), ["screenshot.png"]
                )

    def test_cold_browser_install_requires_nonzero_doctor_exit(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            False,
            "missing; browser install not run",
            expected_status=1,
            expected_failure="doctor-cold-browser-missing-diagnosis",
            doctor_exit=0,
            expect_browser_install=False,
        )

    def test_cold_browser_install_requires_missing_browser_diagnosis(self):
        advice = (
            'Install the browser with: uvx --from "piggyback-design[measure]=='
            f'{__version__}" playwright install chromium'
        )
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            False,
            "missing; browser install not run",
            expected_status=1,
            expected_failure="doctor-cold-browser-missing-diagnosis",
            doctor_output=advice,
            expect_browser_install=False,
        )

    def test_cold_browser_install_rejects_sandbox_failure(self):
        diagnosis = "browser: FAILED bundled chromium: No usable sandbox"
        advice = (
            'Install the browser with: uvx --from "piggyback-design[measure]=='
            f'{__version__}" playwright install chromium'
        )
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            False,
            "missing; browser install not run",
            expected_status=1,
            expected_failure="doctor-cold-browser-missing-diagnosis",
            doctor_output=diagnosis + "\n" + advice,
            expect_browser_install=False,
        )

    def test_cold_browser_install_uses_after_output_on_second_doctor_call(self):
        diagnosis = (
            "browser: FAILED chrome: BrowserType.launch: Chromium distribution 'chrome' "
            "is not found at /opt/google/chrome/chrome; bundled chromium: "
            "BrowserType.launch: Executable doesn't exist at /tmp/chrome-headless-shell"
        )
        advice = (
            'Install the browser with: uvx --from "piggyback-design[measure]=='
            f'{__version__}" playwright install chromium'
        )
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
            doctor_output=diagnosis + "\n" + advice,
        )

    def test_cold_browser_install_accepts_default_missing_diagnosis(self):
        self._main_runs_every_engine_call_from_candidate_wheel(
            "browser: starts with sandbox (bundled chromium)",
            True,
            "installed cold",
        )

    def test_windows_skip_rejects_extra_top_level_section_line(self):
        url = "http://127.0.0.1:41827/"
        accepted = _writer_check(
            url,
            [],
            0,
            f"skipped: unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}",
        )
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(accepted), url, windows=True, plugs=True
            ),
            [],
        )
        status = f"Impeccable: skipped: unverified: {kit_mod.tools.WINDOWS_UNVERIFIED}"
        extra = accepted.replace(status, status + "\nunexpected top-level line", 1)
        self.assertIn("Stop: no actionable gaps remain.", extra)
        self.assertEqual(
            clean_install.check_validation_findings(
                self.check_folder(extra), url, windows=True, plugs=True
            ),
            ["check-validation"],
        )
