"""Check the data seen by the ranker on the published cases."""
from dataclasses import replace
import unittest

from diagnosis.benchmark_replay import default_ranker, replay
from diagnosis.heldout import ARM
from evaluation.baselines import compare, load_cases, simple_rules, slow_backend_check


class MethodologyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pilot = load_cases(False)
        cls.held_out = load_cases(True)

    def test_separate_collections(self):
        cases = self.pilot + self.held_out
        self.assertEqual(len({e.episode_id for e in cases}), 45)
        self.assertEqual(len({e.block_id for e in cases}), 9)
        self.assertEqual(len({e.telemetry for e in cases}), 45)

    def test_case_metadata_and_order_do_not_reach_ranker(self):
        def inputs(episode):
            calls = []

            def observe(rows, **options):
                calls.append((rows, options))
                return default_ranker(rows, **options)

            row = replay([episode], ranker=observe)[0]
            self.assertTrue(all(arm["error_code"] is None for arm in row["arms"].values()))
            self.assertEqual(len(calls), 3)
            return calls

        for case in self.pilot + self.held_out:
            changed = replace(case, episode_id="e0", block_id="b0", position=case.position % 5 + 1,
                              telemetry=tuple(replace(t, slot=f"t{100+i}")
                                              for i, t in enumerate(reversed(case.telemetry))))
            original = inputs(case)
            self.assertEqual(inputs(changed), original)
            operational, graph, policy = (rows for rows, options in original)
            self.assertEqual(operational, graph)
            self.assertEqual(graph, tuple(row for row in policy if row.source_type != "firewall_counter_delta"))

    def test_removing_policy_data_reproduces_dependency_baseline(self):
        delays = 0
        for case in self.pilot + self.held_out:
            masked = tuple(
                replace(t, status="missing", value=None, start_us=None, end_us=None, collected_us=None)
                if t.kind == "policy_drop_delta" else t for t in case.telemetry
            )
            changed = replace(case, telemetry=masked)
            original = replay([case])[0]["arms"]
            without_policy = replay([changed])[0]["arms"]
            self.assertIsNone(without_policy[ARM]["error_code"])
            self.assertEqual(without_policy[ARM]["outcome"],
                             original["operational_dependencies"]["outcome"])
            if simple_rules(case)[1] == "non_policy_path_failure":
                delays += 1
                self.assertEqual(simple_rules(changed), (None, None))
        self.assertEqual(delays, 9)

    def test_retrospective_baselines(self):
        for held_out, blocks in [(False, 4), (True, 5)]:
            counts = compare(held_out)
            self.assertEqual(counts["health_and_counter"]["agreement"], blocks * 5)
            self.assertEqual(counts[ARM]["abstain"], blocks)
            self.assertEqual(counts["direct_health"]["fault"], blocks)
            self.assertEqual(counts["closed_set"]["fault"], blocks * 3)
            self.assertEqual(counts["closed_set"]["healthy"], blocks * 2)
        self.assertEqual(slow_backend_check(), {(None, "non_policy_path_failure"): 3})
