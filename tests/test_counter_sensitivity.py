"""Characterize the frozen ranker on modified copies of recorded cases."""
from dataclasses import replace
import unittest

from diagnosis import benchmark_contracts as contract
from diagnosis.benchmark_replay import replay
from evaluation.checks import check_capture
from evaluation.counter_sensitivity import EVIDENCE, add_drop, decision, delays


class CounterSensitivityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        block = contract.parse_episodes(contract.read_json(EVIDENCE / "block-seed-17.json"))
        cls.denial = next(ep for ep in block if ep.position == 3)

    def test_shared_counter_can_change_a_delay_diagnosis(self):
        cases = list(delays())
        self.assertEqual(len({ep.episode_id for ep in cases}), 9)
        for episode in cases:
            with self.subTest(episode=episode.episode_id):
                self.assertEqual(decision(episode), "insufficient_evidence")
                self.assertEqual(decision(add_drop(episode, "other")), "insufficient_evidence")
                self.assertEqual(decision(add_drop(episode, "shared")), "network_policy_denial")

    def test_missing_counter_leaves_denial_unresolved(self):
        telemetry = tuple(
            replace(t, status="missing", value=None, start_us=None, end_us=None, collected_us=None)
            if t.scope == "shared" else t for t in self.denial.telemetry
        )
        self.assertEqual(decision(replace(self.denial, telemetry=telemetry)), "insufficient_evidence")

    def test_success_log_conflicts_with_502_and_drop(self):
        telemetry = tuple(
            replace(t, value=True) if t.kind == "dependency_result" else t
            for t in self.denial.telemetry
        )
        self.assertEqual(decision(replace(self.denial, telemetry=telemetry)), "ambiguous")

    def test_omitted_counter_invalidates_capture_even_when_prediction_is_unchanged(self):
        telemetry = tuple(t for t in self.denial.telemetry if t.scope != "other")
        incomplete = replace(self.denial, telemetry=telemetry)
        self.assertEqual(decision(incomplete), decision(self.denial))
        with self.assertRaisesRegex(ValueError, "telemetry slots"):
            check_capture(replay([incomplete])[0])

    def test_prediction_error_cannot_count_as_an_abstention(self):
        def broken_ranker(*args, **kwargs):
            raise ValueError("simulated failure")

        row = replay([self.denial], ranker=broken_ranker)[0]
        with self.assertRaisesRegex(ValueError, "prediction failed"):
            check_capture(row)
