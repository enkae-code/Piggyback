import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from piggyback import fingerprint, measure


class PageJsonTests(unittest.TestCase):
    def test_reduced_motion_groups_drop_malformed_and_normalize_values(self):
        projected = fingerprint.page_fields(
            [
                {
                    "kind": "animation",
                    "name": 3,
                    "duration": float("inf"),
                    "iterations": "infinite",
                    "count": 2,
                    "target": "div.good",
                },
                {"kind": "bad", "name": "valid", "count": 1, "target": "p"},
                {"kind": "transition", "count": "bad", "target": "p"},
            ],
            fingerprint.CAPTURE_FIELDS["reduced_motion"]["groups"],
        )
        self.assertEqual(
            projected,
            [
                {
                    "kind": "animation",
                    "name": None,
                    "duration": None,
                    "iterations": "infinite",
                    "count": 2,
                    "target": "div.good",
                }
            ],
        )

    def test_shared_text(self):
        self.assertEqual(fingerprint.page_text("a\x00\u202e\u2069\nb`c", 4), "a b`")
        self.assertEqual(len(fingerprint.page_text("x" * 1000)), 60)

    def test_fingerprint_projects_browser_objects(self):
        page = Mock()
        page.evaluate.side_effect = [
            {
                "canary": "unexpected",
                "type": {"families": [{"value": "Some\u202eFont, 正常体", "canary": 0}]},
                "anchors": {"heading": {"text": "a" * 300, "box": {"x": 1, "canary": 1}}},
                "motion": [{"props": ["--page\x00prop"]}],
            },
            {"still_running": 0, "groups": []},
        ]
        result = measure._capture_motion(page, None)
        self.assertNotIn("canary", json.dumps(result))
        self.assertEqual(result["type"]["families"], [{"value": None}])
        self.assertEqual(result["anchors"]["heading"]["text"], "a" * 80)
        self.assertEqual(result["motion"][0]["props"][0], "--page prop")

    def test_wrong_shapes_refuse_the_capture(self):
        for data, count in [
            ([], 1),
            ({"motion": {}}, 1),
            ({"anchors": {"body": []}}, 1),
            ({"spacing": {"gaps": [{"value": True}]}}, 1),
            ({"rounded_boxes": float("nan")}, 1),
            ({"motion": []}, {}),
        ]:
            with self.subTest(data=data), self.assertRaises(measure.MeasureError):
                page = Mock()
                page.evaluate.side_effect = [data, count]
                measure._capture_motion(page, None)

    def test_typed_leaves_and_font_grammar(self):
        def capture(color, size, kind, family):
            page = Mock()
            page.evaluate.side_effect = [
                {
                    "anchors": {
                        "heading": {"color": color, "font_size": size, "font_family": family}
                    },
                    "motion": [{"kind": kind}],
                },
                {"still_running": 1, "groups": []},
            ]
            return measure._capture_motion(page, None)

        good = capture("rgba(20, 40, 60, 0.4)", "38.5px", "waapi", '"新 字体", Arial')
        self.assertEqual(
            good["anchors"]["heading"],
            {
                "color": "rgba(20, 40, 60, 0.4)",
                "font_size": "38.5px",
                "font_family": "新 字体, Arial",
            },
        )
        self.assertEqual(good["motion"][0]["kind"], "waapi")
        bad = capture("rgb(1..2, 3)", "DELETE-canary", "DELETE-canary", "Bad:Font")
        self.assertEqual(list(bad["anchors"]["heading"].values()), [None] * 3)
        self.assertIsNone(bad["motion"][0]["kind"])
        self.assertIsNone(fingerprint.primary_font(None))
        self.assertEqual(fingerprint.font_names("A" * 65 + "," + "界" * 64), [])
        self.assertEqual(fingerprint.font_names("界" * 64 + "," + "A" * 65), ["界" * 64])
        self.assertEqual(fingerprint.font_names("A," * 10), ["A"] * 8)
        self.assertEqual(fingerprint.font_names("Bad\tName, Bad:Name, Bad\u2066Name"), [])

    def test_starter_fingerprints_keep_measured_fields(self):
        starters = list(Path(fingerprint.__file__).with_name("starters").glob("*/fingerprint.json"))
        self.assertTrue(starters)
        for path in starters:
            source = json.loads(path.read_bytes())
            with self.subTest(starter=path.parent.name):
                result = fingerprint.page_fields(source, fingerprint.CAPTURE_FIELDS)
                for key in ("viewport", "palette", "spacing", "radius", "shadow", "motion"):
                    self.assertEqual(result[key], source[key])
                for key, rows in source["type"].items():
                    if key == "families":
                        self.assertTrue(all(row["value"] for row in result["type"][key]))
                    else:
                        self.assertEqual(result["type"][key], rows)

    def test_font_tokens_exclude_non_letter_non_digit_numbers(self):
        self.assertEqual(fingerprint.font_names("½, 字体٢, A-B_C.D"), [])
        self.assertEqual(fingerprint.font_names("字体٢, ½, A-B_C.D"), ["字体٢", "A-B_C.D"])

    def test_capture_receipt_and_blocked_requests(self):
        from unittest.mock import patch

        from tests.test_measure import URL, FakeProxy, run_capture

        def shot(page, path):
            page.url = URL + "a\u202eb" + "z" * 2100
            Path(path).touch()

        with tempfile.TemporaryDirectory() as tmp, patch.object(FakeProxy, "blocked", ["a\u202eb"]):
            result = run_capture(Path(tmp) / "shot.png", shot)
        self.assertEqual(result["capture"]["final_url"], (URL + "a b" + "z" * 2100)[:2048])
        self.assertEqual(result["blocked_requests"], ["a b"])

    def test_evidence_projects_js_and_keeps_cdp_indices(self):
        page = Mock()
        page.evaluate.return_value = {"title": "CDP\x00title", "text": "visible", "canary": 1}
        session = page.context.new_cdp_session.return_value
        session.send.side_effect = [
            {
                "documents": [{"nodes": {"nodeType": [1], "nodeName": [0], "backendNodeId": [10]}}],
                "strings": ["P", "alt\u2069text"],
            },
            {"object": {"objectId": "p"}},
            {"result": {"value": {"canary": 1}}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "evidence.json"
            measure._save_evidence(page, path)
            result = json.loads(path.read_bytes())
        self.assertNotIn("canary", json.dumps(result))
        self.assertEqual(result["strings"], ["P", "alt text"])
        self.assertEqual(result["page"]["title"], "CDP title")
