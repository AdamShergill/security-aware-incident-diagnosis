"""Opt-in destructive-to-local-Compose tests; never run by ordinary discovery.

COMP8800_LIVE=1 python3 -m unittest discover -s tests -p test_live_experiments.py -v
Requires the documented local Docker environment and noninteractive sudo.
"""
import json
import os
import unittest

from diagnosis.experiments import run_experiment


@unittest.skipUnless(os.environ.get("COMP8800_LIVE") == "1", "Set COMP8800_LIVE=1 to authorize live local Compose faults")
class LiveExperimentTests(unittest.TestCase):
    def verify(self, scenario):
        root = run_experiment(scenario)
        manifest = json.loads((root / "manifest.json").read_text())
        evaluation = json.loads((root / "evaluation.json").read_text())
        self.assertEqual(manifest["status"], "passed")
        self.assertTrue(manifest["recovery_verified"])
        self.assertTrue(evaluation["matches_ground_truth"])
        self.assertGreater(evaluation["association_counts"].get("confirmed", 0), 0)
        self.assertEqual(evaluation["association_counts"].get("legacy", 0), 0)
        if scenario == "security":
            self.assertTrue(manifest["firewall_rule_removed"])
        print(f"Live {scenario} artifacts: {root}")

    def test_live_operational(self):
        self.verify("operational")

    def test_live_security(self):
        self.verify("security")
