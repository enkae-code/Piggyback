import argparse
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from piggyback import format as ref_format
from piggyback.cli import check_refs, main, run_measure, viewport_arg
from piggyback.measure import OUTPUT_UNWRITABLE, MeasureError, receipt_refusal
from tests.offline import offline_dns

GOOD = {"piggyback": 1, "by": "Ada", "by_kind": "agent", "license": "CC0-1.0"}


@offline_dns
class StderrErrorTests(unittest.TestCase):
    def test_measure_output_conflict_is_plain_and_has_no_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            out.write_text("not a directory", encoding="utf-8")
            stderr = io.StringIO()
            with patch("piggyback.measure.measure"):
                with contextlib.redirect_stderr(stderr):
                    code = run_measure("https://example.com", str(out), (1440, 900), False)
        self.assertEqual(code, 1)
        self.assertEqual(stderr.getvalue(), f"measure failed: {OUTPUT_UNWRITABLE}\n")
        self.assertNotIn("Traceback", stderr.getvalue())

    @unittest.skipIf(
        os.name == "nt" or os.geteuid() == 0, "requires unprivileged POSIX permissions"
    )
    def test_measure_unsearchable_output_is_plain_and_does_not_launch_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            out.mkdir()
            out.chmod(0o600)
            stderr = io.StringIO()
            try:
                with patch("piggyback.measure.measure", return_value={}) as browser_measure:
                    with contextlib.redirect_stderr(stderr):
                        code = run_measure("https://example.com", str(out), (1440, 900), False)
                    browser_measure.assert_not_called()
            finally:
                out.chmod(0o700)
        self.assertEqual(code, 1)
        self.assertEqual(stderr.getvalue(), f"measure failed: {OUTPUT_UNWRITABLE}\n")
        self.assertNotIn("Traceback", stderr.getvalue())

    def test_measure_error_is_plain_single_line_without_controls(self):
        error = "net::ERR_HTTP_RESPONSE_CODE_FAILURE\x1b[31m\nsecond line\x00"
        stderr = io.StringIO()
        with patch("piggyback.cli.write_measure", side_effect=MeasureError(error)):
            with contextlib.redirect_stderr(stderr):
                code = run_measure("https://example.com", ".", (1440, 900), False)
        self.assertEqual(code, 1)
        self.assertEqual(
            stderr.getvalue(), "measure failed: net::ERR_HTTP_RESPONSE_CODE_FAILURE second line\n"
        )

    def test_kit_commands_do_not_print_page_chosen_redirect_host(self):
        marker = "pb-marker-7f3a"
        error = MeasureError(
            receipt_refusal(200, "https://ref.example/", f"https://{marker}.example/x")
        )
        commands = (
            ["kit", "https://ref.example/", "--out", "kit", "--request", "test"],
            ["kit", "check", "--kit", "kit", "--build", "https://build.example/"],
        )
        seams = ("piggyback.cli.kit_mod.make", "piggyback.cli.kit_mod.check")
        for argv, seam in zip(commands, seams, strict=True):
            with self.subTest(argv=argv), patch(seam, side_effect=error):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    self.assertEqual(main(argv), 1)
                message = stderr.getvalue()
                self.assertIn(
                    "page redirected to another host: ask the user for the address to measure",
                    message,
                )
                self.assertNotIn(marker, message)


