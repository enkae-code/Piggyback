import hashlib
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from piggyback import recon

CAPTURE = "c" * 32
GOOD = b"e.to(t,{duration:.8})"


class ReconTests(unittest.TestCase):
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
            self.assertEqual(limits, [[1, 1], [192 * 1024**2] * 2, [0, 0], [0, 0]])
