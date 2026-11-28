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
