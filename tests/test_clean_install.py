import importlib.util
import unittest
from pathlib import Path

from piggyback import __version__

SCRIPT = Path(__file__).parents[1] / "scripts" / "clean_install.py"
SPEC = importlib.util.spec_from_file_location("clean_install", SCRIPT)
clean_install = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(clean_install)


class CleanInstallParsingTests(unittest.TestCase):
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
        self.assertFalse(clean_install.browser_cold("browser: starts with sandbox (chrome)", True))
        self.assertFalse(clean_install.browser_cold("browser: starts with sandbox (chrome)", False))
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
        self.assertTrue(clean_install.browser_cold(missing, True))
        self.assertFalse(clean_install.browser_cold(missing, False))

    def test_ci_clean_install_never_allows_preinstalled_browser(self):
        workflow = SCRIPT.parents[1] / ".github/workflows/ci.yml"
        self.assertNotIn("--allow-preinstalled-browser", workflow.read_text())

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
            "craft": {"state": "missing"},
        }
        self.assertEqual(clean_install.kit_stage_findings(win, windows=True), [])

    def test_check_validation_rejects_placeholder_and_accepts_real_attempt(self):
        placeholder = "# Check\n\nNot run.\n"
        self.assertEqual(
            clean_install.check_validation_findings(placeholder, windows=False, plugs=True),
            ["check-validation"],
        )
        real = "\n".join(
            [
                "# Check",
                "",
                "## Attempt 1",
                "Impeccable's own findings: 0",
                '<!-- piggyback-check {"attempts":[{}]} -->',
                "",
            ]
        )
        self.assertEqual(
            clean_install.check_validation_findings(real, windows=False, plugs=True), []
        )
        win = "\n".join(
            [
                "# Check",
                "",
                "## Attempt 1",
                "Impeccable: skipped: unverified: add-on tools aren't verified on Windows yet",
                '<!-- piggyback-check {"attempts":[{}]} -->',
                "",
            ]
        )
        self.assertEqual(clean_install.check_validation_findings(win, windows=True, plugs=True), [])

    def test_check_without_plugs_accepts_real_attempt_without_impeccable_line(self):
        real = "\n".join(
            ["# Check", "", "## Attempt 1", '<!-- piggyback-check {"attempts":[{}]} -->', ""]
        )
        self.assertEqual(
            clean_install.check_validation_findings(real, windows=False, plugs=False), []
        )

    def test_check_without_plugs_still_rejects_placeholder(self):
        self.assertEqual(
            clean_install.check_validation_findings(
                "# Check\n\nNot run.\n", windows=False, plugs=False
            ),
            ["check-validation"],
        )

    def test_check_with_plugs_requires_impeccable_line_on_both_platforms(self):
        real = "\n".join(
            ["# Check", "", "## Attempt 1", '<!-- piggyback-check {"attempts":[{}]} -->', ""]
        )
        for windows in (False, True):
            with self.subTest(windows=windows):
                self.assertEqual(
                    clean_install.check_validation_findings(real, windows=windows, plugs=True),
                    ["check-validation"],
                )
