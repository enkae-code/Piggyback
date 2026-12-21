"""Local screen server: real ephemeral server and HTTP client. Only `measure` is stubbed."""

import contextlib
import copy
import http.client
import io
import json
import os
import re
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit
from urllib.request import url2pathname

from piggyback import brief as brief_mod
from piggyback import defaults as defaults_mod
from piggyback import fingerprint as fp
from piggyback import gap as gap_mod
from piggyback import server
from piggyback.measure import MeasureError
from tests.offline import offline_dns

FIXTURES = Path(__file__).parent / "fixtures" / "fingerprints"
PNG = b"\x89PNG\r\n\x1a\n" + b"stub"


def fake_measure(url, *, allow_loopback=False, screenshot=None, **_):
    data = fp.load(FIXTURES / ("build.json" if allow_loopback else "ref.json"))
    Path(str(screenshot)).write_bytes(PNG)
    return {**data, "url": url, "screenshot": str(screenshot)}


@offline_dns
class ScreenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.screen = server.Screen(0, self.tmp.name, self.tmp.name)
        threading.Thread(target=self.screen.serve_forever, daemon=True).start()
        self.addCleanup(self.close)
        self.measure = mock.patch("piggyback.server.measure", side_effect=fake_measure).start()
        self.addCleanup(mock.patch.stopall)

    def close(self):
        self.screen.shutdown()
        self.screen.server_close()
        self.tmp.cleanup()

    def call(
        self,
        method,
        path,
        body=None,
        *,
        raw=None,
        token=True,
        host=None,
        origin=None,
        ctype="application/json",
    ):
        conn = http.client.HTTPConnection("127.0.0.1", self.screen.port, timeout=30)
        headers = {"Host": host or f"127.0.0.1:{self.screen.port}"}
        if token:
            headers["X-Piggyback-Token"] = self.screen.token
        if origin:
            headers["Origin"] = origin
        payload = raw if raw is not None else (None if body is None else json.dumps(body))
        if payload is not None:
            headers["Content-Type"] = ctype
        conn.request(method, path, body=payload, headers=headers)
        res = conn.getresponse()
        data = res.read()
        conn.close()
        return res.status, dict(res.getheaders()), data

    def post_measure(self, body, **kwargs):
        status, _, data = self.call("POST", "/api/measure", body, **kwargs)
        return status, json.loads(data)

    def test_page_is_served_without_token_with_strict_headers(self):
        status, headers, data = self.call("GET", "/", token=False)
        self.assertEqual(status, 200)
        self.assertIn(b"<title>Piggyback</title>", data)
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertIn("object-src 'none'", headers["Content-Security-Policy"])

    def test_unknown_static_path_is_not_found(self):
        self.assertEqual(self.call("GET", "/../server.py", token=False)[0], 404)

    def test_api_without_token_is_refused(self):
        status, _, _ = self.call("POST", "/api/measure", {"references": []}, token=False)
        self.assertEqual(status, 403)

    def test_api_with_wrong_token_is_refused(self):
        self.screen.token = "right-token"
        conn = http.client.HTTPConnection("127.0.0.1", self.screen.port, timeout=10)
        conn.request(
            "POST",
            "/api/measure",
            body="{}",
            headers={
                "Host": f"127.0.0.1:{self.screen.port}",
                "X-Piggyback-Token": "wrong",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()

    def test_bad_host_is_refused_dns_rebinding(self):
        status, _, _ = self.call(
            "GET", "/", token=False, host="evil.example:" + str(self.screen.port)
        )
        self.assertEqual(status, 403)

    def test_localhost_host_is_accepted(self):
        host = f"localhost:{self.screen.port}"
        self.assertEqual(self.call("GET", "/", token=False, host=host)[0], 200)

    def test_cross_origin_is_refused(self):
        status, _, _ = self.call("GET", "/", token=False, origin="http://evil.example")
        self.assertEqual(status, 403)

    def test_same_origin_is_accepted(self):
        origin = f"http://127.0.0.1:{self.screen.port}"
        self.assertEqual(self.call("GET", "/", token=False, origin=origin)[0], 200)

    def test_body_must_be_json(self):
        status, _, _ = self.call("POST", "/api/measure", raw="{}", ctype="text/plain")
        self.assertEqual(status, 415)

    def test_oversized_body_is_refused(self):
        raw = "{" + " " * server.MAX_BODY + "}"
        self.assertEqual(self.call("POST", "/api/measure", raw=raw)[0], 413)

    def test_invalid_json_and_non_object_are_bad_requests(self):
        self.assertEqual(self.call("POST", "/api/measure", raw="{nope")[0], 400)
        self.assertEqual(self.call("POST", "/api/measure", raw="[1]")[0], 400)

    def test_reference_loopback_is_refused_before_any_work(self):
        status, data = self.post_measure({"references": ["http://127.0.0.1:9/"]})
        self.assertEqual(status, 400)
        self.assertIn("public", data["error"])
        self.measure.assert_not_called()

    def test_build_loopback_is_allowed_and_reference_is_not(self):
        status, data = self.post_measure(
            {"references": ["https://example.com"], "build": "http://localhost:3000"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["state"], "compare")
        flags = [call.kwargs["allow_loopback"] for call in self.measure.call_args_list]
        self.assertEqual(flags, [False, True])

    def test_public_build_gets_no_loopback_reach(self):
        self.assertEqual(self.post_measure({"build": "https://example.com/"})[0], 200)
        self.assertEqual(self.measure.call_args.kwargs["allow_loopback"], False)

    def test_private_build_is_refused_before_any_work(self):
        status, _ = self.post_measure(
            {"references": ["https://example.com"], "build": "http://10.0.0.1/"}
        )
        self.assertEqual(status, 400)
        self.measure.assert_not_called()

    def test_build_name_resolving_to_loopback_is_refused_with_a_screen_hint(self):
        # Only the policy's resolver is faked; the test client still resolves normally.
        with mock.patch("piggyback.netpolicy.socket") as fake:
            fake.getaddrinfo.return_value = [(2, 1, 6, "", ("127.0.0.1", 0))]
            status, data = self.post_measure({"build": "http://lvh.me:3000/"})
        self.assertEqual(status, 400)
        self.assertIn("localhost or 127.0.0.1", data["error"])
        self.measure.assert_not_called()

    def test_overlong_url_is_refused(self):
        url = "https://example.com/" + "a" * server.MAX_URL
        self.assertEqual(self.post_measure({"references": [url]})[0], 400)
        self.measure.assert_not_called()

    def test_null_origin_is_refused(self):
        self.assertEqual(self.call("GET", "/", token=False, origin="null")[0], 403)

    def test_unexpected_error_is_a_500_not_a_dropped_connection(self):
        self.measure.side_effect = KeyError("boom")
        status, data = self.post_measure({"references": ["https://example.com"]})
        self.assertEqual(status, 500)
        self.assertNotIn("boom", data["error"])
        self.assertTrue(self.screen.busy.acquire(blocking=False))
        self.screen.busy.release()

    def test_brief_refuses_to_write_through_a_symlink(self):
        self.post_measure({"references": ["https://example.com"]})
        target = Path(self.tmp.name, "elsewhere.txt")
        Path(self.tmp.name, "BRIEF.md").symlink_to(target)
        self.assertEqual(self.call("POST", "/api/brief", {})[0], 409)
        self.assertFalse(target.exists())

    def test_write_new_refuses_a_dangling_link_even_when_create_follows_it(self):
        # Windows O_EXCL follows a dangling link and creates its target; emulate that here.
        real_open = os.open

        def windows_open(path, flags, mode=0o777):
            if flags & os.O_EXCL and os.path.islink(path):
                return real_open(os.readlink(path), flags, mode)
            return real_open(path, flags, mode)

        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, "elsewhere.txt")
            link = Path(folder, "BRIEF.md")
            link.symlink_to(target)
            with mock.patch.object(server.os, "open", side_effect=windows_open):
                with self.assertRaises(FileExistsError):
                    server.write_new(link, "text")
            self.assertFalse(target.exists())

    def test_reference_only_is_a_brief_with_no_paths_in_the_payload(self):
        status, data = self.post_measure({"references": ["https://example.com"]})
        self.assertEqual(status, 200)
        self.assertEqual(data["state"], "brief")
        shot = data["references"][0]["shot"]
        self.assertRegex(shot, r"^[0-9a-f]{32}$")
        self.assertNotIn(self.tmp.name, json.dumps(data))

    def test_build_only_is_defaults(self):
        status, data = self.post_measure({"build": "http://localhost:3000"})
        self.assertEqual(status, 200)
        self.assertEqual(data["state"], "defaults")
        self.assertTrue(data["items"])

    def test_build_localhost_is_measured_as_loopback_ip(self):
        self.post_measure({"build": "http://localhost:3000/app?x=1"})
        self.assertEqual(self.measure.call_args.args[0], "http://127.0.0.1:3000/app?x=1")

    def test_no_slots_is_refused(self):
        self.assertEqual(self.post_measure({"references": []})[0], 400)

    def test_more_than_three_references_is_refused(self):
        self.assertEqual(self.post_measure({"references": ["https://a.example"] * 4})[0], 400)

    def test_screenshot_served_by_opaque_id_only(self):
        _, data = self.post_measure({"references": ["https://example.com"]})
        shot = data["references"][0]["shot"]
        status, headers, body = self.call("GET", f"/api/shot/{shot}.png")
        self.assertEqual((status, headers["Content-Type"], body), (200, "image/png", PNG))
        self.assertEqual(self.call("GET", f"/api/shot/{'0' * 32}.png")[0], 404)
        self.assertEqual(self.call("GET", "/api/shot/..%2F..%2Fetc%2Fpasswd.png")[0], 404)

    def test_shot_without_token_is_refused(self):
        self.assertEqual(self.call("GET", f"/api/shot/{'0' * 32}.png", token=False)[0], 403)

    def test_measure_error_is_reported_not_crashed(self):
        self.measure.side_effect = MeasureError("browser did not start")
        status, data = self.post_measure({"references": ["https://example.com"]})
        self.assertEqual(status, 422)
        self.assertEqual(data["error"], "browser did not start")

    def test_second_measure_while_busy_gets_429(self):
        self.screen.busy.acquire()
        self.addCleanup(self.screen.busy.release)
        self.assertEqual(self.post_measure({"build": "http://localhost:3000"})[0], 429)

    def use_build(self, build):
        """Reference is the fixture; the loopback build is the given fingerprint."""

        def measure_pages(url, *, allow_loopback=False, screenshot=None, **_):
            Path(str(screenshot)).write_bytes(PNG)
            data = build if allow_loopback else fp.load(FIXTURES / "ref.json")
            return {**data, "url": url, "screenshot": str(screenshot)}

        self.measure.side_effect = measure_pages

    def test_a_pin_ticks_only_while_its_element_still_compares(self):
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        # Run 1: the nav is on both pages and differs. (The build fixture has no nav at all.)
        build["anchors"]["nav"] = {**ref["anchors"]["nav"], "font_size": "20px"}
        self.use_build(build)
        body = {"references": ["https://example.com"], "build": "http://localhost:3000"}
        _, first = self.post_measure(body)
        self.assertIn("nav_type", {pin["concept"] for pin in first["pins"]})
        # Run 2: the heading now matches and the nav has vanished from the build.
        build = copy.deepcopy(build)
        for metric in ("font_size", "line_height", "letter_spacing"):
            build["anchors"]["heading"][metric] = ref["anchors"]["heading"][metric]
        del build["anchors"]["nav"]
        self.use_build(build)
        status, second = self.post_measure({**body, "rerun": True})
        self.assertEqual(status, 200)
        self.assertEqual([pin["concept"] for pin in second["ticked"]], ["heading_type"])

    def test_a_reduced_motion_difference_ticks_once_it_closes(self):
        ref = fp.load(FIXTURES / "ref.json")
        ref["reduced_motion"] = {"still_running": 0}
        build = fp.load(FIXTURES / "build.json")
        build["reduced_motion"] = {"still_running": 2}

        def use_pages(build):
            def measure_pages(url, *, allow_loopback=False, screenshot=None, **_):
                Path(str(screenshot)).write_bytes(PNG)
                data = build if allow_loopback else ref
                return {**copy.deepcopy(data), "url": url, "screenshot": str(screenshot)}

            self.measure.side_effect = measure_pages

        body = {"references": ["https://example.com"], "build": "http://localhost:3000"}
        use_pages(build)
        _, first = self.post_measure(body)
        self.assertIn("reduced_motion", {pin["concept"] for pin in first["pins"]})
        use_pages({**build, "reduced_motion": {"still_running": 0}})
        _, second = self.post_measure({**body, "rerun": True})
        self.assertIn("reduced_motion", [pin["concept"] for pin in second["ticked"]])

    def test_a_motion_tick_is_dropped_once_its_count_goes_missing(self):
        row = {
            "kind": "animation",
            "props": ["opacity"],
            "duration": 300,
            "delay": 0,
            "easing": "ease",
        }
        ref = fp.load(FIXTURES / "ref.json")
        ref["motion"] = [{**row, "count": 2}]
        body = {"references": ["https://example.com"], "build": "http://localhost:3000"}

        def use_build(motion):
            build = fp.load(FIXTURES / "build.json")
            build["motion"] = motion

            def measure_pages(url, *, allow_loopback=False, screenshot=None, **_):
                Path(str(screenshot)).write_bytes(PNG)
                data = build if allow_loopback else ref
                return {**copy.deepcopy(data), "url": url, "screenshot": str(screenshot)}

            self.measure.side_effect = measure_pages

        use_build([{**row, "count": 5}])
        _, first = self.post_measure(body)  # run 1: the count differs
        self.assertIn("motion_reach", {pin["concept"] for pin in first["pins"]})
        use_build([{**row, "count": 2}])
        _, second = self.post_measure({**body, "rerun": True})  # run 2: the count matches
        self.assertIn("motion_reach", [pin["concept"] for pin in second["ticked"]])
        use_build([dict(row)])  # run 3: the count goes missing; the carried tick must go too
        _, third = self.post_measure({**body, "rerun": True})
        self.assertNotIn("motion_reach", [pin["concept"] for pin in third["ticked"]])

    def test_a_tick_is_dropped_once_its_element_vanishes(self):
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        body = {"references": ["https://example.com"], "build": "http://localhost:3000"}
        self.use_build(build)
        self.post_measure(body)  # run 1: the heading differs
        build = copy.deepcopy(build)
        for metric in ("font_size", "line_height", "letter_spacing"):
            build["anchors"]["heading"][metric] = ref["anchors"]["heading"][metric]
        self.use_build(build)
        _, second = self.post_measure({**body, "rerun": True})
        self.assertEqual([pin["concept"] for pin in second["ticked"]], ["heading_type"])
        del build["anchors"]["heading"]  # run 3: the heading vanishes; its tick must go too
        self.use_build(build)
        _, third = self.post_measure({**body, "rerun": True})
        self.assertEqual(third["ticked"], [])

    def _screen_ticks(self, build, open_concepts, *, rerun=True):
        self.use_build(build)
        body = {"references": ["https://example.com"], "build": "http://localhost:3000"}
        status, data = self.post_measure({**body, "rerun": rerun})
        self.assertEqual(status, 200)
        self.assertEqual([pin["concept"] for pin in data["pins"]], open_concepts)
        return [pin["concept"] for pin in data["ticked"]]

    def test_same_heading_fixed_ticks_but_replacement_does_not(self):
        build = fp.load(FIXTURES / "build.json")
        fixed = copy.deepcopy(build)
        heading = fp.load(FIXTURES / "ref.json")["anchors"]["heading"]
        heading["text"] = build["anchors"]["heading"]["text"]
        fixed["anchors"]["heading"] = heading
        other = ["accent", "container", "motion_only_one_page", "motion_only_one_page"]
        opened = ["heading_type", *other]
        self.assertEqual(self._screen_ticks(build, opened, rerun=False), [])
        self.assertEqual(self._screen_ticks(fixed, other), ["heading_type"])

        for change in (
            {"path": "body>main>section:nth-of-type(9)>h1", "text": "A different heading"},
            {"path": "html:1>body:1>main:1>h1:1"},
            {"text": "A different heading"},
            {"tag": "h2"},
        ):
            with self.subTest(change=change):
                self.assertEqual(self._screen_ticks(build, opened, rerun=False), [])
                fixed["anchors"]["heading"] = {**heading, **change}
                self.assertEqual(self._screen_ticks(fixed, other), [])

    def test_carried_ticks_drop_only_for_replaced_build_anchors(self):
        fixed = fp.load(FIXTURES / "ref.json")
        for name, anchor in fixed["anchors"].items():
            fixed["anchors"][name] = fp.page_fields(anchor, fp.ANCHOR_FIELDS)
        build = copy.deepcopy(fixed)
        for anchor in build["anchors"].values():
            anchor["font_size"] = "30px"
        build["container_width"] = 1280
        concepts = ["heading_type", "body_type", "button_type", "nav_type", "card_type"]
        opened = [*concepts, "container"]
        replacement = fp.page_fields({"text": "Replacement"}, fp.ANCHOR_FIELDS)
        for name, (_, concept) in gap_mod.ANCHORS.items():
            with self.subTest(anchor=name):
                self.assertEqual(self._screen_ticks(build, opened, rerun=False), [])
                self.assertEqual(self._screen_ticks(fixed, []), opened)
                self.assertEqual(self._screen_ticks(fixed, []), opened)
                changed = copy.deepcopy(fixed)
                changed["anchors"][name]["text_digest"] = replacement["text_digest"]
                remaining = [c for c in opened if c != concept]
                self.assertEqual(self._screen_ticks(changed, []), remaining)

    def test_page_and_motion_ticks_survive_a_heading_replacement(self):
        fixed = fp.load(FIXTURES / "ref.json")
        build = copy.deepcopy(fixed)
        build["palette"]["accent_share"] = 0.19
        build["container_width"] = 1280
        build["motion"] = []
        opened = ["accent", "container", "motion_total", "motion_only_one_page"]
        self.assertEqual(self._screen_ticks(build, opened, rerun=False), [])
        self.assertEqual(self._screen_ticks(fixed, []), opened)
        fixed["anchors"]["heading"]["text"] = "Replacement"
        self.assertEqual(self._screen_ticks(fixed, []), opened)

    def test_still_open_pin_keeps_the_opening_heading_identity(self):
        build = fp.load(FIXTURES / "ref.json")
        heading = build["anchors"]["heading"]
        size = heading["font_size"]
        heading["font_size"] = "36px"
        self.assertEqual(self._screen_ticks(build, ["heading_type"], rerun=False), [])
        heading["text"] = "Replacement"
        self.assertEqual(self._screen_ticks(build, ["heading_type"]), [])
        heading["font_size"] = size
        self.assertEqual(self._screen_ticks(build, []), [])

    def test_ambiguous_heading_in_current_capture_does_not_tick(self):
        ref = fp.load(FIXTURES / "ref.json")
        cases = (
            {"repeated": True},
            {"path": "#cut>…"},
            {"path": "html:1>body:1>*:1>h1:1"},
        )
        for refusal in cases:
            with self.subTest(refusal=refusal):
                build = copy.deepcopy(ref)
                build["anchors"]["heading"]["font_size"] = "36px"
                build["anchors"]["heading"].update(refusal)
                self.assertEqual(self._screen_ticks(build, ["heading_type"], rerun=False), [])
                build["anchors"]["heading"]["font_size"] = ref["anchors"]["heading"]["font_size"]
                self.assertEqual(self._screen_ticks(build, []), [])

    def test_opening_capture_refusal_prevents_a_later_tick(self):
        ref = fp.load(FIXTURES / "ref.json")
        repeated = copy.deepcopy(ref)
        repeated["anchors"]["heading"].update(repeated=True, font_size="36px")
        self.assertEqual(self._screen_ticks(repeated, ["heading_type"], rerun=False), [])
        unique = copy.deepcopy(ref)
        self.assertEqual(self._screen_ticks(unique, []), [])

    def test_carried_tick_drops_when_heading_becomes_repeated(self):
        ref = fp.load(FIXTURES / "ref.json")
        build = copy.deepcopy(ref)
        build["anchors"]["heading"]["font_size"] = "36px"
        self.assertEqual(self._screen_ticks(build, ["heading_type"], rerun=False), [])
        self.assertEqual(self._screen_ticks(ref, []), ["heading_type"])
        repeated = copy.deepcopy(ref)
        repeated["anchors"]["heading"]["repeated"] = True
        self.assertEqual(self._screen_ticks(repeated, []), [])

    def test_a_measured_reference_drops_the_last_compare(self):
        self.screen.last_compare = {"state": "compare", "pins": [], "ticked": [{"concept": "x"}]}
        self.screen._measure_references(["https://example.com"])
        self.assertIsNone(self.screen.last_compare)

    def test_a_rerun_reuses_the_reference_capture_until_the_list_changes(self):
        body = {"references": ["https://example.com"], "build": "http://localhost:3000"}

        def ref_measures():
            return sum(not call.kwargs["allow_loopback"] for call in self.measure.call_args_list)

        _, first = self.post_measure(body)
        ref_shot = f"/api/shot/{first['reference']['shot']}.png"
        self.assertEqual(self.call("GET", ref_shot)[0], 200)
        self.post_measure({**body, "rerun": True})
        self.assertEqual(ref_measures(), 1)  # the rerun measured only the build
        self.assertEqual(self.call("GET", ref_shot)[0], 200)  # the kept capture still serves
        self.post_measure(body)  # a fresh measure measures the reference again
        self.assertEqual(ref_measures(), 2)
        other = {"references": ["https://example.org"], "build": body["build"], "rerun": True}
        self.post_measure(other)  # a changed list is measured again
        self.assertEqual(ref_measures(), 3)

    def test_brief_is_never_overwritten(self):
        self.post_measure({"references": ["https://example.com"]})
        self.assertEqual(self.call("POST", "/api/brief", {})[0], 200)
        status, _, data = self.call("POST", "/api/brief", {})
        body = json.loads(data)
        self.assertEqual(status, 409)
        self.assertIn("BRIEF.md already exists", body["error"])
        self.assertEqual(body["text"], self.screen.last_text)  # the page can still copy it

    def test_brief_needs_a_measure_first_then_writes_the_file(self):
        self.assertEqual(self.call("POST", "/api/brief", {})[0], 409)
        self.post_measure({"references": ["https://example.com"]})
        status, _, data = self.call("POST", "/api/brief", {})
        self.assertEqual(status, 200)
        body = json.loads(data)
        written = Path(self.tmp.name, "BRIEF.md").read_text(encoding="utf-8")
        self.assertEqual(written, body["text"])
        self.assertTrue(written.startswith("# Design brief"))

    def test_design_md_needs_a_reference_run_then_writes_it_once(self):
        self.assertEqual(self.call("POST", "/api/design-md", {})[0], 409)
        self.post_measure({"references": ["https://example.com"]})
        status, _, data = self.call("POST", "/api/design-md", {})
        body = json.loads(data)
        self.assertEqual(status, 200)
        ref = self.screen.ref_fps[0]
        self.assertEqual(body["text"], brief_mod.design_md(ref))
        self.assertEqual(body["source"], brief_mod.source_title(ref))
        written = Path(self.tmp.name, "DESIGN.md").read_text(encoding="utf-8")
        self.assertEqual(written, body["text"])

    def test_design_md_is_refused_after_a_build_only_run(self):
        self.post_measure({"references": ["https://example.com"]})
        self.post_measure({"build": "http://localhost:3000"})
        self.assertEqual(self.call("POST", "/api/design-md", {})[0], 409)
        self.assertFalse(Path(self.tmp.name, "DESIGN.md").exists())

    def test_design_md_is_never_overwritten_and_still_carries_the_text(self):
        self.post_measure({"references": ["https://example.com"]})
        self.assertEqual(self.call("POST", "/api/design-md", {})[0], 200)
        written = Path(self.tmp.name, "DESIGN.md").read_text(encoding="utf-8")
        status, _, data = self.call("POST", "/api/design-md", {})
        body = json.loads(data)
        self.assertEqual(status, 409)
        self.assertIn("DESIGN.md already exists", body["error"])
        self.assertEqual(body["text"], brief_mod.design_md(self.screen.ref_fps[0]))
        self.assertEqual(Path(self.tmp.name, "DESIGN.md").read_text(encoding="utf-8"), written)

    def test_design_md_without_a_token_is_refused(self):
        self.post_measure({"references": ["https://example.com"]})
        self.assertEqual(self.call("POST", "/api/design-md", {}, token=False)[0], 403)
        self.assertFalse(Path(self.tmp.name, "DESIGN.md").exists())

    def test_a_refusal_reaches_a_client_still_sending_its_body(self):
        # The server refuses before reading the body. Closing the socket with the body unread
        # resets the connection, which fails a client still sending and, on Windows, can destroy
        # a refusal the client has not read yet. No socket buffer holds 16 MiB, so the client is
        # still sending when the refusal goes out.
        body = b" " * (16 * 1024 * 1024)
        head = (
            f"POST /api/design-md HTTP/1.0\r\nHost: 127.0.0.1:{self.screen.port}\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
        )
        with socket.create_connection(("127.0.0.1", self.screen.port), timeout=30) as sock:
            sock.sendall(head.encode("ascii") + body)
            reply = b"".join(iter(lambda: sock.recv(65536), b""))
        self.assertTrue(reply.startswith(b"HTTP/1.0 403 "), reply[:80])
        self.assertIn(b"missing or wrong session token", reply)

    def test_design_md_follows_the_new_first_reference(self):
        self.post_measure({"references": ["https://example.com"]})
        status, data = self.post_measure({"references": ["https://example.org"], "rerun": True})
        self.assertEqual(status, 200)
        status, _, raw = self.call("POST", "/api/design-md", {})
        body = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertEqual(body["source"], brief_mod.source_title(self.screen.ref_fps[0]))
        self.assertIn("example.org", body["source"])

    def test_design_md_is_the_first_of_several_references(self):
        self.post_measure({"references": ["https://example.com", "https://example.org"]})
        status, _, raw = self.call("POST", "/api/design-md", {})
        body = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertIn("example.com", body["source"])
        self.assertNotIn("example.org", body["source"])
        self.assertEqual(body["text"], brief_mod.design_md(self.screen.ref_fps[0]))

    def test_a_reference_reset_clears_the_design_md_reference(self):
        self.post_measure({"references": ["https://example.com"]})
        self.screen._measure_references(["https://example.com"])
        self.assertEqual(self.screen.last_refs, [])
        self.assertEqual(self.call("POST", "/api/design-md", {})[0], 409)

    def test_notes_reach_the_file_and_the_text(self):
        self.post_measure({"references": ["https://example.com"]})
        notes = [{"ref": 1, "concept": "radius", "verdict": "avoid", "text": "Too round"}]
        status, _, data = self.call(
            "POST", "/api/brief", {"notes": notes, "refs": ["https://example.com"]}
        )
        body = json.loads(data)
        self.assertEqual(status, 200)
        self.assertIn(
            "### Avoid\n\n- Radius (how rounded the corners of a box are): 8px, 4px", body["text"]
        )
        self.assertIn("— Too round", body["text"])
        written = Path(self.tmp.name, "BRIEF.md").read_text(encoding="utf-8")
        self.assertEqual(written, body["text"])

    def test_a_note_on_the_second_reference_lands_under_it(self):
        self.post_measure({"references": ["https://example.com", "https://example.org"]})
        self.assertEqual(len(self.screen.last_refs), 2)
        notes = [{"ref": 2, "concept": "palette", "verdict": "borrow"}]
        refs = ["https://example.com", "https://example.org"]
        _, _, data = self.call("POST", "/api/brief", {"notes": notes, "refs": refs})
        first, second = json.loads(data)["text"].split("## Reference 2:")
        self.assertNotIn("### Borrow", first)
        self.assertIn("### Borrow", second)

    def test_a_note_keeps_the_compare_differences_and_defaults(self):
        body = {"references": ["https://example.com"], "build": "http://localhost:3000"}
        self.use_build(fp.load(FIXTURES / "build.json"))
        self.post_measure(body)
        plain = self.screen.last_text or ""
        notes = [{"ref": 1, "concept": "radius", "verdict": "avoid", "text": "Too round"}]
        _, _, data = self.call("POST", "/api/brief", {"notes": notes, "refs": body["references"]})
        text = json.loads(data)["text"]
        self.assertIn("— Too round", text)
        self.assertIn("## Differences", text)
        self.assertIn("## Defaults detected", text)
        suffix = plain[len(brief_mod.brief(self.screen.last_refs)) :]
        self.assertTrue(text.endswith(suffix), "the compare suffix must survive a note")

    def test_two_clients_a_copy_after_the_references_changed_is_refused(self):
        self.post_measure({"references": ["https://example.com"]})
        notes = [{"ref": 1, "concept": "radius", "verdict": "avoid", "text": "Too round"}]
        self.post_measure({"references": ["https://example.org"]})
        status, _, data = self.call(
            "POST", "/api/brief", {"notes": notes, "refs": ["https://example.com"]}
        )
        self.assertEqual(status, 409)
        self.assertEqual(
            json.loads(data)["error"],
            "the references changed since you added notes: measure again",
        )
        self.assertFalse(Path(self.tmp.name, "BRIEF.md").exists())

    def test_notes_without_their_references_are_a_400(self):
        self.post_measure({"references": ["https://example.com"]})
        notes = [{"ref": 1, "concept": "radius", "verdict": "avoid"}]
        status, _, data = self.call("POST", "/api/brief", {"notes": notes})
        self.assertEqual(status, 400)
        self.assertIn("send refs", json.loads(data)["error"])
        self.assertFalse(Path(self.tmp.name, "BRIEF.md").exists())

    def test_a_bad_note_is_a_400_and_writes_nothing(self):
        self.post_measure({"references": ["https://example.com"]})
        notes = [{"ref": 1, "concept": "nope", "verdict": "borrow"}]
        status, _, data = self.call(
            "POST", "/api/brief", {"notes": notes, "refs": ["https://example.com"]}
        )
        self.assertEqual(status, 400)
        self.assertEqual(
            json.loads(data)["error"], "a note must name one measured row of the reference"
        )
        self.assertFalse(Path(self.tmp.name, "BRIEF.md").exists())

    def test_notes_need_a_reference_measured_first(self):
        self.post_measure({"build": "http://localhost:3000"})
        notes = [{"ref": 1, "concept": "radius", "verdict": "borrow"}]
        refs = ["https://example.com"]
        status, _, data = self.call("POST", "/api/brief", {"notes": notes, "refs": refs})
        self.assertEqual(status, 409)
        self.assertIn("measure a reference first", json.loads(data)["error"])
        self.assertFalse(Path(self.tmp.name, "BRIEF.md").exists())

    def test_empty_notes_keep_the_current_brief(self):
        self.post_measure({"references": ["https://example.com"]})
        status, _, data = self.call("POST", "/api/brief", {"notes": []})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["text"], self.screen.last_text)

    def test_build_is_shown_as_typed_and_visuals_come_from_measured_values(self):
        _, data = self.post_measure(
            {"references": ["https://example.com"], "build": "http://localhost:3000"}
        )
        self.assertEqual(data["build"]["url"], "http://localhost:3000")
        _, brief = self.post_measure({"references": ["https://example.com"]})
        visuals = [line["visual"] for line in brief["references"][0]["lines"]]
        kinds = {visual["kind"] for visual in visuals if visual}
        self.assertTrue({"swatches", "sizes", "radii"} <= kinds)

    def test_compare_result_names_pins_and_not_found_once_per_concept(self):
        _, data = self.post_measure(
            {"references": ["https://example.com"], "build": "http://localhost:3000"}
        )
        numbers = [pin["number"] for pin in data["pins"]]
        self.assertEqual(numbers, sorted(numbers))
        whys = [pin["why"] for pin in data["pins"] if pin["why"]]
        self.assertEqual(len(whys), len({pin["concept"] for pin in data["pins"]}))
        self.assertTrue(all(isinstance(text, str) for text in data["not_found"]))

    def use_pages(self, ref, build):
        def measure_pages(url, *, allow_loopback=False, screenshot=None, **_):
            Path(str(screenshot)).write_bytes(PNG)
            data = build if allow_loopback else ref
            return {**copy.deepcopy(data), "url": url, "screenshot": str(screenshot)}

        self.measure.side_effect = measure_pages

    def test_comparison_limits_are_not_compared_not_missing_on_one_page(self):
        # The Atlassian replay's shape (round 48, F2): a cut motion row on both captures.
        ref = fp.load(FIXTURES / "ref.json")
        ref["motion"] = [{"kind": "transition", "props": ["opacity"], "count": 4, "lossy": True}]
        build = copy.deepcopy(ref)
        del build["anchors"]["nav"]  # genuinely missing on one page
        build["anchors"]["body"]["font_size"] = None  # on both pages, size not measured
        self.use_pages(ref, build)
        body = {"references": ["https://example.com"], "build": "http://localhost:3000"}
        _, data = self.post_measure(body)
        self.assertEqual(data["pins"], [])
        self.assertEqual(data["not_found"], ["Navigation: not found on the build — can't compare"])
        self.assertEqual(
            [text.split(":")[0] for text in data["not_compared"]], ["Body text", "Motion", "Motion"]
        )
        self.assertIn("the reference capture has motion", data["not_compared"][1])
        self.assertIn("the build capture has motion", data["not_compared"][2])
        # Equal captures with nothing cut: nothing is missing and nothing went uncompared.
        self.use_pages(fp.load(FIXTURES / "ref.json"), fp.load(FIXTURES / "ref.json"))
        _, equal = self.post_measure(body)
        self.assertEqual((equal["pins"], equal["not_found"], equal["not_compared"]), ([], [], []))

    def test_a_measured_line_height_that_turns_normal_is_not_compared_and_not_fixed(self):
        # B30 (round 52): Stripe's measured heading line height against docs.python.org's
        # `normal` gave every list empty, so the screen said "No differences found".
        ref = fp.load(FIXTURES / "ref.json")

        def build(line_height):
            page = copy.deepcopy(ref)
            page["anchors"]["heading"]["line_height"] = line_height
            page["container_width"] = 1100  # a difference that stays comparable
            return page

        body = {"references": ["https://example.com"], "build": "http://localhost:3000"}
        notice = "Heading: line height not measured on the build — can't compare"
        for fix, ticked, not_compared in (("normal", [], [notice]), ("58px", ["heading_type"], [])):
            with self.subTest(fix):
                self.use_pages(ref, build("36px"))
                _, opened = self.post_measure(body)
                self.assertEqual(
                    sorted(pin["concept"] for pin in opened["pins"]), ["container", "heading_type"]
                )
                self.use_pages(ref, build(fix))
                _, data = self.post_measure({**body, "rerun": True})
                self.assertEqual([pin["concept"] for pin in data["pins"]], ["container"])
                self.assertEqual([pin["concept"] for pin in data["ticked"]], ticked)
                self.assertEqual((data["not_found"], data["not_compared"]), ([], not_compared))

    def clear_build(self):
        build = fp.load(FIXTURES / "build.json")
        build["effects"] = {"gradient_text": 0, "tinted_icon_squares": 0}
        build["motion"] = []
        return build

    def test_compare_carries_defaults_shaped_like_the_build_only_items(self):
        body = {"references": ["https://example.com"], "build": "http://localhost:3000"}
        self.use_build(fp.load(FIXTURES / "build.json"))
        _, data = self.post_measure(body)
        _, build_only = self.post_measure({"build": body["build"]})
        self.assertEqual(data["defaults"], build_only["items"])
        self.assertEqual([item["number"] for item in data["defaults"]], [1, 2, 3])
        self.use_build(self.clear_build())
        _, clear = self.post_measure(body)
        self.assertEqual(clear["defaults"], [])

    def test_compare_brief_names_defaults_only_when_the_build_has_hits(self):
        body = {"references": ["https://example.com"], "build": "http://localhost:3000"}
        self.use_build(fp.load(FIXTURES / "build.json"))
        self.post_measure(body)
        self.assertIn("## Defaults detected", self.screen.last_text or "")
        self.use_build(self.clear_build())
        self.post_measure(body)
        self.assertNotIn(
            "efaults detected", self.screen.last_text or ""
        )  # also catches "No generic defaults detected."

    def test_build_match_stays_in_markdown_not_screen_values(self):
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        pins = gap_mod.gap(ref, build)
        views = server._pin_views(pins, set())

        motion = gap_mod.Pin(
            1,
            "motion_reach",
            "motion count differs in whole document: fade_in, opacity, 300ms duration, "
            "0ms delay, easing: ease, 5 → 6 elements\neasing: ease",
            None,
            None,
        )
        reduced = gap_mod.Pin(
            2,
            "reduced_motion",
            "fix the build: more animations still running with reduced motion requested — "
            "build: 2, reference: 0 (whole document)\n```page-data\n"
            "animation: spin, 1000ms, infinite iterations — 2 elements at div.x\n```",
            None,
            None,
        )
        views.extend(server._pin_views([motion, reduced], set()))
        for view in views:
            for key in ("detail", "before", "after", "shared"):
                self.assertNotIn("matched in the build", view.get(key, ""))
                self.assertNotIn("`", view.get(key, ""))
        motion_view = next(view for view in views if view["concept"] == "motion_reach")
        self.assertEqual(motion_view["after"], "6 elements")
        self.assertTrue(motion_view["before"].endswith(", 5"))
        self.assertEqual(motion_view["shared"], "easing: ease")
        reduced_view = next(view for view in views if view["concept"] == "reduced_motion")
        self.assertEqual(
            reduced_view["shared"],
            "animation: spin, 1000ms, infinite iterations — 2 elements at div.x",
        )
        markdown = gap_mod.render([motion, reduced])
        self.assertIn("easing: ease", markdown)
        self.assertIn("```page-data", markdown)
        heading = next(view for view in views if view["concept"] == "heading_type")
        self.assertEqual(heading["before"], "Heading at heading anchor: 36/44, tracking 0.00em")

        markdown = gap_mod.render(gap_mod.gap(ref, build))
        self.assertIn("matched in the build:", markdown)
        self.assertIn('h1 "Build faster"', markdown)

    def test_each_side_of_a_pin_shows_only_its_own_values(self):
        # B33 (round 54): the anchor pin's tracking pair split at its first arrow put the build's
        # tracking under Reference. Every arrowed pin shape gap.py numbers, as build | reference.
        ref = fp.load(FIXTURES / "ref.json")
        build = fp.load(FIXTURES / "build.json")
        heading = {k: fp.anchor(ref, "heading")[k] for k in ("font_size", "line_height")}
        tracking_only, no_tracking = copy.deepcopy(build), copy.deepcopy(build)
        fp.anchor(tracking_only, "heading").update(heading)
        fp.anchor(no_tracking, "heading")["letter_spacing"] = "-0.72px"  # -0.02em at 36px
        at = "Heading at heading anchor: "
        motion_total = gap_mod.Pin(
            1, "motion_total", "motion signatures in whole document: 3 → 4", None, None
        )
        # name: (build page, pin text, Your build, Reference)
        cases = {
            "size and tracking": (
                build,
                at + "36/44 → 56/58, tracking 0.00em → -0.02em",
                at + "36/44, tracking 0.00em",
                "56/58, tracking -0.02em",
            ),
            "tracking only": (
                tracking_only,
                at + "56/58 → 56/58, tracking 0.00em → -0.02em",
                at + "56/58, tracking 0.00em",
                "56/58, tracking -0.02em",
            ),
            "no tracking": (no_tracking, at + "36/44 → 56/58", at + "36/44", "56/58"),
        }
        for name, (page, detail, before, after) in cases.items():
            with self.subTest(name):
                pins = gap_mod.gap(ref, page)
                view = next(
                    view
                    for view in server._pin_views(pins, set())
                    if view["concept"] == "heading_type"
                )
                # The pin text, which Markdown, the CLI and MCP print, stays as gap.py wrote it.
                self.assertEqual(view["detail"], detail)
                self.assertEqual((view["before"], view["after"]), (before, after))
        views = {
            view["concept"]: view for view in server._pin_views(gap_mod.gap(ref, build), set())
        }
        views.update((view["concept"], view) for view in server._pin_views([motion_total], set()))
        sides = {
            "accent": ("accent share at first screen: 19%", "2%"),
            "container": ("Container width at main content column: 1280px", "1200px"),
            "motion_total": ("motion signatures in whole document: 3", "4"),
        }
        for concept, pair in sides.items():
            with self.subTest(concept):
                self.assertEqual((views[concept]["before"], views[concept]["after"]), pair)
        self.assertNotIn("before", views["motion_only_one_page"])

    def test_build_only_payload_and_text_are_unchanged(self):
        build = {**fp.load(FIXTURES / "build.json"), "url": "http://127.0.0.1:9/", "shot": "a" * 32}
        payload, text = server._render([], build)
        self.assertEqual(set(payload), {"state", "build", "items"})
        self.assertEqual(
            [item["concept"] for item in payload["items"]],
            ["gradient_text", "repeated_motion", "icon_tile"],
        )
        self.assertEqual(text, defaults_mod.render(defaults_mod.find(build)))
        self.assertTrue(all("build_box" not in item for item in payload["items"]))

    def test_build_only_items_carry_build_box_for_the_three_rules(self):
        build = fp.load(FIXTURES / "build.json")
        box = {"x": 80, "y": 120, "width": 520, "height": 44}
        build["effects"] = {
            **build["effects"],
            "gradient_text_box": box,
            "tinted_icon_square_box": box,
        }
        build["motion"] = [{**build["motion"][0], "box": box}]
        build.update(url="http://127.0.0.1:9/", shot="a" * 32)
        payload, text = server._render([], build)
        self.assertEqual([item.get("build_box") for item in payload["items"]], [box, box, box])
        self.assertEqual([item["number"] for item in payload["items"]], [1, 2, 3])
        self.assertEqual(text, defaults_mod.render(defaults_mod.find(build)))

    def test_compare_defaults_never_carry_build_box(self):
        build = fp.load(FIXTURES / "build.json")
        box = {"x": 80, "y": 120, "width": 520, "height": 44}
        build["effects"] = {**build["effects"], "gradient_text_box": box}
        build.update(url="http://127.0.0.1:9/", shot="a" * 32)
        ref = {**fp.load(FIXTURES / "ref.json"), "url": "https://example.com/", "shot": "b" * 32}
        payload, _ = server._render([ref], build)
        self.assertTrue(payload["defaults"])
        self.assertTrue(all("build_box" not in item for item in payload["defaults"]))


class OpenRedirectTests(unittest.TestCase):
    def open_serve(self):
        """Run serve() with the loop stubbed; return what webbrowser.open got and saw on disk."""
        seen = {}

        def record(uri):
            seen["uri"] = uri
            seen["path"] = Path(url2pathname(urlsplit(uri).path))
            seen["exists"] = seen["path"].exists()
            seen["text"] = seen["path"].read_text(encoding="utf-8") if seen["exists"] else ""
            seen["mode"] = os.stat(seen["path"]).st_mode & 0o777 if seen["exists"] else None

        with (
            contextlib.redirect_stdout(io.StringIO()),
            mock.patch("piggyback.server.webbrowser.open", side_effect=record),
            mock.patch.object(server.Screen, "serve_forever", return_value=None),
        ):
            server.serve(0, self.tmp.name)
        return seen

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_browser_gets_a_file_uri_without_the_token(self):
        seen = self.open_serve()
        self.assertTrue(seen["uri"].startswith("file://"))
        found = re.search(r"\?t=([\w-]+)", seen["text"])
        if found is None:
            self.fail("redirect file holds no token URL")
        self.assertNotIn(found.group(1), seen["uri"])

    def test_redirect_file_holds_the_token_url_while_serving(self):
        seen = self.open_serve()
        self.assertTrue(seen["exists"])
        self.assertIn('http-equiv="refresh"', seen["text"])
        self.assertIn("<a href=", seen["text"])
        self.assertRegex(seen["text"], r"http://127\.0\.0\.1:\d+/\?t=[\w-]+")

    @unittest.skipUnless(os.name == "posix", "POSIX modes only")
    def test_redirect_file_is_mode_0600(self):
        self.assertEqual(self.open_serve()["mode"], 0o600)

    def test_a_temp_folder_with_a_space_still_works(self):
        spaced = Path(self.tmp.name) / "has space"
        spaced.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(spaced)):
            seen = self.open_serve()
        self.assertIn("%20", seen["uri"])
        self.assertTrue(seen["exists"])
        self.assertIn("?t=", seen["text"])

    def test_redirect_file_is_gone_after_serve_returns(self):
        seen = self.open_serve()
        self.assertFalse(seen["path"].exists())

    def test_redirect_url_is_html_escaped(self):
        page = server.redirect_file(self.tmp.name, 'http://h/?t=a&b"<c>')
        text = page.read_text(encoding="utf-8")
        self.assertIn("t=a&amp;b&quot;&lt;c&gt;", text)
        self.assertNotIn('"<c>', text)


class OpenCommandTests(unittest.TestCase):
    def test_no_command_and_open_both_start_the_screen(self):
        from piggyback.cli import main

        for argv in ([], ["open", "--port", "8123", "--out", "/tmp/x"]):
            with self.subTest(argv=argv), mock.patch("piggyback.server.serve") as serve:
                self.assertEqual(main(argv), 0)
                serve.assert_called_once()

    def test_port_in_use_is_a_clean_error(self):
        from piggyback.cli import main

        err = io.StringIO()
        with mock.patch("piggyback.server.serve", side_effect=OSError(98, "Address in use")):
            with contextlib.redirect_stderr(err):
                self.assertEqual(main(["open"]), 1)
        self.assertIn("Address in use", err.getvalue())


if __name__ == "__main__":
    unittest.main()
