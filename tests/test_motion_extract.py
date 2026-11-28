import json
import re
import unittest
from collections import Counter
from pathlib import Path

from piggyback import _motion_extract as motion

FIXTURES = Path(__file__).parent / "fixtures" / "recon"


class MotionExtractTests(unittest.TestCase):
    def test_answer_keys(self):
        found, expected = Counter(), Counter()
        for style in ("plain", "minified"):
            page = (FIXTURES / f"{style}.html").read_text()
            keys = json.loads((FIXTURES / f"{style}.json").read_text())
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
                    self.assertEqual(missed, 0)
                    for target, prop, value, unit, *_ in rows:
                        self.assertTrue(motion.valid_target(target))
                        self.assertTrue(motion.valid_value(prop, value, unit))
            self.assertEqual(keys, {})
        if __name__ == "__main__":
            for lib in sorted(expected):
                print(f"{lib}: {found[lib]}/{expected[lib]} (0 false)")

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


if __name__ == "__main__":
    unittest.main()
