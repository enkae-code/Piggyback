import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from piggyback import kit, tools
from tests.test_tool_fakes import craft_key, impeccable_engine, impeccable_engine_key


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
        key = impeccable_engine_key()
        self.engine = impeccable_engine(self.package)
        self.engine.parent.mkdir(parents=True)
        self.engine.write_bytes(b"pinned fake engine")
        self.engine.chmod(0o755)
        self.executable = self.package / "cli.js"
        self.executable.write_text('#!/bin/sh\necho ran > "$MARKER"\n', encoding="utf-8")
        self.executable.chmod(0o755)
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
        identity, reason, launch = tools.tool_identity("impeccable", str(self.executable))
        self.assertIsNone(reason)
        self.assertEqual(launch, str(self.engine.resolve()))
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
            (None, "package version does not match the pin", None),
        )
        rea = self.root / "node_modules/rea-agents"
        rea.mkdir(parents=True)
        (rea / "package.json").write_text(
            '{"name":"rea-agents","version":"9.9.9"}', encoding="utf-8"
        )
        self.assertEqual(
            tools.tool_identity("rea", str(rea / "bin/rea")),
            (None, "package version does not match the pin", None),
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
            (None, "pinned entry point is missing", None),
        )

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_hash_mismatch_reports_exact_reason_for_each_tool(self):
        self.engine.write_bytes(b"not the pin")
        self.assertEqual(
            tools.tool_identity("impeccable", str(self.executable)),
            (None, "SHA-256 does not match the pin", None),
        )
        rea = self.root / "node_modules/rea-agents"
        (rea / "scripts").mkdir(parents=True)
        (rea / "package.json").write_text(
            '{"name":"rea-agents","version":"6.10.1"}', encoding="utf-8"
        )
        (rea / "scripts/rea.mjs").write_text("not the pin", encoding="utf-8")
        self.assertEqual(
            tools.tool_identity("rea", str(rea / "scripts/rea.mjs")),
            (None, "SHA-256 does not match the pin", None),
        )
        craft = self.root / "craft"
        craft.write_text("not the pin", encoding="utf-8")
        # Craft has no pin on every platform; a host pin makes this the hash path everywhere.
        with mock.patch.dict(tools.PINS["craft-anything-cli"]["hashes"], {craft_key(): "0" * 64}):
            self.assertEqual(
                tools.tool_identity("craft-anything-cli", str(craft)),
                (None, "SHA-256 does not match the pin", None),
            )

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_mismatch_digests_reports_expected_and_observed(self):
        expected = tools.PINS["impeccable"]["hashes"][impeccable_engine_key()]
        self.engine.write_bytes(b"not the pin")
        actual = hashlib.sha256(b"not the pin").hexdigest()
        self.assertEqual(
            tools.mismatch_digests("impeccable", str(self.executable)),
            {"expected_sha256": expected, "sha256": actual},
        )
        self.engine.write_bytes(b"pinned fake engine")
        self.assertIsNone(tools.mismatch_digests("impeccable", str(self.executable)))

        craft = self.root / "craft"
        craft.write_bytes(b"craft bytes")
        expected = "0" * 64
        actual = hashlib.sha256(b"craft bytes").hexdigest()
        with mock.patch.dict(tools.PINS["craft-anything-cli"]["hashes"], {craft_key(): expected}):
            self.assertEqual(
                tools.mismatch_digests("craft-anything-cli", str(craft)),
                {"expected_sha256": expected, "sha256": actual},
            )

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_non_executable_engine_is_unverified(self):
        self.engine.chmod(0o644)
        self.assertEqual(
            tools.tool_identity("impeccable", str(self.executable)),
            (None, "pinned engine is not executable", None),
        )
        self.engine.chmod(0o755)
        identity, reason, launch = tools.tool_identity("impeccable", str(self.executable))
        self.assertIsNotNone(identity)
        self.assertIsNone(reason)
        self.assertEqual(launch, str(self.engine.resolve()))

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_unreadable_package_reports_exact_reason(self):
        with mock.patch.object(tools, "_read_package", side_effect=OSError("unreadable")):
            self.assertEqual(
                tools.tool_identity("impeccable", str(self.executable)),
                (None, "installation identity could not be read", None),
            )

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_hash_oserror_reports_exact_reason(self):
        with mock.patch.object(tools, "_file_hash", side_effect=OSError("unreadable")):
            self.assertEqual(
                tools.tool_identity("impeccable", str(self.executable)),
                (None, "installation identity could not be read", None),
            )

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFOs are POSIX only")
    def test_file_hash_refuses_fifo_without_blocking(self):
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        code = (
            "from piggyback.tools import _file_hash\nimport sys\n"
            "try:\n _file_hash(sys.argv[1])\n"
            "except (ValueError, OSError):\n print('refused')\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(fifo)], capture_output=True, text=True, timeout=1
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "refused")

    def test_file_hash_enforces_cap_while_reading(self):
        path = self.root / "large"
        path.write_bytes(b"larger than cap")
        real_fstat, real_fdopen = os.fstat, os.fdopen
        reads = []

        def report_within_cap(fd):
            result = real_fstat(fd)
            return type("Stat", (), {"st_mode": result.st_mode, "st_size": 4})()

        class BoundedReads:
            """Refuses a read with no size, and any read that would pass the cap plus one byte."""

            def __init__(self, handle):
                self.handle, self.seen = handle, 0

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.handle.close()

            def fileno(self):
                return self.handle.fileno()

            def read(self, size=-1):
                reads.append(size)
                if size is None or size < 0 or self.seen + size > 5:
                    raise AssertionError(f"unbounded or over-cap read: {size}")
                chunk = self.handle.read(size)
                self.seen += len(chunk)
                return chunk

        with (
            mock.patch.object(tools, "HASH_MAX_BYTES", 4),
            mock.patch.object(tools.os, "fstat", side_effect=report_within_cap),
            mock.patch.object(
                tools.os, "fdopen", side_effect=lambda *a, **k: BoundedReads(real_fdopen(*a, **k))
            ),
            self.assertRaisesRegex(ValueError, "file exceeds identity hash limit"),
        ):
            tools._file_hash(path)
        self.assertEqual(reads, [5])  # the first read asks for the cap plus one byte, then refuses

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks are unavailable")
    def test_launch_path_is_the_resolved_file_that_was_hashed(self):
        original = self.engine
        replacement = self.root / "replacement"
        replacement.write_bytes(b"different engine")
        original.unlink()
        original.symlink_to(self.root / "engine-a")
        (self.root / "engine-a").write_bytes(b"pinned fake engine")
        (self.root / "engine-a").chmod(0o755)
        expected = hashlib.sha256(b"pinned fake engine").hexdigest()

        def retarget_after_hash(path):
            self.assertEqual(Path(path), (self.root / "engine-a").resolve())
            original.unlink()
            original.symlink_to(replacement)
            return expected

        with mock.patch.object(tools, "_file_hash", side_effect=retarget_after_hash):
            identity, reason, launch = tools.tool_identity("impeccable", str(self.executable))
        self.assertEqual(identity["sha256"], expected)
        self.assertIsNone(reason)
        self.assertEqual(launch, str((self.root / "engine-a").resolve()))

    def test_oversized_package_json_is_unverified(self):
        (self.package / "package.json").write_text(
            '{"name":"impeccable","version":"4.11.1"}' + " " * (1024 * 1024),
            encoding="utf-8",
        )
        with (
            mock.patch.object(tools.sys, "platform", "linux"),
            mock.patch.object(tools.platform, "machine", return_value="x86_64"),
        ):
            identity, reason, launch = tools.tool_identity("impeccable", str(self.executable))
        self.assertIsNone(identity)
        self.assertEqual(reason, "package version does not match the pin")
        self.assertIsNone(launch)

    def test_non_json_package_file_is_unverified_without_raising(self):
        (self.package / "package.json").write_text("not json", encoding="utf-8")
        with (
            mock.patch.object(tools.sys, "platform", "linux"),
            mock.patch.object(tools.platform, "machine", return_value="x86_64"),
        ):
            identity, reason, launch = tools.tool_identity("impeccable", str(self.executable))
        self.assertIsNone(identity)
        self.assertEqual(reason, "package version does not match the pin")
        self.assertIsNone(launch)

    def test_package_json_too_deep_to_parse_is_unreadable_metadata(self):
        # How deep json.loads can nest depends on the interpreter: Python 3.14.10 parses 100,000
        # levels that 3.14.9 refuses. So the parser raises RecursionError directly here.
        (self.package / "package.json").write_text("[0]")
        with (
            mock.patch.object(tools.sys, "platform", "linux"),
            mock.patch.object(tools.platform, "machine", return_value="x86_64"),
            mock.patch.object(tools.json, "loads", side_effect=RecursionError),
        ):
            self.assertEqual(
                tools.tool_identity("impeccable", str(self.executable)),
                (None, "installation identity could not be read", None),
            )

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFOs are POSIX only")
    def test_fifo_package_json_is_refused_without_blocking(self):
        package = self.package / "package.json"
        package.unlink()
        os.mkfifo(package)
        code = (
            "from unittest.mock import patch; from piggyback import tools; import sys; "
            "e=sys.argv[1]; "
            "c=patch.object(tools.sys,'platform','linux'); c.start(); "
            "a=patch.object(tools.platform,'machine',return_value='x86_64'); a.start(); "
            "print(tools.tool_identity('impeccable',e)[1])"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(self.executable)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "installation identity could not be read")

    def test_rea_refuses_a_different_launcher_inside_the_pinned_package(self):
        rea = self.root / "node_modules/rea-agents"
        entry = rea / "scripts/rea.mjs"
        entry.parent.mkdir(parents=True)
        (rea / "package.json").write_text(
            '{"name":"rea-agents","version":"6.10.1"}', encoding="utf-8"
        )
        entry.write_text("pinned entry", encoding="utf-8")
        evil = rea / "evil.sh"
        evil.write_text("#!/bin/sh\\nexit 0\\n", encoding="utf-8")
        pins = dict(tools.PINS)
        pins["rea"] = {**pins["rea"], "sha256": hashlib.sha256(entry.read_bytes()).hexdigest()}
        with (
            mock.patch.object(tools, "PINS", pins),
            mock.patch.object(tools.sys, "platform", "linux"),
            mock.patch.object(tools.platform, "machine", return_value="x86_64"),
        ):
            self.assertEqual(
                tools.tool_identity("rea", str(evil)),
                (None, "launcher is not the pinned entry point", None),
            )

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_missing_engine_is_unverified_and_shim_never_runs(self):
        self.engine.unlink()
        with mock.patch.object(tools, "_spawn") as spawn:
            identity, reason, _ = tools.tool_identity("impeccable", str(self.executable))
        self.assertIsNone(identity)
        self.assertEqual(reason, "pinned engine package is missing")
        spawn.assert_not_called()

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_unknown_platform_is_unverified(self):
        with mock.patch.object(tools.platform, "machine", return_value="mips"):
            identity, reason, launch = tools.tool_identity("impeccable", str(self.executable))
            self.assertIsNone(identity)
            self.assertEqual(reason, "platform isn't verified")
            self.assertIsNone(launch)

    def test_windows_reports_exact_reason(self):
        with mock.patch.object(tools.sys, "platform", "win32"):
            self.assertEqual(
                tools.tool_identity("impeccable", str(self.executable)),
                (None, "add-on tools aren't verified on Windows yet", None),
            )

    def test_impeccable_stage_skips_wrong_version_without_running_the_shim(self):
        (self.package / "package.json").write_text(
            '{"name":"impeccable","version":"9.9.9"}', encoding="utf-8"
        )
        with (
            mock.patch("piggyback.kit.tools.find", return_value=str(self.executable)),
            mock.patch.object(tools, "_spawn") as spawn,
        ):
            stage = kit._impeccable_stage()
        self.assertEqual(stage["state"], "skipped")
        self.assertTrue(stage["reason"].startswith("unverified:"))
        spawn.assert_not_called()

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_craft_stage_mismatch_keeps_both_digests_and_never_runs(self):
        binary = self.root / "craft"
        binary.write_text('#!/bin/sh\necho ran > "$MARKER"\n', encoding="utf-8")
        binary.chmod(0o755)
        actual = hashlib.sha256(binary.read_bytes()).hexdigest()
        with (
            mock.patch.dict(tools.PINS["craft-anything-cli"]["hashes"], {craft_key(): "0" * 64}),
            mock.patch("piggyback.kit.tools.find", return_value=str(binary)),
            mock.patch.object(tools, "_spawn") as spawn,
        ):
            stage = kit._craft_stage(self.root / "kit", "example.com", [])
        self.assertEqual(stage["state"], "skipped")
        self.assertEqual(stage["reason"], "unverified: SHA-256 does not match the pin")
        self.assertEqual(stage["expected_sha256"], "0" * 64)
        self.assertEqual(stage["sha256"], actual)
        spawn.assert_not_called()

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_craft_stage_skips_hash_mismatch_without_running_the_binary(self):
        binary = self.root / "craft"
        binary.write_text('#!/bin/sh\necho ran > "$MARKER"\n', encoding="utf-8")
        binary.chmod(0o755)
        # A pin for this machine's key, so the check reaches the hash on every architecture.
        pins = {craft_key(): "0" * 64}
        with (
            mock.patch.dict(tools.PINS["craft-anything-cli"]["hashes"], pins),
            mock.patch("piggyback.kit.tools.find", return_value=str(binary)),
            mock.patch.object(tools, "_spawn") as spawn,
        ):
            stage = kit._craft_stage(self.root / "kit", "example.com", [])
        self.assertEqual(stage["state"], "skipped")
        self.assertEqual(stage["reason"], "unverified: SHA-256 does not match the pin")
        spawn.assert_not_called()
