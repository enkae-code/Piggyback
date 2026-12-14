import json
import unittest
from pathlib import Path

from piggyback.plugs_panel import kit_plug_states


class KitPlugStateTests(unittest.TestCase):
    def test_last_attempt_overrides_kit_time_for_impeccable(self):
        fixture = Path(__file__).parent / "fixtures" / "plugs-panel"
        stages = json.loads((fixture / "kit.json").read_text())["stages"]
        check = (fixture / "CHECK.md").read_text()
        self.assertEqual(
            kit_plug_states(stages, check),
            {
                "craft-anything-cli": ("done, findings", "2"),
                "rea": ("skipped", "unverified: pin"),
                "impeccable": ("done, no findings", ""),
            },
        )

    def test_missing_and_failed_states_are_distinguished(self):
        fixture = Path(__file__).parent / "fixtures" / "plugs-panel"
        stages = {"craft": {"state": "failed", "reason": "timeout"}}
        check = (fixture / "CHECK-failed.md").read_text()
        states = kit_plug_states(stages, check)
        self.assertEqual(states["craft-anything-cli"], ("failed", "timeout"))
        self.assertEqual(states["rea"], ("not installed when the kit was made", ""))
        self.assertEqual(states["impeccable"], ("failed", "<script>alert(1)</script>"))

    def test_rea_done_uses_kit_time_version(self):
        self.assertEqual(
            kit_plug_states(
                {"rea": {"state": "done", "version": "6.10.1"}},
                "Not run.",
            )["rea"],
            ("done", "6.10.1"),
        )

    def test_failed_last_attempt_is_preserved_as_untrusted_detail(self):
        self.assertEqual(
            kit_plug_states(
                {"impeccable": {"state": "done", "version": "4.11.1"}},
                "## Attempt 1\n## Impeccable detect\n"
                "Impeccable: failed: <script>alert(1)</script>\n",
            )["impeccable"],
            ("failed", "<script>alert(1)</script>"),
        )


if __name__ == "__main__":
    unittest.main()
