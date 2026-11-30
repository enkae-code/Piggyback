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

        clean_install = (ROOT / "scripts/clean_install.py").read_text(encoding="utf-8")
        cli_version = re.search(r"skills@(\d+\.\d+\.\d+)", clean_install).group(1)

        def drift(text):
            """Check each documented install command at its own target boundary."""
            bad = []
            for line in text.splitlines():
                for command in re.findall(r"\bskills(?:@[^\s]+)?\s+add\b[^\n]*", line):
                    if not re.search(rf"\bskills@{re.escape(cli_version)}\s+add\b", line):
                        bad.append("skills CLI unpinned or wrong")
                    if not re.search(rf"enkae-code/piggyback@v{re.escape(__version__)}\b", command):
                        bad.append("Piggyback skill tag unpinned or wrong")
                for target, pin in pins.items():
                    for command in re.findall(
                        rf"\bnpm install\b[^\n]*\b{re.escape(target)}(?:@[^\s\"'`)]+)?", line
                    ):
                        if not re.search(rf"\b{re.escape(target)}@{re.escape(pin)}\b", command):
                            bad.append(f"{target} install unpinned or wrong")
                invocations = re.split(r"\buvx\b", line)[1:]
                invocations = [
                    part for part in invocations if part.lstrip().startswith(("--", "piggyback"))
                ]
                for invocation in invocations:
                    if not re.search(
                        rf"piggyback-design\[measure\]=={re.escape(__version__)}\b", invocation
                    ):
                        bad.append("uvx invocation unpinned or wrong")
            for spec in re.findall(r"piggyback-design\[[^\]]+\](?:==[^\s\"'`)]+)?", text):
                if spec.rstrip(".,;:").partition("==")[2] != __version__:
                    bad.append(spec)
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
            f"npx skills@1.9.0 add enkae-code/piggyback@v{__version__} --skill piggyback",
        ):
            with self.subTest(accepts=text):
                self.assertEqual(drift(text), [])
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        skill = (ROOT / "skills/piggyback/SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(drift(readme), [])
        self.assertEqual(drift(skill), [])
        for mutated in (
            readme.replace("@v0.2.1 --skill piggyback", " --skill piggyback", 1),
            readme.replace(
                "npm install --global --ignore-scripts impeccable@4.11.1",
                "npm install --global --ignore-scripts impeccable",
                1,
            ),
            skill.replace(
                f'uvx --from "piggyback-design[measure]=={__version__}" piggyback doctor',
                f'uvx --from "piggyback-design[measure]=={__version__}" piggyback doctor '
                "uvx piggyback-design[measure] piggyback",
                1,
            ),
        ):
            with self.subTest(mutation=mutated[:80]):
                self.assertNotEqual(drift(mutated), [])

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
