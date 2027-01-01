import json
from pathlib import Path
import unittest

from diagnosis import benchmark_contracts as contract
from diagnosis.benchmark_replay import replay
from evaluation.checks import check_pilot, check_timing

ROOT = Path(__file__).resolve().parents[1]


class EvaluationChecks(unittest.TestCase):
    def test_wrong_label_on_abstention(self):
        data = ROOT / "evaluation"
        path = data / "evidence/block-seed-17.json"
        rows = replay(contract.parse_episodes(contract.read_json(path)))
        labels = json.loads((data / "evaluation-labels.json").read_text())
        check_pilot(17, rows, labels)
        # The ranker abstained on the delay, so relabelling it leaves accuracy unchanged.
        delay = next(row for row in rows if row["position"] == 4)
        labels[delay["episode_id"]] = "network_policy_denial"
        with self.assertRaisesRegex(ValueError, "pilot label"):
            check_pilot(17, rows, labels)

    def test_timing_cutoff(self):
        ledger = json.loads((ROOT / "timing_study/results/seed2/ledger.json").read_text())
        check_timing(2, ledger)
        ledger["later_us"] += 1
        with self.assertRaisesRegex(ValueError, "four-second cutoff"):
            check_timing(2, ledger)

    def test_timing_trial_requires_clean_collection_and_recovery(self):
        path = ROOT / "timing_study/results/seed2/ledger.json"
        for field, value in [
            ("collector_errors", ["timeout"]),
            ("recovery", "failed"),
            ("cleanup", "failed"),
            ("reset", "failed"),
        ]:
            with self.subTest(field=field):
                ledger = json.loads(path.read_text())
                ledger["attempts"][0][field] = value
                with self.assertRaisesRegex(ValueError, field.split("_")[0]):
                    check_timing(2, ledger)

    def test_reordered_trials_cannot_validate_their_own_schedule(self):
        ledger = json.loads((ROOT / "timing_study/results/seed2/ledger.json").read_text())
        ledger["attempts"].reverse()
        ledger["order"].reverse()
        with self.assertRaisesRegex(ValueError, "timing conditions"):
            check_timing(2, ledger)
