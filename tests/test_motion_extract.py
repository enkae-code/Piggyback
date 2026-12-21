import json
import re
import unittest
from collections import Counter
from pathlib import Path

from piggyback import _motion_extract as motion
from piggyback import fingerprint

FIXTURES = Path(__file__).parent / "fixtures" / "recon"


class MotionExtractTests(unittest.TestCase):
    def test_gsap_timeline_publishes_delay_and_defaults_only(self):
        source = (
            "gsap.timeline({duration:2,delay:.5,ease:'linear',stagger:.125,"
            "defaults:{duration:.25}}).to('.a',{x:1});"
            "gsap.timeline({scrollTrigger:{trigger:'.a',start:'top top'}})"
        )
        rows, unread = motion.extract(source)
        self.assertEqual(
            rows,
            [
                ["unknown", "delay", 0.5, "s", 32, 34],
                ["unknown", "duration", 0.25, "s", 81, 84],
                [".a", "start", "top top", "position", 152, 161],
            ],
        )
        self.assertEqual(unread, 3)
        tween_rows, tween_unread = motion.extract("gsap.to('.a',{x:1,duration:2,ease:'linear'});")
        self.assertEqual(
            [(row[0], row[1], row[2], row[3]) for row in tween_rows],
            [(".a", "duration", 2.0, "s"), (".a", "ease", "linear", "name")],
        )
        self.assertEqual(tween_unread, 0)

    def test_object_valued_motion_override_withholds_outer_options(self):
        source = (
            "const subject={repeat:0};"
            "animate(subject,{repeat:1},{duration:1.5,repeat:{duration:.2}})"
        )
        self.assertEqual(motion.extract(source), ([], 1))

    def test_motion_override_control_publishes_outer_duration(self):
        rows, unread = motion.extract("animate('.box',{x:100},{duration:1.5,repeat:2})")
        self.assertEqual([(row[1], row[2], row[3]) for row in rows], [("duration", 1.5, "s")])
        self.assertEqual(unread, 0)

    def test_motion_keyframe_keys_do_not_count_unread_fields(self):
        cases = {
            "animate('.box',{...from,x:100},{duration:1.5})": ([], 1),
            "animate('.box',{opacity},{duration:1.5})": (
                [[".box", "duration", 1.5, "s", 35, 38]],
                0,
            ),
            "animate('.box',{[k]:1},{duration:1.5})": ([], 1),
            "animate(subject,({repeat:1}),{duration:1.5,repeat:tx})": ([], 1),
            "animate(subject,{...{},repeat:1},{duration:1.5,repeat:tx})": ([], 1),
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(motion.extract(source), expected)

    def test_animated_value_transition_key_withholds_outer_options(self):
        for transition in ("tx", "(tx)"):
            with self.subTest(transition=transition):
                source = (
                    "const tx={duration:.2};"
                    f"animate(subject,{{repeat:1}},{{duration:1.5,repeat:{transition}}})"
                )
                self.assertEqual(motion.extract(source), ([], 1))

    def test_motion_options_follow_the_selected_generator(self):
        cases = {
            (
                "animate('.box', {x: 100}, "
                "{type: 'spring', stiffness: 120, duration: 1.5, ease: 'linear'})"
            ): (
                ["stiffness"],
                2,
            ),
            (
                "m.div({transition: "
                "{type: 'spring', stiffness: 120, duration: 1.5, ease: 'linear'}})"
            ): (
                ["stiffness"],
                2,
            ),
            (
                "animate('.box', {x: 100}, "
                "{type: 'spring', duration: 0.8, delay: 0.2, ease: 'linear'})"
            ): (
                ["duration", "delay"],
                1,
            ),
            "animate('.box', {x: 100}, {type: 'spring', damping: 15, duration: 2})": (
                ["damping"],
                1,
            ),
            (
                "animate('.box', {x: 100}, "
                "{type: 'inertia', duration: 1, ease: 'linear', delay: 0.1})"
            ): (
                ["delay"],
                2,
            ),
            "animate('.box', {x: 100}, {type: 'decay', duration: 1, ease: 'linear', delay: 0.1})": (
                ["delay"],
                2,
            ),
            "animate('.box', {x: 100}, {type: spring, stiffness: 120, ease: 'linear'})": ([], 2),
            "animate('.box', {x: 100}, {stiffness: 120, duration: 1.5})": (["duration"], 1),
            "animate('.box', {x: 100}, {duration: 1.5, ease: 'linear'})": (["duration", "ease"], 0),
            "animate('.box', {x: 100}, {type: 'tween', duration: 1.5, ease: 'linear'})": (
                ["duration", "ease"],
                0,
            ),
            "animate('.box', {x: 100}, {type: 'keyframes', duration: 1.5, ease: 'linear'})": (
                ["duration", "ease"],
                0,
            ),
            "animate('.box', {x: 100}, {type: 'Spring', duration: 1.5, ease: 'linear'})": (
                ["duration", "ease"],
                0,
            ),
        }
        for source, (expected, missed) in cases.items():
            with self.subTest(source=source):
                rows, unread = motion.extract(source)
                self.assertEqual([row[1] for row in rows], expected)
                self.assertEqual(unread, missed)

    def test_r10_motion_generator_options_are_not_false_receipts(self):
        cases = {
            "animate('.box', {x: 100}, {type: 'spring', visualDuration: 0.5, duration: 1.5})": (
                [],
                1,
            ),
            (
                "animate('.box', {x: 100}, "
                "{type: 'spring', visualDuration: 0.5, bounce: 0.2, duration: 1.5})"
            ): (
                [],
                1,
            ),
            "m.div({transition: {type: 'spring', visualDuration: 0.5, duration: 1.5}})": ([], 1),
            "animate('.box', {x: 100}, {type: 'spring', duration: 1.5})": (
                [("duration", 1.5, "s")],
                0,
            ),
            (
                "animate('.box', {x: 100}, "
                "{type: 'spring', visualDuration: 0.5, stiffness: 120, duration: 1.5})"
            ): (
                [("stiffness", 120.0, "number")],
                1,
            ),
            "animate('.box', {x: 100}, {visualDuration: 0.5, duration: 1.5})": (
                [("duration", 1.5, "s")],
                0,
            ),
            (
                "animate('.box', {x: 100}, "
                "{type: 'spr\\u0069ng', stiffness: 120, duration: 1.5, ease: 'linear'})"
            ): (
                [],
                3,
            ),
            "animate('.box', {x: 100}, {type: 'inert\\u0069a', duration: 1.5, ease: 'linear'})": (
                [],
                2,
            ),
            (
                "m.div({transition: "
                "{type: 'spr\\x69ng', stiffness: 120, duration: 1.5, ease: 'linear'}})"
            ): (
                [],
                3,
            ),
            "animate('.box', {x: 100}, {type: 'spr\\u0069ng', delay: 0.2})": (
                [("delay", 0.2, "s")],
                0,
            ),
        }
        for source, (expected, missed) in cases.items():
            with self.subTest(source=source):
                rows, unread = motion.extract(source)
                self.assertEqual([(row[1], row[2], row[3]) for row in rows], expected)
                self.assertEqual(unread, missed)

    def test_motion_transition_overrides_withhold_outer_options(self):
        cases = {
            "animate('.box', {x: 100}, {default: {type: 'spring'}, duration: 1.5, delay: 0.3})": (
                [],
                2,
            ),
            (
                "animate('.box', {x: 100, opacity: 1}, "
                "{opacity: {duration: 2}, duration: 1.5, ease: 'linear'})"
            ): (
                [],
                2,
            ),
            "animate(0, 100, {default: {duration: 2}, duration: 1.5})": ([], 1),
            "m.div({transition: {default: {duration: 2}, delay: 0.3}})": ([], 1),
            "m.div({transition: {x: {type: 'spring'}, duration: 1.5}})": ([], 1),
            "animate('.box', {x: 100}, {duration: 1.5, delay: 0.3})": (
                [("duration", 1.5, "s"), ("delay", 0.3, "s")],
                0,
            ),
            "animate('.box', {x: 100}, {type: 'spring', stiffness: 120})": (
                [("stiffness", 120.0, "number")],
                0,
            ),
        }
        for source, (expected, unread) in cases.items():
            with self.subTest(source=source):
                rows, actual_unread = motion.extract(source)
                self.assertEqual([(r[1], r[2], r[3]) for r in rows], expected)
                self.assertEqual(actual_unread, unread)

    def test_motion_override_by_variable_or_expression_withholds_outer_options(self):
        values = {
            "variable": "tx",
            "ternary": "fast?{duration:.2}:{duration:.4}",
            "parenthesized": "({duration:.2})",
        }
        for name, value in values.items():
            for prefix, suffix in (
                ("animate('.box',{x:100},{x:", ",duration:1.5,ease:'linear'})"),
                ("m.div({transition:{x:", ",duration:1.5,ease:'linear'}})"),
            ):
                source = "const tx={duration:.2};" + prefix + value + suffix
                with self.subTest(name=name, prefix=prefix):
                    rows, unread = motion.extract(source)
                    self.assertEqual(rows, [])
                    self.assertEqual(unread, 2)

    def test_lenis_duration_or_easing_takes_precedence_over_lerp(self):
        cases = {
            "import Lenis from 'https://esm.sh/lenis@1.3.4'\nnew Lenis({lerp:.12,duration:1.6})": (
                [("duration", 1.6, "s")],
                1,
            ),
            "new Lenis({lerp: .12, duration: 1.6})": ([], 2),
            "new Lenis({lerp: .12, easing: t => t})": ([], 1),
            "new Lenis({lerp: .12})": ([("lerp", 0.12, "number")], 0),
        }
        for source, (expected, unread) in cases.items():
            with self.subTest(source=source):
                rows, actual_unread = motion.extract(source)
                self.assertEqual([(r[1], r[2], r[3]) for r in rows], expected)
                self.assertEqual(actual_unread, unread)

    def test_lenis_literal_zero_turns_its_mode_off(self):
        cases = {
            "new Lenis({lerp:.12,duration:0})": ([("lerp", 0.12, "number")], 1),
            "new Lenis({lerp:.12,duration:0x0})": ([("lerp", 0.12, "number")], 1),
            "new Lenis({lerp:.12,duration:0b0})": ([("lerp", 0.12, "number")], 1),
            "new Lenis({lerp:.12,duration:-(0)})": ([("lerp", 0.12, "number")], 1),
            "new Lenis({lerp:.12,duration:- 0})": ([("lerp", 0.12, "number")], 1),
            "new Lenis({lerp:0})": ([], 1),
            "new Lenis({duration:0})": ([], 1),
            "new Lenis({lerp:.12})": ([("lerp", 0.12, "number")], 0),
            "new Lenis({lerp:.12,duration:1.2})": ([], 2),
        }
        for source, (expected, unread) in cases.items():
            with self.subTest(source=source):
                rows, actual_unread = motion.extract(source)
                self.assertEqual([(r[1], r[2], r[3]) for r in rows], expected)
                self.assertEqual(actual_unread, unread)

    def test_bundler_alias_lenis_duration_or_easing_takes_precedence(self):
        cases = {
            "new f({lerp: .12, duration: 1.6, smoothWheel: true})": ([], 2),
            "new f({lerp: .12, easing: t => t, smoothWheel: true})": ([], 1),
        }
        for source, (expected, unread) in cases.items():
            with self.subTest(source=source):
                rows, actual_unread = motion.extract(source)
                self.assertEqual([(r[1], r[2], r[3]) for r in rows], expected)
                self.assertEqual(actual_unread, unread)

    def test_r10_css_step_keywords_reject_the_whole_shorthand(self):
        cases = {
            "el.style.transition = '1s step-start'": ([], 1),
            "el.style.transition = '1s STEP-START'": ([], 1),
            "el.style.transition = 'opacity 1s step-end'": ([], 1),
            "el.style.animation = '1s STEP-END'": ([], 1),
            "el.style.animation = '1s step-end spin'": ([], 1),
            "el.style.transition = 'opacity 1s ease-in'": (
                [("duration", 1.0, "s"), ("ease", "ease-in", "name")],
                0,
            ),
        }
        for source, (expected, missed) in cases.items():
            with self.subTest(source=source):
                rows, unread = motion.extract(source)
                self.assertEqual([(row[1], row[2], row[3]) for row in rows], expected)
                self.assertEqual(unread, missed)

    def test_scrolltrigger_create_reads_first_argument_with_animation(self):
        cases = {
            "ScrollTrigger.create({trigger: '.first', end: 800}, animation)": (
                [[".first", "end", 800.0, "px"]],
                0,
            ),
            "ScrollTrigger.create({trigger: '.first', start: 'top center', scrub: true}, tl)": (
                [
                    [".first", "start", "top center", "position"],
                    [".first", "scrub", True, "boolean"],
                ],
                0,
            ),
            "ScrollTrigger.create('.first', animation)": ([], 0),
            "Mt.ScrollTrigger.create(t,e)": ([], 0),
            "ScrollTrigger.create(config)": ([], 1),
            "ScrollTrigger.create({trigger: '.first', end: 800})": (
                [[".first", "end", 800.0, "px"]],
                0,
            ),
        }
        for source, (expected_rows, expected_unread) in cases.items():
            with self.subTest(source=source):
                rows, unread = motion.extract(source)
                self.assertEqual([row[:4] for row in rows], expected_rows)
                self.assertEqual(unread, expected_unread)

    def test_selector_limit_matches_published_text_and_rejects_longer_targets(self):
        self.assertEqual(motion.SELECTOR_MAX, fingerprint.MAX_TEXT)
        accepted = "." + "x" * 59
        rejected = "." + "x" * 60
        self.assertTrue(motion.valid_target(accepted))
        self.assertFalse(motion.valid_target(rejected))
        self.assertEqual(motion.extract(f'e.to("{rejected}",{{duration:1}})')[0][0][0], "unknown")

    def test_answer_keys(self):
        found, expected = Counter(), Counter()
        for style in ("plain", "minified"):
            page = (FIXTURES / f"{style}.html").read_text(encoding="utf-8")
            keys = json.loads((FIXTURES / f"{style}.json").read_text(encoding="utf-8"))
            for lib, script in re.findall(
                r'<script(?: data-library="(\w+)")?>(.*?)</script>', page, re.S
            ):
                with self.subTest(style=style, lib=lib):
                    rows, missed = motion.extract(script)
                    key = keys.pop(lib) if lib else []
                    self.assertEqual(rows, key)
                    if lib:
                        found[lib] += len(rows)
                        expected[lib] += len(key)
                    # minified gsap: `e.timeline().fromTo` has no GSAP receiver (round 51, B28b)
                    # a global Lenis with lerp and duration withholds both (round 53, B31)
                    unread = 2 if lib == "lenis" else int((style, lib) == ("minified", "gsap"))
                    self.assertEqual(missed, unread)
                    for target, prop, value, unit, *_ in rows:
                        self.assertTrue(motion.valid_target(target))
                        self.assertTrue(motion.valid_value(prop, value, unit))
            self.assertEqual(keys, {})
        if __name__ == "__main__":
            for lib in sorted(expected):
                print(
                    f"{lib}: {found[lib]}/{expected[lib]} on the answer-key fixtures, "
                    "no extra rows there"
                )

    def test_noncode(self):
        fake = "e.to(t,{duration:42})"
        for source in (
            f'"{fake}"',
            f"'{fake}'",
            f"// {fake}",
            f"/* {fake} */",
            f"if (x) /[/{fake}]/",
            f"`x${{`{fake}`}}`",
            f"<!-- {fake}",
            f"#! {fake}",
            f"--> {fake}",
            f"/* {fake}",
            f"'oops\n{fake}",
        ):
            with self.subTest(source=source):
                try:
                    rows, _ = motion.extract(source)
                except ValueError:
                    continue
                self.assertEqual(rows, [])

    def test_unsupported_and_context(self):
        source = """const bad={duration:111}; f({ease:"linear"});
        gsap.to("https://invalid.example/", {duration:1+x, delay:2, ease:"private text",
          stagger:n(), nested:{duration:99}, scrollTrigger:{start:"untrusted", scrub:false}});"""
        rows, missed = motion.extract(source)
        self.assertEqual(
            [r[:4] for r in rows],
            [["unknown", "delay", 2, "s"], ["unknown", "scrub", False, "boolean"]],
        )
        self.assertEqual(missed, 4)

    def test_css_numbers_require_digits_after_decimal_points(self):
        cases = {
            "el.style.transition = 'opacity 1.s'": ([], 1),
            "el.style.transition = 'opacity 1.ms'": ([], 1),
            "el.style.animation = 'pulse 1s cubic-bezier(1.,0,.5,1)'": ([], 1),
            "el.style.transition = 'opacity 1.5s cubic-bezier(.2,0,.5,1)'": (
                [
                    ["unknown", "duration", 1.5, "s"],
                    ["unknown", "ease", [0.2, 0.0, 0.5, 1.0], "bezier"],
                ],
                0,
            ),
            "el.style.transition = 'opacity .5s 1e1ms'": (
                [["unknown", "duration", 0.5, "s"], ["unknown", "delay", 0.01, "s"]],
                0,
            ),
            "gsap.to('.box', {duration: 1., x: 1})": ([[".box", "duration", 1.0, "s"]], 0),
            "animate('.box', {x: 1}, {ease: [1., 0, .5, 1]})": (
                [[".box", "ease", [1.0, 0.0, 0.5, 1.0], "bezier"]],
                0,
            ),
        }
        for source, (expected, unread) in cases.items():
            with self.subTest(source=source):
                rows, missed = motion.extract(source)
                self.assertEqual([row[:4] for row in rows], expected)
                self.assertEqual(missed, unread)
        self.assertEqual(motion.span_value("duration", "1.s"), (None, None))
        self.assertIsNone(motion.span_value("ease", "cubic-bezier(1.,0,.5,1)")[0])

    def test_js_eases_are_scoped_to_their_library(self):
        for value in (
            "'cubic-bezier(.2,0,.8,1)'",
            "'ease-in-out'",
            "'ease'",
            "'easeInOut'",
            "'anticipate'",
            "[.2, 0, .8, 1]",
        ):
            for source in (
                f"gsap.to('.b', {{x: 9, ease: {value}}})",
                f"gsap.timeline({{defaults: {{ease: {value}}}}})",
            ):
                with self.subTest(library="gsap", value=value, source=source):
                    self.assertEqual(motion.extract(source), ([], 1))
        for value in ("'power2.out'", "'Power2.easeOut'", "'none'", "'linear'", "'steps(4)'"):
            for source in (
                f"gsap.to('.b', {{x: 9, ease: {value}}})",
                f"gsap.timeline({{defaults: {{ease: {value}}}}})",
            ):
                with self.subTest(library="gsap", value=value, source=source):
                    rows, missed = motion.extract(source)
                    self.assertEqual([row[1] for row in rows], ["ease"])
                    self.assertEqual(rows[0][3], "name")
                    self.assertEqual(missed, 0)

        motion_valid = ("'easeInOut'", "'anticipate'", "'linear'", "[.2, 0, .8, 1]")
        motion_invalid = (
            "'power2.out'",
            "'ease'",
            "'ease-in-out'",
            "'none'",
            "'steps(4)'",
            "'cubic-bezier(.2,0,.8,1)'",
        )
        for value in motion_valid:
            for source in (
                f"animate('.b', {{opacity: 1}}, {{ease: {value}}})",
                f"m.div({{transition: {{ease: {value}}}}})",
            ):
                with self.subTest(library="motion", value=value, source=source):
                    rows, missed = motion.extract(source)
                    self.assertEqual(len([row for row in rows if row[1] == "ease"]), 1)
                    self.assertEqual(missed, 0)
        for value in motion_invalid:
            for source in (
                f"animate('.b', {{opacity: 1}}, {{ease: {value}}})",
                f"m.div({{transition: {{ease: {value}}}}})",
            ):
                with self.subTest(library="motion", value=value, source=source):
                    rows, missed = motion.extract(source)
                    self.assertEqual(len([row for row in rows if row[1] == "ease"]), 0)
                    self.assertEqual(missed, 1)
        for css in ("opacity 1s ease-in-out", "opacity 1s cubic-bezier(.2,0,.8,1)"):
            with self.subTest(css=css):
                rows, missed = motion.extract(f"el.style.transition = '{css}'")
                self.assertTrue(any(row[1] == "ease" for row in rows))
                self.assertEqual(missed, 0)

    def test_css_keywords_and_units_match_ascii_case_insensitively(self):
        duration = ["unknown", "duration", 1.0, "s"]
        bezier = ["unknown", "ease", [0.2, 0.0, 0.8, 1.0], "bezier"]
        # Each case and its lowercase control give the same exact rows: equal output alone would
        # pass if a keyword were dropped from both.
        pairs = (
            ("transition", "1s INHERIT", "1s inherit", ([], 1)),
            ("animation", "1s INHERIT", "1s inherit", ([], 1)),
            (
                "transition",
                "1s EASE-IN",
                "1s ease-in",
                ([[*duration, 23, 25], ["unknown", "ease", "ease-in", "name", 26, 33]], 0),
            ),
            (
                "transition",
                "opacity 1s Linear",
                "opacity 1s linear",
                ([[*duration, 31, 33], ["unknown", "ease", "linear", "name", 34, 40]], 0),
            ),
            # INFINITE is the iteration count, a known flag: the duration is still published.
            ("animation", "1s INFINITE spin", "1s infinite spin", ([[*duration, 22, 24]], 0)),
            ("transition", "opacity 1S", "opacity 1s", ([[*duration, 31, 33]], 0)),
            (
                "transition",
                "opacity 100MS",
                "opacity 100ms",
                ([["unknown", "duration", 0.1, "s", 31, 36]], 0),
            ),
            (
                "transition",
                "opacity 1s CUBIC-BEZIER(.2,0,.8,1)",
                "opacity 1s cubic-bezier(.2,0,.8,1)",
                ([[*duration, 31, 33], [*bezier, 34, 57]], 0),
            ),
            (
                "transition",
                "opacity 1s Cubic-Bezier(.2, 0, .8, 1)",
                "opacity 1s cubic-bezier(.2, 0, .8, 1)",
                ([[*duration, 31, 33], [*bezier, 34, 60]], 0),
            ),
        )
        for prop, mixed, lowercase, expected in pairs:
            with self.subTest(prop=prop, mixed=mixed):
                self.assertEqual(motion.extract(f"el.style.{prop} = '{mixed}'"), expected)
                self.assertEqual(motion.extract(f"el.style.{prop} = '{lowercase}'"), expected)
        self.assertEqual(
            motion.extract("el.style.animation = '1s MySpin'"),
            ([["unknown", "duration", 1.0, "s", 22, 24]], 0),
        )
        self.assertEqual(motion.extract("el.style.animation = '1s bac\u212awards'"), ([], 1))

    def test_css_receipt_values_match_ascii_case_insensitively(self):
        for prop, mixed, lowercase in (
            ("duration", "1S", "1s"),
            ("duration", "100MS", "100ms"),
            ("ease", "EASE-IN", "ease-in"),
            ("ease", "CUBIC-BEZIER(.2, 0, .8, 1)", "cubic-bezier(.2, 0, .8, 1)"),
        ):
            with self.subTest(prop=prop, mixed=mixed):
                expected = motion.span_value(prop, lowercase)
                self.assertIsNotNone(expected[0])
                self.assertEqual(motion.span_value(prop, mixed), expected)

    def test_css_whitespace_matches_css_tokens(self):
        rejected = (
            "opacity 1s\u00a02s",
            "opacity 1s\u00a0cubic-bezier(.2,0,.8,1)",
            "opacity 1s cubic-bezier(\u00a0.2,0,.8,1)",
            "opacity\u000b1s\u000b2s",
            "opacity 1s cubic-bezier(\u000b.2,0,.8,1)",
        )
        for shorthand in rejected:
            with self.subTest(shorthand=shorthand):
                self.assertEqual(motion.extract(f"el.style.transition = '{shorthand}'"), ([], 1))

        expected = [
            ["unknown", "duration", 1.0, "s"],
            ["unknown", "delay", 2.0, "s"],
        ]
        for whitespace in ("\t", "\f"):
            with self.subTest(whitespace=whitespace):
                rows, unread = motion.extract(
                    f"el.style.transition = 'opacity{whitespace}1s{whitespace}2s'"
                )
                self.assertEqual([row[:4] for row in rows], expected)
                self.assertEqual(unread, 0)
        for whitespace in ("\n", "\r"):
            with self.subTest(whitespace=whitespace):
                self.assertEqual(
                    [
                        part[:3]
                        for part in motion._css_parts(
                            f"opacity{whitespace}1s{whitespace}2s", "transition"
                        )
                    ],
                    [("duration", 1.0, "s"), ("delay", 2.0, "s")],
                )

        rows, unread = motion.extract(
            "el.style.transition = 'opacity 1s cubic-bezier(\t.2,0,.8,1)'"
        )
        self.assertEqual(
            [row[:4] for row in rows],
            [expected[0], ["unknown", "ease", [0.2, 0.0, 0.8, 1.0], "bezier"]],
        )
        self.assertEqual(unread, 0)
        self.assertIsNone(motion.span_value("ease", "cubic-bezier(\u00a0.2,0,.8,1)")[0])
        self.assertEqual(
            motion.span_value("ease", "cubic-bezier(\t.2,0,.8,1)")[0], [0.2, 0.0, 0.8, 1.0]
        )

    def test_cubic_bezier_accepts_css_whitespace_before_commas(self):
        kept = (
            "opacity 1s cubic-bezier(.2 ,0 ,.8 ,1)",
            "opacity 1s cubic-bezier(.2 , 0 , .8 , 1)",
            "opacity 1s cubic-bezier(.2\u0009,0,.8,1)",
        )
        expected = [
            ["unknown", "duration", 1.0, "s"],
            ["unknown", "ease", [0.2, 0.0, 0.8, 1.0], "bezier"],
        ]
        for shorthand in kept:
            with self.subTest(shorthand=shorthand):
                rows, unread = motion.extract(f"el.style.transition = '{shorthand}'")
                self.assertEqual([row[:4] for row in rows], expected)
                self.assertEqual(unread, 0)

        rejected = (
            "opacity 1s cubic-bezier(.2\u00a0,0,.8,1)",
            "opacity 1s cubic-bezier(.2\u000b,0,.8,1)",
            "opacity 1s cubic-bezier(.2,\u30000,.8,1)",
        )
        for shorthand in rejected:
            with self.subTest(shorthand=shorthand):
                self.assertEqual(motion.extract(f"el.style.transition = '{shorthand}'"), ([], 1))

        self.assertEqual(
            motion.span_value("ease", "cubic-bezier(.2 , 0 , .8 , 1)")[0],
            [0.2, 0.0, 0.8, 1.0],
        )
        self.assertIsNone(motion.span_value("ease", "cubic-bezier(.2\u00a0, 0 , .8 , 1)")[0])

    def test_shorthands_are_atomic(self):
        for shorthand in (
            "opacity 1s, transform 2s",
            "opacity 1s 2s 3s",
            "opacity 1s cubic-bezier(0,bad,0,1)",
            "not css 2s",
        ):
            with self.subTest(shorthand=shorthand):
                self.assertEqual(motion.extract(f't.style.transition="{shorthand}";'), ([], 1))
        self.assertEqual(motion.extract('const transition="private data 1s";'), ([], 0))

    def test_gsap_registered_and_config_eases_keep_exact_spans(self):
        families = (
            "Linear Power0 Power1 Power2 Power3 Power4 Quad Cubic Quart Quint "
            "Strong Sine Expo Circ Back Bounce Elastic"
        ).split()
        forms = [
            f"{family.lower()}{suffix}"
            for family in families
            for suffix in ("", ".in", ".out", ".inOut")
        ] + [
            f"{family}.ease{direction}"
            for family in families
            for direction in ("In", "Out", "InOut")
        ]
        forms += [
            f"{family}{suffix}({args})"
            for family, suffixes in (
                ("back", ("", ".in", ".out", ".inOut")),
                ("Back", (".easeIn", ".easeOut", ".easeInOut")),
            )
            for suffix in suffixes
            for args in ("1.4",)
        ]
        forms += [
            f"{family}{suffix}({args})"
            for family, suffixes in (
                ("elastic", ("", ".in", ".out", ".inOut")),
                ("Elastic", (".easeIn", ".easeOut", ".easeInOut")),
            )
            for suffix in suffixes
            for args in ("1", "1, 0.75")
        ]
        forms += ["steps(12)"]
        source = "".join(f'gsap.to(t,{{ease:"{form}"}});' for form in forms)
        rows, missed = motion.extract(source)
        self.assertEqual(missed, 0)
        self.assertEqual([row[2] for row in rows], forms)
        self.assertEqual([source[a:b] for *_, a, b in rows], [f'"{form}"' for form in forms])

    def test_config_eases_need_a_registered_name(self):
        values = [
            f"{family}{suffix}(1.4)"
            for family, suffixes in (
                ("Back", ("", ".in", ".out", ".inOut")),
                ("back", (".easeIn", ".easeOut", ".easeInOut")),
                ("Elastic", ("", ".in", ".out", ".inOut")),
                ("elastic", (".easeIn", ".easeOut", ".easeInOut")),
            )
            for suffix in suffixes
        ]
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(motion.extract(f'e.to(t,{{ease:"{value}"}})'), ([], 1))

    def test_unregistered_and_malformed_eases_are_rejected(self):
        for value in (
            "Power4.inOut",
            "Power4",
            "Linear.easeNone",
            "wobble.out",
            "back.out(1.7",
            "back.out()",
            "back.out(1.7, 2)",
            "elastic.out(1, 0.3, 2)",
            "back.out(1e999)",
            "steps(0)",
            "bounce.out(2)",
            "M0,0 C0.2,0 0.3,1 1,1",
            "x" * 65,
        ):
            with self.subTest(value=value):
                self.assertEqual(motion.extract(f'e.to(t,{{ease:"{value}"}})'), ([], 1))

    def test_scrolltrigger_uses_trigger_or_literal_pin_not_tween_target(self):
        cases = {
            (
                "gsap.to('.animated', {duration: 1, scrollTrigger: {pin: '.pinned', "
                "start: 'top bottom', end: '+=500', scrub: 0.5}})"
            ): [
                [".animated", "duration", 1.0, "s"],
                [".pinned", "start", "top bottom", "position"],
                [".pinned", "end", 500.0, "relative-px"],
                [".pinned", "scrub", 0.5, "s"],
            ],
            "gsap.to('.animated', {duration: 1, scrollTrigger: {start: 'top bottom'}})": [
                [".animated", "duration", 1.0, "s"],
                ["unknown", "start", "top bottom", "position"],
            ],
            (
                "gsap.to('.animated', {duration: 1, scrollTrigger: "
                "{pin: true, start: 'top bottom'}})"
            ): [
                [".animated", "duration", 1.0, "s"],
                ["unknown", "start", "top bottom", "position"],
            ],
            (
                "gsap.to('.animated', {duration: 1, scrollTrigger: "
                "{trigger: '.t', pin: '.pinned', start: 'top bottom'}})"
            ): [
                [".animated", "duration", 1.0, "s"],
                [".t", "start", "top bottom", "position"],
            ],
            (
                "gsap.to('.animated', {duration: 1, scrollTrigger: "
                "{trigger: el, pin: '.pinned', start: 'top bottom'}})"
            ): [
                [".animated", "duration", 1.0, "s"],
                ["unknown", "start", "top bottom", "position"],
            ],
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                rows, _ = motion.extract(source)
                self.assertEqual([row[:4] for row in rows], expected)

    def test_scrolltrigger_absolute_numeric_end_keeps_trigger_target(self):
        cases = {
            "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',end:800})": (
                [[".first", "end", 800.0, "px"]],
                0,
            ),
            "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',end:-800})": (
                [[".first", "end", -800.0, "px"]],
                0,
            ),
            "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',end:1e3})": (
                [[".first", "end", 1000.0, "px"]],
                0,
            ),
            "gsap.to('.box',{x:1,scrollTrigger:{trigger:'.first',endTrigger:'.last',end:800}})": (
                [[".first", "end", 800.0, "px"]],
                0,
            ),
            "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',end:'bottom top'})": (
                [[".last", "end", "bottom top", "position"]],
                0,
            ),
            "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',end:'-=100'})": (
                [[".last", "end", -100.0, "relative-px"]],
                0,
            ),
            "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',end:'+=500'})": (
                [[".first", "end", 500.0, "relative-px"]],
                0,
            ),
            "ScrollTrigger.create({trigger:'.first',end:800})": (
                [[".first", "end", 800.0, "px"]],
                0,
            ),
            "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',end:'800'})": ([], 1),
        }
        for source, (expected, expected_missed) in cases.items():
            with self.subTest(source=source):
                rows, missed = motion.extract(source)
                self.assertEqual([row[:4] for row in rows], expected)
                self.assertEqual(missed, expected_missed)

    def test_scrolltrigger_end_target_follows_endtrigger_when_element_relative(self):
        cases = {
            (
                "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',"
                "start:'top bottom',end:'bottom top'})"
            ): [
                [".first", "start", "top bottom", "position"],
                [".last", "end", "bottom top", "position"],
            ],
            (
                "gsap.to('.box',{x:1,scrollTrigger:{trigger:'.first',"
                "endTrigger:'.last',end:'bottom top'}})"
            ): [[".last", "end", "bottom top", "position"]],
            "ScrollTrigger.create({trigger:'.first',endTrigger:el,end:'bottom top'})": [
                ["unknown", "end", "bottom top", "position"]
            ],
            "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',end:'-=100'})": [
                [".last", "end", -100.0, "relative-px"]
            ],
            "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',end:'+=500'})": [
                [".first", "end", 500.0, "relative-px"]
            ],
            "ScrollTrigger.create({trigger:'.first',start:'top bottom',end:'bottom top'})": [
                [".first", "start", "top bottom", "position"],
                [".first", "end", "bottom top", "position"],
            ],
            "ScrollTrigger.create({trigger:'.first',end:'-=100'})": [
                [".first", "end", -100.0, "relative-px"]
            ],
            "ScrollTrigger.create({pin:'.pinned',end:'bottom top'})": [
                [".pinned", "end", "bottom top", "position"]
            ],
            "ScrollTrigger.create({trigger:'.first',endTrigger:'.last',scrub:1})": [
                [".first", "scrub", 1.0, "s"]
            ],
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                rows, missed = motion.extract(source)
                self.assertEqual([row[:4] for row in rows], expected)
                self.assertEqual(missed, 0)

    def test_scrolltrigger_position_grammar_and_offsets_keep_exact_spans(self):
        values = [
            ("start", "top 70%"),
            ("start", "left 70%"),
            ("start", "bottom 50%+=100px"),
            ("start", "top bottom-=100px"),
            ("end", "center 100px"),
            ("end", "+=3000px"),
        ]
        source = "".join(
            f'gsap.to(t,{{scrollTrigger:{{{prop}:"{value}"}}}});' for prop, value in values
        )
        rows, missed = motion.extract(source)
        self.assertEqual(missed, 0)
        self.assertEqual(
            [(row[1], row[2], row[3]) for row in rows],
            [
                (
                    prop,
                    (3000.0 if value == "+=3000px" else value),
                    ("relative-px" if value == "+=3000px" else "position"),
                )
                for prop, value in values
            ],
        )
        self.assertEqual(
            [source[a:b] for *_, a, b in rows],
            [f'"{value}"' for _, value in values],
        )

    def test_scrolltrigger_positions_reject_malformed_or_oversized_values(self):
        for value in (
            "top secret",
            "top  center",
            "top",
            "top center bottom",
            "top 1e999%",
            "clamp(top bottom)",
            "top 70%+=",
            "+=50%",
            "x" * 65,
        ):
            with self.subTest(value=value):
                source = f'gsap.to(t,{{scrollTrigger:{{start:"{value}"}}}});'
                self.assertEqual(motion.extract(source), ([], 1))

    def test_timeline_defaults_and_offsets(self):
        source = """gsap.timeline({defaults:{duration:.5,ease:"linear"}, scrollTrigger:{
          trigger:"#pin", start:100, end:"+=500"}});"""
        rows, missed = motion.extract(source)
        self.assertEqual(missed, 0)
        literals = [".5", '"linear"', "100", '"+=500"']
        self.assertEqual([source[a:b] for *_, a, b in rows], literals)
        self.assertEqual(
            [r[:4] for r in rows],
            [
                ["unknown", "duration", 0.5, "s"],
                ["unknown", "ease", "linear", "name"],
                ["#pin", "start", 100, "px"],
                ["#pin", "end", 500, "relative-px"],
            ],
        )

    def test_no_expression_fragment_or_legacy_octal(self):
        source = """e.to(t,{duration:010}); t.style.animation='fade 2s' + suffix;"""
        self.assertEqual(motion.extract(source), ([], 2))

    def test_from_to_reads_only_destination_options(self):
        for source in (
            'e.fromTo(t,{duration:5,delay:2,ease:"none"},{duration:1})',
            'tl.fromTo(t,{delay:2},{duration:1},"<")',
        ):
            with self.subTest(source=source):
                rows, missed = motion.extract(source)
                self.assertEqual([row[:4] for row in rows], [["unknown", "duration", 1.0, "s"]])
                self.assertEqual(missed, 0)

    def test_from_to_variable_start_and_position_literal_is_modern_gsap(self):
        cases = {
            "tl.fromTo('.box', fromVars, {duration: 2}, '<')": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            "tl.fromTo('.box', fromVars, {duration: 2}, 0.5)": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            "tl.fromTo('.box', fromVars, {duration: 2}, -0.5)": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            "tl.fromTo('.box', fromVars, {duration: 2}, 0x1)": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            "tl.fromTo('.box', 0x1, {duration: 9}, '<')": ([], 1),
            "tl.fromTo('.box', 1, {duration: 9}, {duration: 0.2}, '<')": ([], 1),
            "tl.fromTo('.box', 1, {x: 0}, {x: 9}, 0.5)": ([], 1),
            "tl.fromTo('.box', fromVars, {duration: 2}, 1)": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            "tl.fromTo('.box', fromVars, {duration: 2}, 1e0)": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            # Round 6 (S1-R6-01, S1-R6-02): `1.`, `(1)` and `- 1` are numbers at runtime too.
            "tl.fromTo('.box', 1., {duration: 9}, '<')": ([], 1),
            "tl.fromTo('.box', 1., {x: 0}, {x: 9}, 0.5)": ([], 1),
            "tl.fromTo('.box', (1), {duration: 9}, '<')": ([], 1),
            "tl.fromTo('.box', - 1, {duration: 9}, '<')": ([], 1),
            "tl.fromTo('.box', -(1), {duration: 9}, '<')": ([], 1),
            "tl.fromTo('.box', fromVars, {duration: 2}, 1.)": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            "tl.fromTo('.box', fromVars, {duration: 2}, 1.e3)": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            "tl.fromTo('.box', fromVars, {duration: 2}, (1))": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            "tl.fromTo('.box', fromVars, {duration: 2}, - 1)": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            "tl.fromTo('.box', 1n, {duration: 9}, '<')": ([[".box", "duration", 9.0, "s"]], 0),
            "TweenMax.to('.box', 0x1, {x: 100})": ([], 1),
            "gsap.to('.box', {duration: 0x2})": ([], 1),
            "gsap.fromTo('.box', fromVars, {duration: 2}, '+=1')": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            "TweenMax.fromTo('.box', d, {duration: 9}, {x: 1})": ([], 1),
            "TweenMax.fromTo('.box', 1, {duration: 9}, '<')": ([], 1),
            "tl.fromTo('.box', fromVars, toVars, '<')": ([], 1),
            "TweenMax.fromTo('.box', d, {duration: 9}, toVars)": ([], 1),
        }
        for source, (expected_rows, expected_missed) in cases.items():
            with self.subTest(source=source):
                rows, missed = motion.extract(source)
                self.assertEqual([row[:4] for row in rows], expected_rows)
                self.assertEqual(missed, expected_missed)

    def test_comments_in_gsap_numeric_arguments_preserve_overload_classification(self):
        cases = {
            "tl.fromTo('.box', (/* seconds */ 1), {duration: 9}, '<')": ([], 1),
            "tl.fromTo('.box', (/*d*/1), {duration: 9}, '<')": ([], 1),
            "tl.fromTo('.box', -/*d*/1, {duration: 9}, '<')": ([], 1),
            "gsap.fromTo('.box', (/*d*/ 1), {x: 0}, {x: 9, duration: 2}, '<')": ([], 1),
            "tl.fromTo('.box', 1 /*d*/, {duration: 9}, '<')": ([], 1),
            "tl.fromTo('.box', - 1, {duration: 9}, '<')": ([], 1),
            "tl.fromTo('.box', 1.e3, {duration: 9}, '<')": ([], 1),
            "tl.fromTo('.box', 1 . e3, {duration: 9}, '<')": (
                [[".box", "duration", 9.0, "s"]],
                0,
            ),
            "tl.to('.box', {duration: 9}, (/*p*/ 1))": (
                [[".box", "duration", 9.0, "s"]],
                0,
            ),
            # A variable start object: only the position decides that this call is modern.
            "tl.fromTo('.box', fromVars, {x: 9, duration: 2}, (/*p*/ 1))": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
        }
        for source, (expected_rows, expected_missed) in cases.items():
            with self.subTest(source=source):
                rows, missed = motion.extract(source)
                self.assertEqual([row[:4] for row in rows], expected_rows)
                self.assertEqual(missed, expected_missed)

    def test_gsap_unread_options_are_counted_only_for_clear_gsap_calls(self):
        cases = {
            "gsap.fromTo('.box', fromVars, {duration: 0.4})": ([[".box", "duration", 0.4, "s"]], 0),
            "gsap.to('.box', options)": ([], 1),
            "gsap.from('.box', options)": ([], 1),
            "TweenLite.to('.box', options)": ([], 1),
            "x.fromTo('.box', a, b)": ([], 1),
            "TweenMax.to('.box', 1, {x: 100, duration: 2})": ([], 1),
            "TweenLite.fromTo('.box', 1, {delay: 9}, {delay: 0.2})": ([], 1),
            "TweenMax.fromTo('.box', 1, {duration: 9}, toVars)": ([], 1),
            "TweenMax.fromTo('.box', d, {duration: 9}, toVars)": ([], 1),
            "gsap.to('.box', {x: 1, scrollTrigger: st})": ([], 1),
            "gsap.timeline({defaults: d})": ([], 1),
            "chart.timeline({defaults: d})": ([], 0),
            "gsap.fromTo('.box', {x: 0}, {duration: 2}, '<')": (
                [[".box", "duration", 2.0, "s"]],
                0,
            ),
            "tl.to('.box', {duration: 1}, '<')": (
                [[".box", "duration", 1.0, "s"]],
                0,
            ),
            "gsap.to('.box', {x: 1, scrollTrigger: '.trigger'})": ([], 0),
            "gsap.to('.box', {x: 1, scrollTrigger: {scrub: 1}})": (
                [["unknown", "scrub", 1.0, "s"]],
                0,
            ),
            "Array.from(items, mapper)": ([], 0),
            "Buffer.from(text, 'utf8')": ([], 0),
            "Array.from(items, mapFn, {})": ([], 0),
            "tl.to('.box', options)": ([], 0),
            "tl.to('.box', 1, {duration: 2})": ([], 0),
            "gsap.to('.box')": ([], 0),
            'tl.fromTo(t, {delay: 2}, {duration: 1}, "<")': (
                [["unknown", "duration", 1.0, "s"]],
                0,
            ),
        }
        for source, (expected_rows, expected_missed) in cases.items():
            with self.subTest(source=source):
                rows, missed = motion.extract(source)
                self.assertEqual([row[:4] for row in rows], expected_rows)
                self.assertEqual(missed, expected_missed)

    def test_gsap_scroll_trigger_expression_counts_as_unread(self):
        cases = {
            "gsap.to('.box', {scrollTrigger: '.box' && opts})": ([], 1),
            "gsap.to('.box', {x: 1, scrollTrigger: '.a' + b})": ([], 1),
            "gsap.to('.box', {x: 1, scrollTrigger: '.trigger'})": ([], 0),
            "gsap.to('.box', {x: 1, scrollTrigger: st})": ([], 1),
            "gsap.to('.box', {x: 1, scrollTrigger: {scrub: 1}})": (
                [["unknown", "scrub", 1.0, "s"]],
                0,
            ),
            "chart.to('.box', {duration: 1, scrollTrigger: '.box' && opts})": (
                [[".box", "duration", 1.0, "s"]],
                0,
            ),
        }
        for source, (expected_rows, expected_missed) in cases.items():
            with self.subTest(source=source):
                rows, missed = motion.extract(source)
                self.assertEqual([row[:4] for row in rows], expected_rows)
                self.assertEqual(missed, expected_missed)

    def test_negative_duration_is_rejected_but_negative_delay_is_valid(self):
        self.assertEqual(motion.extract("e.to(t,{duration:-1})"), ([], 1))
        self.assertFalse(motion.valid_value("duration", -0.5, "s"))
        self.assertTrue(motion.valid_value("delay", -0.5, "s"))

    def test_units_and_caps(self):
        for args in [
            ("duration", True, "s"),
            ("duration", float("inf"), "s"),
            ("ease", [1] * 3, "bezier"),
            ("ease", [0, True, 1, 1], "bezier"),
            ("ease", "arbitrary", "name"),
            ("scrub", 1, "boolean"),
            ("start", "top secret", "position"),
            ([], 0, "s"),
            ("ease", [], []),
            ("duration", 10**999, "s"),
        ]:
            self.assertFalse(motion.valid_value(*args))
        for target in ([], ".x > #y", "javascript:test", "#name\n", ".x" * 500):
            self.assertFalse(motion.valid_target(target))
        call = "e.to(t,{duration:.8});"
        with self.assertRaises(ValueError):
            motion.extract(call * motion.MAX_ROWS)
        self.assertEqual(len(motion.extract(call * (motion.MAX_ROWS - 1))[0]), motion.MAX_ROWS - 1)

    def test_overridden_fields_and_incomplete_shapes_are_not_measurements(self):
        for source in [
            "e.to(t,{duration:5,...opts})",
            "e.to(t,{duration:5,duration:x})",
            "e.to(t,{duration:5,[key]:x})",
            "e.fromTo(t,{duration:5})",
            "const opt={transition:{duration:5} && opts}",
            "const x = a ? transition : {duration:5};",
            "const {transition:{duration:alias}}=props;",
            't.style.transition="ease ease -1s";',
            't.style.transition="opacity -1s";',
            't.style.transition="opacity 1s cubic-bezier(-1,0,2,1)";',
        ]:
            with self.subTest(source=source):
                self.assertEqual(motion.extract(source)[0], [])

    def test_minified_bundle_lexical_noise(self):
        source = "let r=/e.to(t,{duration:42})/g,s=`e.to(t,{duration:42})`;if(n<2)n=8/n;"
        rows, missed = motion.extract(source + "e.to(t,{duration:.8})")
        self.assertEqual([r[:4] for r in rows], [["unknown", "duration", 0.8, "s"]])
        self.assertEqual(missed, 0)

    def test_use_scroll_offset_calls_and_rejections(self):
        forms = [
            'useScroll({offset:["start 0.85","start 0.4"]})',
            'motion.useScroll({offset:["start 0.85","start 0.4"]})',
            '(0,motion.useScroll)({offset:["start 0.85","start 0.4"]})',
        ]
        for source in forms:
            with self.subTest(source=source):
                rows, missed = motion.extract(source)
                self.assertEqual(missed, 0)
                self.assertEqual(
                    [row[:4] for row in rows],
                    [["unknown", "offset", ["start 0.85", "start 0.4"], "intersections"]],
                )
                a, b = rows[0][4:]
                self.assertEqual(source[a:b], '["start 0.85","start 0.4"]')
        for source in (
            'useScroll({offset:["start end","end end","center start"]})',
            "useScroll({offset:[[0,1],[1,0]]})",
            'useScroll({offset:["start banana","end end"]})',
            "useScroll({offset:x})",
            "useScroll({offset:[`start end`,`end end`]})",
            "useScroll(opts)",
            'useScroll({offset:["start end","end end"]}, extra)',
            'function useScroll({offset:["start end","end end"]}){}',
            'wrap(motion.useScroll)({offset:["start end","end end"]})',
        ):
            with self.subTest(source=source):
                self.assertEqual(motion.extract(source)[0], [])

    def test_offset_validation(self):
        for value in (
            ["start end", "center 0.5"],
            ["-20px 110%", "end 100vh"],
            ["0.5vw start", "1.2 -0.5"],
        ):
            self.assertTrue(motion.valid_value("offset", value, "intersections"))
        for value in (
            ["start end"],
            ["start end", "end end", "center start"],
            ["start banana", "end end"],
            ["start 1e999", "end end"],
            ["start end", 1],
            [[0, 1], [1, 0]],
            ["x" * 33, "end end"],
        ):
            self.assertFalse(motion.valid_value("offset", value, "intersections"))

    def test_bundler_alias_lenis_and_near_misses(self):
        source = "new f({anchors:e,lerp:.09,virtualScroll:()=>0})"
        rows, missed = motion.extract(source)
        self.assertEqual([row[:4] for row in rows], [["unknown", "lerp", 0.09, "number"]])
        a, b = rows[0][4:]
        self.assertEqual(source[a:b], ".09")
        self.assertEqual(missed, 0)

        for source, expected_missed in (
            ("constructor({lerp:d=.1,smoothWheel:s=!0}={}){}", 0),
            ("new Cursor({lerp:.15})", 0),
            ("new X({duration:2,keyframes:k})", 0),
            ("const x={lerp:.1,smoothWheel:!0}", 0),
            ("new f(opts,{lerp:.5,smoothWheel:!0})", 0),
            ("new f({...opts,lerp:.5,smoothWheel:!0})", 1),
            ("new X({...opts})", 0),
        ):
            with self.subTest(source=source):
                self.assertEqual(motion.extract(source), ([], expected_missed))
        named = "new Lenis({lerp:.1,smoothWheel:!0})"
        self.assertEqual(
            [r[:4] for r in motion.extract(named)[0]], [["unknown", "lerp", 0.1, "number"]]
        )

    def test_named_lenis_counts_options_it_cannot_read(self):
        for source in (
            "new Lenis({...opts})",
            "new Lenis({...opts,smoothWheel:!0})",
            "new Lenis({lerp})",
        ):
            with self.subTest(source=source):
                self.assertEqual(motion.extract(source), ([], 1))

        rows, missed = motion.extract("new Lenis({lerp:.1,smoothWheel:!0})")
        self.assertEqual([row[:4] for row in rows], [["unknown", "lerp", 0.1, "number"]])
        self.assertEqual(missed, 0)

    def test_known_calls_count_unread_options_only_for_named_receivers(self):
        for source, expected_rows, expected_missed in (
            ("gsap.timeline(opts)", [], 1),
            ("ScrollTrigger.create(opts)", [], 1),
            # Round 6 (S1-R6-03): a string is GSAP's trigger shorthand, with no options.
            ("ScrollTrigger.create('.trigger')", [], 0),
            ("ScrollTrigger.create(el)", [], 1),
            ("new Lenis(opts)", [], 1),
            ("gsap.timeline()", [], 0),
            ("t.timeline(opts)", [], 0),
            ("e.create(opts)", [], 0),
            ("gsap.timeline({defaults: {duration: 2}})", [["unknown", "duration", 2.0, "s"]], 0),
        ):
            with self.subTest(source=source):
                rows, missed = motion.extract(source)
                self.assertEqual([row[:4] for row in rows], expected_rows)
                self.assertEqual(missed, expected_missed)

    def test_scrolltrigger_create_counts_unread_first_argument_with_animation(self):
        self.assertEqual(motion.extract("ScrollTrigger.create(opts, animation)"), ([], 1))
        self.assertEqual(motion.extract("ScrollTrigger.create(opts)"), ([], 1))
        rows, missed = motion.extract("ScrollTrigger.create({trigger:'.pin',scrub:.5},animation)")
        self.assertIn([".pin", "scrub", 0.5, "s"], [row[:4] for row in rows])
        self.assertEqual(missed, 0)
        self.assertEqual(motion.extract("ScrollTrigger.create('.pin',animation)"), ([], 0))

    def test_qualified_scrolltrigger_create_counts_unread_first_argument(self):
        # 480fe30 counted it; the two-argument rule must not drop it. A qualified two-argument
        # call stays GSAP's own bundled code (round 8's Mt.ScrollTrigger.create(t,e) case).
        self.assertEqual(motion.extract("window.ScrollTrigger.create(opts)"), ([], 1))

    def test_browser_global_scrolltrigger_create_reads_two_arguments(self):
        for receiver in ("window", "globalThis", "self"):
            with self.subTest(receiver=receiver):
                self.assertEqual(
                    motion.extract(f"{receiver}.ScrollTrigger.create(opts,animation)"), ([], 1)
                )
        rows, unread = motion.extract(
            "window.ScrollTrigger.create({trigger:'.pin',scrub:.5},animation)"
        )
        self.assertEqual([row[:4] for row in rows], [[".pin", "scrub", 0.5, "s"]])
        self.assertEqual(unread, 0)
        for source in (
            "window.ScrollTrigger.create('.pin',animation)",
            "Mt.ScrollTrigger.create(t,e)",
            "a.window.ScrollTrigger.create(opts,animation)",
        ):
            with self.subTest(source=source):
                self.assertEqual(motion.extract(source), ([], 0))

    def test_unqualified_two_argument_create_counts_after_other_code(self):
        # Round 14's rule holds wherever the call sits, not only at the start of a script.
        for source in (
            "const opts={trigger:'.pin',scrub:.5};ScrollTrigger.create(opts,animation)",
            "foo();ScrollTrigger.create(opts,animation)",
        ):
            with self.subTest(source=source):
                self.assertEqual(motion.extract(source), ([], 1))

    def test_uncertain_options_abstain(self):
        for source in [
            "m.div({transition:{duration:5}, ...overrides})",
            'Object.assign(t.style,{transition:"opacity 2s ease", transition:fn()})',
            "new Lenis(opts,{lerp:.5})",
            't.style.animation="rise 2s both forwards"',
            't.style.transition="inherit 2s"',
        ]:
            with self.subTest(source=source):
                self.assertEqual(motion.extract(source)[0], [])


class LexicalContextTests(unittest.TestCase):
    call = 'gsap.to(".box", {duration: 1})'
    decoy = 'gsap.to(".fake", {duration: 42})'

    def check_prefix(self, prefix):
        source = prefix + ";" + self.call
        start = len(source[: source.rindex("1")].encode("utf-16-le")) // 2
        self.assertEqual(
            motion.extract(source), ([[".box", "duration", 1, "s", start, start + 1]], 0)
        )

    def test_division(self):
        for operand in ("amount", "8", "(a+b)", "f(x)", "xs[0]", "obj.if(x)", "i++"):
            with self.subTest(operand=operand):
                self.check_prefix(operand + "/2")

    def test_less_than(self):
        self.check_prefix("a<b; a<=b; a<<b")

    def test_for_comparison(self):
        self.check_prefix("for (i=0;i<n;i++) {}")

    def test_nested_template(self):
        self.check_prefix("`🌱${{x:`a${/}/.test('}')}b`}.x}c`")

    def test_deep_substitutions(self):
        self.check_prefix("`a${" * 1500 + "x" + "}b`" * 1500)

    def test_identifier_escapes(self):
        self.check_prefix(r"const \u0061\u{62}=4; \u{61}b/2")

    def test_regex_goal(self):
        literal = "/" + self.decoy + "/"
        for expression in (
            "(R)",
            "f(x,R)",
            "x=R",
            "({x:R})",
            "[R]",
            "!R",
            "x&&R",
            "x||R",
            "x?R:y",
            "{R.test(x)}",
            "{}R.test(x)",
            "x;R",
            "function f(){return R}",
            "typeof R",
        ):
            with self.subTest(expression=expression):
                self.check_prefix(expression.replace("R", literal))

    def test_control_heads(self):
        for head in ("if(x)", "while(f(x))", "for(;;)", "with(x)"):
            with self.subTest(head=head):
                self.check_prefix(head + " /" + self.decoy + "/.test(y)")

    def test_regex_after_block(self):
        self.check_prefix("if(x){f()} /" + self.decoy + "/.test(y)")

    def test_division_after_object(self):
        self.check_prefix("let x={value:1}/2")

    def test_function_body_goal(self):
        self.check_prefix("function f(){}function g(){} /" + self.decoy + "/.test(x)")
        self.check_prefix("let f=function g(){}/2")

    def test_arrow_body_statement_boundary(self):
        self.check_prefix("const f=()=>{}\n/" + self.decoy + "/.test(x)")

    def test_async_identifier_before_declaration(self):
        self.check_prefix("let x=async\nfunction f(){} /" + self.decoy + "/.test(x)")

    def test_object_in_for_test(self):
        self.check_prefix("for(;{}/2;) break")

    def test_update_after_contextual_keyword(self):
        source = "async function f(){await ++/" + self.decoy + "/.lastIndex}"
        try:
            rows, _ = motion.extract(source)
        except ValueError:  # A contextual keyword may require a parser.
            return
        self.assertEqual(rows, [])

    def test_private_keyword_member(self):
        self.check_prefix("class A{#if(){}; run(){return this.#if()/2}}")

    def test_regex_body(self):
        self.check_prefix(r"""const r=/["'][/]\//g""")

    def test_comment_quotes(self):
        self.check_prefix("/* '\"` */ // `\"'\n")

    def test_string_decoy(self):
        self.check_prefix("'" + self.decoy + "'")

    def test_template_text_decoy(self):
        self.check_prefix("`x${n} " + self.decoy + "`")

    def test_regex_decoy(self):
        self.check_prefix("/" + self.decoy + "/")

    def test_comment_decoy(self):
        self.check_prefix("/*" + self.decoy + "*/")


if __name__ == "__main__":
    unittest.main()