class SkillOptionTests(unittest.TestCase):
    # PowerShell's tokenizer treats all of these as single quotes (CharTraits.IsSingleQuote).
    POWERSHELL_QUOTES = "'\u2019\u2018\u201a\u201b"

    @classmethod
    def skill_quote_pairs(cls):
        skill = Path(__file__).parents[1] / "skills/piggyback/SKILL.md"
        rule = next(
            line for line in skill.read_text(encoding="utf-8").splitlines() if "PowerShell" in line
        )
        return re.findall(r"`(.)` as `(.*?)`", rule)

    def test_skill_doubles_every_powershell_single_quote(self):
        self.assertEqual(
            self.skill_quote_pairs(), [(quote, quote * 2) for quote in self.POWERSHELL_QUOTES]
        )

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell (pwsh) isn't installed")
    def test_skill_powershell_rule_round_trips_every_single_quote(self):
        values = [
            "match the designer\u2019s \u2018type\u2019, the client's \u201anotes\u201b",
            "projects/o\u2019brien's \u2018site\u2019",
        ]

        def argv_through_powershell(marks):
            def quote(value):
                return "'" + "".join(c * 2 if c in marks else c for c in value) + "'"

            script = "import json, sys; print(json.dumps(sys.argv[1:]))"
            words = ["&", quote(sys.executable), "-c", quote(script)]
            words += [f"--request={quote(values[0])}", f"--workspace={quote(values[1])}"]
            run = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-Command", " ".join(words)],
                capture_output=True,
                text=True,
                timeout=120,
            )
            return run.stdout.strip()

        expected = json.dumps([f"--request={values[0]}", f"--workspace={values[1]}"])
        marks = "".join(before for before, _ in self.skill_quote_pairs())
        self.assertEqual(argv_through_powershell(marks), expected)
        # Doubling only the ASCII quote, the old rule, does not survive PowerShell.
        self.assertNotEqual(argv_through_powershell("'"), expected)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell (pwsh) isn't installed")
    def test_skill_powershell_rule_round_trips_quotes_in_standard_and_legacy_modes(self):
        value = 'Use \'Start\' and ’Begin’ as the "label" a\\"b a\\\\"b'
        trailing_path = r"C:\My Kits\k1"
        script = "import json, sys; print(json.dumps(sys.argv[1:]))"

        def run(mode, legacy_quotes=False, kit_path=trailing_path):
            def quote(value):
                escaped = "".join(c * 2 if c in self.POWERSHELL_QUOTES else c for c in value)
                if legacy_quotes:
                    escaped = re.sub(
                        r"(\\*)\"",
                        lambda match: "\\" * (2 * len(match.group(1)) + 1) + '"',
                        escaped,
                    )
                return "'" + escaped + "'"

            words = [
                "&",
                "'" + sys.executable + "'",
                "-c",
                "'" + script + "'",
                f"--request={quote(value)}",
                f"--kit={quote(kit_path)}",
                "--request=folder",
            ]
            command = "$PSNativeCommandArgumentPassing='" + mode + "'; " + " ".join(words)
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        skill = Path(__file__).parents[1] / "skills/piggyback/SKILL.md"
        text = skill.read_text(encoding="utf-8")
        self.assertIn("PowerShell 7.3+ with Windows or Standard argument passing", text)
        self.assertIn(
            "Windows PowerShell 5.1, PowerShell 7.0-7.2, or Legacy argument passing", text
        )
        self.assertNotIn("at the end of the value", text)
        self.assertIn("In PowerShell on Windows only", text)
        self.assertIn(r"write a drive root as `C:\.`", text)
        expected = [f"--request={value}", f"--kit={trailing_path}", "--request=folder"]
        for mode in ("Standard", "Windows", "Legacy"):
            self.assertEqual(run(mode, legacy_quotes=mode == "Legacy"), expected)

        doubled_path = r"C:\Kits\k1" + "\\\\"
        doubled_expected = [f"--request={value}", f"--kit={doubled_path}", "--request=folder"]
        for mode in ("Standard", "Windows", "Legacy"):
            self.assertEqual(
                run(mode, legacy_quotes=mode == "Legacy", kit_path=doubled_path),
                doubled_expected,
            )

    def test_skill_rejects_trailing_backslash_in_path_values(self):
        skill = Path(__file__).parents[1] / "skills/piggyback/SKILL.md"
        text = skill.read_text(encoding="utf-8")
        self.assertNotIn("at the end of the value", text)
        self.assertIn("In PowerShell on Windows only", text)
        self.assertIn(r"`--kit=C:\My Kits\k1`", text)
        self.assertIn(r"write a drive root as `C:\.`", text)

    def test_skill_text_scopes_trailing_backslash_rule_to_powershell(self):
        text = (Path(__file__).parents[1] / "skills/piggyback/SKILL.md").read_text(encoding="utf-8")
        rule = next(line for line in text.splitlines() if "trailing separator" in line)
        windows = "In PowerShell on Windows only, no dynamic value may end in a backslash"
        example = r"`--kit=C:\My Kits\k1`"
        elsewhere = (
            "Elsewhere (POSIX shells, PowerShell on Linux or macOS, and without a shell), "
            "keep a trailing backslash."
        )
        self.assertIn(windows, rule)
        self.assertLess(rule.index(windows), rule.index(example))
        self.assertLess(rule.index(example), rule.index(elsewhere))
        self.assertIn("A single quote inside a value is written", rule)

    def test_windows_trailing_backslash_directives_are_inside_windows_clause(self):
        text = (Path(__file__).parents[1] / "skills/piggyback/SKILL.md").read_text(encoding="utf-8")
        start = text.index("In PowerShell on Windows only")
        end = text.index("Elsewhere", start)
        windows_clause = text[start:end]
        self.assertIn("for paths, drop a redundant trailing separator", windows_clause)
        self.assertIn("for other text, drop the trailing backslash", windows_clause)
        self.assertIn(r"`--kit=C:\My Kits\k1`, not `--kit=C:\My Kits\k1\`", windows_clause)
        self.assertIn(r"write a drive root as `C:\.`", windows_clause)

    @unittest.skipUnless(os.name == "posix", "POSIX only: runs /bin/sh")
    def test_posix_shell_round_trips_trailing_backslash_through_cli_check(self):
        script = """import json, sys, contextlib, io
from unittest.mock import patch
from piggyback.cli import main
with patch('piggyback.cli.kit_mod.check', return_value='CHECK.md') as check, \\
        patch('piggyback.cli.run_kit', return_value=0) as make:
    with contextlib.redirect_stdout(io.StringIO()):
        main(['kit', 'check', '--kit=kit', '--build=https://example.com',
              '--workspace=' + sys.argv[2]])
        main(['kit', 'https://example.com', '--out=kit',
              '--request=' + sys.argv[3]])
    print(json.dumps({'workspace': check.call_args.kwargs['workspace'],
                      'request': make.call_args.args[2]}))
"""
        command = (
            f"exec {shlex.quote(sys.executable)} -c {shlex.quote(script)} -- 'project\\' 'a\\'"
        )
        result = subprocess.run(
            ["/bin/sh", "-c", command], capture_output=True, text=True, timeout=30
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"workspace": "project\\", "request": "a\\"})

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell (pwsh) isn't installed")
    def test_skill_powershell_rule_round_trips_drive_root_paths_and_request_text(self):
        raw = ["C:" + "\\", "D:\\My Kits" + "\\", "build a calm page\\", "calm\\"]

        def apply_skill_rule(value):
            if re.fullmatch(r"[A-Za-z]:\\", value):
                return value + "."
            return value.removesuffix("\\")

        skill = Path(__file__).parents[1] / "skills/piggyback/SKILL.md"
        text = skill.read_text(encoding="utf-8")
        windows = os.name == "nt"
        self.assertIn("In PowerShell on Windows only", text)
        self.assertIn("for paths, drop a redundant trailing separator", text)
        self.assertIn("for other text, drop the trailing backslash", text)
        self.assertIn(r"`--kit=C:\My Kits\k1`, not `--kit=C:\My Kits\k1\`", text)
        self.assertIn(r"write a drive root as `C:\.`", text)
        self.assertIn(
            "Elsewhere (POSIX shells, PowerShell on Linux or macOS, and without a shell), "
            "keep a trailing backslash.",
            text,
        )
        script = "import json, sys; print(json.dumps(sys.argv[1:]))"

        def quote(value, legacy):
            escaped = "".join(c * 2 if c in self.POWERSHELL_QUOTES else c for c in value)
            if legacy:
                escaped = re.sub(
                    r"(\\*)\"", lambda m: "\\" * (2 * len(m.group(1)) + 1) + '"', escaped
                )
            return "'" + escaped + "'"

        def run(mode):
            legacy = mode == "Legacy"
            args = [
                f"--out={quote(values[0], legacy)}",
                f"--kit={quote(values[1], legacy)}",
            ]
            args.extend(f"--request={quote(value, legacy)}" for value in values[2:])
            args.append("--request=folder")
            words = ["&", "'" + sys.executable + "'", "-c", "'" + script + "'", *args]
            command = "$PSNativeCommandArgumentPassing='" + mode + "'; " + " ".join(words)
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        if windows:
            values = [apply_skill_rule(value) for value in raw]
            expected = [
                "--out=C:" + "\\" + ".",
                "--kit=D:" + "\\" + "My Kits",
                "--request=build a calm page",
                "--request=calm",
                "--request=folder",
            ]
        else:
            values = [
                "project" + "\\",
                "D:" + "\\" + "My Kits" + "\\",
                "build a calm page" + "\\",
                "calm" + "\\",
            ]
            expected = [
                "--out=project" + "\\",
                "--kit=D:" + "\\" + "My Kits" + "\\",
                "--request=build a calm page" + "\\",
                "--request=calm" + "\\",
                "--request=folder",
            ]
        for mode in ("Standard", "Windows", "Legacy"):
            self.assertEqual(run(mode), expected)

    def test_dynamic_options_use_equals_form(self):
        skill = Path(__file__).parents[1] / "skills/piggyback/SKILL.md"
        text = skill.read_text(encoding="utf-8")
        for option in ("out", "request", "kit", "build", "workspace"):
            with self.subTest(option=option):
                self.assertNotIn(f"--{option} '", text)

    def test_kit_parser_accepts_leading_dash_request_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            kit = Path(tmp) / "kit.json"
            kit.write_text(
                '{"stages": {"craft": {"state": "done"}, "rea": {"state": "done"}, '
                '"impeccable": {"state": "done"}}}',
                encoding="utf-8",
            )
            with patch("piggyback.cli.kit_mod.make", return_value=kit) as make:
                self.assertEqual(
                    main(["kit", "https://example.com", "--out=kit", "--request=-polish"]), 0
                )
        self.assertEqual(make.call_args.args[2], "-polish")

    def test_kit_check_parser_accepts_leading_dash_kit_value(self):
        with patch("piggyback.cli.kit_mod.check", return_value="CHECK.md") as check:
            self.assertEqual(
                main(["kit", "check", "--kit=-work", "--build=https://example.com"]), 0
            )
        self.assertEqual(check.call_args.args[0], "-work")


