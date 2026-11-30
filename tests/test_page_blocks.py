import re
import unittest
from pathlib import Path

from piggyback import fingerprint as fp
from piggyback import kit


class PageBlocks(unittest.TestCase):
    def test_clean_before_choosing_fence_and_keep_trusted_row_breaks_only(self):
        block = fp.page_data(["one\n`````\u202eXtail", "\u2069two"], 11)
        self.assertEqual(block, "``````page-data\none ````` X\ntwo\n``````")

    def test_check_quotes_build_host_motion_differences_and_detector_fields(self):
        finding = kit._finding(
            dict(name="NameMark", severity="SeverityMark", file="FileMark", snippet="QuoteMark"),
            Path.cwd(),
        )
        ref = {"motion": [{"kind": "KindMark", "props": ["PropMark"], "count": 1}]}
        current = dict(n=1, impeccable="ran", warnings=[finding], **kit.compare(ref, {}, set()))
        text = kit._check_text("digest", [], current, "", "HostMark")
        blocks = re.compile(r"^(`{3,})page-data\n(.*?)^\1$", re.M | re.S)
        inside = "\n".join(content for _, content in blocks.findall(text))
        outside = blocks.sub("", text)
        for marker in (
            "HostMark",
            "KindMark",
            "PropMark",
            "NameMark",
            "SeverityMark",
            "FileMark",
            "QuoteMark",
        ):
            self.assertIn(marker, inside)
            self.assertNotIn(marker, outside)

    def test_reach_and_absence_pins_quote_their_values_inside_page_data(self):
        """Round 6 (S2-R6-05): both motion pin kinds, each with a value only it carries."""

        def motion(kind, prop, count):
            return {"kind": kind, "props": [prop], "count": count}

        ref = {
            "motion": [motion("ReachKind", "ReachProp", 2), motion("AbsentKind", "AbsentProp", 1)]
        }
        build = {"motion": [motion("ReachKind", "ReachProp", 7)]}
        current = dict(n=1, impeccable="ran", warnings=[], **kit.compare(ref, build, set()))
        text = kit._check_text("digest", [], current, "", "H")
        self.assertIn("motion count differs", text)  # the reach pin rendered
        self.assertIn("motion signature in whole document", text)  # and the absence pin
        blocks = re.compile(r"^(`{3,})page-data\n(.*?)^\1$", re.M | re.S)
        inside = "\n".join(content for _, content in blocks.findall(text))
        outside = blocks.sub("", text)
        for marker in ("ReachKind", "ReachProp", "AbsentKind", "AbsentProp"):
            with self.subTest(marker=marker):
                self.assertIn(marker, inside)
                self.assertNotIn(marker, outside)
