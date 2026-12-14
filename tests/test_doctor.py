import contextlib
import io
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from piggyback import kit, tools
from piggyback.cli import doctor
from tests.test_kit import URL, fake_write_measure, linux_x64


class DoctorTests(unittest.TestCase):
    def test_doctor_tool_returns_machine_readable_found_and_missing_records(self):
        from piggyback.cli import _doctor_tool

        with (
            patch("piggyback.cli.tools.platform_support", return_value=(True, None)),
            patch("piggyback.cli.tools.find", side_effect=["/plug/rea", None]),
            patch(
                "piggyback.cli.tools.tool_identity",
                return_value=({"version": "6.10.1"}, None, "/plug/rea"),
            ),
        ):
            found = _doctor_tool("rea", "PIGGYBACK_REA")
            missing = _doctor_tool("rea", "PIGGYBACK_REA")

        self.assertEqual(
            found,
            {
                "name": "rea",
                "path": "/plug/rea",
                "state": "verified",
                "detail": "6.10.1",
                "hint": "npm install --global --ignore-scripts rea-agents@6.10.1",
            },
        )
        self.assertEqual(
            missing,
            {
                "name": "rea",
                "path": None,
                "state": "missing",
                "detail": "",
                "hint": "npm install --global --ignore-scripts rea-agents@6.10.1",
            },
        )

    def run_doctor(self, path, *, env=None, launch_error=None):
        fake_playwright = types.ModuleType("playwright")
        fake_sync_api = types.ModuleType("playwright.sync_api")

        class PlaywrightContext:
            def __enter__(self):
                return object()

            def __exit__(self, *_):
                return False

        fake_sync_api.sync_playwright = PlaywrightContext
        fake_playwright.sync_api = fake_sync_api
        out = io.StringIO()
        with (
            patch.dict(os.environ, {"PATH": str(path), **(env or {})}),
            patch.dict(
                "sys.modules", {"playwright": fake_playwright, "playwright.sync_api": fake_sync_api}
            ),
            patch(
                "piggyback.cli.launch",
                side_effect=launch_error,
                return_value=(
                    types.SimpleNamespace(
                        close=lambda: None,
                        browser_type=types.SimpleNamespace(name="chromium"),
                        version="test",
                    ),
                    "fake",
                ),
            ),
            contextlib.redirect_stdout(out),
        ):
            code = doctor()
        return code, out.getvalue()

    def test_missing_optional_plugs_print_pinned_commands_without_failure(self):
        # Install advice is for platforms that run add-ons; Windows is covered by the test below.
        with tempfile.TemporaryDirectory() as tmp, linux_x64():
            code, output = self.run_doctor(tmp)

        self.assertEqual(code, 0)
        self.assertIn(
            "impeccable: missing (optional stage); install with: "
            "npm install --global --ignore-scripts impeccable@4.11.1",
            output,
        )
        self.assertIn(
            "rea: missing (optional stage); install with: "
            "npm install --global --ignore-scripts rea-agents@6.10.1",
            output,
        )
        self.assertIn(
            "craft-anything-cli: missing (optional stage); install with: release v0.6.1: https://github.com/storytold/craft-anything/releases/tag/v0.6.1",
            output,
        )

    def test_windows_plugs_never_print_install_advice(self):
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp)
            executable = bindir / "impeccable"
            executable.write_text("#!/bin/sh\\nexit 0\\n", encoding="utf-8")
            executable.chmod(0o755)
            with (
                patch("piggyback.cli.sys.platform", "win32"),
                patch(
                    "piggyback.cli.tools.find",
                    side_effect=[None, None, None, str(executable), None, None],
                ),
            ):
                missing_code, missing = self.run_doctor(tmp)
                found_code, found = self.run_doctor(
                    tmp, env={"PIGGYBACK_IMPECCABLE": str(executable)}
                )

        self.assertEqual(missing_code, 0)
        self.assertEqual(found_code, 0)
        for output in (missing, found):
            self.assertNotIn("install with:", output)
            self.assertNotIn("Install the pinned version", output)
        self.assertIn(
            f"impeccable: missing (optional stage); not supported here: {tools.WINDOWS_UNVERIFIED}",
            missing,
        )
        self.assertIn(
            f"impeccable: found at {executable}, unverified: {tools.WINDOWS_UNVERIFIED}; "
            "Piggyback won't run it.",
            found,
        )

    @unittest.skipIf(sys.platform == "win32", "add-on tools aren't verified on Windows yet")
    def test_found_optional_plugs_are_reported_from_isolated_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp)
            names = {
                "impeccable": "PIGGYBACK_IMPECCABLE",
                "rea": "PIGGYBACK_REA",
                "craft-anything-cli": "PIGGYBACK_CRAFT",
            }
            for name in names:
                executable = bindir / name
                executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                executable.chmod(0o755)
            code, output = self.run_doctor(tmp)

        self.assertEqual(code, 0)
        for name in names:
            self.assertIn(f"{name}: found at ", output)
            self.assertIn(str(bindir / name), output)
            self.assertIn("unverified:", output)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFOs are POSIX only")
    def test_doctor_finishes_when_craft_on_path_is_a_fifo(self):
        with tempfile.TemporaryDirectory() as tmp:
            fifo = Path(tmp) / "craft-anything-cli"
            os.mkfifo(fifo, 0o755)
            code = """
import contextlib, io, os, shutil, sys, types
from unittest.mock import patch
from piggyback.cli import doctor
p = types.ModuleType("playwright")
s = types.ModuleType("playwright.sync_api")
p.sync_api = s
class Context:
    def __enter__(self): return object()
    def __exit__(self, *_): return False
s.sync_playwright = Context
out = io.StringIO()
launcher = types.SimpleNamespace(
    close=lambda: None,
    browser_type=types.SimpleNamespace(name="chromium"),
    version="test",
)
with patch.dict(os.environ, {"PATH":sys.argv[1], "PIGGYBACK_CRAFT":""}, clear=False), \\
     patch.dict(sys.modules, {"playwright":p,"playwright.sync_api":s}), \\
     patch("piggyback.cli.launch", return_value=(launcher, "fake")), \\
     contextlib.redirect_stdout(out):
    assert shutil.which("craft-anything-cli") == os.path.join(sys.argv[1], "craft-anything-cli")
    code = doctor()
print(code)
print(out.getvalue())
"""
            result = subprocess.run(
                [sys.executable, "-c", code, tmp], capture_output=True, text=True, timeout=5
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("craft-anything-cli: missing (optional stage)", result.stdout)

    def test_doctor_reports_verified_unverified_and_missing_states(self):
        with tempfile.TemporaryDirectory() as tmp, linux_x64():
            with (
                patch(
                    "piggyback.cli.tools.find",
                    side_effect=["/verified/impeccable", "/bad/rea", None],
                ),
                patch(
                    "piggyback.cli.tools.tool_identity",
                    side_effect=[
                        ({"version": "4.11.1", "sha256": "a" * 64}, None, "/verified/engine"),
                        (None, "wrong hash", None),
                        (None, "platform isn't verified", None),
                    ],
                ),
            ):
                code, output = self.run_doctor(tmp)

        self.assertEqual(code, 0)
        self.assertIn("impeccable: found at /verified/impeccable, verified (4.11.1)", output)
        self.assertIn(
            "rea: found at /bad/rea, unverified: wrong hash; Piggyback won't run it.", output
        )
        self.assertIn(
            "craft-anything-cli: missing (optional stage); install with: release v0.6.1:",
            output,
        )

    def test_doctor_uses_pin_table_reason_for_linux_arm64(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("piggyback.cli.sys.platform", "linux"),
            patch("piggyback.tools.sys.platform", "linux"),
            patch("piggyback.tools.platform.machine", return_value="aarch64"),
        ):
            code, output = self.run_doctor(tmp)

        self.assertEqual(code, 0)
        self.assertIn(
            "craft-anything-cli: missing (optional stage); not supported here: "
            "no pinned build for this platform",
            output,
        )

    def test_craft_is_not_recommended_on_linux_arm64_when_missing_or_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp) / "craft-anything-cli"
            executable.write_text("unverified", encoding="utf-8")
            with (
                patch("piggyback.cli.sys.platform", "linux"),
                patch("piggyback.tools.platform.machine", return_value="aarch64"),
                patch(
                    "piggyback.cli.tools.find",
                    side_effect=[None, None, None, None, None, str(executable)],
                ),
            ):
                missing_code, missing = self.run_doctor(tmp)
                present_code, present = self.run_doctor(
                    tmp, env={"PIGGYBACK_CRAFT": str(executable)}
                )

        for code in (missing_code, present_code):
            self.assertEqual(code, 0)
        self.assertIn("not supported here: no pinned build for this platform", missing)
        self.assertIn("found at", present)
        self.assertIn("no pinned build for this platform", present)
        for output in (missing, present):
            self.assertNotIn("github.com/storytold/craft-anything/releases", output)

    def test_linux_x64_still_recommends_missing_craft(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("piggyback.cli.sys.platform", "linux"),
            patch("piggyback.tools.platform.machine", return_value="x86_64"),
        ):
            code, output = self.run_doctor(tmp)

        self.assertEqual(code, 0)
        self.assertIn("craft-anything-cli: missing (optional stage); install with:", output)
        self.assertIn("https://github.com/storytold/craft-anything/releases/tag/v0.6.1", output)

    def test_doctor_does_not_probe_identity_with_an_empty_path(self):
        with tempfile.TemporaryDirectory() as tmp, patch("piggyback.cli.sys.platform", "linux"):
            real_identity = tools.tool_identity
            with patch(
                "piggyback.cli.tools.tool_identity",
                side_effect=lambda name, path: (
                    self.fail("doctor probed identity with an empty path")
                    if path == ""
                    else real_identity(name, path)
                ),
            ):
                code, output = self.run_doctor(tmp)

        self.assertEqual(code, 0)
        self.assertIn("craft-anything-cli: missing", output)

    def test_deeply_nested_package_metadata_keeps_doctor_and_kit_creation_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / "node_modules/impeccable"
            package.mkdir(parents=True)
            (package / "package.json").write_text("[" * 100_000 + "0" + "]" * 100_000)
            executable = package / "bin/impeccable"
            executable.parent.mkdir()
            executable.write_text("not executed", encoding="utf-8")
            executable.chmod(0o755)
            env = {"PIGGYBACK_IMPECCABLE": str(executable)}
            # Real nesting, so the verdict is the interpreter's: Python 3.14.10 parses 100,000
            # levels that 3.14.9 refuses, and Windows never verifies add-on tools. Each verdict
            # must be a refusal that doctor reports and kit creation skips.
            reason = tools.tool_identity("impeccable", str(executable))[1]
            self.assertIn(
                reason,
                {
                    "installation identity could not be read",
                    "package version does not match the pin",
                    "add-on tools aren't verified on Windows yet",
                },
            )
            code, output = self.run_doctor(root, env=env)
            self.assertEqual(code, 0)
            self.assertIn("impeccable: found at", output)
            self.assertIn(f"unverified: {reason}; Piggyback won't run it", output)
            for tool in ("impeccable", "rea", "craft-anything-cli"):
                self.assertIn(f"{tool}:", output)

            out = root / "kit"
            with (
                patch.dict(os.environ, env),
                patch("piggyback.kit.write_measure", side_effect=fake_write_measure),
            ):
                result = kit.make(URL, out, "a page")
            self.assertTrue(result.is_file())
            stages = __import__("json").loads(result.read_text(encoding="utf-8"))["stages"]
            self.assertEqual(stages["impeccable"]["state"], "skipped")
            self.assertEqual(stages["impeccable"]["reason"], f"unverified: {reason}")

    def test_missing_playwright_reports_pinned_install_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with (
                patch.dict(os.environ, {"PATH": tmp}),
                # Block the submodule too: once an earlier test has imported it, Python finds it
                # in sys.modules before looking at the parent.
                patch.dict("sys.modules", {"playwright": None, "playwright.sync_api": None}),
                contextlib.redirect_stdout(out),
            ):
                code = doctor()

        self.assertEqual(code, 1)
        self.assertIn('pip install "piggyback-design[measure]==0.2.1"', out.getvalue())

    def test_missing_browser_prints_pinned_install_command_not_sandbox_help(self):
        from piggyback.browser import BrowserUnavailable

        with tempfile.TemporaryDirectory() as tmp:
            code, output = self.run_doctor(
                tmp, launch_error=BrowserUnavailable("executable doesn't exist")
            )

        self.assertEqual(code, 1)
        self.assertIn(
            'uvx --from "piggyback-design[measure]==0.2.1" playwright install chromium',
            output,
        )
        self.assertNotIn("sandbox.", output)

    def test_sandbox_failure_retains_sandbox_help_without_install_command(self):
        from piggyback.browser import BrowserUnavailable

        with tempfile.TemporaryDirectory() as tmp:
            code, output = self.run_doctor(tmp, launch_error=BrowserUnavailable("sandbox denied"))

        self.assertEqual(code, 1)
        self.assertIn("Chromium would not start with its sandbox", output)
        self.assertIn(
            'uvx --from "piggyback-design[measure]==0.2.1" playwright install chromium', output
        )

    def test_browser_hint_uses_bundled_missing_executable_error(self):
        from piggyback.browser import BrowserUnavailable

        errors = {
            "chrome": (
                "BrowserType.launch: Chromium distribution 'chrome' is not found at "
                "/opt/google/chrome/chrome"
            ),
            "bundled chromium": (
                "BrowserType.launch: Executable doesn't exist at "
                "/home/runner/.cache/ms-playwright/chromium_headless_shell-1255/"
                "chrome-headless-shell-linux64/chrome-headless-shell"
            ),
        }
        with tempfile.TemporaryDirectory() as tmp:
            code, output = self.run_doctor(
                tmp,
                launch_error=BrowserUnavailable(
                    "; ".join(f"{k}: {v}" for k, v in errors.items()), errors=errors
                ),
            )

        self.assertEqual(code, 1)
        self.assertIn("browser: FAILED chrome: BrowserType.launch:", output)
        self.assertIn("Install the browser with:", output)

    def test_browser_hint_uses_bundled_sandbox_error_not_chrome_text(self):
        from piggyback.browser import BrowserUnavailable

        errors = {
            "chrome": "BrowserType.launch: Executable doesn't exist at /opt/google/chrome/chrome",
            "bundled chromium": (
                "BrowserType.launch: Target page, context or browser has been closed"
            ),
        }
        with tempfile.TemporaryDirectory() as tmp:
            code, output = self.run_doctor(
                tmp,
                launch_error=BrowserUnavailable(
                    "; ".join(f"{k}: {v}" for k, v in errors.items()), errors=errors
                ),
            )

        self.assertEqual(code, 1)
        self.assertNotIn("Install the browser with:", output)
        self.assertIn("Chromium would not start with its sandbox", output)

    def test_browser_hint_uses_install_command_when_both_are_missing(self):
        from piggyback.browser import BrowserUnavailable

        errors = {
            "chrome": "BrowserType.launch: Executable doesn't exist at /opt/google/chrome/chrome",
            "bundled chromium": (
                "BrowserType.launch: Executable doesn't exist at /home/runner/chrome"
            ),
        }
        with tempfile.TemporaryDirectory() as tmp:
            code, output = self.run_doctor(
                tmp,
                launch_error=BrowserUnavailable(
                    "; ".join(f"{k}: {v}" for k, v in errors.items()), errors=errors
                ),
            )

        self.assertEqual(code, 1)
        self.assertIn("Install the browser with:", output)


if __name__ == "__main__":
    unittest.main()
