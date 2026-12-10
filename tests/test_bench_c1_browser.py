"""Browser tests for the C1 evidence hook. Skipped without Playwright; Hermes runs them."""

import contextlib
import html
import http.server
import importlib.util
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

if importlib.util.find_spec("playwright") is None:
    raise unittest.SkipTest("playwright not installed; run with the measure extra")

from bench.c1.snapshot import Snapshot  # noqa: E402
from bench.c1.targets import lock_targets  # noqa: E402
from piggyback import kit  # noqa: E402
from piggyback.measure import measure  # noqa: E402

PAGE = b"""<!doctype html><html><head><title>C1 fixture</title></head><body>
<h1 style="font-size:48px;margin:0">Fixture heading</h1>
<p>This paragraph has more than forty characters of plain body text for the snapshot.</p>
<button style="background:#0a5;padding:12px">Go now</button>
</body></html>"""


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if urlsplit(self.path).path == "/anchor-identity":
            query = parse_qs(urlsplit(self.path).query)
            text = html.escape(query.get("text", [""])[0])
            font = html.escape(query.get("font", ["48"])[0])
            duplicate = f"<h1>{text}</h1>" if query.get("duplicate") == ["1"] else ""
            body = (
                f'<!doctype html><body><h1 style="font-size:{font}px">{text}</h1>{duplicate}</body>'
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        if self.path == "/source-elements":
            self.wfile.write(
                (Path(__file__).parent / "fixtures" / "c1" / "source-element-nav.html").read_bytes()
            )
            return
        if self.path == "/cta-surrogate-cut":
            self.wfile.write(
                ("<!doctype html><body><button>" + "a" * 79 + "😀</button></body>").encode()
            )
            return
        if urlsplit(self.path).path == "/cta-code-points":
            label = parse_qs(urlsplit(self.path).query).get("text", [""])[0]
            self.wfile.write(f"<!doctype html><body><button>{label}</button></body>".encode())
            return
        selection_pages = {
            "/body-padded": '<div role=" dialog "><p>{lead}</p></div><p>{next}</p>',
            "/body-newline": '<div role="dialog&#10;"><p>{lead}</p></div><p>{next}</p>',
            "/body-cookie-past-cap": '<div class="{cookie_past}"><p>{lead}</p></div><p>{next}</p>',
            "/body-dialog-control": '<div role="dialog"><p>{lead}</p></div><p>{next}</p>',
            "/body-cookie-control": (
                '<div class="{cookie_control}"><p>{lead}</p></div><p>{next}</p>'
            ),
            "/nav-padded-control": (
                '<div role=" navigation "><a href="#">Home</a></div><nav><a href="#">Real</a></nav>'
            ),
            "/cta-input-uppercase": '<input type="BUTTON" value="Go now">',
            "/cta-role-control": '<a role=" button " href="#">Start</a><button>Go now</button>',
            "/control-padded": (
                '<div role=" button " class="card" style="width:200px;height:120px">first</div>'
                '<div class="card" style="width:200px;height:120px">second</div>'
                '<div class="card" style="width:200px;height:120px">third</div>'
            ),
            "/control-exact": (
                '<div role="button" class="card" style="width:200px;height:120px">first</div>'
                '<div class="card" style="width:200px;height:120px">second</div>'
                '<div class="card" style="width:200px;height:120px">third</div>'
            ),
        }
        if self.path in selection_pages:
            lead = "This lead paragraph has more than forty characters of body copy."
            next_text = "This second paragraph also has more than forty characters of copy."
            body = selection_pages[self.path].format(
                lead=lead,
                next=next_text,
                cookie_past="a" * 4000 + " cookie",
                cookie_control="cookie " + "a" * 4000,
            )
            self.wfile.write(f"<!doctype html><html><body>{body}</body></html>".encode("utf-8"))
            return
        if self.path in ("/classes", "/classes-control", "/classes-blank"):
            classes = (
                ("card grid", "card  grid", "card\tgrid")
                if self.path == "/classes"
                else (" ",) * 3
                if self.path == "/classes-blank"
                else ("card grid",) * 3
            )
            cards = "".join(
                f'<div class="{cls}" style="width:300px;height:120px">card {i}</div>'
                for i, cls in enumerate(classes)
            )
            self.wfile.write(f"<!doctype html><body>{cards}</body>".encode())
            return
        if self.path in ("/heading-nel", "/heading-pua", "/cards-nel", "/cards-pua"):
            # Text made only of a character page_text removes and JavaScript's trim keeps.
            char = "\u0085" if self.path.endswith("nel") else "\ue000"
            lead = "This paragraph has more than forty characters of plain body text."
            card = (
                '<div class="card" style="display:inline-block;width:200px;height:100px">{}</div>'
            )
            body = (
                f'<h1 style="font-size:64px;margin:0">{char}</h1>'
                f'<h2 style="font-size:32px;margin:0">Second heading</h2><p>{lead}</p>'
                if self.path.startswith("/heading")
                else f"<h1>Cards</h1><p>{lead}</p><section>{card.format(char) * 3}</section>"
            )
            self.wfile.write(f"<!doctype html><meta charset=utf-8><body>{body}</body>".encode())
            return
        if self.path in ("/nel", "/nel-control"):
            own_text = "\u0085" * 40 if self.path == "/nel" else "y" * 40
            self.wfile.write(
                (
                    # U+0085 is two bytes in UTF-8; undeclared, Chrome reads them as windows-1252
                    "<!doctype html><meta charset=utf-8><body><div>"
                    + own_text
                    + "</div><div>"
                    + "x" * 45
                    + "</div></body>"
                ).encode("utf-8")
            )
            return
        page = (
            b"<!doctype html><body><p style='white-space:pre'>a"
            + b" " * 38
            + b"b</p><p>"
            + b"x" * 45
            + b"</p></body>"
            if self.path == "/whitespace"
            else (
                b"<!doctype html><body><h1>T</h1><div>"
                + b"a" * 19
                + b" <b>x</b>"
                + b"b" * 20
                + b"</div><div>"
                + b"c" * 45
                + b"</div></body>"
                if self.path == "/fallback-split"
                else (
                    b"<!doctype html><body><h1>T</h1><div>"
                    + b"a" * 19
                    + b" "
                    + b"b" * 20
                    + b"</div><div>"
                    + b"c" * 45
                    + b"</div></body>"
                    if self.path == "/fallback-control"
                    else PAGE
                )
            )
        )
        self.wfile.write(page)


class EvidenceHook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_evidence_written_and_fingerprint_unchanged_when_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            evidence = Path(tmp) / "evidence.json"
            with_ev = measure(self.url, allow_loopback=True, evidence=evidence)
            without = measure(self.url, allow_loopback=True)
            self.assertEqual(
                {k: v for k, v in with_ev.items() if k not in ("captured_at", "capture")},
                {k: v for k, v in without.items() if k not in ("captured_at", "capture")},
            )
            data = json.loads(evidence.read_text(encoding="utf-8"))
            self.assertEqual(data["page"]["title"], "C1 fixture")
            snap = Snapshot(data)
            heading = next(e for e in snap.elements() if e.tag == "h1")
            self.assertEqual(heading.style["font-size"], "48px")
            self.assertEqual(snap.inner_text(heading.idx), "Fixture heading")

    def test_whitespace_preserving_paragraph_keeps_browser_length_for_oracle(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "evidence.json"
            measured = measure(self.url + "whitespace", allow_loopback=True, evidence=path)
            data = json.loads(path.read_text(encoding="utf-8"))
            nodes = data["documents"][0]["nodes"]
            paragraphs = [
                str(nodes["backendNodeId"][i])
                for i, n in enumerate(nodes["nodeName"])
                if data["strings"][n] == "P"
            ]
            self.assertEqual(data["inner_text"][paragraphs[0]], "a b")
            self.assertEqual(data["inner_text_length"][paragraphs[0]], 40)
            oracle = lock_targets(data)["body"]
            self.assertEqual(
                oracle["dom_index"],
                next(i for i, n in enumerate(nodes["nodeName"]) if data["strings"][n] == "P"),
            )
            # measure.js picked the same paragraph.
            body = measured["anchors"]["body"]
            self.assertEqual(oracle["box"], [body["box"][k] for k in ("x", "y", "width", "height")])

    def test_fallback_own_text_length_matches_browser_across_text_nodes(self):
        for route in ("fallback-split", "fallback-control"):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "evidence.json"
                measured = measure(self.url + route, allow_loopback=True, evidence=path)
                data = json.loads(path.read_text(encoding="utf-8"))
                nodes = data["documents"][0]["nodes"]
                div_idx = next(
                    i for i, n in enumerate(nodes["nodeName"]) if data["strings"][n] == "DIV"
                )
                backend = str(nodes["backendNodeId"][div_idx])
                oracle = lock_targets(data)["body"]
                self.assertEqual(oracle["dom_index"], div_idx)
                if route == "fallback-split":
                    self.assertEqual(data["own_text_length"][backend], 40)
                # measure.js picked the same div.
                body = measured["anchors"]["body"]
                self.assertEqual(
                    oracle["box"], [body["box"][k] for k in ("x", "y", "width", "height")]
                )

    def test_nel_own_text_fallback_matches_browser_and_control(self):
        for route in ("nel", "nel-control"):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "evidence.json"
                measured = measure(self.url + route, allow_loopback=True, evidence=path)
                data = json.loads(path.read_text(encoding="utf-8"))
                nodes = data["documents"][0]["nodes"]
                div_idx = next(
                    i for i, n in enumerate(nodes["nodeName"]) if data["strings"][n] == "DIV"
                )
                backend = str(nodes["backendNodeId"][div_idx])
                oracle = lock_targets(data)["body"]
                self.assertEqual(oracle["dom_index"], div_idx)
                self.assertEqual(data["own_text_length"][backend], 40)
                # measure.js picked the same div. Its text is blank once sanitized; its box isn't.
                body = measured["anchors"]["body"]
                self.assertEqual(
                    oracle["box"], [body["box"][k] for k in ("x", "y", "width", "height")]
                )

    def test_text_only_the_serializer_blanks_still_counts_for_heading_and_cards(self):
        for route in ("heading-nel", "heading-pua", "cards-nel", "cards-pua"):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "evidence.json"
                measured = measure(self.url + route, allow_loopback=True, evidence=path)
                slot = route.split("-")[0].rstrip("s")  # heading or card
                oracle = lock_targets(json.loads(path.read_text(encoding="utf-8")))[slot]
                anchor = measured["anchors"][slot]
                self.assertNotIn("absent", oracle)
                self.assertEqual(
                    oracle["box"], [anchor["box"][k] for k in ("x", "y", "width", "height")]
                )
                if slot == "heading":
                    self.assertEqual((oracle["tag"], anchor["tag"]), ("h1", "h1"))
                else:
                    self.assertEqual((oracle["count"], anchor["count"]), (3, 3))

    def test_raw_class_card_group_matches_fingerprint_measure(self):
        for route, absent in (
            ("classes", True),
            ("classes-control", False),
            ("classes-blank", False),
        ):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "evidence.json"
                measured = measure(self.url + route, allow_loopback=True, evidence=path)
                data = json.loads(path.read_text(encoding="utf-8"))
                oracle = lock_targets(data)["card"]
                card = measured["anchors"]["card"]  # measure.js: null when no card group
                self.assertEqual("absent" in oracle, absent)
                self.assertEqual(card is None, absent)
                if not absent:
                    self.assertEqual(
                        (oracle["count"], oracle["tag"], oracle["text"], oracle["box"]),
                        (
                            card["count"],
                            card["tag"],
                            card["text"],
                            [card["box"][k] for k in ("x", "y", "width", "height")],
                        ),
                    )

    def test_raw_selection_attributes_match_measure_js_targets(self):
        cases = {
            "body-padded": "body",
            "body-newline": "body",
            "body-cookie-past-cap": "body",
            "body-dialog-control": "body",
            "body-cookie-control": "body",
            "nav-padded-control": "nav",
            "cta-input-uppercase": "cta",
            "cta-role-control": "cta",
            "control-padded": "card",
            "control-exact": "card",
        }
        for route, slot in cases.items():
            with self.subTest(route=route), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "evidence.json"
                measured = measure(self.url + route, allow_loopback=True, evidence=path)
                data = json.loads(path.read_text(encoding="utf-8"))
                oracle = lock_targets(data)[slot]
                anchor = measured["anchors"][slot]
                if anchor is None:
                    self.assertEqual(oracle, {"absent": True})
                else:
                    self.assertNotEqual(oracle, {"absent": True})
                    self.assertEqual(
                        oracle["box"],
                        [anchor["box"][key] for key in ("x", "y", "width", "height")],
                    )

    def test_source_style_is_skipped_by_live_capture_and_saved_evidence_oracle(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "evidence.json"
            measured = measure(self.url + "source-elements", allow_loopback=True, evidence=path)
            data = json.loads(path.read_text(encoding="utf-8"))
            oracle = lock_targets(data)["nav"]
            anchor = measured["anchors"]["nav"]
            self.assertEqual((oracle["tag"], anchor["tag"]), ("nav", "nav"))
            self.assertEqual(
                oracle["box"], [anchor["box"][key] for key in ("x", "y", "width", "height")]
            )

    def test_cta_text_cut_does_not_leave_half_surrogate(self):
        measured = measure(self.url + "cta-surrogate-cut", allow_loopback=True)
        self.assertEqual(measured["anchors"]["cta"]["text"], "a" * 79 + "😀")

    def test_cta_text_keeps_eightieth_code_point_in_anchor_identity(self):
        labels = ("a" * 79 + "😀", "a" * 79, "a" * 79 + "😁", "a" * 79 + "😀" + "x")
        digests = []
        texts = []
        for label in labels:
            measured = measure(
                self.url + "cta-code-points?text=" + quote(label), allow_loopback=True
            )
            anchor = measured["anchors"]["cta"]
            texts.append(anchor["text"])
            digests.append(anchor["text_digest"])
        self.assertEqual(texts[0], labels[0])
        self.assertNotEqual(digests[0], digests[1])
        self.assertNotEqual(digests[0], digests[2])
        self.assertEqual(digests[0], digests[3])

    def test_cta_identity_normalizes_hidden_characters_before_the_cut(self):
        visible = "a" * 40 + " " + "b" * 40 + "tail"
        hidden = visible.replace(" ", " \u200b", 1)
        anchors = [
            measure(self.url + "cta-code-points?text=" + quote(label), allow_loopback=True)[
                "anchors"
            ]["cta"]
            for label in (visible, hidden)
        ]
        self.assertEqual(anchors[0]["text_digest"], anchors[1]["text_digest"])

    def test_cta_identity_distinguishes_the_eightieth_visible_character(self):
        first = "a" * 39 + " " + "b" * 39 + "X" + "tail"
        second = first.replace(" ", " \u200b", 1).replace("X", "Y", 1)
        anchors = [
            measure(self.url + "cta-code-points?text=" + quote(label), allow_loopback=True)[
                "anchors"
            ]["cta"]
            for label in (first.replace(" ", " \u200b", 1), second)
        ]
        self.assertNotEqual(anchors[0]["text_digest"], anchors[1]["text_digest"])

    def test_real_capture_keeps_heading_fixable_after_hidden_only_edit(self):
        label = "a" * 40 + " " + "b" * 40 + "tail"
        captures = [
            measure(
                self.url + "anchor-identity?text=" + quote(text) + "&font=" + font,
                allow_loopback=True,
            )
            for text, font in (
                (label, "48"),
                (label, "36"),
                (label.replace(" ", " \u200b", 1), "48"),
            )
        ]
        first = kit.compare(captures[0], captures[1], set())
        self.assertIn("heading_type", first["open"])
        result = kit.compare(
            captures[0], captures[2], set(first["open"]), kit._anchor_digests(captures[1])
        )
        self.assertIn("heading_type", result["fixed"])
        self.assertNotIn("heading_type", result["uncomparable"])

    def test_real_capture_makes_eightieth_visible_character_change_uncomparable(self):
        first_label = "a" * 39 + " " + "b" * 39 + "X" + "tail"
        changed_label = first_label.replace(" ", " \u200b", 1).replace("X", "Y", 1)
        captures = [
            measure(
                self.url + "anchor-identity?text=" + quote(text) + "&font=" + font,
                allow_loopback=True,
            )
            for text, font in ((first_label, "48"), (first_label, "36"), (changed_label, "48"))
        ]
        first = kit.compare(captures[0], captures[1], set())
        self.assertIn("heading_type", first["open"])
        result = kit.compare(
            captures[0], captures[2], set(first["open"]), kit._anchor_digests(captures[1])
        )
        self.assertNotIn("heading_type", result["fixed"])
        self.assertIn("heading_type", result["uncomparable"])

    def test_real_capture_keeps_duplicate_normalized_heading_uncomparable(self):
        label = "a" * 40 + " " + "b" * 40 + "tail"
        captures = [
            measure(
                self.url + "anchor-identity?text=" + quote(text) + "&font=" + font + suffix,
                allow_loopback=True,
            )
            for text, font, suffix in (
                (label, "48", ""),
                (label, "36", ""),
                (label.replace(" ", " \u200b", 1), "48", "&duplicate=1"),
            )
        ]
        first = kit.compare(captures[0], captures[1], set())
        self.assertIn("heading_type", first["open"])
        self.assertTrue(captures[2]["anchors"]["heading"].get("repeated"))
        result = kit.compare(
            captures[0], captures[2], set(first["open"]), kit._anchor_digests(captures[1])
        )
        self.assertNotIn("heading_type", result["fixed"])
        self.assertIn("heading_type", result["uncomparable"])


if __name__ == "__main__":
    with contextlib.suppress(SystemExit):
        unittest.main()
