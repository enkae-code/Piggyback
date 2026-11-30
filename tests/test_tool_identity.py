import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from piggyback import kit, tools


class ToolIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.package = self.root / "node_modules/impeccable"
        self.package.mkdir(parents=True)
        (self.package / "package.json").write_text(
            json.dumps({"name": "impeccable", "version": "4.11.1"}), encoding="utf-8"
        )
        key = "linux-x64" if sys.platform == "linux" else "darwin-arm64"
        self.engine = self.package / "node_modules/@impeccable" / f"cli-{key}" / "bin/impeccable"
        self.engine.parent.mkdir(parents=True)
        self.engine.write_bytes(b"pinned fake engine")
        self.executable = self.package / "cli.js"
        self.executable.write_text('#!/bin/sh\necho ran > "$MARKER"\n', encoding="utf-8")
        self.executable.chmod(0o755)
        self.marker = self.root / "marker"
        pins = dict(tools.PINS)
        pin = dict(pins["impeccable"])
        pin["hashes"] = dict(pin["hashes"])
        pin["hashes"][key] = hashlib.sha256(self.engine.read_bytes()).hexdigest()
        pins["impeccable"] = pin
        patcher = mock.patch.object(tools, "PINS", pins)
        patcher.start()
        self.addCleanup(patcher.stop)

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_verified_engine_reports_the_pinned_identity(self):
        identity, reason = tools.tool_identity("impeccable", str(self.executable))
        self.assertIsNone(reason)
        self.assertEqual(
            identity,
            {"version": "4.11.1", "sha256": hashlib.sha256(self.engine.read_bytes()).hexdigest()},
        )

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_wrong_version_reports_exact_reason_for_impeccable_and_rea(self):
        (self.package / "package.json").write_text(
            '{"name":"impeccable","version":"9.9.9"}', encoding="utf-8"
        )
        self.assertEqual(
            tools.tool_identity("impeccable", str(self.executable)),
            (None, "package version does not match the pin"),
        )
        rea = self.root / "node_modules/rea-agents"
        rea.mkdir(parents=True)
        (rea / "package.json").write_text(
            '{"name":"rea-agents","version":"9.9.9"}', encoding="utf-8"
        )
        self.assertEqual(
            tools.tool_identity("rea", str(rea / "bin/rea")),
            (None, "package version does not match the pin"),
        )

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_missing_rea_entry_reports_exact_reason(self):
        rea = self.root / "node_modules/rea-agents"
        (rea / "scripts").mkdir(parents=True)
        (rea / "package.json").write_text(
            '{"name":"rea-agents","version":"6.10.1"}', encoding="utf-8"
        )
        self.assertEqual(
            tools.tool_identity("rea", str(rea / "bin/rea")),
            (None, "pinned entry point is missing"),
        )

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_hash_mismatch_reports_exact_reason_for_each_tool(self):
        self.engine.write_bytes(b"not the pin")
        self.assertEqual(
            tools.tool_identity("impeccable", str(self.executable)),
            (None, "SHA-256 does not match the pin"),
        )
        rea = self.root / "node_modules/rea-agents"
        (rea / "scripts").mkdir(parents=True)
        (rea / "package.json").write_text(
            '{"name":"rea-agents","version":"6.10.1"}', encoding="utf-8"
        )
        (rea / "scripts/rea.mjs").write_text("not the pin", encoding="utf-8")
        self.assertEqual(
            tools.tool_identity("rea", str(rea / "bin/rea")),
            (None, "SHA-256 does not match the pin"),
        )
        craft = self.root / "craft"
        craft.write_text("not the pin", encoding="utf-8")
        self.assertEqual(
            tools.tool_identity("craft-anything-cli", str(craft)),
            (None, "SHA-256 does not match the pin"),
        )

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_unreadable_package_reports_exact_reason(self):
        with mock.patch.object(tools, "_read_package", side_effect=OSError("unreadable")):
            self.assertEqual(
                tools.tool_identity("impeccable", str(self.executable)),
                (None, "installation identity could not be read"),
            )

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_hash_oserror_reports_exact_reason(self):
        with mock.patch.object(tools, "_file_hash", side_effect=OSError("unreadable")):
            self.assertEqual(
                tools.tool_identity("impeccable", str(self.executable)),
                (None, "installation identity could not be read"),
            )

    def test_oversized_package_json_is_unverified(self):
        (self.package / "package.json").write_text(
            '{"name":"impeccable","version":"4.11.1"}' + " " * (1024 * 1024),
            encoding="utf-8",
        )
        self.assertIsNone(tools.tool_identity("impeccable", str(self.executable))[0])

    def test_non_json_package_file_is_unverified_without_raising(self):
        (self.package / "package.json").write_text("not json", encoding="utf-8")
        identity, reason = tools.tool_identity("impeccable", str(self.executable))
        self.assertIsNone(identity)
        self.assertIsNotNone(reason)

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_missing_engine_is_unverified_and_shim_never_runs(self):
        self.engine.unlink()
        with mock.patch.dict(os.environ, {"MARKER": str(self.marker)}):
            identity, reason = tools.tool_identity("impeccable", str(self.executable))
            self.assertIsNone(identity)
            self.assertEqual(reason, "pinned engine package is missing")
        self.assertFalse(self.marker.exists())

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_unknown_platform_is_unverified(self):
        with mock.patch.object(tools.platform, "machine", return_value="mips"):
            identity, reason = tools.tool_identity("impeccable", str(self.executable))
        self.assertIsNone(identity)
        self.assertEqual(reason, "platform isn't verified")

    def test_windows_reports_exact_reason(self):
        with mock.patch.object(tools.sys, "platform", "win32"):
            self.assertEqual(
                tools.tool_identity("impeccable", str(self.executable)),
                (None, "add-on tools aren't verified on Windows yet"),
            )

    def test_impeccable_stage_skips_wrong_version_without_running_the_shim(self):
        (self.package / "package.json").write_text(
            '{"name":"impeccable","version":"9.9.9"}', encoding="utf-8"
        )
        with mock.patch("piggyback.kit.tools.find", return_value=str(self.executable)):
            stage = kit._impeccable_stage()
        self.assertEqual(stage["state"], "skipped")
        self.assertTrue(stage["reason"].startswith("unverified:"))
        self.assertFalse(self.marker.exists())

    def test_craft_stage_skips_hash_mismatch_without_running_the_binary(self):
        binary = self.root / "craft"
        binary.write_text('#!/bin/sh\necho ran > "$MARKER"\n', encoding="utf-8")
        binary.chmod(0o755)
        with mock.patch("piggyback.kit.tools.find", return_value=str(binary)):
            stage = kit._craft_stage(self.root / "kit", "example.com", [])
        self.assertEqual(stage["state"], "skipped")
        self.assertTrue(stage["reason"].startswith("unverified:"))
        self.assertFalse(self.marker.exists())