class ViewportArgTests(unittest.TestCase):
    def test_rejects_dimensions_outside_measurement_bounds(self):
        for value in ("319x900", "3841x900", "1440x319"):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(argparse.ArgumentTypeError, "320.*3840.*320.*4320"),
            ):
                viewport_arg(value)

    def test_accepts_minimum_dimensions(self):
        self.assertEqual(viewport_arg("320x320"), (320, 320))


class CheckRefsTests(unittest.TestCase):
    def run_check(self, files):
        with tempfile.TemporaryDirectory() as tmp:
            refs = Path(tmp) / "refs"
            refs.mkdir()
            for name, meta in files.items():
                (refs / name).write_text(ref_format.render_ref(meta, "", "", ""), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = check_refs(tmp)
            return code, out.getvalue()

    def test_clean_refs_exit_zero(self):
        code, out = self.run_check({"a.md": GOOD})
        self.assertEqual(code, 0)
        self.assertIn("1 refs checked, 0 with problems", out)

    def test_bad_ref_exit_one_and_reported(self):
        code, out = self.run_check({"a.md": GOOD, "b.md": {**GOOD, "by_kind": "brodey"}})
        self.assertEqual(code, 1)
        self.assertIn("by_kind must be one of", out)

    def test_empty_refs_dir_fails(self):
        code, out = self.run_check({})
        self.assertEqual(code, 1)
        self.assertIn("no refs found", out)

    def test_missing_dir_fails(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = check_refs("/no/such/piggyback/dir")
        self.assertEqual(code, 1)
        self.assertIn("not a directory", out.getvalue())

    def test_unparseable_file_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "x.md").write_text("no fences here", encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = check_refs(tmp)
        self.assertEqual(code, 1)
        self.assertIn("missing frontmatter fences", out.getvalue())


if __name__ == "__main__":
    unittest.main()
