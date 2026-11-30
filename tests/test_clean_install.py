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
