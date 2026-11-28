import re
import tomllib
import unittest
from pathlib import Path

from piggyback import __version__

ROOT = Path(__file__).resolve().parents[1]


class VersionPinTests(unittest.TestCase):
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
