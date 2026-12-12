import hashlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from piggyback import kit, measure, motion, tools
from tests.test_kit import fake_write_measure


class ReconCaptureTests(unittest.TestCase):
    def test_recon_matching_explanation_only_when_measured(self):
        explanation = (
            "Values are matched by call and option names (GSAP-style `to`, `from`, `fromTo` and "
            "`timeline` calls, `ScrollTrigger.create`, Motion-style `animate` and `useScroll`, "
            "Lenis options, and CSS `transition` and `animation` values set from script), "
            "not by proving "
            "which library made a call. A library's own code can add a few values whose target is "
            "unknown. Bare numbers for duration, delay, stagger and scrub are read as seconds, "
            "as GSAP and Motion use them; each row states its unit."
        )
        measured = motion.recon_section({"values": [], "unvalidated": 0, "unmeasured_scripts": 0})
        unmeasured = motion.recon_section(None)
        self.assertIn(explanation, measured)
        self.assertNotIn(explanation, unmeasured)

    def test_persisted_target_goes_through_page_text(self):
        observation = {"version": "1", "recon": {"values": [{"target": ".page-selector"}]}}
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                tools, "page_text", side_effect=lambda value: "SANITIZED"
            ) as writer:
                tools.publish_rea(tmp, observation)
            writer.assert_called_once_with(".page-selector")
            saved = json.loads(Path(tmp, "rea-observation.json").read_text())
        self.assertEqual(saved["recon"]["values"][0]["target"], "SANITIZED")
        self.assertNotEqual(saved["recon"]["values"][0]["target"], ".page-selector")

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_observed_sources_to_kit_without_a_browser(self):
        source = 'gsap.to(".box", {duration: 1.375, ease: "PRIVATE_CANARY"});'
        ran = [{"name": "tick", "ranges": [{"count": 1}]}]
        scripts = [{"script_id": i, "functions": ran if i else []} for i in range(4)]
        sources = [
            {"script_id": 0, "source": {"text": 'gsap.to(".box", {duration: 42});'}},
            {"script_id": 1, "source": {"text": source}},
            {"script_id": 2, "source": {"text": source, "truncated": True}},
        ]
        raw = json.dumps(
            {
                "normalized_result": {
                    "coverage": {"scripts": scripts},
                    "sources": sources,
                    "requests": [],
                }
            }
        )
        url = "http://127.0.0.1/"
        ctx = mock.Mock()
        page = ctx.new_page.return_value
        page.url = url
        page.goto.return_value.status = 200
        page.evaluate.return_value = 0
        cdp = ctx.new_cdp_session.return_value
        cdp.send.side_effect = [
            {"frameTree": {"frame": {"id": "f"}}},
            {"executionContextId": 7},
            {"result": {"value": [True]}},
        ]

        def capture(url, folder, **kwargs):
            result = fake_write_measure(url, folder)
            req = {"rea": "test", "viewport": [400, 400], "url": url}
            observation = measure._rea_observe(ctx, req, None, {}, time.monotonic() + 60)
            fp = json.loads(result[0].read_text())
            fp["rea"] = tools.publish_rea(folder, observation)
            result[0].write_text(json.dumps(fp))
            return result

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(tools, "devtools_endpoint", return_value=("endpoint", "path")),
            mock.patch.object(tools, "verify_browser"),
            mock.patch.object(tools, "rea_version", return_value="1.2.3"),
            mock.patch.object(tools, "rea_target", return_value="target"),
            mock.patch.object(tools, "rea_observe", return_value=raw),
            mock.patch.object(kit, "write_measure", capture),
            mock.patch.object(tools, "find", return_value=None),
        ):
            folder = Path(tmp) / "kit"
            kit.make(url, folder, "motion", allow_loopback=True)
            md = (folder / "MOTION.md").read_text().split("## Script motion values (recon)\n")[1]
            self.assertIn("```page-data\n.box", md)
            self.assertIn("duration: 1.375 s", md)
            self.assertIn(hashlib.sha256(source.encode()).hexdigest(), md)
            start = source.index("1.375")
            self.assertRegex(md, rf"capture [0-9a-f]{{32}}.*span \[{start}, {start + 5}\)")
            self.assertIn("Values that couldn't be validated: 1.", md)
            self.assertIn("2 scripts not measured", md)
            self.assertNotIn("42 s", md)
            self.assertNotIn("42.0 s", md)
            self.assertNotIn(hashlib.sha256(sources[0]["source"]["text"].encode()).hexdigest(), md)
            self.assertNotIn(
                b"PRIVATE_CANARY",
                b"".join(p.read_bytes() for p in folder.rglob("*") if p.is_file()),
            )
            self.assertEqual(
                cdp.send.call_args_list[-1].args[1]["arguments"], [{"value": [".box"]}]
            )

    def test_deserialized_values_are_not_free_text(self):
        row = dict(
            capture_id="0" * 32,
            target=".box",
            property="duration",
            value=2,
            unit="s",
            source_sha256="a" * 64,
            span=[10, 11],
        )
        rows = [{**row, key: "https://private.invalid/"} for key in row]
        result = motion.recon_section({"values": rows, "unvalidated": 0, "unmeasured_scripts": 0})
        self.assertNotIn("private", result)
        self.assertIn(f"Values that couldn't be validated: {len(rows)}.", result)
