import unittest

from timing_study.matched import predictions
from timing_study.score_cutoffs import evidence_times


class CutoffTests(unittest.TestCase):
    def setUp(self):
        self.slots = [{
            "slot": "t1",
            "kind": "request_status",
            "scope": "target",
            "port": None,
            "value": 502,
            "status": "observed",
            "start_us": 0,
            "end_us": 2_000_000,
            "collected_us": 2_000_000,
        }]
        self.events = [
            dict(name="dependency_request_started", event_us=100, received_us=9_000),
            dict(name="request_received", event_us=3_100, received_us=12_000),
            dict(name="response_ready", event_us=3_003_100, received_us=3_200_000),
        ]

    def choice(self, cutoff):
        view = predictions(self.slots, self.events, cutoff)
        return view["decisions"]["security_plus_timing"]

    def test_late_arrival_at_collector(self):
        self.assertEqual(self.choice(2_000_000), "insufficient_evidence")
        self.assertEqual(self.choice(3_199_999), "insufficient_evidence")
        self.assertEqual(self.choice(3_200_000), "slow_backend_processing")

    def test_late_backend_arrival_and_missing_receipt(self):
        self.events[1].update(event_us=3_001_100, received_us=3_150_000)
        self.assertEqual(self.choice(4_000_000), "non_policy_path_failure")
        self.events.pop(1)
        self.assertEqual(self.choice(4_000_000), "insufficient_evidence")

    def test_actuator_metadata_cannot_substitute_for_service_event(self):
        self.events[-1]["name"] = "actuator_end"
        self.assertEqual(self.choice(4_000_000), "insufficient_evidence")

    def test_evidence_times_include_receipt_and_exclude_future_events(self):
        times = evidence_times(self.slots, self.events, 2_000_000, 3_100_000)
        self.assertEqual(times, [2_000_000, 3_100_000])
        times = evidence_times(self.slots, self.events, 2_000_000, 4_000_000)
        self.assertEqual(times, [2_000_000, 3_200_000, 4_000_000])
