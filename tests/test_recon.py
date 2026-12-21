import hashlib
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from piggyback import motion as motion_report
from piggyback import recon, tools
from piggyback._motion_extract import _Scan

CAPTURE = "c" * 32
NONE_VALIDATED = (
    "Script motion values: none validated. MOTION.md gives the counts that couldn't "
    "be validated or measured."
)
GOOD = b"e.to(t,{duration:.8})"


class ReconTests(unittest.TestCase):
    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_gsap_timeline_publishes_delay_and_defaults_only(self):
        source = (
            "gsap.timeline({duration:2,delay:.5,ease:'linear',stagger:.125,"
            "defaults:{duration:.25}}).to('.a',{x:1});"
            "gsap.timeline({scrollTrigger:{trigger:'.a',start:'top top'}})"
        )
        result = recon.recover([source], CAPTURE)
        values = [
            (row["target"], row["property"], row["value"], row["unit"], row["span"])
            for row in result["values"]
        ]
        self.assertEqual(
            values,
            [
                ("unknown", "delay", 0.5, "s", [32, 34]),
                ("unknown", "duration", 0.25, "s", [81, 84]),
                (".a", "start", "top top", "position", [152, 161]),
            ],
        )
        self.assertEqual(result["unvalidated"], 3)
        tween = recon.recover(["gsap.to('.a',{x:1,duration:2,ease:'linear'});"], CAPTURE)
        self.assertEqual(
            [
                (row["target"], row["property"], row["value"], row["unit"])
                for row in tween["values"]
            ],
            [(".a", "duration", 2.0, "s"), (".a", "ease", "linear", "name")],
        )
        self.assertEqual(tween["unvalidated"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_optional_chain_skips_keep_their_counts(self):
        accepted = recon.recover(["gsap.to('.box',{duration:2})"], CAPTURE)
        self.assertEqual(
            [(row["property"], row["value"]) for row in accepted["values"]],
            [("duration", 2.0)],
        )
        self.assertEqual(accepted["unvalidated"], 0)
        cases = (
            "(o).null?.(gsap.to('.box',options))",
            "(o).undefined?.(gsap.to('.box',options))",
            "(x)?.null?.(gsap.to('.box',options))",
            "\"s\".null?.(gsap.to('.box',options))",
            "(o).null?.(new Lenis(opts))",
            "obj.null?.m\n(0)\n(gsap.to('.box',options))",
            "((undefined)=>undefined?.(gsap.to('.box',options)))(()=>{})",
        )
        for source in cases:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(result["values"], [])
                self.assertEqual((result["unvalidated"], result["unmeasured_scripts"]), (1, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_scrolltrigger_create_with_animation_uses_first_argument(self):
        cases = (
            (
                "ScrollTrigger.create({trigger: '.first', end: 800}, animation)",
                [[".first", "end", 800.0, "px"]],
                0,
            ),
            (
                "ScrollTrigger.create({trigger: '.first', start: 'top center', scrub: true}, tl)",
                [
                    [".first", "start", "top center", "position"],
                    [".first", "scrub", True, "boolean"],
                ],
                0,
            ),
            ("ScrollTrigger.create('.first', animation)", [], 0),
            ("Mt.ScrollTrigger.create(t,e)", [], 0),
            ("ScrollTrigger.create(config)", [], 1),
            (
                "ScrollTrigger.create({trigger: '.first', end: 800})",
                [[".first", "end", 800.0, "px"]],
                0,
            ),
        )
        for source, expected, unread in cases:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(
                    [
                        [row["target"], row["property"], row["value"], row["unit"]]
                        for row in result["values"]
                    ],
                    expected,
                )
                self.assertEqual(result["unvalidated"], unread)
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_confirmed_boundary_selector_is_published_unchanged(self):
        selector = "." + "x" * 59
        source = f'e.to("{selector}",{{duration:1}})'
        seen = []

        def confirm(selectors):
            seen.extend(selectors)
            return [selector]

        result = recon.confirm(recon.recover([source], CAPTURE), confirm)
        self.assertEqual(seen, [selector])
        self.assertEqual(result["values"][0]["target"], selector)
        observation = {"version": "0.2.0", "recon": result}
        with tempfile.TemporaryDirectory() as folder:
            tools.publish_rea(folder, observation)
            stored = __import__("json").loads((Path(folder) / "rea-observation.json").read_text())
        self.assertEqual(stored["recon"]["values"][0]["target"], selector)
        # Render what was saved, as kit.py does, so the whole receipt must survive the write.
        value_at = source.index("1}")
        digest = hashlib.sha256(source.encode()).hexdigest()
        row = (
            f"{selector} duration: 1.0 s; capture {CAPTURE}; "
            f"sha256 {digest}; span [{value_at}, {value_at + 1})"
        )
        self.assertIn(row, motion_report.recon_section(stored["recon"]))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_over_limit_selector_recovers_as_unknown(self):
        selector = "." + "x" * 60
        result = recon.recover([f'e.to("{selector}",{{duration:1}})'], CAPTURE)
        self.assertEqual(result["values"][0]["target"], "unknown")
        self.assertEqual(result["unvalidated"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_receipts_and_target_confirmation(self):

        capture = "c" * 32
        source = '/* 🎈 */e.to(".here",{duration:.8});e.from(".absent",{ease:"power2.out"});'
        seen = []

        def confirm(selectors):
            seen.extend(selectors)
            return [".here"]

        result = recon.confirm(recon.recover([source], capture), confirm)
        self.assertCountEqual(seen, [".here", ".absent"])
        self.assertEqual(result["unvalidated"], 0)
        self.assertEqual(result["unmeasured_scripts"], 0)
        rows = result["values"]
        self.assertEqual(len(rows), 2)
        for row, (target, literal) in zip(
            rows, [(".here", ".8"), ("unknown", '"power2.out"')], strict=True
        ):
            a, b = row["span"]
            self.assertEqual(source.encode("utf-16-le")[a * 2 : b * 2].decode("utf-16-le"), literal)
            self.assertEqual(row["source_sha256"], hashlib.sha256(source.encode()).hexdigest())
            self.assertEqual(row["capture_id"], capture)
            self.assertEqual(row["target"], target)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_scrolltrigger_confirmation_uses_trigger_target_not_tween_target(self):
        cases = (
            (
                (
                    "gsap.to('.animated', {duration: 1, scrollTrigger: "
                    "{pin: '.pinned', start: 'top bottom', end: '+=500', scrub: 0.5}})"
                ),
                [".animated", ".pinned"],
                [
                    [".animated", "duration", 1.0, "s"],
                    [".pinned", "start", "top bottom", "position"],
                    [".pinned", "end", 500.0, "relative-px"],
                    [".pinned", "scrub", 0.5, "s"],
                ],
            ),
            (
                "gsap.to('.animated', {duration: 1, scrollTrigger: {start: 'top bottom'}})",
                [".animated"],
                [
                    [".animated", "duration", 1.0, "s"],
                    ["unknown", "start", "top bottom", "position"],
                ],
            ),
        )
        for source, expected_selectors, expected_rows in cases:
            with self.subTest(source=source):
                seen = []

                def confirm(selectors, seen=seen):
                    seen.extend(selectors)
                    return selectors

                result = recon.confirm(recon.recover([source], "c" * 32), confirm)
                self.assertCountEqual(seen, expected_selectors)
                self.assertEqual(
                    [
                        [row["target"], row["property"], row["value"], row["unit"]]
                        for row in result["values"]
                    ],
                    expected_rows,
                )

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_endtrigger_targets_survive_confirmation_independently(self):
        source = (
            "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',"
            "start:'top bottom',end:'bottom top'})"
        )
        expected = [(".first", "start"), (".last", "end")]

        result = recon.recover([source], CAPTURE)
        recon.confirm(result, lambda selectors: {".first", ".last"})
        self.assertEqual([(row["target"], row["property"]) for row in result["values"]], expected)

        result = recon.recover([source], CAPTURE)
        recon.confirm(result, lambda selectors: {".first"})
        self.assertEqual(
            [(row["target"], row["property"]) for row in result["values"]],
            [(".first", "start"), ("unknown", "end")],
        )

        absolute = "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',end:800})"
        result = recon.recover([absolute], CAPTURE)
        recon.confirm(result, lambda selectors: {".first", ".last"})
        self.assertEqual(result["values"][0]["target"], ".first")

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_adversarial_sources_do_not_poison_next_script(self):
        for kind, bad in {
            "huge": GOOD + b";" * recon.schema.MAX_SOURCE,
            "nesting": "(" * 50_000 + ")" * 50_000,
            "redos": '"' + "\\\\" * 100_000,
            "invalid UTF-8": GOOD + b"\xff",
            "lone surrogate": GOOD.decode() + "\ud800",
            "strings/comments": f'"{GOOD.decode()}"; /* {GOOD.decode()} */ // {GOOD.decode()}',
            "row cap": (GOOD + b";") * recon.schema.MAX_ROWS,
        }.items():
            with self.subTest(kind=kind):
                then = time.monotonic()
                result = recon.recover([bad, GOOD], CAPTURE)
                self.assertLess(time.monotonic() - then, recon.TOTAL_SECONDS + 0.5)
                self.assertEqual(
                    [r["source_sha256"] for r in result["values"]],
                    [hashlib.sha256(GOOD).hexdigest()],
                )

    def test_loss_is_atomic_for_real_worker_failures(self):
        for worker in [
            "raise SystemExit(2)",
            "import time; time.sleep(10)",
            'import sys; sys.stdout.buffer.write(b"x" * 1000000)',
        ]:
            with self.subTest(worker=worker), tempfile.TemporaryDirectory() as tmp:
                script = Path(tmp) / "worker.py"
                script.write_text(worker)
                with (
                    patch.object(recon, "WORKER", script),
                    patch.object(recon, "SCRIPT_SECONDS", 0.3),
                ):
                    start = time.monotonic()
                    result = recon.recover([GOOD], CAPTURE)
                    self.assertLess(time.monotonic() - start, 2)
                    self.assertEqual(result, dict(values=[], unvalidated=0, unmeasured_scripts=1))

    def test_oversized_valid_reply_is_refused_after_a_bounded_read(self):
        cap = recon.schema.MAX_REPLY
        # Valid, hash-bound JSON padded past the cap: only the size check can refuse it.
        worker = (
            "import hashlib, json, sys\n"
            "reply = json.dumps([hashlib.sha256(sys.stdin.buffer.read()).hexdigest(), [], 0])\n"
            f"sys.stdout.buffer.write(reply.encode() + b' ' * ({cap} + 1 - len(reply)))\n"
        )
        sizes = []
        real_popen = subprocess.Popen

        class Reader:
            def __init__(self, raw):
                self.raw = raw

            def read(self, size=-1):
                sizes.append(size)
                return self.raw.read(size)

            def close(self):
                self.raw.close()

        def popen(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            proc.stdout = Reader(proc.stdout)
            return proc

        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "worker.py"
            script.write_text(worker)
            with (
                patch.object(recon, "WORKER", script),
                patch.object(recon.subprocess, "Popen", popen),
            ):
                result = recon.recover([GOOD], CAPTURE)
        self.assertEqual(result, dict(values=[], unvalidated=0, unmeasured_scripts=1))
        self.assertTrue(sizes)
        self.assertTrue(all(0 <= size <= cap + 1 for size in sizes), sizes)

    def test_parent_drops_bad_rows_and_binds_the_hash(self):
        row = ["unknown", "duration", 0.8, "s", 17, 19]
        wrong = [
            row[:i] + [bad] + row[i + 1 :]
            for i, bad in [
                (0, "http://bad"),
                (1, []),
                (2, float("nan")),
                (2, float("inf")),
                (3, "wat"),
                (4, True),
                (4, -1),
                (5, len(GOOD) + 1),
            ]
        ]
        sha = hashlib.sha256(GOOD).hexdigest()
        replies = [
            [sha, [row, *wrong], 1],
            ["x" * 64, [row], 0],
            ["0" * 64, [row], 0],
            [sha, [row], False],
            [sha, [row] * recon.schema.MAX_ROWS, 0],
        ]
        with patch.object(recon, "_exchange", side_effect=replies):
            result = recon.recover([GOOD] * len(replies), CAPTURE)
        self.assertEqual(len(result["values"]), 1)
        self.assertEqual(result["unvalidated"], len(wrong) + 1)
        self.assertEqual(result["unmeasured_scripts"], len(replies) - 1)

    def test_parent_drops_rows_whose_spans_do_not_hold_the_value(self):
        cases = [
            (
                GOOD.decode(),
                [
                    ["unknown", "duration", 0.8, "s", 17, 19],
                    ["unknown", "duration", 0.8, "s", 18, 20],
                    ["unknown", "duration", 0.9, "s", 17, 19],
                    ["unknown", "duration", 0.8, "s", 17, 20],
                ],
            ),
            (
                'e.to(t,{ease:"power2.out"})',
                [
                    ["unknown", "ease", "power2.out", "name", 13, 25],
                    ["unknown", "ease", "power2.out", "name", 13, 24],
                ],
            ),
            (
                'e.to(t,{ease:"x\'power2.out"})',
                [["unknown", "ease", "power2.out", "name", 15, 27]],
            ),
            (
                '"🎈.8"',
                [["unknown", "duration", 0.8, "s", 2, 5]],
            ),
            (
                'e.to(t,{scrollTrigger:{end:"+=500"}})',
                [["unknown", "end", 500, "px", 27, 34]],
            ),
            (
                "🎈" + GOOD.decode(),
                [
                    ["unknown", "duration", 0.8, "s", 19, 21],
                    ["unknown", "duration", 0.8, "s", 1, 3],
                ],
            ),
            (
                "e.to(t,{duration:" + ".8" + "0" * 1100 + "})",
                [["unknown", "duration", 0.8, "s", 17, 1119]],
            ),
        ]
        replies = []
        for source, rows in cases:
            data = source.encode()
            replies.append([hashlib.sha256(data).hexdigest(), rows, 0])
        with patch.object(recon, "_exchange", side_effect=replies):
            result = recon.recover([source for source, _ in cases], CAPTURE)
        self.assertEqual(len(result["values"]), 3)
        self.assertEqual(result["unvalidated"], 9)
        self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_only_publishes_motion_options_used_by_generator(self):
        source = (
            "animate('.box', {x: 100}, "
            "{type: 'spring', stiffness: 120, duration: 1.5, ease: 'linear'})"
        )
        result = recon.recover([source], CAPTURE)
        self.assertEqual(
            [(v["target"], v["property"], v["value"], v["unit"]) for v in result["values"]],
            [(".box", "stiffness", 120.0, "number")],
        )
        self.assertEqual(result["unvalidated"], 2)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_withholds_motion_spring_false_receipts(self):
        for source, expected_unread in (
            (
                "animate('.box', {x: 100}, {type: 'spring', visualDuration: 0.5, duration: 1.5})",
                1,
            ),
            (
                "animate('.box', {x: 100}, "
                "{type: 'spr\\u0069ng', stiffness: 120, duration: 1.5, ease: 'linear'})",
                3,
            ),
        ):
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(result["values"], [])
                self.assertEqual(result["unvalidated"], expected_unread)
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_withholds_transition_overrides_and_lenis_lerp(self):
        for source, unread in (
            (
                "animate('.box', {x: 100}, {default: {type: 'spring'}, duration: 1.5, delay: 0.3})",
                2,
            ),
            (
                "import Lenis from 'https://esm.sh/lenis@1.3.4'\n"
                "new Lenis({lerp: .12, duration: 1.6})",
                1,
            ),
        ):
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                expected = [("unknown", "duration", 1.6, "s")] if "Lenis" in source else []
                self.assertEqual(
                    [(v["target"], v["property"], v["value"], v["unit"]) for v in result["values"]],
                    expected,
                )
                self.assertEqual(result["unvalidated"], unread)
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_lenis_precedence_needs_an_established_version(self):
        # Round 53, B31: with both options the wheel takes lerp in @studio-freight/lenis and
        # lenis <=1.1.2, duration from lenis 1.1.3 (published bundles, r54a-lenis-versions.out).
        both = "new Lenis({ duration: 1.2, lerp: 0.1, smoothWheel: true });"
        lerp, duration = [("unknown", "lerp", 0.1, "number")], [("unknown", "duration", 1.2, "s")]
        legacy = "import Lenis from '@studio-freight/lenis';\n"
        cases = (
            (legacy + "const lenis = " + both, lerp, 1),  # Stack Overflow 79424183
            ("const Lenis = require('@studio-freight/lenis');\n" + both, lerp, 1),
            ("const {default: Lenis} = await import('lenis@1.0.43');\n" + both, lerp, 1),
            ("import Lenis from 'https://esm.sh/@studio-freight/lenis@1.0.42';\n" + both, lerp, 1),
            (
                "import Lenis from 'https://cdn.jsdelivr.net/npm/lenis@1.1.2/+esm';\n" + both,
                lerp,
                1,
            ),
            (
                "import Lenis from 'https://unpkg.com/lenis@1.1.3/dist/lenis.mjs';\n" + both,
                duration,
                1,
            ),
            ("import Lenis from 'https://esm.sh/lenis@1.1.10';\n" + both, duration, 1),
            ("import Lenis from 'https://esm.sh/lenis@1.3.4';\n" + both, duration, 1),
            (legacy + "new Lenis({ duration: 1.2, lerp: 0 });", [], 2),
            ("import Lenis from 'lenis';\n" + both, [], 2),
            ("import Lenis from 'https://cdn.jsdelivr.net/npm/lenis@1/+esm';\n" + both, [], 2),
            (legacy + "import 'https://esm.sh/lenis@1.3.4';\n" + both, [], 2),
            (both, [], 2),  # global / UMD
            ("new f({ duration: 1.2, lerp: 0.1, smoothWheel: true });", [], 2),  # bundler alias
            (legacy + "new Lenis({ duration: 1.2 });", duration, 0),
            (legacy + "new Lenis({ lerp: 0.1 });", lerp, 0),
            ("new Lenis({ duration: 1.2 });", duration, 0),
            ("new Lenis({ lerp: 0.1 });", lerp, 0),
        )
        for source, expected, unread in cases:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(
                    [(v["target"], v["property"], v["value"], v["unit"]) for v in result["values"]],
                    expected,
                )
                self.assertEqual(result["unvalidated"], unread)
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_withholds_variable_motion_override(self):
        src = "const tx={duration:.2};animate('.box',{x:100},{x:tx,duration:1.5})"
        result = recon.recover([src], "c" * 32)
        self.assertEqual(result["values"], [])
        self.assertEqual(result["unvalidated"], 1)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_withholds_object_valued_motion_override(self):
        source = (
            "const subject={repeat:0};"
            "animate(subject,{repeat:1},{duration:1.5,repeat:{duration:.2}});"
            "gsap.to('.box',{duration:.8})"
        )
        result = recon.recover([source], CAPTURE)
        durations = [
            (row["target"], row["value"])
            for row in result["values"]
            if row["property"] == "duration"
        ]
        self.assertEqual(durations, [(".box", 0.8)])
        self.assertEqual(result["unvalidated"], 1)
        self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_withholds_animated_value_transition_overrides(self):
        for transition in ("tx", "(tx)"):
            source = (
                "const tx={duration:.2};"
                f"animate(subject,{{repeat:1}},{{duration:1.5,repeat:{transition}}});"
                "gsap.to('.box',{duration:.8})"
            )
            with self.subTest(transition=transition):
                result = recon.recover([source], CAPTURE)
                durations = [
                    (row["target"], row["value"])
                    for row in result["values"]
                    if row["property"] == "duration"
                ]
                self.assertEqual(durations, [(".box", 0.8)])
                self.assertEqual(result["unvalidated"], 1)
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_reads_motion_keyframes_without_counting_them(self):
        cases = (
            ("animate('.box',{...from,x:100},{duration:1.5})", [], 1),
            ("animate(subject,({repeat:1}),{duration:1.5,repeat:tx})", [], 1),
        )
        for source, expected, unread in cases:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                values = [
                    (row["target"], row["property"], row["value"], row["unit"])
                    for row in result["values"]
                ]
                self.assertEqual(values, expected)
                self.assertEqual(result["unvalidated"], unread)
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_decodes_escaped_motion_keyframes_before_option_collision(self):
        slash = chr(92)
        cases = (
            (f"animate(el,{{{slash}u0064uration:[0,1]}},{{duration:2}})", True),
            (f"animate(el,{{{slash}u{{64}}uration:[0,1]}},{{duration:2}})", True),
            (f"animate(el,{{'d{slash}u0075ration':[0,1]}},{{duration:2}})", True),
            (f"animate(el,{{'{slash}x64uration':[0,1]}},{{duration:2}})", True),
            (f"animate(el,{{'{slash}duration':[0,1]}},{{duration:2}})", True),
            (f"animate(el,{{'{slash}144uration':[0,1]}},{{duration:2}})", True),
            (f"animate(el,{{'dur{slash}\n" + "ation':[0,1]},{duration:2})", True),
            (f"animate(el,{{'repe{slash}x61t':[0,1]}},{{duration:1.5,repeat:tx}})", True),
            (f"animate(el,{{'re{slash}pe{slash}u0061t':[0,1]}},{{duration:1.5,repeat:tx}})", True),
            ("const duration=[0,1];animate(el,{duration},{duration:2})", True),
            ("animate(el,{opacity:[0,1]},{duration:2})", False),
            (f"animate(el,{{{slash}u0064urationX:[0,1]}},{{duration:2}})", False),
        )
        for source, collides in cases:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                durations = [row for row in result["values"] if row["property"] == "duration"]
                self.assertEqual(bool(durations), not collides)
                if collides:
                    self.assertEqual(result["unvalidated"], 1)
                else:
                    self.assertEqual(durations[0]["value"], 2.0)
                    self.assertEqual(result["unvalidated"], 0)
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_numeric_transition_key_on_other_value_keeps_duration(self):
        source = "animate('.box',{x:100},{duration:1.5,repeat:2});gsap.to('.box',{duration:.8})"
        result = recon.recover([source], CAPTURE)
        durations = [
            (row["target"], row["value"])
            for row in result["values"]
            if row["property"] == "duration"
        ]
        self.assertEqual(durations, [(".box", 1.5), (".box", 0.8)])
        self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_publishes_zero_duration_for_falsy_keyframes(self):
        for keyframes in ("null", "false"):
            with self.subTest(keyframes=keyframes):
                result = recon.recover(
                    [f"gsap.to('.box',{{duration:0,x:100,keyframes:{keyframes}}})"], CAPTURE
                )
                self.assertEqual(
                    [(row["property"], row["value"], row["unit"]) for row in result["values"]],
                    [("duration", 0.0, "s")],
                )
                self.assertEqual(result["unvalidated"], 0)
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_withholds_outer_ease_overridden_by_keyframes(self):
        source = (
            "gsap.to('.box',{duration:1,keyframes:{x:[0,100],ease:'none',"
            "easeEach:'none'},ease:'power2.out'})"
        )
        result = recon.recover([source], CAPTURE)
        self.assertEqual(
            [(row["property"], row["value"], row["unit"]) for row in result["values"]],
            [("duration", 1.0, "s")],
        )
        self.assertEqual(result["unvalidated"], 1)
        self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_withholds_outer_ease_for_unresolved_keyframes(self):
        result = recon.recover(
            ["gsap.to('.box',{duration:1,keyframes:frames,ease:'power2.out'})"], CAPTURE
        )
        self.assertEqual([row["property"] for row in result["values"]], ["duration"])
        self.assertEqual(result["unvalidated"], 1)
        self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_keeps_outer_ease_for_non_overriding_keyframes(self):
        for keyframes in ("[{x:100},{x:0}]", "{x:[0,100]}"):
            with self.subTest(keyframes=keyframes):
                result = recon.recover(
                    [f"gsap.to('.box',{{duration:1,keyframes:{keyframes},ease:'power2.out'}})"],
                    CAPTURE,
                )
                self.assertEqual(
                    [(row["property"], row["value"]) for row in result["values"]],
                    [("duration", 1.0), ("ease", "power2.out")],
                )
                self.assertEqual(result["unvalidated"], 0)

        zero = recon.recover(
            ["gsap.to('.box',{duration:0,x:100,keyframes:[{x:100},{x:0}]})"], CAPTURE
        )
        self.assertEqual(zero["values"], [])
        self.assertEqual(zero["unvalidated"], 1)
        self.assertEqual(zero["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_withholds_duration_for_unknown_and_computed_keyframes(self):
        cases = (
            ("animate(subject,{[key]:1},{duration:1.5,repeat:tx})", [], 1),
            ("animate(subject,{...keyframes},{duration:1.5})", [], 1),
            ("animate(el,{['duration']:[0,1]},{duration:2})", [], 1),
            ("animate(el,{[`duration`]:[0,1]},{duration:2})", [], 1),
            ("animate(el,{'duration':[0,1]},{duration:2})", [], 1),
            ("animate(el,{x:[0,1]},{duration:2})", [("unknown", 2.0)], 0),
            ("animate(el,{['x']:[0,1]},{duration:2})", [("unknown", 2.0)], 0),
            ("animate(el,{[`x`]:[0,1]},{duration:2})", [("unknown", 2.0)], 0),
        )
        for source, expected, unread in cases:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                durations = [
                    (row["target"], row["value"])
                    for row in result["values"]
                    if row["property"] == "duration"
                ]
                self.assertEqual(durations, expected)
                self.assertEqual(result["unvalidated"], unread)
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_rows_all_have_matching_spans(self):
        source = (
            '/* 🎈 */e.to(t,{duration:.8,ease:"power2.out"});'
            'e.to(t,{ease:[.4,0,.2,1],scrollTrigger:{start:"top center",end:"+=500",scrub:true}});'
            "e.to(t,{scrollTrigger:{start:100}});"
            'document.body.style.transition="1s ease 300ms";'
            'document.body.style.animation="1s cubic-bezier(0.4,0,0.2,1) both";'
            "new Lenis({lerp:.1});"
        )
        result = recon.recover([source], CAPTURE)
        rows, _ = recon.schema.extract(source)
        self.assertEqual(result["unvalidated"], 1)
        self.assertEqual(result["unmeasured_scripts"], 0)
        self.assertGreater(len(rows), 10)
        self.assertEqual(
            [(r["property"], r["value"], r["unit"], r["span"]) for r in result["values"]],
            [(p, v, u, [a, b]) for _, p, v, u, a, b in rows],
        )

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_recovers_use_scroll_offsets(self):
        source = (
            'useScroll({offset:["start 0.85","start 0.4"]});'
            'motion.useScroll({offset:["start 0.85","start 0.4"]});'
            '(0,motion.useScroll)({offset:["start 0.85","start 0.4"]});'
        )
        result = recon.recover([source], CAPTURE)
        rows, _ = recon.schema.extract(source)
        self.assertEqual([row[2] for row in rows], [["start 0.85", "start 0.4"]] * 3)
        self.assertEqual(result["unvalidated"], 0)
        self.assertEqual(result["unmeasured_scripts"], 0)
        self.assertEqual(
            [
                (r["target"], r["property"], r["value"], r["unit"], r["span"])
                for r in result["values"]
            ],
            [(t, p, v, u, [a, b]) for t, p, v, u, a, b in rows],
        )

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_counts_unread_gsap_options_in_design_summary(self):
        source = "gsap.to('.box', options);"
        result = recon.recover([source], CAPTURE)
        self.assertEqual(result["values"], [])
        self.assertEqual(result["unvalidated"], 1)
        self.assertIn(NONE_VALIDATED, motion_report.design_section({}, result))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_counts_known_calls_with_unread_options_in_design_summary(self):
        for source in ("gsap.timeline(opts)", "ScrollTrigger.create(opts)", "new Lenis(opts)"):
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(result["values"], [])
                self.assertEqual(result["unvalidated"], 1)
                self.assertIn(NONE_VALIDATED, motion_report.design_section({}, result))
        # A string is GSAP's trigger shorthand: nothing is left unread (S1-R6-03).
        result = recon.recover(["ScrollTrigger.create('.trigger')"], CAPTURE)
        self.assertEqual((result["values"], result["unvalidated"]), ([], 0))
        self.assertIn("Script motion values: 0 found.", motion_report.design_section({}, result))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_counts_scroll_trigger_variable_in_design_summary(self):
        source = "gsap.to('.box', {x: 1, scrollTrigger: scrollOptions});"
        result = recon.recover([source], CAPTURE)
        self.assertEqual(result["values"], [])
        self.assertEqual(result["unvalidated"], 1)
        self.assertIn(NONE_VALIDATED, motion_report.design_section({}, result))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_counts_scrolltrigger_create_unread_first_argument(self):
        result = recon.recover(["ScrollTrigger.create(opts,animation)"], CAPTURE)
        self.assertEqual(
            (result["values"], result["unvalidated"], result["unmeasured_scripts"]), ([], 1, 0)
        )
        result = recon.recover(["ScrollTrigger.create(opts)"], CAPTURE)
        self.assertEqual((result["values"], result["unvalidated"]), ([], 1))
        result = recon.recover(
            ["ScrollTrigger.create({trigger:'.pin',scrub:.5},animation)"], CAPTURE
        )
        self.assertIn(
            (".pin", "scrub", 0.5),
            [(row["target"], row["property"], row["value"]) for row in result["values"]],
        )
        result = recon.recover(["ScrollTrigger.create('.pin',animation)"], CAPTURE)
        self.assertEqual(
            (result["values"], result["unvalidated"], result["unmeasured_scripts"]),
            ([], 0, 0),
        )

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_reads_browser_global_scrolltrigger_create_options(self):
        for receiver in ("window", "globalThis", "self"):
            with self.subTest(receiver=receiver):
                result = recon.recover(
                    [f"{receiver}.ScrollTrigger.create(opts,animation)"], CAPTURE
                )
                self.assertEqual(
                    (result["values"], result["unvalidated"], result["unmeasured_scripts"]),
                    ([], 1, 0),
                )
        result = recon.recover(
            ["window.ScrollTrigger.create({trigger:'.pin',scrub:.5},animation)"], CAPTURE
        )
        self.assertIn(
            (".pin", "scrub", 0.5),
            [(row["target"], row["property"], row["value"]) for row in result["values"]],
        )
        self.assertEqual(result["unvalidated"], 0)
        result = recon.recover(
            ["const opts={trigger:'.pin',scrub:.5};window?.ScrollTrigger.create(opts,animation)"],
            CAPTURE,
        )
        self.assertEqual(
            (result["values"], result["unvalidated"], result["unmeasured_scripts"]),
            ([], 1, 0),
        )
        for source in (
            "window.ScrollTrigger.create('.pin',animation)",
            "Mt.ScrollTrigger.create(t,e)",
            "a.window.ScrollTrigger.create(opts,animation)",
        ):
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(
                    (result["values"], result["unvalidated"], result["unmeasured_scripts"]),
                    ([], 0, 0),
                )

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_reads_optional_chain_browser_global_scrolltrigger_options(self):
        for source in (
            "window?.ScrollTrigger.create({trigger:'.pin',scrub:.5})",
            "globalThis?.ScrollTrigger.create({trigger:'.pin',scrub:.5},animation)",
            "self.ScrollTrigger?.create({trigger:'.pin',scrub:.5})",
        ):
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertIn(
                    (".pin", "scrub", 0.5),
                    [(row["target"], row["property"], row["value"]) for row in result["values"]],
                )
                self.assertEqual(result["unvalidated"], 0)
        result = recon.recover(
            ["const opts={trigger:'.pin',scrub:.5};window?.ScrollTrigger.create(opts,animation)"],
            CAPTURE,
        )
        self.assertEqual(
            (result["values"], result["unvalidated"], result["unmeasured_scripts"]),
            ([], 1, 0),
        )
        for source in (
            "a?.window.ScrollTrigger.create(x,{scrub:.5})",
            "Mt.ScrollTrigger.create(x,{scrub:.5})",
            "Mt?.ScrollTrigger.create(x,{scrub:.5})",
        ):
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(
                    (result["values"], result["unvalidated"], result["unmeasured_scripts"]),
                    ([], 0, 0),
                )

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_reads_scrolltrigger_optional_call_options(self):
        result = recon.recover(
            ["const opts={trigger:'.pin',scrub:.5};window?.ScrollTrigger.create?.(opts,animation)"],
            CAPTURE,
        )
        self.assertEqual(
            (result["values"], result["unvalidated"], result["unmeasured_scripts"]),
            ([], 1, 0),
        )
        result = recon.recover(["foo?.bar(x)"], CAPTURE)
        self.assertEqual(
            (result["values"], result["unvalidated"], result["unmeasured_scripts"]),
            ([], 0, 0),
        )

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_reads_animate_optional_call_options(self):
        result = recon.recover(["animate?.(el,{opacity:[0,1]},{duration:2})"], CAPTURE)
        self.assertIn(
            ("unknown", "duration", 2.0),
            [(row["target"], row["property"], row["value"]) for row in result["values"]],
        )

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_total_input_refuses_whole_script_before_launch(self):
        with (
            patch.object(recon, "TOTAL_BYTES", 2 * len(GOOD) - 1),
            patch.object(recon, "_exchange", wraps=recon._exchange) as run,
        ):
            result = recon.recover([GOOD, GOOD], CAPTURE)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(len(result["values"]), 1)
        self.assertEqual(result["unmeasured_scripts"], 1)

    def test_sub_millisecond_budget_counts_script_without_launching_worker(self):
        with patch.object(recon, "_exchange") as worker:
            result = recon.recover([GOOD], CAPTURE, deadline=time.monotonic() + 0.0004)
        worker.assert_not_called()
        self.assertEqual(result["unmeasured_scripts"], 1)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_launch_and_effective_worker_limits(self):
        # An owned diagnostic entry point records limits at the actual parse boundary.
        worker = f"""import resource, runpy
main = runpy.run_path({str(recon.WORKER)!r})['_worker']
def probe(text):
    limits = ('RLIMIT_CPU', 'RLIMIT_AS', 'RLIMIT_NOFILE', 'RLIMIT_FSIZE')
    return text, [resource.getrlimit(getattr(resource, k)) for k in limits]
main.__globals__['extract'] = probe
raise SystemExit(main())
"""
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "probe.py"
            script.write_text(worker)
            real_spawn = subprocess.Popen

            def spawn(argv, **kwargs):
                self.assertEqual(argv[1:], ["-I", "-S", "-B", str(script)])
                self.assertEqual(kwargs["env"], {})
                self.assertEqual(os.listdir(kwargs["cwd"]), [])
                return real_spawn(argv, **kwargs)

            with (
                patch.object(recon, "WORKER", script),
                patch.object(recon.subprocess, "Popen", spawn),
            ):
                _, source, limits = recon._exchange(GOOD, recon.SCRIPT_SECONDS)
            self.assertEqual(source, GOOD.decode())
            memory = [192 * 1024**2] * 2
            if sys.platform == "darwin":
                import resource  # Windows has no resource module; it skips this test

                memory = list(resource.getrlimit(resource.RLIMIT_AS))  # macOS keeps its own
            self.assertEqual(limits, [[1, 1], memory, [0, 0], [0, 0]])

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_lenis_hex_zero_keeps_following_gsap_receipt(self):
        for duration in ("0x0", "0"):
            with self.subTest(duration=duration):
                result = recon.recover(
                    [
                        f"new Lenis({{lerp:.12,duration:{duration}}});"
                        "gsap.to('.box',{duration:.8})"
                    ],
                    CAPTURE,
                )
                self.assertIn(
                    ("duration", 0.8, "s"),
                    [(row["property"], row["value"], row["unit"]) for row in result["values"]],
                )
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_reads_gsap_options_through_optional_receivers(self):
        pairs = (
            ("gsap.to('.box', options)", "gsap?.to('.box', options)"),
            ("gsap.timeline(opts)", "gsap?.timeline(opts)"),
            ("gsap.to('.box', opts)", "gsap?.to?.('.box', opts)"),
            (
                "TweenMax.to('.box', 1, {x: 100, duration: 2})",
                "TweenMax?.to('.box', 1, {x: 100, duration: 2})",
            ),
        )
        for plain, optional in pairs:
            with self.subTest(source=optional):
                control = recon.recover([plain], CAPTURE)
                result = recon.recover([optional], CAPTURE)
                self.assertEqual(control["unvalidated"], 1)
                self.assertEqual(result["unvalidated"], control["unvalidated"])
                self.assertIn(NONE_VALIDATED, motion_report.design_section({}, result))
        for source in ("foo.to('.box', opts)", "foo?.to('.box', opts)"):
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual((result["values"], result["unvalidated"]), ([], 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_reads_optional_indirect_use_scroll_call_with_receipt(self):
        plain = '(0,motion.useScroll)({offset:["start end","end start"]})'
        optional = '(0,motion.useScroll)?.({offset:["start end","end start"]})'
        control = recon.recover([plain], CAPTURE)
        result = recon.recover([optional], CAPTURE)
        self.assertEqual(len(control["values"]), 1)
        self.assertEqual(len(result["values"]), 1)
        self.assertEqual(
            (result["values"][0]["property"], result["values"][0]["value"]),
            (control["values"][0]["property"], control["values"][0]["value"]),
        )
        shifted_span = [x + 2 for x in control["values"][0]["span"]]
        self.assertEqual(result["values"][0]["span"], shifted_span)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_keeps_other_receipts_after_uncalled_indirect_use_scroll(self):
        for ending in ("(0,motion.useScroll)", "f=(0,motion.useScroll)"):
            with self.subTest(ending=ending):
                result = recon.recover([f"gsap.to('.a',{{duration:1}});{ending}"], CAPTURE)
                self.assertEqual(
                    [(row["target"], row["property"], row["value"]) for row in result["values"]],
                    [(".a", "duration", 1.0)],
                )
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_does_not_publish_indirect_factory_use_scroll_offsets(self):
        for invocation in ("factory(0,motion.useScroll)(", "factory(0,motion.useScroll)?.("):
            with self.subTest(invocation=invocation):
                source = (
                    "const factory=()=>()=>{};" + invocation + '{offset:["start end","end start"]})'
                )
                result = recon.recover([source], CAPTURE)
                self.assertNotIn("offset", [row["property"] for row in result["values"]])
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_keeps_genuine_grouped_use_scroll_controls(self):
        sources = (
            '(0,motion.useScroll)({offset:["start end","end start"]})',
            '(0,motion.useScroll)?.({offset:["start end","end start"]})',
            'function f(){return(0,motion.useScroll)({offset:["start end","end start"]})}',
        )
        for source in sources:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual([row["property"] for row in result["values"]], ["offset"])
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_rejects_literal_use_scroll_receivers(self):
        offset = '{offset:["start end","end start"]}'
        rejected = (
            "null?.useScroll(" + offset + ")",
            "null.useScroll(" + offset + ")",
            "undefined.useScroll(" + offset + ")",
            "(0,undefined.useScroll)(" + offset + ")",
            "(0,NaN.useScroll)?.(" + offset + ")",
            "(0,Infinity.useScroll)(" + offset + ")",
        )
        for source in rejected:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(result["values"], [])
                self.assertEqual(result["unvalidated"], 1)
        for source in (
            "useScroll(" + offset + ")",
            "motion.useScroll(" + offset + ")",
            "obj.null.useScroll(" + offset + ")",
        ):
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual([row["property"] for row in result["values"]], ["offset"])
                self.assertEqual(result["unvalidated"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_applies_receiver_rule_to_every_member_call(self):
        offset = '{offset:["start end","end start"]}'
        rejected = (
            ('"s".useScroll(' + offset + ")", "motion.useScroll(" + offset + ")"),
            ("/x/.useScroll(" + offset + ")", "motion.useScroll(" + offset + ")"),
            ("1..useScroll(" + offset + ")", "motion.useScroll(" + offset + ")"),
            ("`t`.useScroll(" + offset + ")", "motion.useScroll(" + offset + ")"),
            ("(null)?.useScroll(" + offset + ")", "motion.useScroll(" + offset + ")"),
            ("(null).useScroll(" + offset + ")", "motion.useScroll(" + offset + ")"),
            ("void 0?.useScroll(" + offset + ")", "motion.useScroll(" + offset + ")"),
            (r"u\u006edefined?.useScroll(" + offset + ")", "motion.useScroll(" + offset + ")"),
            ("null?.to('.box',{duration:2})", "gsap.to('.box',{duration:2})"),
            (
                "null?.animate('.box',{x:1},{duration:2})",
                "animate('.box',{x:1},{duration:2})",
            ),
            ("(null).to('.box',{duration:2})", "gsap.to('.box',{duration:2})"),
        )
        for source, accepted_source in rejected:
            with self.subTest(source=source):
                accepted = recon.recover([accepted_source], CAPTURE)
                self.assertTrue(accepted["values"])
                self.assertEqual(accepted["unvalidated"], 0)
                result = recon.recover([source], CAPTURE)
                self.assertEqual(result["values"], [])
                self.assertEqual(result["unvalidated"], 1)
        controls = (
            "useScroll(" + offset + ")",
            "motion.useScroll(" + offset + ")",
            "obj.null.useScroll(" + offset + ")",
            "this.#null.useScroll(" + offset + ")",
            "gsap.to('.box',{duration:2})",
            "gsap.timeline().to('.box',{duration:2})",
            "tl[0].to('.box',{duration:2})",
        )
        for source in controls:
            with self.subTest(control=source):
                result = recon.recover([source], CAPTURE)
                self.assertTrue(result["values"])
                self.assertEqual(result["unvalidated"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_counts_unvalidated_indirect_use_scroll_calls(self):
        offset = '({offset:["start end","end start"]})'
        sources = (
            "const $factory=()=>()=>{};$factory(0,motion.useScroll)" + offset,
            "const $factory=()=>()=>{};$factory(0,motion.useScroll)?." + offset,
            "const of=()=>()=>{};of(0,motion.useScroll)" + offset,
            "var await=()=>()=>{};await(0,motion.useScroll)" + offset,
            "const obj={return:()=>()=>{}};obj.return(0,motion.useScroll)" + offset,
            "t`x`(0,motion.useScroll)" + offset,
            "if(0,motion.useScroll)" + offset,
        )
        for source in sources:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertNotIn("offset", [row["property"] for row in result["values"]])
                self.assertEqual(result["unvalidated"], 1)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_publishes_dollar_prefixed_indirect_use_scroll(self):
        result = recon.recover(
            [';(0,$motion.useScroll)({offset:["start end","end start"]})'], CAPTURE
        )
        self.assertEqual([row["property"] for row in result["values"]], ["offset"])
        self.assertEqual(result["unvalidated"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_counts_dollar_prefixed_indirect_factory_call(self):
        result = recon.recover(
            ['f(0,$motion.useScroll)({offset:["start end","end start"]})'], CAPTURE
        )
        self.assertEqual(result["values"], [])
        self.assertEqual(result["unvalidated"], 1)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_publishes_export_default_indirect_use_scroll(self):
        result = recon.recover(
            ['export default(0,motion.useScroll)({offset:["start end","end start"]})'],
            CAPTURE,
        )
        self.assertEqual([row["property"] for row in result["values"]], ["offset"])
        self.assertEqual(result["unvalidated"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_classifies_indirect_use_scroll_grouping_context(self):
        offset = '({offset:["start end","end start"]})'
        call = "(0,motion.useScroll)" + offset
        controls = (
            call,
            "x();" + call,
            "a=" + call,
            "x&&" + call,
            "function f(){return(0,motion.useScroll)" + offset + "}",
            "(0,motion.useScroll)?." + offset,
        )
        for source in controls:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual([row["property"] for row in result["values"]], ["offset"])
                self.assertEqual(result["unvalidated"], 0)

        result = recon.recover(["if(true)" + call], CAPTURE)
        self.assertFalse(result["values"])
        self.assertEqual(result["unvalidated"], 1)

        for source in (
            "default" + call,
            "x.default" + call,
            "x#default" + call,
            "x?.default" + call,
        ):
            result = recon.recover([source], CAPTURE)
            self.assertEqual(result["values"], [])
            self.assertEqual(result["unvalidated"], 1)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_does_not_publish_tween_defaults(self):
        source = "gsap.to('.box',{x:100,duration:1,defaults:{duration:2,ease:'linear'}})"
        result = recon.recover([source], CAPTURE)
        self.assertEqual(
            [
                (row["target"], row["property"], row["value"], row["unit"])
                for row in result["values"]
            ],
            [(".box", "duration", 1.0, "s")],
        )
        self.assertEqual(result["unvalidated"], 0)
        self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_counts_keyframed_tween_defaults_as_unvalidated(self):
        source = "gsap.to('.box',{keyframes:[{x:100}],defaults:{duration:2}})"
        result = recon.recover([source], CAPTURE)
        self.assertEqual(result["values"], [])
        self.assertEqual(result["unvalidated"], 1)
        self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_still_publishes_timeline_defaults(self):
        source = "gsap.timeline({defaults:{duration:2}}).to('.box',{x:100})"
        result = recon.recover([source], CAPTURE)
        self.assertEqual(
            [
                (row["target"], row["property"], row["value"], row["unit"])
                for row in result["values"]
            ],
            [("unknown", "duration", 2.0, "s")],
        )
        self.assertEqual(result["unvalidated"], 0)
        self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_reads_timelines_only_on_a_gsap_receiver(self):
        # Anime.js timeline options are milliseconds (round 50, B28): without a `gsap`
        # receiver a timeline, and any call chained on it, is withheld and counted once.
        withheld = (
            (
                'anime.timeline({delay:1000,easing:"easeOutExpo"}).add({targets:".card",opacity:1});',
                1,
            ),
            ('const a = anime; a.timeline({delay:1000,duration:800}).add({targets:".x"});', 1),
            ('anime.timeline({defaults:{duration:800}}).add({targets:".x",opacity:1});', 1),
            ('anime.timeline({duration:750}).add({targets:".a",duration:500,delay:200});', 1),
            ("window.anime?.timeline({delay:1000})", 1),
            ("anime.timeline({scrollTrigger:{trigger:'.a',scrub:1}})", 1),
            ("e.timeline({delay:1})", 1),
            ("gsapx.timeline({delay:1000})", 1),
            ('anime.timeline().to(".x",{duration:800});', 1),
            ('anime.timeline({delay:1000}).to(".a",{x:1}).from(".b",{duration:2});', 2),
            ('a.timeline({delay:1000})\n.from(".b",{duration:2});', 2),
            # Round 51 (B28b): every tween method, and a variable bound to such a timeline,
            # goes through the same receiver gate.
            ('anime.timeline().fromTo(".x",{x:0},{duration:800});', 1),
            ('e.timeline({delay:1}).fromTo(".b",{x:0},{duration:2})', 2),
            ('const tl = anime.timeline(); tl.to(".x",{duration:800});', 1),
            ('let tl; tl = t.timeline(); tl.fromTo(".x",{x:0},{duration:800});', 1),
            ('const g = gsap.timeline(), tl = anime.timeline(); tl.from(".x",{duration:8});', 1),
            ('this.tl = anime.timeline(); this.tl.to(".x",{duration:8}).to(".y",{delay:1});', 2),
        )
        for source, unread in withheld:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(result["values"], [])
                self.assertEqual((result["unvalidated"], result["unmeasured_scripts"]), (unread, 0))
                section = motion_report.recon_section(result)
                self.assertNotIn(" s; capture", section)
                self.assertIn(f"Values that couldn't be validated: {unread}.", section)
        published = (
            ('gsap.timeline({delay:1}).to(".x",{opacity:1});', [("delay", 1.0)]),
            ('gsap.timeline({defaults:{duration:0.5}}).to(".x",{opacity:1});', [("duration", 0.5)]),
            (
                'const tl = gsap.timeline(); tl.to(".x",{opacity:1,duration:0.6});',
                [("duration", 0.6)],
            ),
            ("window.gsap?.timeline({delay:1})", [("delay", 1.0)]),
            (
                'gsap.timeline({delay:1}).to(".x",{x:1}).from(".y",{duration:2})',
                [("delay", 1.0), ("duration", 2.0)],
            ),
            ("gsap.timeline().to('.box',{duration:2})", [("duration", 2.0)]),
            ("tl[0].to('.box',{duration:2})", [("duration", 2.0)]),
            ("e.to(t,{duration:.8})", [("duration", 0.8)]),
            ('gsap.timeline().fromTo(".b",{x:0},{duration:2})', [("duration", 2.0)]),
            (
                'const tl = gsap.timeline(), a = anime.timeline(); tl.to(".x",{duration:0.6});',
                [("duration", 0.6)],
            ),
            ('x == anime.timeline(); x.to(".x",{duration:2});', [("duration", 2.0)]),
            ('a[0] = anime.timeline(); tl[0].to(".x",{duration:2});', [("duration", 2.0)]),
        )
        for source, expected, *unread in published:
            with self.subTest(control=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(
                    [(row["property"], row["value"]) for row in result["values"]], expected
                )
                self.assertEqual(
                    (result["unvalidated"], result["unmeasured_scripts"]), (sum(unread), 0)
                )
        section = motion_report.recon_section(recon.recover([published[0][0]], CAPTURE))
        self.assertIn("unknown delay: 1.0 s; capture", section)
        self.assertIn("Values that couldn't be validated: 0.", section)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_resolves_a_timeline_property_by_its_binding(self):
        # Round 51 (B29): only an invoked `.timeline(` is a timeline factory. A property named
        # `timeline` is a name, so it abstains only when bound to a non-GSAP `.timeline(...)`.
        # Shaped like ThreeJS Starter's src/javascript/World/Transition.js.
        transition = """import gsap from 'gsap';
export default class Transition {
    constructor(_option) {
        this.camera = _option.camera;
        this.timeline = gsap.timeline();
    }
    firstTransition() {
        this.timeline.to(this.camera.position, { z: 1, duration: 2 }, 'firstTransition');
        this.timeline.to(this.light, { intensity: 0.8, duration: 3 }, '<');
        this.timeline.to(this.ambient, { intensity: 0.8, duration: 3 }, '<');
        return this.timeline;
    }
}"""
        cases = (
            (transition, [2.0, 3.0, 3.0], 0),
            (transition.replace("gsap.timeline()", "anime.timeline()"), [], 3),
            ('this.timeline=gsap.timeline();this.timeline.to(".x",{duration:2})', [2.0], 0),
            ('const o={};o.timeline=gsap.timeline();o.timeline.to(".x",{duration:2})', [2.0], 0),
            (
                'this.timeline=gsap.timeline();this.timeline.fromTo(".x",{y:0},{duration:1.5})',
                [1.5],
                0,
            ),
            ('t.timeline.to(".x",{duration:2})', [2.0], 0),
            (
                'this.timeline=gsap.timeline();const tl=this.timeline;tl.to(".x",{duration:2})',
                [2.0],
                0,
            ),
            ('this.timeline=anime.timeline();this.timeline.to(".x",{duration:800})', [], 1),
            ('o.timeline=e.timeline();o.timeline.fromTo(".x",{y:0},{duration:800})', [], 1),
            ('anime.timeline?.().to(".x",{duration:800})', [], 1),
            ('gsap.timeline?.().to(".x",{duration:2})', [2.0], 0),
        )
        for case, (source, durations, unread) in enumerate(cases):
            with self.subTest(case=case):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(
                    [(row["property"], row["value"]) for row in result["values"]],
                    [("duration", value) for value in durations],
                )
                self.assertEqual((result["unvalidated"], result["unmeasured_scripts"]), (unread, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_reads_webpack_scrolltrigger_create_options(self):
        # Round 51 (B28b amendment): the property name `ScrollTrigger` is GSAP evidence on its
        # own, so the timeline gate leaves the common webpack form publishing.
        result = recon.recover(["r.ScrollTrigger.create({trigger:'.a',scrub:1})"], CAPTURE)
        self.assertEqual(
            [(row["property"], row["value"]) for row in result["values"]], [("scrub", 1.0)]
        )
        self.assertEqual((result["unvalidated"], result["unmeasured_scripts"]), (0, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_rejects_non_identifier_indirect_use_scroll_receivers(self):
        calls = (
            '(0,{receiver}.useScroll)?.({{offset:["start end","end start"]}})',
            '(0,{receiver}.useScroll)({{offset:["start end","end start"]}})',
            '(0,{receiver}.useScroll)({{offset:["start end","end start"]}})',
            '(0,{receiver} .useScroll)({{offset:["start end","end start"]}})',
        )
        for receiver, call in zip(('"idle"', '"s"', "/x/", "1"), calls, strict=True):
            with self.subTest(receiver=receiver):
                accepted = recon.recover([call.format(receiver="motion")], CAPTURE)
                self.assertEqual(len(accepted["values"]), 1)
                self.assertEqual(accepted["unvalidated"], 0)
                result = recon.recover([call.format(receiver=receiver)], CAPTURE)
                self.assertEqual(result["values"], [])
                self.assertEqual(result["unvalidated"], 1)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_keeps_identifier_receivers_and_ignores_uncalled_string_receiver(self):
        for receiver in ("$motion", "_m"):
            with self.subTest(receiver=receiver):
                result = recon.recover(
                    [f';(0,{receiver}.useScroll)({{offset:["start end","end start"]}})'], CAPTURE
                )
                self.assertEqual(len(result["values"]), 1)
                self.assertEqual(result["unvalidated"], 0)
        accepted = recon.recover([";(0,motion.useScroll)"], CAPTURE)
        self.assertEqual(accepted["values"], [])
        self.assertEqual(accepted["unvalidated"], 0)
        result = recon.recover([';(0,"s".useScroll)'], CAPTURE)
        self.assertEqual(result["values"], [])
        self.assertEqual(result["unvalidated"], 0)
        escaped = recon.recover(
            [';(0,\\u006dotion.useScroll)({offset:["start end","end start"]})'], CAPTURE
        )
        self.assertEqual(len(escaped["values"]), 1)
        self.assertEqual(escaped["unvalidated"], 0)
        for receiver in ("this", "$motion", "_m"):
            with self.subTest(receiver=receiver):
                valid = recon.recover(
                    [f';(0,{receiver}.useScroll)({{offset:["start end","end start"]}})'], CAPTURE
                )
                self.assertEqual(len(valid["values"]), 1)
                self.assertEqual(valid["unvalidated"], 0)
        for receiver in ("null", "true", "false", "typeof"):
            for call in ("?.(", "("):
                with self.subTest(receiver=receiver, call=call):
                    source = f';(0,{receiver}.useScroll){call}{{offset:["start end","end start"]}})'
                    result = recon.recover([source], CAPTURE)
                    self.assertEqual(result["values"], [])
                    self.assertEqual(result["unvalidated"], 1)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_withholds_zero_top_level_keyframed_duration(self):
        accepted = recon.recover(
            ['gsap.to(".box",{duration:1,keyframes:[{x:100,duration:2}]})'], CAPTURE
        )
        self.assertEqual(accepted["values"][0]["value"], 1.0)
        self.assertEqual(accepted["unvalidated"], 0)

        result = recon.recover(
            ['gsap.to(".box",{duration:0,keyframes:[{x:100,duration:2}]})'], CAPTURE
        )
        self.assertEqual(result["values"], [])
        self.assertEqual(result["unvalidated"], 1)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_counts_only_motion_keyframed_defaults(self):
        accepted = recon.recover(
            ["gsap.to('.box',{keyframes:[{x:100}],defaults:{duration:2,ease:'linear'}})"],
            CAPTURE,
        )
        self.assertEqual(accepted["unvalidated"], 2)

        result = recon.recover(
            [
                "gsap.to('.box',{keyframes:[{x:100}],defaults:{duration:2,immediateRender:false,overwrite:true}})"
            ],
            CAPTURE,
        )
        self.assertEqual(result["unvalidated"], 1)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_ignores_non_motion_keyframed_defaults(self):
        accepted = recon.recover(
            ["gsap.to('.box',{keyframes:[{x:100}],defaults:{duration:2}})"], CAPTURE
        )
        self.assertEqual(accepted["unvalidated"], 1)

        result = recon.recover(
            ["gsap.to('.box',{keyframes:[{x:100}],defaults:{overwrite:true,autoRevert:false}})"],
            CAPTURE,
        )
        self.assertEqual(result["unvalidated"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_plain_zero_and_keyframed_nonzero_durations_remain(self):
        plain = recon.recover(['gsap.to(".box",{duration:0,x:100})'], CAPTURE)
        self.assertEqual(
            [
                (row["target"], row["property"], row["value"], row["unit"])
                for row in plain["values"]
            ],
            [(".box", "duration", 0.0, "s")],
        )
        self.assertEqual(plain["unvalidated"], 0)

        keyed = recon.recover(
            ['gsap.to(".box",{duration:1,keyframes:[{x:100,duration:2}]})'], CAPTURE
        )
        self.assertEqual(keyed["values"][0]["value"], 1.0)
        self.assertEqual(keyed["unvalidated"], 0)

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_withholds_outer_ease_for_unreadable_keyframe_objects(self):
        cases = (
            "{ '0%':{x:0}, '100%':{x:100}, ease:'none' }",
            "{x:[0,100], ...opts}",
            "{x:[0,100], ['ease']:'none'}",
        )
        for keyframes in cases:
            with self.subTest(keyframes=keyframes):
                accepted = recon.recover(
                    [f"gsap.to('.box',{{duration:2,keyframes:{keyframes},ease:'power2.out'}})"],
                    CAPTURE,
                )
                self.assertEqual(
                    [(row["property"], row["value"], row["unit"]) for row in accepted["values"]],
                    [("duration", 2.0, "s")],
                )
                self.assertEqual(accepted["unvalidated"], 1)
                self.assertEqual(accepted["unmeasured_scripts"], 0)

        controls = (
            ("{x:[0,100], ease:'none'}", [("duration", 2.0, "s")], 1),
            ("{x:[0,100]}", [("duration", 2.0, "s"), ("ease", "power2.out", "name")], 0),
        )
        for keyframes, expected, missed in controls:
            with self.subTest(control=keyframes):
                result = recon.recover(
                    [f"gsap.to('.box',{{duration:2,keyframes:{keyframes},ease:'power2.out'}})"],
                    CAPTURE,
                )
                self.assertEqual(
                    [(row["property"], row["value"], row["unit"]) for row in result["values"]],
                    expected,
                )
                self.assertEqual(result["unvalidated"], missed)
                self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_treats_all_numeric_zero_keyframes_as_absent(self):
        for keyframes in ("0.0", ".0", "0e-1", "-0", "(0)", "0"):
            with self.subTest(keyframes=keyframes):
                source = f"gsap.to('.box',{{duration:0,x:100,keyframes:{keyframes}}})"
                accepted = recon.recover([source], CAPTURE)
                self.assertEqual(
                    [(row["property"], row["value"], row["unit"]) for row in accepted["values"]],
                    [("duration", 0.0, "s")],
                )
                self.assertEqual(accepted["unvalidated"], 0)
                self.assertEqual(accepted["unmeasured_scripts"], 0)

        truthy = recon.recover(["gsap.to('.box',{duration:0,x:100,keyframes:[{x:100}]})"], CAPTURE)
        self.assertEqual(truthy["values"], [])
        self.assertEqual(truthy["unvalidated"], 1)
        self.assertEqual(truthy["unmeasured_scripts"], 0)

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_withholds_proto_keyframes_and_falsy_scroll_end(self):
        for spelling in ("__proto__", "'__proto__'"):
            with self.subTest(key=spelling):
                source = (
                    "gsap.to('.box',{duration:2,keyframes:{x:[0,100],"
                    f"{spelling}:{{ease:'none'}}}},ease:'power2.out'}})"
                )
                accepted = recon.recover(
                    ["gsap.to('.box',{duration:2,keyframes:{x:[0,100]},ease:'power2.out'})"],
                    CAPTURE,
                )
                self.assertEqual(accepted["unvalidated"], 0)
                result = recon.recover([source], CAPTURE)
                self.assertEqual(
                    [(row["property"], row["value"]) for row in result["values"]],
                    [("duration", 2.0)],
                )
                self.assertEqual(result["unvalidated"], 1)
                self.assertEqual(result["unmeasured_scripts"], 0)

        for end in ("0", "-0", "0.0", "''"):
            with self.subTest(end=end):
                accepted = recon.recover(
                    ["ScrollTrigger.create({trigger:'.top',endTrigger:'.bottom',end:800})"],
                    CAPTURE,
                )
                self.assertEqual(
                    [(row["property"], row["value"]) for row in accepted["values"]],
                    [("end", 800.0)],
                )
                result = recon.recover(
                    [f"ScrollTrigger.create({{trigger:'.top',endTrigger:'.bottom',end:{end}}})"],
                    CAPTURE,
                )
                self.assertEqual(result["values"], [])
                self.assertEqual(result["unvalidated"], 1)
                self.assertEqual(result["unmeasured_scripts"], 0)

        start = recon.recover(["ScrollTrigger.create({trigger:'.top',start:0})"], CAPTURE)
        self.assertEqual(
            [(row["property"], row["value"]) for row in start["values"]],
            [("start", 0.0)],
        )
        self.assertEqual(start["unvalidated"], 0)
        percentage = recon.recover(
            ["gsap.to('.box',{duration:2,keyframes:{'0%':{x:0},'100%':{x:100}}})"],
            CAPTURE,
        )
        self.assertEqual(
            [(row["property"], row["value"]) for row in percentage["values"]],
            [("duration", 2.0)],
        )
        self.assertEqual(percentage["unvalidated"], 0)
        self.assertEqual(percentage["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_allows_only_safe_member_receiver_chains(self):
        offset = '{offset:["start end","end start"]}'
        rejected = (
            ("null?.a.to('.box',{duration:2})", "gsap?.a.to('.box',{duration:2})"),
            ("(null)?.a.to('.box',{duration:2})", "gsap?.a.to('.box',{duration:2})"),
            ("null?.motion.useScroll(" + offset + ")", "gsap?.motion.useScroll(" + offset + ")"),
            ("void 0?.a.useScroll(" + offset + ")", "gsap?.a.useScroll(" + offset + ")"),
            ("(void 0)?.useScroll(" + offset + ")", "gsap?.useScroll(" + offset + ")"),
            ("if(true)(null)?.to('.box',{duration:2})", "if(true)gsap?.to('.box',{duration:2})"),
            (
                "null?.ScrollTrigger.create({trigger:'.box',end:800})",
                "gsap?.ScrollTrigger.create({trigger:'.box',end:800})",
            ),
            ("\"s\".a.to('.box',{duration:2})", "gsap.a.to('.box',{duration:2})"),
            ("(0, x).to('.box',{duration:2})", "x.to('.box',{duration:2})"),
        )
        for source, accepted_source in rejected:
            with self.subTest(source=source):
                accepted = recon.recover([accepted_source], CAPTURE)
                self.assertTrue(accepted["values"])
                self.assertEqual(accepted["unvalidated"], 0)
                result = recon.recover([source], CAPTURE)
                self.assertEqual(result["values"], [])
                self.assertEqual(result["unvalidated"], 1)
                self.assertEqual(result["unmeasured_scripts"], 0)

        controls = (
            "gsap.to('.box',{duration:2})",
            "gsap.core.to('.box',{duration:2})",
            "gsap.timeline().to('.box',{duration:2})",
            "tl[0].to('.box',{duration:2})",
            "a.b().c[0].to('.box',{duration:2})",
            "obj.null.useScroll(" + offset + ")",
            "this.#null.useScroll(" + offset + ")",
            "motion.useScroll(" + offset + ")",
            "useScroll(" + offset + ")",
            "ScrollTrigger.create({trigger:'.box',end:800})",
            "if(x){gsap.to('.box',{duration:2})}",
        )
        for source in controls:
            with self.subTest(control=source):
                result = recon.recover([source], CAPTURE)
                self.assertTrue(result["values"])
                self.assertEqual(result["unvalidated"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_does_not_reject_unary_void_before_motion_calls(self):
        sources = (
            "void gsap.to('.box',{duration:2})",
            "function f(){return void gsap.to('.box',{duration:2})}",
            "a&&void tl.fromTo('.box',{x:0},{duration:2})",
        )
        for source in sources:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(
                    [(row["property"], row["value"]) for row in result["values"]],
                    [("duration", 2.0)],
                )
                self.assertEqual(result["unvalidated"], 0)
        for source in ("void Array.from(items)",):
            with self.subTest(non_motion=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(result["values"], [])
                self.assertEqual(result["unvalidated"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_keeps_trailing_value_after_large_timeline_chain(self):
        calls = 12_000
        source = (
            "".join(f"gsap.timeline().to('.b{i}',{{x:1}});" for i in range(calls))
            + "gsap.to('.z',{duration:3})"
        )
        self.assertGreaterEqual(len(source), 300_000)
        result = recon.recover([source], CAPTURE)
        self.assertEqual(
            [(row["target"], row["property"], row["value"]) for row in result["values"]],
            [(".z", "duration", 3.0)],
        )
        self.assertEqual(result["unvalidated"], 0)
        self.assertEqual(result["unmeasured_scripts"], 0)

    def worker_rows(self, source):
        result = recon.recover([source], CAPTURE)
        rows = [(row["target"], row["property"], row["value"]) for row in result["values"]]
        return rows, result["unvalidated"], result["unmeasured_scripts"]

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_judges_array_literal_and_computed_key_calls_from_their_own_root(self):
        published = (
            ("const a=[gsap.to('.a',{duration:2})]", [(".a", "duration", 2.0)]),
            ("tl.add([gsap.to('.a',{duration:2})])", [(".a", "duration", 2.0)]),
            ("[ScrollTrigger.create({trigger:'.a',end:800})]", [(".a", "end", 800.0)]),
            ("null[gsap.to('.a',{duration:2})]", [(".a", "duration", 2.0)]),
        )
        for source, rows in published:
            with self.subTest(source=source):
                self.assertEqual(self.worker_rows(source), (rows, 0, 0))
        accepted = "[gsap.to('.a',{duration:2})]"
        self.assertEqual(self.worker_rows(accepted), ([(".a", "duration", 2.0)], 0, 0))
        self.assertEqual(self.worker_rows("[null.to('.a',{duration:2})]"), ([], 1, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_reads_calls_through_index_call_and_keyword_named_member_steps(self):
        box = [(".box", "duration", 2.0)]
        for step in (
            "a?.[0]",
            "f?.()",
            "obj.if()(null)?",
            "obj.while(x)(y)",
            "a?.for(x)",
            "obj.if()",
            "obj.await(x)(null)?",
        ):
            source = step + ".to('.box',{duration:2})"
            with self.subTest(source=source):
                self.assertEqual(self.worker_rows(source), (box, 0, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_keeps_identifier_rooted_receiver_controls_published(self):
        offset = '{offset:["start end","end start"]}'
        box = [(".box", "duration", 2.0)]
        for source, rows in (
            ("gsap.to('.box',{duration:2})", box),
            ("gsap.core.to('.box',{duration:2})", box),
            ("gsap.timeline().to('.box',{duration:2})", box),
            ("tl[0].to('.box',{duration:2})", box),
            ("a.b().c[0].to('.box',{duration:2})", box),
            ("void gsap.to('.box',{duration:2})", box),
            ("function f(){return void gsap.to('.box',{duration:2})}", box),
            ("if(x){gsap.to('.box',{duration:2})}", box),
            ("null[gsap.to('.box',{duration:2})]", box),
            ("ScrollTrigger.create({trigger:'.box',end:800})", [(".box", "end", 800.0)]),
        ):
            with self.subTest(control=source):
                self.assertEqual(self.worker_rows(source), (rows, 0, 0))
        for source in (
            "obj.null.useScroll(" + offset + ")",
            "this.#null.useScroll(" + offset + ")",
            "motion.useScroll(" + offset + ")",
            "useScroll(" + offset + ")",
        ):
            with self.subTest(control=source):
                rows, unvalidated, unmeasured = self.worker_rows(source)
                self.assertEqual([row[1] for row in rows], ["offset"])
                self.assertEqual((unvalidated, unmeasured), (0, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_never_reads_a_parenthesised_group_as_a_receiver_root(self):
        call = ".to('.box',{duration:2})"
        pairs = (
            ("(true?null:gsap)?" + call, "gsap?" + call),
            ("(null&&gsap)?" + call, "gsap?" + call),
            (
                "async function f(){for await (const x of xs)(null)?" + call + "}",
                "async function f(){for await (const x of xs)gsap?" + call + "}",
            ),
            ("if(x)(null)?" + call, "if(x)gsap?" + call),
            ("if(true)(gsap)?" + call, "if(true)gsap?" + call),
            ("(tl)" + call, "tl" + call),
            ("(gsap)" + call, "gsap" + call),
            ("(gsap)?.a" + call, "gsap?.a" + call),
            ("(null)?.a" + call, "gsap?.a" + call),
            ("(void 0)?.x" + call, "gsap?.x" + call),
            ("(0, x)" + call, "x" + call),
            ("let tween=(gsap)" + call, "let tween=gsap" + call),
            ("function f(){return (gsap)" + call + "}", "function f(){return gsap" + call + "}"),
            ("foo();(tl)" + call, "foo();tl" + call),
            ("x=(tl)" + call, "x=tl" + call),
            ("x=(a)(null)?" + call, "x=a(null)?" + call),
            ("function f(){}(gsap)" + call, "function f(){}gsap" + call),
            ("await (null)?" + call, "await gsap?" + call),
            ("function*g(){yield (null)?" + call + "}", "function*g(){yield gsap?" + call + "}"),
            ("for(const k of (null)?" + call + ");", "for(const k of gsap?" + call + ");"),
        )
        for source, accepted in pairs:
            with self.subTest(source=source):
                self.assertEqual(self.worker_rows(accepted), ([(".box", "duration", 2.0)], 0, 0))
                self.assertEqual(self.worker_rows(source), ([], 1, 0))
        self.assertEqual(self.worker_rows("x.from(y)"), ([], 0, 0))
        self.assertEqual(self.worker_rows("(x).from(y)"), ([], 1, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_withholds_calls_in_skipped_receivers_and_boundaries(self):
        rejected = (
            "null?.[gsap.to('.box',{duration:2})]",
            "undefined?.[gsap.to('.box',{duration:2})]",
            "null?.(gsap.to('.box',{duration:2}))",
            "null?.b(gsap.to('.box',{duration:2}))",
            "null?.b.c(gsap.to('.box',{duration:2}))",
            "(null)?.[gsap.to('.box',{duration:2})]",
            "null?.[[gsap.to('.box',{duration:2})]]",
            "let a\n(null)?.to('.box',{duration:2})",
            "let a\n(b).to('.box',{duration:2})",
            "let a\r(null)?.to('.box',{duration:2})",
            "let a\u2028(null)?.to('.box',{duration:2})",
            "let a\u2029(null)?.to('.box',{duration:2})",
            "let a/*\n*/(null)?.to('.box',{duration:2})",
            "x:for(;;){break x\n(null)?.to('.box',{duration:2})}",
            "let a\n[gsap][0].to('.box',{duration:2})",
            "let a\r[gsap][0].to('.box',{duration:2})",
            "let a\u2028[gsap][0].to('.box',{duration:2})",
            "let a\u2029[gsap][0].to('.box',{duration:2})",
            "let a/*\r*/[gsap][0].to('.box',{duration:2})",
            "let a/*\u2028*/[gsap][0].to('.box',{duration:2})",
            "let a/*\u2029*/[gsap][0].to('.box',{duration:2})",
            "const cond=true;cond ? .5.to('.box',{duration:2}) : 0",
            "cond?.5.to('.box',{duration:2})",
            "x.5.to('.box',{duration:2})",
            "x?.5.to('.box',{duration:2})",
        )
        for source in rejected:
            with self.subTest(source=source):
                self.assertEqual(
                    self.worker_rows("gsap.to('.box',{duration:2})"),
                    ([(".box", "duration", 2.0)], 0, 0),
                )
                self.assertEqual(self.worker_rows(source), ([], 1, 0))
        controls = (
            ("a?.[gsap.to('.box',{duration:2})]", [(".box", "duration", 2.0)]),
            ("f?.(gsap.to('.box',{duration:2}))", [(".box", "duration", 2.0)]),
            ("a?.b(gsap.to('.box',{duration:2}))", [(".box", "duration", 2.0)]),
            ("a?.b.c(gsap.to('.box',{duration:2}))", [(".box", "duration", 2.0)]),
            ("null[gsap.to('.box',{duration:2})]", [(".box", "duration", 2.0)]),
            ("[gsap.to('.box',{duration:2})]", [(".box", "duration", 2.0)]),
            ("tl.add([gsap.to('.box',{duration:2})])", [(".box", "duration", 2.0)]),
            ("foo(null?.x, gsap.to('.box',{duration:2}))", [(".box", "duration", 2.0)]),
            ("gsap\n.to('.box',{duration:2})", [(".box", "duration", 2.0)]),
            (
                "gsap.timeline()\n  .to('.box',{duration:2})\n  .to('.c',{duration:3})",
                [(".box", "duration", 2.0), (".c", "duration", 3.0)],
            ),
            ("foo()(gsap.to('.box',{duration:2}))", [(".box", "duration", 2.0)]),
            ("gsap?.to('.box',{duration:2})", [(".box", "duration", 2.0)]),
            ("cond ? gsap.to('.box',{duration:2}) : 0", [(".box", "duration", 2.0)]),
        )
        for source, rows in controls:
            with self.subTest(control=source):
                self.assertEqual(self.worker_rows(source), (rows, 0, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_keeps_trailing_value_after_long_member_chains(self):
        for links in (197, 1_000, 5_000):
            source = "gsap.timeline()" + ".to('.a',{x:1})" * links + ";gsap.to('.z',{duration:3})"
            with self.subTest(links=links):
                self.assertEqual(self.worker_rows(source), ([(".z", "duration", 3.0)], 0, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_withholds_rows_inside_multiline_optional_steps(self):
        withheld = (
            ("null?.\n(gsap.to('.box',{duration:2}))", 1),
            ("null?.\n[gsap.to('.box',{duration:2})]", 1),
            ("null?.b\n(gsap.to('.box',{duration:2}))", 1),
            ("null?.b\n[gsap.to('.box',{duration:2})]", 1),
            ("null?.(new Lenis({lerp:.1,duration:1.6}))", 2),
            ("null?.[new Lenis({lerp:.1})]", 1),
            ("null?.(el.style.transition='opacity 1s ease-in')", 2),
            ("null?.(m.div({transition:{duration:1.5}}))", 1),
            ("null?.(Object.assign(t.style,{transition:'opacity 1s'}))", 1),
            ('null?.((0,motion.useScroll)({offset:["start end","end start"]}))', 1),
            ("null?.[Array.from([]),Object.create(null)]", 0),
            ("null?.[Array.from([]),gsap.to('.box',{duration:2})]", 1),
        )
        for source, missed in withheld:
            with self.subTest(source=source):
                self.assertEqual(self.worker_rows(source), ([], missed, 0))
        controls = (
            ("let a\n[gsap.to('.box',{duration:2})]", [(".box", "duration", 2.0)], 0),
            (
                "import Lenis from 'https://esm.sh/lenis@1.3.4'\n"
                "a?.(new Lenis({lerp:.1,duration:1.6}))",
                [("unknown", "duration", 1.6)],
                1,
            ),
            (
                "a?.(el.style.transition='opacity 1s ease-in')",
                [("unknown", "duration", 1.0), ("unknown", "ease", "ease-in")],
                0,
            ),
            ("a?.[gsap.to('.box',{duration:2})]", [(".box", "duration", 2.0)], 0),
            ("null[gsap.to('.box',{duration:2})]", [(".box", "duration", 2.0)], 0),
            ("[Array.from([]),Object.create(null)]", [], 0),
        )
        for source, rows, missed in controls:
            with self.subTest(control=source):
                self.assertEqual(self.worker_rows(source), (rows, missed, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_withholds_calls_across_line_start_optional_chain_brackets(self):
        tween = "gsap.to('.box',{duration:2})"
        withheld = (
            ("null?.\n(0)\n(" + tween + ")", 1),
            ("null?.a\n()\n(" + tween + ")", 1),
            ("null?.b\n[0]\n[" + tween + "]", 1),
            ("null?.b\n[0][" + tween + "]", 1),
            ("null?.\n[0][" + tween + "]", 1),
            ("null?.b\n()(" + tween + ")", 1),
            ("null?.b\n[0]\n(" + tween + ")", 1),
            ("null?.\n[0]\n.c(" + tween + ")", 1),
            ("null?.b/*\n*/(0)/*\n*/(" + tween + ")", 1),
            ("null?.b\n(0)\n(new Lenis({lerp:.1}))", 1),
            (
                "null?.b\n(0)\n(el.style.transition='opacity 1s ease-in')",
                2,
            ),
        )
        for source, missed in withheld:
            with self.subTest(source=source):
                self.assertEqual(self.worker_rows(source), ([], missed, 0))

        controls = (
            ("a?.b\n(0)\n(" + tween + ")", [], 1),
            ("a?.b(0)\n(" + tween + ")", [(".box", "duration", 2.0)], 0),
            ("a?.b()\n(" + tween + ")", [(".box", "duration", 2.0)], 0),
            ("let a\n[gsap.to('.box',{duration:2})]", [(".box", "duration", 2.0)], 0),
            ("null?.a()\n(" + tween + ")", [], 1),
        )
        for source, rows, missed in controls:
            with self.subTest(control=source):
                self.assertEqual(self.worker_rows(source), (rows, missed, 0))

        offsets = '{offset:["start end","end start"]}'
        published = recon.recover(["a?.((0,motion.useScroll)(" + offsets + "))"], CAPTURE)
        self.assertEqual(
            [(row["property"], row["value"]) for row in published["values"]],
            [("offset", ["start end", "end start"])],
        )
        self.assertEqual((published["unvalidated"], published["unmeasured_scripts"]), (0, 0))
        for source in (
            "null?.((0,motion.useScroll)(" + offsets + "))",
            "null?.[(0,motion.useScroll)(" + offsets + ")]",
        ):
            with self.subTest(use_scroll=source):
                self.assertEqual(self.worker_rows(source), ([], 1, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_optional_rows_count_only_withheld_values_and_keep_row_cap(self):
        tween = "gsap.to('.box',{duration:2})"
        skipped = "null?.[gsap.to('.skip',{duration:2})]"
        accepted = "gsap.to('.box',{duration:2})"
        for count, source in ((255, ";".join([accepted] * 255) + ";" + skipped),):
            with self.subTest(count=count):
                rows, unvalidated, unmeasured = self.worker_rows(source)
                self.assertEqual(len(rows), 255)
                self.assertEqual((unvalidated, unmeasured), (1, 0))

        # Round 32: over-count, never under-count; skipped candidates keep their own counts.
        grouped = (
            ("null?.[(Array).from([])]", 1),
            ("null?.[(Array).from([])," + tween + "]", 2),
            ("null?.[(gsap).to('.box',{duration:2})]", 1),
        )
        for source, counted in grouped:
            with self.subTest(source=source):
                rows, unvalidated, unmeasured = self.worker_rows(source)
                self.assertEqual((rows, unvalidated, unmeasured), ([], counted, 0))

        cap_controls = (
            (";".join([accepted] * 256), ([], 0, 1)),
            (";".join([accepted] * 255) + ";" + skipped + ";" + accepted, ([], 0, 1)),
        )
        for source, expected in cap_controls:
            with self.subTest(cap_control=source[:80]):
                rows, unvalidated, unmeasured = self.worker_rows(source)
                self.assertEqual((rows, unvalidated, unmeasured), expected)

        count_controls = (
            ("(Array).from([])", ([], 1, 0)),
            ("null?.[Array.from([])," + tween + "]", ([], 1, 0)),
        )
        for source, expected in count_controls:
            with self.subTest(count_control=source):
                rows, unvalidated, unmeasured = self.worker_rows(source)
                self.assertEqual((rows, unvalidated, unmeasured), expected)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_counts_calls_under_uncertain_optional_chains(self):
        tween = "gsap.to('.box',{duration:2})"
        sources = (
            ("(x)?.(" + tween + ")", 1),
            ("(0,x.cb)?.(" + tween + ")", 1),
            ("(gsap)?.[" + tween + "]", 1),
            ("(x)?.[(gsap).to('.box',{duration:2})]", 1),
            ("(0,x.cb)?.((gsap).to('.box',{duration:2}))", 1),
            ("a?.b\n(0)\n(" + tween + ")", 1),
            ("a?.b\n(0)\n(new Lenis(opts))", 1),
            ("(x)?.[(gsap).to('.box',{duration:2})]", 1),
            ("a?.b\n[0]\n[" + tween + "]", 1),
            ("make()?.(" + tween + ")", 0),
        )
        for source, counted in sources:
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                expected = [(".box", "duration", 2.0)] if source.startswith("make()") else []
                self.assertEqual(
                    [(row["target"], row["property"], row["value"]) for row in result["values"]],
                    expected,
                )
                self.assertEqual(
                    (result["unvalidated"], result["unmeasured_scripts"]),
                    (counted, 0),
                )

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_ends_style_values_at_optional_bracket_close(self):
        source = "a?.[el.style.transition='opacity 1s ease-in']"
        accepted = recon.recover([source], CAPTURE)
        self.assertEqual(
            [(row["property"], row["value"]) for row in accepted["values"]],
            [("duration", 1.0), ("ease", "ease-in")],
        )
        self.assertEqual((accepted["unvalidated"], accepted["unmeasured_scripts"]), (0, 0))
        changed = source.replace("a?.[", "null?.[", 1)
        rejected = recon.recover([changed], CAPTURE)
        self.assertEqual(rejected["values"], [])
        self.assertEqual((rejected["unvalidated"], rejected["unmeasured_scripts"]), (2, 0))
        paren = recon.recover(["null?.(el.style.transition='opacity 1s ease-in')"], CAPTURE)
        self.assertEqual(
            (rejected["values"], rejected["unvalidated"]),
            (paren["values"], paren["unvalidated"]),
        )

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_memoizes_optional_skip_walk_for_large_script(self):
        calls = ",".join(['gsap.to(".box",opts)'] * 6000)
        source = "(" * 220 + calls + ")" * 220 + ';gsap.to(".box",{duration:2})'
        result = recon.recover([source], CAPTURE)
        self.assertEqual(
            [(row["property"], row["value"]) for row in result["values"]],
            [("duration", 2.0)],
        )
        self.assertEqual(result["unvalidated"], 6000)
        self.assertEqual(result["unmeasured_scripts"], 0)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_optional_skip_control_600_calls(self):
        calls = ",".join(['gsap.to(".box",opts)'] * 600)
        source = "(" * 22 + calls + ")" * 22 + ';gsap.to(".box",{duration:2})'
        result = recon.recover([source], CAPTURE)
        self.assertEqual(
            [(row["property"], row["value"]) for row in result["values"]],
            [("duration", 2.0)],
        )
        self.assertEqual(result["unvalidated"], 600)
        self.assertEqual(result["unmeasured_scripts"], 0)

    def test_optional_skip_bracket_verdict_walk_is_bounded_by_groups(self):
        from piggyback import _motion_extract

        calls = 6_000
        quoted_source = (
            '"null?.a"' + ".m(gsap.to('.box',opts))" * calls + ";gsap.to('.z',{duration:2})"
        )
        source = "null?.a" + ".m(gsap.to('.box',opts))" * calls + ";gsap.to('.z',{duration:2})"
        nested_calls = 1_500
        nested_source = "f(gsap.to('.b',o)," * nested_calls + "0" + ")" * nested_calls
        skipped_nested_source = "null?.(" + nested_source + ")"
        scan = _Scan(source)
        groups = sum(word in ("(", "[") for word in scan.w)
        original = _Scan.rejects_optional_bracket
        original_step = _Scan.receiver_step
        walked = visits = 0

        def counted(self, opening):
            nonlocal walked
            walked += 1
            return original(self, opening)

        def counted_step(self, end):
            nonlocal visits
            visits += 1
            return original_step(self, end)

        with (
            patch.object(_motion_extract._Scan, "rejects_optional_bracket", counted),
            patch.object(_motion_extract._Scan, "receiver_step", counted_step),
        ):
            rows, missed = scan.run()

        quoted_scan = _Scan(quoted_source)
        quoted_rows, quoted_missed = quoted_scan.run()
        self.assertEqual(
            [(row[0], row[1], row[2]) for row in quoted_rows], [(".z", "duration", 2.0)]
        )
        self.assertEqual(quoted_missed, 6000)
        self.assertEqual([(row[0], row[1], row[2]) for row in rows], [(".z", "duration", 2.0)])
        self.assertEqual(missed, 6000)
        self.assertLessEqual(walked, 2 * groups)
        self.assertLessEqual(visits, 4 * len(scan.w))

        for nested_input in (nested_source, skipped_nested_source):
            nested_scan = _Scan(nested_input)
            nested_groups = sum(word in ("(", "[") for word in nested_scan.w)
            walked = 0
            with patch.object(_motion_extract._Scan, "rejects_optional_bracket", counted):
                nested_rows, nested_missed = nested_scan.run()
            self.assertEqual(nested_rows, [])
            self.assertEqual(nested_missed, nested_calls)
            self.assertLessEqual(walked, 2 * nested_groups)

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_keeps_trailing_value_after_8000_optional_receiver_prefixes(self):
        quoted = '"null?.a"' + ".m(gsap.to('.box',opts))" * 8_000 + ";gsap.to('.box',{duration:2})"
        self.assertEqual(self.worker_rows(quoted), ([(".box", "duration", 2.0)], 8_000, 0))
        source = "null?.a" + ".m(gsap.to('.box',opts))" * 8_000 + ";gsap.to('.box',{duration:2})"
        self.assertEqual(self.worker_rows(source), ([(".box", "duration", 2.0)], 8_000, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_optional_chain_left_operand_spellings_keep_counts(self):
        tween = "gsap.to('.box',{duration:2})"
        unread_options = "gsap.to('.box',options)"
        cases = (
            ("null?.(" + unread_options + ")", 1),
            ("undefined?.(" + unread_options + ")", 1),
            ("(x)?.null?.(" + tween + ")", 1),
            ("obj.null?.(" + tween + ")", 0),
            ("(null)?.(" + tween + ")", 1),
            ("make()?.(" + tween + ")", 0),
            ("let a\n[" + tween + "]", 0),
            ("((undefined)=>undefined?.(" + tween + "))(()=>{})", 1),
        )
        for source, count in cases:
            with self.subTest(source=source):
                rows, missed, unmeasured = self.worker_rows(source)
                publishes = source.startswith(("make()", "obj.null", "let a"))
                expected = [(".box", "duration", 2.0)] if publishes else []
                self.assertEqual((rows, missed, unmeasured), (expected, count, 0))

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_css_style_writes_only_publish_strings(self):
        object_writes = (
            "el.style.transition={duration:2}",
            "Object.assign(el.style,{transition:{duration:2}})",
            "Object.assign(el.style,{}, {transition:{duration:2}})",
            "Object.assign(el,{style:{transition:{duration:2}}})",
            "el.style.setProperty('transition',{duration:2})",
        )
        for source in object_writes:
            with self.subTest(source=source):
                self.assertEqual(self.worker_rows(source), ([], 1, 0))

        string_writes = (
            "el.style.transition='opacity 1s ease-in'",
            "el.style.transition=`opacity 1s ease-in`",
            "Object.assign(el.style,{transition:'opacity 1s ease-in'})",
            "Object.assign(el,{style:{transition:'opacity 1s ease-in'}})",
            "el.style.setProperty('transition','opacity 1s ease-in')",
            "el.style.setProperty('transition',`opacity 1s ease-in`)",
        )
        expected = (
            [("unknown", "duration", 1.0), ("unknown", "ease", "ease-in")],
            0,
            0,
        )
        for source in string_writes:
            with self.subTest(string=source):
                self.assertEqual(self.worker_rows(source), expected)

        for source in (
            "el.style.color='red'",
            "el.style.setProperty(name,'opacity 1s ease-in')",
            "el.style.setProperty('color','red')",
        ):
            with self.subTest(ignored=source):
                self.assertEqual(self.worker_rows(source), ([], 0, 0))

        self.assertEqual(
            self.worker_rows("m.div({transition:{duration:2}})"),
            ([("unknown", "duration", 2.0)], 0, 0),
        )

    @unittest.skipIf(
        sys.platform == "win32",
        "the recon worker needs POSIX resource limits; REA, which feeds it, "
        "isn't verified on Windows yet",
    )
    def test_real_worker_css_setters_read_only_string_values(self):
        object_rhs = (
            "const x={};const el=document.createElement('div');"
            "x?.[el.style.transition={duration:2}]"
        )
        no_chain_object = "el.style.transition={duration:2}"
        array_rhs = "el.style.animation=[1,2]"
        for source in (object_rhs, no_chain_object, array_rhs):
            with self.subTest(source=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(result["values"], [])
                self.assertEqual(result["unvalidated"], 1)
                self.assertEqual(result["unmeasured_scripts"], 0)

        for source in (
            "x?.[el.style.transition='opacity 1s ease-in']",
            "el.style.transition='opacity 1s ease-in'",
        ):
            with self.subTest(control=source):
                result = recon.recover([source], CAPTURE)
                self.assertEqual(
                    [(row["property"], row["value"], row["unit"]) for row in result["values"]],
                    [("duration", 1.0, "s"), ("ease", "ease-in", "name")],
                )
                self.assertEqual((result["unvalidated"], result["unmeasured_scripts"]), (0, 0))

        result = recon.recover(["animate(el,{x:1},{duration:2})"], CAPTURE)
        self.assertEqual(
            [(row["property"], row["value"], row["unit"]) for row in result["values"]],
            [("duration", 2.0, "s")],
        )
        self.assertEqual((result["unvalidated"], result["unmeasured_scripts"]), (0, 0))
        # Round 40, B7: animate() takes no `transition` option, so that object is counted.
        self.assertEqual(
            self.worker_rows("animate(el,{x:1},{transition:{duration:2}})"), ([], 1, 0)
        )

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_css_writes_require_one_whole_literal(self):
        forms = (
            lambda value: f"el.style.transition={value}",
            lambda value: f"Object.assign(el.style,{{transition:{value}}})",
            lambda value: f"Object.assign(el,{{style:{{transition:{value}}}}})",
            lambda value: f"el.style.setProperty('transition',{value})",
        )
        rejected = (
            "'opacity 1s ease-in'+x",
            "'opacity 1s ease-in'||x",
            "'opacity 1s ease-in'&&''",
            "'opacity 1s ease-in'.slice(1)",
            "flag?'opacity 1s ease-in':'opacity 2s ease-out'",
        )
        for form in forms:
            for literal in (
                "'opacity 1s ease-in'",
                "`opacity 1s ease-in`",
                " /* gap */ `opacity 1s ease-in`",
                "/* before */ 'opacity 1s ease-in'",
            ):
                accepted = recon.recover([form(literal)], CAPTURE)
                self.assertEqual(
                    [(r["property"], r["value"], r["unit"]) for r in accepted["values"]],
                    [("duration", 1.0, "s"), ("ease", "ease-in", "name")],
                )
                self.assertEqual((accepted["unvalidated"], accepted["unmeasured_scripts"]), (0, 0))
            for value in rejected:
                source = form(value)
                with self.subTest(source=source):
                    result = recon.recover([source], CAPTURE)
                    self.assertEqual(result["values"], [])
                    self.assertEqual((result["unvalidated"], result["unmeasured_scripts"]), (1, 0))
        spaced = recon.recover(["el.style.transition = /* gap */ `opacity 1s ease-in`"], CAPTURE)
        self.assertEqual(
            [(r["property"], r["value"]) for r in spaced["values"]],
            [("duration", 1.0), ("ease", "ease-in")],
        )
        self.assertEqual((spaced["unvalidated"], spaced["unmeasured_scripts"]), (0, 0))
        named = recon.recover(["el.style.setProperty(`transition`, `opacity 1s ease-in`)"], CAPTURE)
        self.assertEqual(
            [(r["property"], r["value"]) for r in named["values"]],
            [("duration", 1.0), ("ease", "ease-in")],
        )
        self.assertEqual((named["unvalidated"], named["unmeasured_scripts"]), (0, 0))
        for source in (
            "null?.style.setProperty('transition','opacity 1s ease-in')",
            "null?.style.transition='opacity 1s ease-in'",
        ):
            skipped = recon.recover([source], CAPTURE)
            self.assertEqual(skipped["values"], [])
            self.assertEqual((skipped["unvalidated"], skipped["unmeasured_scripts"]), (2, 0))
        self.assertEqual(
            [
                (row["property"], row["value"])
                for row in recon.recover(["m.div({transition:{duration:2}})"], CAPTURE)["values"]
            ],
            [("duration", 2.0)],
        )

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_style_owner_is_local_and_object_fields_are_scanned_once(self):
        cases = (
            ("h('div',{style:{transition:{duration:2}}})", [], 1),
            ("h('div',{...props,style:{transition:{duration:2}}})", [], 1),
            ("h('div',{id,style:{transition:{duration:2}}})", [], 1),
            ("h('div',{a:f(),style:{transition:{duration:2}}})", [], 1),
        )
        for source, expected, unread in cases:
            with self.subTest(source=source):
                self.assertEqual(self.worker_rows(source), (expected, unread, 0))
        wide = "h('div',{" + ",".join(f"k{i}:{{transition:{{}}}}" for i in range(6000))
        wide += "});gsap.to('.box',{duration:2})"
        original = _Scan.items
        calls = 0

        def counted(scan, group):
            nonlocal calls
            calls += 1
            return original(scan, group)

        with patch.object(_Scan, "items", counted):
            rows, missed = _Scan(wide).run()
        self.assertEqual([(r[0], r[1], r[2]) for r in rows], [(".box", "duration", 2.0)])
        # No `k:{transition:{}}` owner has Motion evidence, so each is counted (round 37, B4).
        self.assertEqual(missed, 6000)
        # Linear in the field count: style_field asks items() once per field (round 36, B1).
        self.assertLessEqual(calls, 2 * 6000 + 20)

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_style_fields_keep_their_own_token_check(self):
        css = "'opacity 1s ease-in'"
        unreadable = (
            # A later spread, duplicate or computed key can replace the transition.
            'function F(e){return(0,r.jsx)("div",{style:{transition:"opacity 300ms ease-in",'
            "...e.style},children:e.children})}",
            'function Fade(props){return React.createElement("div",{className:"fade",'
            'style:{opacity:props.in?1:0,transition:"opacity 300ms ease-in",...props.style}},'
            "props.children)}",
            f"h('div',{{style:{{transition:{css},transition:x}}}})",
            f"h('div',{{style:{{transition:{css},...s}}}})",
            f"h('div',{{style:{{transition:{css},[k]:x}}}})",
            f"const el=document.body;Object.assign(el,{{style:{{transition:{css},...s}}}})",
            "h('div',{...props,style:{transition:{duration:2}}})",
            "h('div',{id,style:{transition:{duration:2}}})",
            "h('div',{a:f(),style:{transition:{duration:2}}})",
        )
        for source in unreadable:
            with self.subTest(source=source):
                self.assertEqual(self.worker_rows(source), ([], 1, 0))
        self.assertEqual(
            self.worker_rows(f"h('div',{{style:{{transition:{css}}}}})"),
            ([("unknown", "duration", 1.0), ("unknown", "ease", "ease-in")], 0, 0),
        )

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_reads_motion_transition_props_on_any_receiver(self):
        eased = [("unknown", "ease", "easeOut"), ("unknown", "duration", 2.0)]
        two_seconds = [("unknown", "duration", 2.0)]
        cases = (
            ("m.div({transition:{duration:2}})", two_seconds),
            ("motion.div({transition:{duration:2}})", two_seconds),
            ('jsx(motion.div,{animate:{x:100},transition:{ease:"easeOut",duration:2}})', eased),
            ('(0,i.jsx)(o.P.div,{animate:{x:100},transition:{ease:"easeOut",duration:2}})', eased),
            (
                "React.createElement(motion.div,{animate:{x:100},transition:{duration:2}})",
                two_seconds,
            ),
            ("jsx(m.div,{animate:{x:100},transition:{duration:2}})", two_seconds),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(self.worker_rows(source), (expected, 0, 0))
        # A style field is CSS and never goes to Motion.
        self.assertEqual(self.worker_rows("h('div',{style:{transition:{duration:2}}})"), ([], 1, 0))
        # A transition expression that is not one whole object is counted, not read.
        self.assertEqual(
            self.worker_rows("m.div({transition:{duration:2} && {duration:3}})"), ([], 1, 0)
        )

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_reads_transition_object_only_with_motion_evidence(self):
        eased = [("unknown", "ease", "easeOut"), ("unknown", "duration", 2.0)]
        two_seconds = [("unknown", "duration", 2.0)]
        published = (
            ("M0 m.div call", "m.div({transition:{duration:2}})", two_seconds),
            ("M1 motion.div call", "motion.div({transition:{duration:2}})", two_seconds),
            (
                "M2 jsx(motion.div)",
                'jsx(motion.div,{animate:{x:100},transition:{ease:"easeOut",duration:2}})',
                eased,
            ),
            (
                "M3 minified o.P.div",
                '(0,i.jsx)(o.P.div,{animate:{x:100},transition:{ease:"easeOut",duration:2}})',
                eased,
            ),
            (
                "M4 createElement(motion.div)",
                "React.createElement(motion.div,{animate:{x:100},transition:{duration:2}})",
                two_seconds,
            ),
            (
                "M5 jsx(m.div)",
                "jsx(m.div,{animate:{x:100},transition:{duration:2}})",
                two_seconds,
            ),
            (
                "variants entry",
                "jsx(motion.div,{variants:{show:{opacity:1,transition:{duration:0.3}}}})",
                [("unknown", "duration", 0.3)],
            ),
            (
                "animate value",
                "jsx(motion.div,{animate:{x:100,transition:{duration:1}}})",
                [("unknown", "duration", 1.0)],
            ),
            (
                "MotionConfig",
                "jsx(MotionConfig,{transition:{duration:0.3},children:c})",
                [("unknown", "duration", 0.3)],
            ),
            # Round 38, B5: Motion callees, tags, layout values and seconds that stay read.
            (
                "namespaced MotionConfig",
                "jsx(fm.MotionConfig,{transition:{duration:1},"
                "children:jsx(fm.motion.div,{animate:{opacity:1}})})",
                [("unknown", "duration", 1.0)],
            ),
            (
                "minified MotionConfig",
                "(0,i.jsx)(s.MotionConfig,{transition:{duration:0.3},children:c})",
                [("unknown", "duration", 0.3)],
            ),
            (
                # An unrecognized component, so `layout:true` is the only Motion evidence.
                "layout true",
                "(0,i.jsx)(o.P.div,{layout:true,transition:{duration:.3}})",
                [("unknown", "duration", 0.3)],
            ),
            (
                "layout !0",
                "jsx(o,{layout:!0,transition:{duration:0.4}})",
                [("unknown", "duration", 0.4)],
            ),
            (
                "layout position",
                'jsx(o,{layout:"position",transition:{duration:0.4}})',
                [("unknown", "duration", 0.4)],
            ),
            (
                "m.div with animate",
                "m.div({animate:{x:1},transition:{duration:2}})",
                two_seconds,
            ),
            (
                "zero duration",
                "jsx(motion.div,{transition:{duration:0}})",
                [("unknown", "duration", 0.0)],
            ),
            (
                "marquee",
                'jsx(motion.div,{animate:{x:-100},transition:{duration:40,repeat:Infinity,ease:"linear"}})',
                [("unknown", "duration", 40.0), ("unknown", "ease", "linear")],
            ),
            # Round 39, B6: a Motion component's props are Motion seconds at any magnitude.
            (
                "LOOP 120s motion.div",
                "jsx(motion.div,{animate:{rotate:360},"
                "transition:{duration:120,repeat:Infinity,ease:'linear'}})",
                [("unknown", "duration", 120.0), ("unknown", "ease", "linear")],
            ),
            (
                "ms duration",
                "jsx(motion.div,{animate:{x:1},transition:{duration:300}})",
                [("unknown", "duration", 300.0)],
            ),
            (
                "ms delay",
                "jsx(motion.div,{animate:{x:1},transition:{duration:0.3,delay:200}})",
                [("unknown", "duration", 0.3), ("unknown", "delay", 200.0)],
            ),
            (
                "ms repeatDelay",
                "jsx(motion.div,{animate:{x:1},transition:{duration:0.3,repeatDelay:500}})",
                [("unknown", "duration", 0.3)],
            ),
            (
                "animate value in motion.div",
                "jsx(motion.div,{animate:{x:1,transition:{duration:120}}})",
                [("unknown", "duration", 120.0)],
            ),
            (
                "variants entry in motion.div",
                "jsx(motion.div,{variants:{show:{x:1,transition:{duration:120}}}})",
                [("unknown", "duration", 120.0)],
            ),
            (
                "MotionConfig 120s",
                "jsx(MotionConfig,{transition:{duration:120},children:c})",
                [("unknown", "duration", 120.0)],
            ),
            (
                "TR cond layout",
                'jsx(motion.tr,{layout:reduce?false:"position",layoutDependency:order,'
                "transition:{duration:.3}})",
                [("unknown", "duration", 0.3)],
            ),
            ("motion.stop", "jsx(motion.stop,{transition:{duration:2}})", two_seconds),
            (
                "motion.dialog",
                "jsx(motion.dialog,{transition:{duration:0.3}})",
                [("unknown", "duration", 0.3)],
            ),
            # Weak evidence reads only times below 10.
            (
                "LAYOUT x o.P.div",
                '(0,i.jsx)(o.P.div,{layout:"x",transition:{duration:.3}})',
                [("unknown", "duration", 0.3)],
            ),
            (
                "layout y",
                '(0,i.jsx)(o.P.div,{layout:"y",transition:{duration:.3}})',
                [("unknown", "duration", 0.3)],
            ),
            (
                "CTL o.P.div 0.3",
                "(0,i.jsx)(o.P.div,{animate:{opacity:1},transition:{duration:.3}})",
                [("unknown", "duration", 0.3)],
            ),
            (
                "weak 9.5",
                "(0,i.jsx)(o.P.div,{animate:{x:1},transition:{duration:9.5}})",
                [("unknown", "duration", 9.5)],
            ),
            # Round 40, B7: animate()'s own options stay read; the call form is weak evidence.
            (
                "CTL animate opts",
                "animate(el,{x:1},{duration:0.4})",
                [("unknown", "duration", 0.4)],
            ),
        )
        for name, source, expected in published:
            with self.subTest(published=name):
                self.assertEqual(self.worker_rows(source), (expected, 0, 0))
        w1 = "h('div',{style:{" + ",".join("transition:{}" for _ in range(6000)) + "}})"
        self.assertEqual(
            self.worker_rows(w1 + ";gsap.to('.b',{duration:2})"),
            ([(".b", "duration", 2.0)], 1, 0),
        )
        # MapLibre/Mapbox style transitions are milliseconds, not Motion seconds.
        abstained = (
            (
                "MapLibre setStyle",
                "map.setStyle({version:8,sources:{},layers:[],transition:{duration:300,delay:0}})",
            ),
            (
                "MapLibre const style",
                "const s={version:8,transition:{duration:300,delay:0},sources:{},layers:[]};"
                "map.setStyle(s)",
            ),
            ("plain options", "const opts={transition:{duration:300}}"),
            ("X1 && expression", "m.div({transition:{duration:2} && {duration:3}})"),
            # Round 38, B5: millisecond libraries and receivers that are not Motion.
            (
                "Plotly.animate",
                "Plotly.animate('myDiv',{data:[{y:[1,2]}]},"
                "{transition:{duration:500},frame:{duration:500,redraw:false}})",
            ),
            (
                "minified o().animate",
                "o().animate(e,t,{transition:{duration:750},frame:{duration:750}})",
            ),
            (
                "Plotly slider, zero ms",
                "Plotly.animate(gd,[l],{mode:'immediate',transition:{duration:0},frame:{duration:0}})",
            ),
            (
                "MapLibre receiver m",
                "function theme(m){m.setStyle({version:8,sources:{},layers:[],"
                "transition:{duration:300,delay:0}})}",
            ),
            (
                "MapLibre receiver m, zero ms",
                "function theme(m){m.setStyle({version:8,transition:{duration:0,delay:0}})}",
            ),
            ("context m.Provider, zero ms", "jsx(m.Provider,{value:v,transition:{duration:0}})"),
            ("Nuxt layout", "export default {layout:'blog',transition:{duration:300}}"),
            ("Nuxt layout, zero ms", "export default {layout:'blog',transition:{duration:0}}"),
            (
                "Moti",
                "jsx(MotiView,{from:{opacity:0},animate:{opacity:1},"
                "transition:{type:'timing',duration:350}})",
            ),
            # Round 39, B6: shared vocabulary only, with a time of 10 or more.
            (
                "VUE initial 50ms",
                "const m={initial:{opacity:0,x:10,transition:{duration:50}},enter:{opacity:1,x:0}}",
            ),
            ("PLOTLY named 50", "(0,r.animate)(gd,f,{transition:{duration:50}})"),
            (
                "MOTI 80",
                "jsx(MotiView,{from:{opacity:0},animate:{opacity:1},"
                "transition:{type:'timing',duration:80}})",
            ),
            (
                "LOOP 120s o.P.div",
                "(0,i.jsx)(o.P.div,{animate:{rotate:360},"
                "transition:{duration:120,repeat:1/0,ease:'linear'}})",
            ),
            (
                "CTL o.P.div 40",
                "(0,i.jsx)(o.P.div,{animate:{x:-100},transition:{duration:40,repeat:1/0}})",
            ),
            ("weak 10", "(0,i.jsx)(o.P.div,{animate:{x:1},transition:{duration:10}})"),
            (
                "weak delay 10",
                "(0,i.jsx)(o.P.div,{animate:{x:1},transition:{duration:0.3,delay:10}})",
            ),
            (
                "WEAK repeatDelay 10",
                "(0,i.jsx)(o.P.div,{animate:{x:1},transition:{duration:.3,repeatDelay:10}})",
            ),
            # Round 40, B7: Motion's animate() has no `transition` option (motion-dom 12.43.0
            # AnimationOptions); one there is Plotly's, in milliseconds. Reverses round 38.
            ("bare animate", "animate(el,{x:1},{transition:{duration:1}})"),
            ("motion.animate", "motion.animate(el,{x:1},{transition:{duration:1}})"),
            ("webpack animate", "(0,r.animate)(el,{x:1},{transition:{duration:1}})"),
            (
                "PLOTLY require 5ms",
                "const {animate}=require('plotly.js');"
                "animate(gd,f,{transition:{duration:5},frame:{duration:30}})",
            ),
            ("PLOTLY webpack no frame", "(0,r.animate)(gd,f,{transition:{duration:5}})"),
            (
                "PLOTLY webpack 5ms",
                "(0,r.animate)(gd,f,{transition:{duration:5,easing:'linear'},"
                "frame:{duration:30,redraw:!1}})",
            ),
            # Motion has no m.div({...}) call form; react-pose's posed.div(config) is milliseconds.
            (
                "POSE m.div call 200",
                "const B=m.div({enter:{opacity:1},exit:{opacity:0,transition:{duration:200}}})",
            ),
        )
        for name, source in abstained:
            with self.subTest(abstained=name):
                self.assertEqual(self.worker_rows(source), ([], 1, 0))

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_animate_options_follow_the_two_tier_rule(self):
        # Round 46, B22: animate()'s own options take B6's tiers. An `animate` imported from
        # Motion is tier S (seconds, no cutoff); any other animate() is tier W (< 10 only).
        moofx = "moofx(nodes).animate('background-color', '#ffa', {duration: 500})"
        motion = "import { animate } from 'motion';"
        quick = (  # motion.dev/docs/quick-start
            "animate(cube.rotation,{ y: rad(360), z: rad(360) },"
            '{ duration: 10, repeat: Infinity, ease: "linear" })'
        )
        quick_rows = [("unknown", "duration", 10.0), ("unknown", "ease", "linear")]
        published = (
            (
                "S framer-motion 500",
                "import {animate} from 'framer-motion'; animate(el,{opacity:1},{duration:500})",
                [("unknown", "duration", 500.0)],
            ),
            # 10 or more, so a fall to tier W fails (round 47, Sol S1-R47-MOTION-IMPORT-CONTROL).
            (
                "S motion 12",
                "import {animate} from 'motion'; animate(el,{opacity:1},{duration:12})",
                [("unknown", "duration", 12.0)],
            ),
            # Round 47, B23: Motion's quick-start (motion.dev/docs/quick-start) imports from a CDN.
            (
                "S jsdelivr quick-start",
                'import { animate, scroll } from "https://cdn.jsdelivr.net/npm/motion@latest/+esm";'
                "animate(cube.rotation,{ y: 1, z: 1 },"
                '{ duration: 10, repeat: Infinity, ease: "linear" })',
                [("unknown", "duration", 10.0), ("unknown", "ease", "linear")],
            ),
            (
                "S unpkg framer-motion dist",
                "import {animate} from 'https://unpkg.com/framer-motion@11.0.3/dist/es/index.mjs';"
                "animate(el,{x:1},{duration:300})",
                [("unknown", "duration", 300.0)],
            ),
            (
                "S esm.sh motion version",
                "import {animate} from 'https://esm.sh/motion@12.23.0';animate(el,{x:1},{duration:20})",
                [("unknown", "duration", 20.0)],
            ),
            (
                "S motion/react minified 120",
                'import{stagger,animate}from"motion/react";animate(el,{x:1},{duration:120})',
                [("unknown", "duration", 120.0)],
            ),
            (
                "S default and named, delay 200",
                "import m,{animate} from 'motion';animate(el,{x:1},{duration:0.3,delay:200})",
                [("unknown", "duration", 0.3), ("unknown", "delay", 200.0)],
            ),
            (
                "W bare 0.4",
                "animate(el,{opacity:1},{duration:0.4})",
                [("unknown", "duration", 0.4)],
            ),
            ("W bare 9.5", "animate(el,{x:1},{duration:9.5})", [("unknown", "duration", 9.5)]),
            # Round 49, B25: Motion's other documented bindings are tier S too: the UMD
            # global destructured, called as a member, or imported as a namespace.
            ("S UMD Motion newline", "const { animate, scroll } = Motion\n" + quick, quick_rows),
            ("S UMD window.Motion", "const { animate } = window.Motion;" + quick, quick_rows),
            (
                "S UMD globalThis.Motion EOF",
                f"function f(){{{quick}}}\nvar {{ animate }} = globalThis.Motion",
                quick_rows,
            ),
            ("S Motion.animate", "Motion." + quick, quick_rows),
            ("S window.Motion.animate", "window.Motion." + quick, quick_rows),
            ("S globalThis.Motion.animate", "globalThis.Motion." + quick, quick_rows),
            ("S namespace motion", 'import * as M from "motion";M.' + quick, quick_rows),
            (
                "S namespace CDN",
                'import * as Motion2 from "https://cdn.jsdelivr.net/npm/motion@latest/+esm";'
                "Motion2." + quick,
                quick_rows,
            ),
            (
                "S namespace framer-motion",
                "import * as fm from 'framer-motion';fm." + quick,
                quick_rows,
            ),
            # motion-dom 12.43.0 clamps a spring's duration to 10 s; a tween's is not clamped.
            (
                "S spring 0.8",
                motion + 'animate(el,{x:1},{type:"spring",duration:0.8,bounce:0})',
                [("unknown", "duration", 0.8)],
            ),
            (
                "S spring 10",
                motion + 'animate(el,{x:1},{type:"spring",duration:10})',
                [("unknown", "duration", 10.0)],
            ),
            (
                "S tween 20",
                motion + "animate(el,{x:1},{duration:20})",
                [("unknown", "duration", 20.0)],
            ),
            # Round 50, B27: Terser's join_vars puts the UMD binding first in a joined declaration.
            (
                "S UMD joined const",
                "const { animate, scroll } = Motion, cube = makeCube();\n" + quick,
                quick_rows,
            ),
            ("S UMD joined let", "let {animate} = window.Motion,c=1;" + quick, quick_rows),
            (
                "S UMD joined var",
                "var {scroll,animate}=globalThis.Motion,\ncube=makeCube()\n" + quick,
                quick_rows,
            ),
            # Its lower clamp, 0.01 s, plays as written; a tween has no clamp at all.
            (
                "S spring 0.01",
                motion + 'animate(el,{x:1},{type:"spring",duration:0.01})',
                [("unknown", "duration", 0.01)],
            ),
            (
                "S tween 0.001",
                motion + "animate(el,{x:1},{duration:0.001})",
                [("unknown", "duration", 0.001)],
            ),
            # Without `type` Motion plays a tween of the stated duration, spring keys or not
            # (motion-dom 12.43.0 JSAnimation.mjs:63-66, AsyncMotionValueAnimation.mjs:22).
            (
                "S bounce tween 20",
                motion + "animate(el,{x:1},{bounce:0.2,duration:20})",
                [("unknown", "duration", 20.0)],
            ),
            (
                "S visualDuration tween 20",
                motion + "animate(el,{x:1},{visualDuration:1,duration:20})",
                [("unknown", "duration", 20.0)],
            ),
        )
        for name, source, expected in published:
            with self.subTest(published=name):
                self.assertEqual(self.worker_rows(source), (expected, 0, 0))
        abstained = (
            ("MOOFX README", moofx),
            ("W bare 10", "animate(el,{x:1},{duration:10})"),
            ("W bare delay 200", "animate(el,{x:1},{duration:0.3,delay:200})"),
            ("W bare repeatDelay 10", "animate(el,{x:1},{duration:0.3,repeatDelay:10})"),
            ("W motion.animate 500", "motion.animate(el,{x:1},{duration:500})"),
            ("other module", "import {animate} from 'moofx'; animate(el,{x:1},{duration:500})"),
            (
                "CDN other package",
                "import {animate} from 'https://cdn.jsdelivr.net/npm/moofx/+esm';"
                "animate(el,{x:1},{duration:500})",
            ),
            (
                "CDN look-alike motion-foo",
                "import {animate} from 'https://cdn.jsdelivr.net/npm/motion-foo/+esm';"
                "animate(el,{x:1},{duration:500})",
            ),
            (
                "CDN look-alike motionx",
                "import {animate} from 'https://esm.sh/motionx@1.0.0';animate(el,{x:1},{duration:500})",
            ),
            (
                "CDN other host",
                "import {animate} from 'https://cdn.example/npm/motion/+esm';"
                "animate(el,{x:1},{duration:500})",
            ),
            ("renamed", "import {animate as a} from 'motion'; animate(el,{x:1},{duration:500})"),
            ("re-export", "export {animate} from 'motion'; animate(el,{x:1},{duration:500})"),
            # Round 49, B25: look-alikes of the Motion bindings stay tier W.
            ("UMD other global", "const {animate} = Moofx;animate(el,{x:1},{duration:10})"),
            (
                "UMD member of Motion",
                "const {animate} = Motion.foo;animate(el,{x:1},{duration:10})",
            ),
            (
                "UMD continued on the next line",
                "const {animate} = Motion\n.foo\nanimate(el,{x:1},{duration:10})",
            ),
            ("member of another global", "Moofx.animate(el,{x:1},{duration:10})"),
            ("member of xMotion", "xMotion.animate(el,{x:1},{duration:10})"),
            ("member of foo.Motion", "foo.Motion.animate(el,{x:1},{duration:10})"),
            (
                "private field Motion",
                "class A{#Motion;f(){this.#Motion.animate(el,{x:1},{duration:10})}}",
            ),
            (
                "namespace as a member",
                'import * as M from "motion";foo.M.animate(el,{x:1},{duration:10})',
            ),
            (
                "namespace other module",
                'import * as M from "moofx";M.animate(el,{x:1},{duration:10})',
            ),
            (
                "namespace other name",
                'import * as M from "motion";N.animate(el,{x:1},{duration:10})',
            ),
            ("MOOFX 3.2.0 bare", "animate(t,{x:1},{duration:500})"),
            # A spring's duration above 10 s is clamped by Motion, so it is not what plays.
            (
                "spring 20",
                motion + 'animate(el,{filter:"blur(0)"},{type:"spring",duration:20,bounce:0})',
            ),
            ("UMD spring 20", 'Motion.animate(el,{x:1},{type:"spring",duration:20})'),
            (
                "transition spring 20",
                'jsx(motion.div,{animate:{x:1},transition:{type:"spring",duration:20}})',
            ),
            # `inherit` can merge a parent's `type: "spring"` (resolve-transition.mjs:7-9).
            (
                "inherit bounce 20",
                "jsx(motion.div,{animate:{x:1},transition:{inherit:true,bounce:0.3,duration:20}})",
            ),
            # Round 50, B27: and to 0.01 s at the bottom (spring.mjs:26,55).
            ("spring 0.009", motion + 'animate(el,{x:1},{type:"spring",duration:0.009})'),
            (
                "transition spring 0.001",
                'jsx(motion.div,{animate:{x:1},transition:{type:"spring",duration:0.001}})',
            ),
            # A comma ends the UMD binding only between declarators of its own declaration.
            (
                "UMD joined other global",
                "const { animate } = Moofx, cube = makeCube();\nanimate(el,{x:1},{duration:10})",
            ),
            (
                "UMD comma in a call",
                "f({animate} = Motion, cube)\nanimate(el,{x:1},{duration:10})",
            ),
            (
                "UMD comma, no declaration",
                "x = {animate} = Motion, cube = makeCube();\nanimate(el,{x:1},{duration:10})",
            ),
            # `in` and `instanceof` after a line break continue the expression (no ASI).
            (
                "UMD continued by instanceof",
                "const {animate} = Motion\ninstanceof X;animate(el,{x:1},{duration:10})",
            ),
            (
                "UMD continued by in",
                "const {animate} = Motion\nin X;animate(el,{x:1},{duration:10})",
            ),
            # A Motion animate() whose options are a variable has options this cannot read.
            (
                "options variable",
                motion + 'const transition = { duration: 0.8 };animate(".box",{x:100},transition)',
            ),
            ("options variable member", "Motion.animate(el,{x:1},transition)"),
        )
        for name, source in abstained:
            with self.subTest(abstained=name):
                self.assertEqual(self.worker_rows(source), ([], 1, 0))
        # Spring keys without `type` are a tween: `mass` is unread, the duration is not clamped.
        self.assertEqual(
            self.worker_rows(motion + "animate(el,{x:1},{mass:1,duration:20})"),
            ([("unknown", "duration", 20.0)], 1, 0),
        )
        # Unrecognised callers with an options variable, and no options at all, stay uncounted.
        for source in (
            'const transition = { duration: 0.8 };animate(".box",{x:100},transition)',
            "Moofx.animate(el,{x:1},transition)",
            motion + "animate(el,keyframes)",
        ):
            with self.subTest(uncounted=source):
                self.assertEqual(self.worker_rows(source), ([], 0, 0))
        # The Motion import vouches for the bare call only, never a member `.animate(`.
        self.assertEqual(
            self.worker_rows(
                "import {animate} from 'motion'; animate(el,{opacity:1},{duration:0.5});" + moofx
            ),
            ([("unknown", "duration", 0.5)], 1, 0),
        )
        # The webpack-qualified call keeps its current behaviour: not a call this reads.
        self.assertEqual(self.worker_rows("(0,r.animate)(e,{opacity:1},{duration:.3})"), ([], 0, 0))

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_nested_transition_needs_its_enclosing_props_to_survive(self):
        # Round 41, B8: a caller's `animate`/`style` replaces the whole object, so a spread,
        # computed or duplicate key in any enclosing object up to the props is one unread.
        css = '"opacity 300ms ease-in"'
        abstained = (
            (
                "CSS trailing spread",
                f'React.createElement("div",{{style:{{transition:{css}}},...props}})',
            ),
            (
                "CSS leading spread",
                f'React.createElement("div",{{...props,style:{{transition:{css}}}}})',
            ),
            (
                "MOTION trailing spread",
                "React.createElement(motion.div,{animate:{opacity:1,transition:{duration:.2}},...props})",
            ),
            (
                "MOTION leading spread",
                "React.createElement(motion.div,{...props,animate:{opacity:1,transition:{duration:.2}}})",
            ),
            (
                "MOTION jsx trailing",
                "(0,i.jsx)(o.P.div,{animate:{opacity:1},transition:{duration:.3},...e})",
            ),
            (
                "MOTION top-level transition trailing",
                "React.createElement(motion.div,{transition:{duration:.2},...props})",
            ),
            (
                "variants entry, spread props",
                "createElement(motion.div,{variants:{a:{transition:{duration:.2}}},...props})",
            ),
            (
                "variants entry, spread variants",
                "createElement(motion.div,{variants:{a:{transition:{duration:.2}},...more}})",
            ),
            (
                "animate value, duplicate key",
                "jsx(motion.div,{animate:{transition:{duration:.2}},animate:x})",
            ),
            (
                "style object, computed key",
                f'React.createElement("div",{{style:{{transition:{css}}},[k]:x}})',
            ),
            # Tier W compares the magnitude: a negative delay is not below 10 (Opus S1-R41-L02).
            (
                "weak negative delay",
                "(0,i.jsx)(o.P.div,{animate:{x:1},transition:{duration:0.3,delay:-300}})",
            ),
        )
        for name, source in abstained:
            with self.subTest(abstained=name):
                self.assertEqual(self.worker_rows(source), ([], 1, 0))
        published = (
            (
                "CSS style object",
                f'React.createElement("div",{{className:"fade",style:{{transition:{css}}}}})',
                [("unknown", "duration", 0.3), ("unknown", "ease", "ease-in")],
            ),
            (
                "MOTION animate value",
                "React.createElement(motion.div,{animate:{opacity:1,transition:{duration:.2}},id:i})",
                [("unknown", "duration", 0.2)],
            ),
            (
                "variants entry",
                "createElement(motion.div,{variants:{a:{transition:{duration:.2}},b:{x:1}}})",
                [("unknown", "duration", 0.2)],
            ),
            (
                "weak small negative delay",
                "(0,i.jsx)(o.P.div,{animate:{x:1},transition:{duration:0.3,delay:-0.1}})",
                [("unknown", "duration", 0.3), ("unknown", "delay", -0.1)],
            ),
        )
        for name, source, expected in published:
            with self.subTest(published=name):
                self.assertEqual(self.worker_rows(source), (expected, 0, 0))

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_nested_value_publishes_only_from_known_safe_props(self):
        # Round 42, B9: quoted and shorthand props are safe; every enclosing literal is judged,
        # and only element props (or a lone argument) publish. A merge call is one unread.
        css = '"opacity 300ms ease-in"'
        css_rows = [("unknown", "duration", 0.3), ("unknown", "ease", "ease-in")]
        motion_rows = [("unknown", "duration", 0.2)]
        published = (
            (
                "O1 aria-hidden style",
                f'(0,r.jsx)("div",{{"aria-hidden":!0,className:"x",style:{{transition:{css}}}}})',
                css_rows,
            ),
            (
                "O2 data-state style",
                f'jsx("div",{{"data-state":s,style:{{transition:{css}}}}})',
                css_rows,
            ),
            (
                "O3 aria-label animate",
                'jsx(motion.div,{"aria-label":"x",animate:{opacity:1,transition:{duration:.2}}})',
                motion_rows,
            ),
            (
                "O4 data-id variants",
                'jsx(motion.div,{"data-id":1,variants:{a:{transition:{duration:.2}}}})',
                motion_rows,
            ),
            ("O5 shorthand id style", f'h("div",{{id,style:{{transition:{css}}}}})', css_rows),
            (
                "O0 control no hyphen",
                f'(0,r.jsx)("div",{{className:"x",style:{{transition:{css}}}}})',
                css_rows,
            ),
            (
                "S1c slotProps no spread",
                f"jsx(Slider,{{slotProps:{{thumb:{{style:{{transition:{css}}}}}}}}})",
                css_rows,
            ),
            # Round 42, B10: a merge's last argument publishes, judged up to the props.
            (
                "S2c Object.assign nothing after",
                "React.createElement(motion.div,"
                "Object.assign({},{animate:{opacity:1,transition:{duration:.2}}}))",
                motion_rows,
            ),
            (
                "_objectSpread third argument",
                f"_objectSpread(_objectSpread({{}},props),{{}},{{style:{{transition:{css}}}}})",
                css_rows,
            ),
        )
        for name, source, expected in published:
            with self.subTest(published=name):
                self.assertEqual(self.worker_rows(source), (expected, 0, 0))
        abstained = (
            (
                "S1 slotProps spread",
                f"jsx(Slider,{{slotProps:{{thumb:{{style:{{transition:{css}}}}}}},...props}})",
            ),
            (
                "S2 Object.assign animate",
                "React.createElement(motion.div,"
                "Object.assign({animate:{opacity:1,transition:{duration:.2}}},props))",
            ),
            (
                "S2s Object.assign style",
                f'React.createElement("div",Object.assign({{style:{{transition:{css}}}}},props))',
            ),
            (
                "S2x _extends style",
                f'React.createElement("div",_extends({{style:{{transition:{css}}}}},props))',
            ),
            ("getter", f"jsx(C,{{style:{{transition:{css}}},get style(){{return {{}}}}}})"),
            # Round 42 amendment: Object.assign publishes only its last argument.
            (
                "Object.assign literal not last",
                "Object.assign(el,{style:{transition:'opacity 1s ease-in'}},more)",
            ),
        )
        for name, source in abstained:
            with self.subTest(abstained=name):
                self.assertEqual(self.worker_rows(source), ([], 1, 0))

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_merge_helpers_publish_only_their_last_argument_up_to_the_props(self):
        # Round 42, B10: compiler merge helpers. A literal publishes only as a merge's last
        # argument, and the merge is judged again where it sits, up to the element props.
        css_rows = [("unknown", "duration", 0.3), ("unknown", "ease", "ease-in")]
        published = (
            # TypeScript 5.9.3 transpileModule, target ES5, classic JSX
            'var a3 = React.createElement("div", __assign({}, props, { style: { transition: "opacity 300ms ease-in" } }));',  # noqa: E501
            'var o2 = __assign(__assign({}, defaults), { style: { transition: "opacity 300ms ease-in" } });',  # noqa: E501
            # TypeScript 5.9.3 transpileModule, target ES2017, classic JSX
            'const a3 = React.createElement("div", Object.assign({}, props, { style: { transition: "opacity 300ms ease-in" } }));',  # noqa: E501
            'const o2 = Object.assign(Object.assign({}, defaults), { style: { transition: "opacity 300ms ease-in" } });',  # noqa: E501
            # TypeScript 5.9.3 transpileModule, target ES5, automatic JSX
            'var a3 = _jsx("div", __assign({}, props, { style: { transition: "opacity 300ms ease-in" } }));',  # noqa: E501
            'var o2 = __assign(__assign({}, defaults), { style: { transition: "opacity 300ms ease-in" } });',  # noqa: E501
            # esbuild 0.28.1 transform, --target=es2017, classic JSX
            'const a3 = /* @__PURE__ */ React.createElement("div", __spreadProps(__spreadValues({}, props), { style: { transition: "opacity 300ms ease-in" } }));',  # noqa: E501
            'const o2 = __spreadProps(__spreadValues({}, defaults), { style: { transition: "opacity 300ms ease-in" } });',  # noqa: E501
            # esbuild 0.28.1 transform, --target=es2017, automatic JSX
            'const a3 = /* @__PURE__ */ jsx("div", __spreadProps(__spreadValues({}, props), { style: { transition: "opacity 300ms ease-in" } }));',  # noqa: E501
            'const o2 = __spreadProps(__spreadValues({}, defaults), { style: { transition: "opacity 300ms ease-in" } });',  # noqa: E501
            # Babel 7 classic JSX, hand-written from its documented _extends output
            'React.createElement("div", _extends({}, props, {style:{transition:"opacity 300ms ease-in"}}))',  # noqa: E501
            # A merge that is a field value is judged with that object, up to the props.
            'jsx(C,{slotProps:Object.assign({},{style:{transition:"opacity 300ms ease-in"}})})',
        )
        for source in published:
            with self.subTest(published=source):
                self.assertEqual(self.worker_rows(source), (css_rows, 0, 0))
        abstained = (
            # TypeScript 5.9.3 transpileModule, target ES5, classic JSX
            'var a1 = React.createElement("div", __assign({}, props, { style: { transition: "opacity 300ms ease-in" } }, more));',  # noqa: E501
            'var a2 = React.createElement("div", __assign({ style: { transition: "opacity 300ms ease-in" } }, props));',  # noqa: E501
            'var o1 = __assign(__assign(__assign({}, defaults), { style: { transition: "opacity 300ms ease-in" } }), overrides);',  # noqa: E501
            # TypeScript 5.9.3 transpileModule, target ES2017, classic JSX
            'const a1 = React.createElement("div", Object.assign({}, props, { style: { transition: "opacity 300ms ease-in" } }, more));',  # noqa: E501
            'const a2 = React.createElement("div", Object.assign({ style: { transition: "opacity 300ms ease-in" } }, props));',  # noqa: E501
            'const o1 = Object.assign(Object.assign(Object.assign({}, defaults), { style: { transition: "opacity 300ms ease-in" } }), overrides);',  # noqa: E501
            # TypeScript 5.9.3 transpileModule, target ES5, automatic JSX
            'var a1 = _jsx("div", __assign({}, props, { style: { transition: "opacity 300ms ease-in" } }, more));',  # noqa: E501
            'var a2 = _jsx("div", __assign({ style: { transition: "opacity 300ms ease-in" } }, props));',  # noqa: E501
            'var o1 = __assign(__assign(__assign({}, defaults), { style: { transition: "opacity 300ms ease-in" } }), overrides);',  # noqa: E501
            # esbuild 0.28.1 transform, --target=es2017, classic JSX
            'const a1 = /* @__PURE__ */ React.createElement("div", __spreadValues(__spreadProps(__spreadValues({}, props), { style: { transition: "opacity 300ms ease-in" } }), more));',  # noqa: E501
            'const a2 = /* @__PURE__ */ React.createElement("div", __spreadValues({ style: { transition: "opacity 300ms ease-in" } }, props));',  # noqa: E501
            'const o1 = __spreadValues(__spreadProps(__spreadValues({}, defaults), { style: { transition: "opacity 300ms ease-in" } }), overrides);',  # noqa: E501
            # esbuild 0.28.1 transform, --target=es2017, automatic JSX
            'const a1 = /* @__PURE__ */ jsx("div", __spreadValues(__spreadProps(__spreadValues({}, props), { style: { transition: "opacity 300ms ease-in" } }), more));',  # noqa: E501
            'const a2 = /* @__PURE__ */ jsx("div", __spreadValues({ style: { transition: "opacity 300ms ease-in" } }, props));',  # noqa: E501
            'const o1 = __spreadValues(__spreadProps(__spreadValues({}, defaults), { style: { transition: "opacity 300ms ease-in" } }), overrides);',  # noqa: E501
            # Babel 7 classic JSX, hand-written from its documented _extends output
            'React.createElement("div", _extends({}, props, {style:{transition:"opacity 300ms ease-in"}}, more))',  # noqa: E501
            # The merge's object is replaceable by the props spread (mutant 10).
            'jsx(C,{slotProps:Object.assign({},{style:{transition:"opacity 300ms ease-in"}}),...props})',  # noqa: E501
            # B9 row S2t (round-42/hv42.py)
            "React.createElement(motion.div,Object.assign({transition:{duration:.2}},props))",
        )
        for source in abstained:
            with self.subTest(abstained=source):
                self.assertEqual(self.worker_rows(source), ([], 1, 0))

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_transition_is_guarded_from_its_own_literal(self):
        # Round 42, B11: the guard starts at the literal holding a read CSS transition, so a
        # style value that is itself a merge call is judged too (round 35 B1, compiled).
        css_rows = [("unknown", "duration", 0.3), ("unknown", "ease", "ease-in")]
        published = (
            # TypeScript 5.9.3 transpileModule, target ES5, classic JSX
            'var b2 = React.createElement("div", { style: __assign(__assign({}, base), { transition: "opacity 300ms ease-in" }) });',  # noqa: E501
            'var b4 = React.createElement("div", __assign({}, props, { style: __assign(__assign({}, base), { transition: "opacity 300ms ease-in" }) }));',  # noqa: E501
            # TypeScript 5.9.3 transpileModule, target ES2017, classic JSX
            'const b2 = React.createElement("div", { style: Object.assign(Object.assign({}, base), { transition: "opacity 300ms ease-in" }) });',  # noqa: E501
            'const b4 = React.createElement("div", Object.assign({}, props, { style: Object.assign(Object.assign({}, base), { transition: "opacity 300ms ease-in" }) }));',  # noqa: E501
            # TypeScript 5.9.3 transpileModule, target ES5, automatic JSX
            'var b2 = _jsx("div", { style: __assign(__assign({}, base), { transition: "opacity 300ms ease-in" }) });',  # noqa: E501
            'var b4 = _jsx("div", __assign({}, props, { style: __assign(__assign({}, base), { transition: "opacity 300ms ease-in" }) }));',  # noqa: E501
            # esbuild 0.28.1 transform, --target=es2017, classic JSX
            'const b2 = /* @__PURE__ */ React.createElement("div", { style: __spreadProps(__spreadValues({}, base), { transition: "opacity 300ms ease-in" }) });',  # noqa: E501
            'const b4 = /* @__PURE__ */ React.createElement("div", __spreadProps(__spreadValues({}, props), { style: __spreadProps(__spreadValues({}, base), { transition: "opacity 300ms ease-in" }) }));',  # noqa: E501
            # esbuild 0.28.1 transform, --target=es2017, automatic JSX
            'const b2 = /* @__PURE__ */ jsx("div", { style: __spreadProps(__spreadValues({}, base), { transition: "opacity 300ms ease-in" }) });',  # noqa: E501
            'const b4 = /* @__PURE__ */ jsx("div", __spreadProps(__spreadValues({}, props), { style: __spreadProps(__spreadValues({}, base), { transition: "opacity 300ms ease-in" }) }));',  # noqa: E501
            # Mutant-10 row without the props spread
            'jsx(C,{style:Object.assign({},{transition:"opacity 300ms ease-in"})})',
        )
        for source in published:
            with self.subTest(published=source):
                self.assertEqual(self.worker_rows(source), (css_rows, 0, 0))
        abstained = (
            # TypeScript 5.9.3 transpileModule, target ES5, classic JSX
            'var b1 = React.createElement("div", { style: __assign({ transition: "opacity 300ms ease-in" }, base) });',  # noqa: E501
            'var b3 = React.createElement("div", __assign({ style: __assign(__assign({}, base), { transition: "opacity 300ms ease-in" }) }, props));',  # noqa: E501
            'var m1 = React.createElement(motion.div, { animate: __assign({ transition: { duration: 0.3, ease: "easeIn" } }, a) });',  # noqa: E501
            'var m2 = React.createElement(motion.div, __assign({ animate: __assign(__assign({}, a), { transition: { duration: 0.3, ease: "easeIn" } }) }, props));',  # noqa: E501
            'var m3 = React.createElement(motion.div, { transition: __assign({ duration: 0.3, ease: "easeIn" }, base) });',  # noqa: E501
            'var m4 = React.createElement(motion.div, __assign({}, props, { animate: __assign(__assign({}, a), { transition: { duration: 0.3, ease: "easeIn" } }) }));',  # noqa: E501
            # TypeScript 5.9.3 transpileModule, target ES2017, classic JSX
            'const b1 = React.createElement("div", { style: Object.assign({ transition: "opacity 300ms ease-in" }, base) });',  # noqa: E501
            'const b3 = React.createElement("div", Object.assign({ style: Object.assign(Object.assign({}, base), { transition: "opacity 300ms ease-in" }) }, props));',  # noqa: E501
            'const m1 = React.createElement(motion.div, { animate: Object.assign({ transition: { duration: 0.3, ease: "easeIn" } }, a) });',  # noqa: E501
            'const m2 = React.createElement(motion.div, Object.assign({ animate: Object.assign(Object.assign({}, a), { transition: { duration: 0.3, ease: "easeIn" } }) }, props));',  # noqa: E501
            'const m3 = React.createElement(motion.div, { transition: Object.assign({ duration: 0.3, ease: "easeIn" }, base) });',  # noqa: E501
            'const m4 = React.createElement(motion.div, Object.assign({}, props, { animate: Object.assign(Object.assign({}, a), { transition: { duration: 0.3, ease: "easeIn" } }) }));',  # noqa: E501
            # TypeScript 5.9.3 transpileModule, target ES5, automatic JSX
            'var b1 = _jsx("div", { style: __assign({ transition: "opacity 300ms ease-in" }, base) });',  # noqa: E501
            'var b3 = _jsx("div", __assign({ style: __assign(__assign({}, base), { transition: "opacity 300ms ease-in" }) }, props));',  # noqa: E501
            'var m1 = _jsx(motion.div, { animate: __assign({ transition: { duration: 0.3, ease: "easeIn" } }, a) });',  # noqa: E501
            'var m2 = _jsx(motion.div, __assign({ animate: __assign(__assign({}, a), { transition: { duration: 0.3, ease: "easeIn" } }) }, props));',  # noqa: E501
            'var m3 = _jsx(motion.div, { transition: __assign({ duration: 0.3, ease: "easeIn" }, base) });',  # noqa: E501
            'var m4 = _jsx(motion.div, __assign({}, props, { animate: __assign(__assign({}, a), { transition: { duration: 0.3, ease: "easeIn" } }) }));',  # noqa: E501
            # esbuild 0.28.1 transform, --target=es2017, classic JSX
            'const b1 = /* @__PURE__ */ React.createElement("div", { style: __spreadValues({ transition: "opacity 300ms ease-in" }, base) });',  # noqa: E501
            'const b3 = /* @__PURE__ */ React.createElement("div", __spreadValues({ style: __spreadProps(__spreadValues({}, base), { transition: "opacity 300ms ease-in" }) }, props));',  # noqa: E501
            'const m1 = /* @__PURE__ */ React.createElement(motion.div, { animate: __spreadValues({ transition: { duration: 0.3, ease: "easeIn" } }, a) });',  # noqa: E501
            'const m2 = /* @__PURE__ */ React.createElement(motion.div, __spreadValues({ animate: __spreadProps(__spreadValues({}, a), { transition: { duration: 0.3, ease: "easeIn" } }) }, props));',  # noqa: E501
            'const m3 = /* @__PURE__ */ React.createElement(motion.div, { transition: __spreadValues({ duration: 0.3, ease: "easeIn" }, base) });',  # noqa: E501
            'const m4 = /* @__PURE__ */ React.createElement(motion.div, __spreadProps(__spreadValues({}, props), { animate: __spreadProps(__spreadValues({}, a), { transition: { duration: 0.3, ease: "easeIn" } }) }));',  # noqa: E501
            # esbuild 0.28.1 transform, --target=es2017, automatic JSX
            'const b1 = /* @__PURE__ */ jsx("div", { style: __spreadValues({ transition: "opacity 300ms ease-in" }, base) });',  # noqa: E501
            'const b3 = /* @__PURE__ */ jsx("div", __spreadValues({ style: __spreadProps(__spreadValues({}, base), { transition: "opacity 300ms ease-in" }) }, props));',  # noqa: E501
            'const m1 = /* @__PURE__ */ jsx(motion.div, { animate: __spreadValues({ transition: { duration: 0.3, ease: "easeIn" } }, a) });',  # noqa: E501
            'const m2 = /* @__PURE__ */ jsx(motion.div, __spreadValues({ animate: __spreadProps(__spreadValues({}, a), { transition: { duration: 0.3, ease: "easeIn" } }) }, props));',  # noqa: E501
            'const m3 = /* @__PURE__ */ jsx(motion.div, { transition: __spreadValues({ duration: 0.3, ease: "easeIn" }, base) });',  # noqa: E501
            'const m4 = /* @__PURE__ */ jsx(motion.div, __spreadProps(__spreadValues({}, props), { animate: __spreadProps(__spreadValues({}, a), { transition: { duration: 0.3, ease: "easeIn" } }) }));',  # noqa: E501
            # Round 43 lane finding: the props spread can replace the merged style
            'jsx(C,{style:Object.assign({},{transition:"opacity 300ms ease-in"}),...props})',
        )
        for source in abstained:
            with self.subTest(abstained=source):
                self.assertEqual(self.worker_rows(source), ([], 1, 0))

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_style_literal_publishes_only_when_nothing_after_it_can_replace_it(self):
        # Round 42, B12 (round-43/emit/rem.py): an animation in a merged style, an early
        # style-array entry and an early Object.assign(el.style) argument can all be replaced.
        T = 'transition:"opacity 300ms ease-in"'
        css_rows = [("unknown", "duration", 0.3), ("unknown", "ease", "ease-in")]
        abstained = (
            'jsx("div",{style:__assign({animation:"spin 1s linear"},base)})',
            'jsx("div",{style:[{%s},props.style]})' % T,
            "Object.assign(el.style,{%s},more)" % T,
        )
        for source in abstained:
            with self.subTest(abstained=source):
                self.assertEqual(self.worker_rows(source), ([], 1, 0))
        published = (
            'jsx("div",{style:[props.style,{%s}]})' % T,
            "Object.assign(el.style,{%s})" % T,
        )
        for source in published:
            with self.subTest(published=source):
                self.assertEqual(self.worker_rows(source), (css_rows, 0, 0))

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_merge_or_call_keeps_style_literal_only_if_nothing_later_replaces_it(self):
        # Round 43, B13-B14 (round-43/emit/hv43.py): a Motion transition object is guarded from
        # its own literal, and a call's second argument is element props only when nothing after
        # it can replace it. Vue rows are @vue/babel-plugin-jsx 3.0.0 output (round-43/emit/vue).
        T = 'style:{transition:"opacity 300ms ease-in"}'
        vue = '_createVNode("div", _mergeProps(props, {\n  "style": {\n    transition: \'opacity 300ms ease-in\'\n  }\n}%s), null);'  # noqa: E501
        abstained = (
            "React.createElement(motion.div, Object.assign({ animate: { x: 1 }, transition: { duration: 0.2 } }, props));",  # noqa: E501
            "React.createElement(motion.div, __assign({ animate: { x: 1 }, transition: { duration: 0.2 } }, props));",  # noqa: E501
            "jsx(motion.div, __spreadValues({ animate: { x: 1 }, transition: { duration: 0.2 } }, props));",  # noqa: E501
            "React.createElement(motion.div, _extends({ animate: { x: 1 }, transition: { duration: 0.2 } }, props));",  # noqa: E501
            "(0,i.jsx)(o.P.div,Object.assign({animate:{x:1},transition:{duration:.2}},e))",
            "React.createElement(motion.div, __assign({}, props, {animate:{x:1}, transition:{duration:0.2}}, more))",  # noqa: E501
            "jsx(o, Object.assign({ layout: true, transition: { duration: 0.2 } }, props))",
            "React.createElement(motion.div,Object.assign({},defaults,{animate:{x:1},transition:{duration:.3}},props))",  # noqa: E501
            "const A = (props, more) => " + vue % ", more",
            "f(e,{%s},more)" % T,
            "_mergeProps(_mergeProps(props,{%s}),more)" % T,
        )
        for source in abstained:
            with self.subTest(abstained=source):
                self.assertEqual(self.worker_rows(source), ([], 1, 0))
        motion = [("unknown", "duration", 0.2)]
        css_rows = [("unknown", "duration", 0.3), ("unknown", "ease", "ease-in")]
        published = (
            (
                "React.createElement(motion.div,__assign({}, props, {animate:{x:1},transition:{duration:0.2}}))",  # noqa: E501
                motion,
            ),
            ("React.createElement(motion.div,{animate:{x:1},transition:{duration:0.2}})", motion),
            ("const B = props => " + vue % "", css_rows),
            ('React.createElement("div",{%s},child)' % T, css_rows),
            ('h("div",{%s},slots)' % T, css_rows),
            ('i(C,{%s},"k")' % T, css_rows),
            ('_createVNode("div",{%s},null)' % T, css_rows),
            ("React.createElement(Card,{%s},child)" % T, css_rows),
            (
                "_jsxDEV(Card,{%s},void 0,false," % T
                + '{fileName:"a.jsx",lineNumber:1,columnNumber:1},this)',
                css_rows,
            ),  # noqa: E501
            # Round 44, S1-R44-L01: webpack's `(0,i.jsx)(…)` factory with a key argument
            ("(0,i.jsx)(o.P.div,{animate:{x:1},transition:{duration:.2}},e.id)", motion),
            ('(0,i.jsx)("div",{%s},e.id)' % T, css_rows),
        )
        for source, rows in published:
            with self.subTest(published=source):
                self.assertEqual(self.worker_rows(source), (rows, 0, 0))

    @unittest.skipIf(sys.platform == "win32", "the recon worker needs POSIX resource limits")
    def test_real_worker_later_timing_longhand_withholds_the_shorthand_value_it_overrides(self):
        # Round 44, B16: in one literal a later timing longhand sets that component, so the
        # earlier shorthand's value is withheld (the literal counts 1 unread); the rest publish.
        T = '"opacity 300ms ease-in 50ms"'
        duration, ease, delay = (
            ("unknown", "duration", 0.3),
            ("unknown", "ease", "ease-in"),
            ("unknown", "delay", 0.05),
        )
        # @mantine/notifications 9.6.0 esm/NotificationContainer.mjs (mantinedev/mantine#9168),
        # stacked layout, abridged: the shorthand is computed, so it is counted, not read.
        mantine = (
            "const notificationStyle = {\n\t\t...baseStyle,\n"
            "\t\ttransform: getStackedTransform(),\n"
            '\t\ttransitionDuration: isDragging ? "0ms, 0ms, 0ms" : resolvedTransitionDuration,\n'
            '\t\t...isStackedLayout ? {\n\t\t\tgridArea: "1 / 1",\n'
            '\t\t\ttransition: isDragging ? "none" : `transform ${transitionDuration}ms '
            "cubic-bezier(.51,.3,0,1.21), opacity ${transitionDuration}ms ease`,\n"
            '\t\t\ttransitionDelay: isDragging || isExiting ? "0ms" : `${staggerDelay}ms`\n'
            "\t\t} : {}\n\t};"
        )
        S = 'jsx("div",{style:{transition:%s,%%s}})' % T
        A = "Object.assign(el.style,{transition:%s,%%s})" % T
        R = 'React.createElement("div",{style:{transition:%s,%%s}})' % T
        rows = (
            (A % 'transitionDelay:"150ms"', [duration, ease], 1),
            (R % 'transitionDelay:"150ms"', [duration, ease], 1),
            (
                'jsx("div",{style:{transition:"opacity 300ms ease-in",transitionDuration:"1s"}})',
                [ease],
                1,
            ),
            (
                'jsx("div",{style:{animation:"spin 2s linear infinite",animationDuration:"5s"}})',
                [("unknown", "ease", "linear")],
                1,
            ),
            (S % 'transitionTimingFunction:"linear"', [duration, delay], 1),
            (S % 'transitionDelay:"0s",transitionDuration:"1s"', [ease], 1),
            (S % '"transition-delay":"150ms"', [duration, ease], 1),
            (A % '"transition-delay":"150ms"', [duration, ease], 1),
            (mantine, [], 1),
            # The stacked branch's keys written as literals: only the later longhand overrides.
            (
                'jsx(Notification,{style:{transitionDuration:"0ms",gridArea:"1 / 1",'
                'transition:"transform 200ms ease 0ms",transitionDelay:"60ms"}})',
                [("unknown", "duration", 0.2), ("unknown", "ease", "ease")],
                1,
            ),
            # Controls: an earlier longhand, another longhand, or another shorthand's longhand.
            (
                'jsx("div",{style:{transitionDelay:"150ms",transition:%s}})' % T,
                [duration, ease, delay],
                0,
            ),
            (S % 'transitionProperty:"opacity"', [duration, ease, delay], 0),
            (S % 'animationDelay:"1s"', [duration, ease, delay], 0),
            ('jsx("div",{style:{transition:%s}})' % T, [duration, ease, delay], 0),
            ("Object.assign(el.style,{transition:%s})" % T, [duration, ease, delay], 0),
        )
        for source, expected, unread in rows:
            with self.subTest(source=source):
                self.assertEqual(self.worker_rows(source), (expected, unread, 0))
