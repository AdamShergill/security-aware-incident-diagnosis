"""Exercise interrupted timing runs without starting containers."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from timing_study import matched
from timing_study.decision_history import history
from timing_study.score_cutoffs import summarize


class TimingRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.run_dir = Path(temp.name) / "trial"

    def test_unverified_recovery_cannot_enter_either_report(self):
        source = Path(__file__).resolve().parents[1] / "timing_study/results/seed2"
        shutil.copytree(source, self.run_dir)
        path = self.run_dir / "ledger.json"
        for step in ("cleanup", "recovery", "reset"):
            ledger = json.loads((source / "ledger.json").read_text())
            del ledger["attempts"][0][step]
            path.write_text(json.dumps(ledger))
            for report in (summarize, history):
                with self.subTest(step=step, report=report.__name__):
                    with self.assertRaisesRegex(ValueError, step):
                        report(self.run_dir)

    def test_capture_and_cleanup_failures_are_both_recorded(self):
        with patch.object(matched, "StudyRuntime", autospec=True) as factory:
            runtime = factory.return_value
            runtime.project = "test"
            runtime.preflight.return_value = {}
            runtime.intent.return_value = {}
            runtime.apply.side_effect = RuntimeError("apply failed")
            runtime.cleanup.side_effect = RuntimeError("cleanup failed")
            with self.assertRaisesRegex(RuntimeError, "cleanup failed"):
                matched.run(self.run_dir, 2, connection=True)
            runtime.reset.assert_not_called()
            runtime.prepare.assert_called_once()
        attempts = json.loads((self.run_dir / "ledger.json").read_text())["attempts"]
        self.assertIn("apply failed", attempts[0]["error"])
        self.assertEqual(attempts[0]["cleanup"], "failed")
        self.assertIn("cleanup failed", attempts[0]["recovery_error"])
        self.assertTrue(all(a["execution"] == "not_attempted" for a in attempts[1:]))

    def test_recovery_and_reset_errors_identify_the_failed_step(self):
        for operation, step in (("ready", "recovery"), ("reset", "reset")):
            with self.subTest(step=step), patch.object(matched, "StudyRuntime", autospec=True) as factory:
                runtime = factory.return_value
                getattr(runtime, operation).side_effect = RuntimeError("unverified")
                row = {"condition": "P"}
                with self.assertRaisesRegex(RuntimeError, "unverified"):
                    matched.finish_attempt(runtime, row, {})
                self.assertEqual(row["cleanup"], "passed")
                self.assertEqual(row[step], "failed")
                if step == "recovery":
                    runtime.reset.assert_not_called()
                else:
                    self.assertEqual(row["recovery"], "passed")

    def test_collector_error_prevents_scoring(self):
        source = Path(__file__).resolve().parents[1] / "timing_study/results/seed2"
        shutil.copytree(source, self.run_dir)
        path = self.run_dir / "ledger.json"
        ledger = json.loads(path.read_text())
        ledger["attempts"][0]["collector_errors"] = ["lost events"]
        path.write_text(json.dumps(ledger))
        with self.assertRaisesRegex(ValueError, "collector errors"):
            summarize(self.run_dir)
