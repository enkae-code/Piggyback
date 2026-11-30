import argparse
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from piggyback import format as ref_format
from piggyback.cli import check_refs, main, run_measure, viewport_arg
from piggyback.measure import MeasureError, receipt_refusal

GOOD = {"piggyback": 1, "by": "Ada", "by_kind": "agent", "license": "CC0-1.0"}


class StderrErrorTests(unittest.TestCase):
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
