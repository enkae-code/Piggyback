import re
import tomllib
import unittest
from pathlib import Path

from piggyback import __version__, tools

ROOT = Path(__file__).resolve().parents[1]


class VersionPinTests(unittest.TestCase):
    def test_readme_commands_match_the_pins(self):
        pins = {"rea-agents": tools.PINS["rea"]["version"]}
        pins["impeccable"] = tools.PINS["impeccable"]["version"]

        def drift(text):
            """Every README mention that names something other than the pinned version."""
            bad = [
                spec
                for spec in re.findall(r"piggyback-design\[[^\]]+\](?:==[^\s\"'`)]+)?", text)
                if spec.rstrip(".,;:").partition("==")[2] != __version__
            ]
            for name, pin in pins.items():
                for version in re.findall(rf"\b{name}@([^\s\"'`)]+)", text):
                    if version.rstrip(".,;:") != pin:
                        bad.append(f"{name}@{version}")
            bad += ["rea-agents (no version)"] * len(re.findall(r"\brea-agents\b(?!@)", text))
            for tag in re.findall(r"enkae-code/piggyback(?:/blob)?[/@]v(\d+\.\d+\.\d+)", text):
                if tag != __version__:
                    bad.append(f"v{tag}")
            return bad

        for text in (
            'uvx "piggyback-design[measure]" mcp',
            "piggyback-design[measure]==0.2.0",
            "npx -y rea-agents mcp",
            "rea-agents@6.10.0",
            "impeccable@4.11",
            "impeccable@latest",
            "https://github.com/enkae-code/piggyback/blob/v0.2.0/LICENSE",
            "npx skills add enkae-code/piggyback@v0.2.0 --skill piggyback",
        ):
            with self.subTest(rejects=text):
                self.assertNotEqual(drift(text), [])
        for text in (
            f'uvx --from "piggyback-design[measure]=={__version__}" piggyback doctor',
            f"npm install --global --ignore-scripts rea-agents@{pins['rea-agents']}",
            f"Run `npm install --global --ignore-scripts impeccable@{pins['impeccable']}`.",
            f"It is pinned at impeccable@{pins['impeccable']}.",
            f"npx skills add enkae-code/piggyback@v{__version__} --skill piggyback",
        ):
            with self.subTest(accepts=text):
                self.assertEqual(drift(text), [])
        self.assertEqual(drift((ROOT / "README.md").read_text(encoding="utf-8")), [])

    def test_skill_uvx_commands_and_project_version_match_package_version(self):
        skill = (ROOT / "skills/piggyback/SKILL.md").read_text()
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())
        commands = re.findall(r"\buvx\b[^\n]*", skill)

        self.assertTrue(commands, "the skill must document uvx commands")
        for command in commands:
            with self.subTest(command=command):
                self.assertIn(f"piggyback-design[measure]=={__version__}", command)
        self.assertEqual(project["project"]["version"], __version__)


if __name__ == "__main__":
    unittest.main()
