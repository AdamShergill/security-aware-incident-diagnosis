"""Regression tests for the offline evidence and evaluation boundaries."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from diagnosis import paired_evaluation as paired
from diagnosis.correlation import load_logs
from diagnosis.evidence import load_evidence


class PairedEvaluationTests(unittest.TestCase):
    roots = tuple(paired.ROOT / "results" / name for name in paired.RUNS)

    def setUp(self):
        # Milestone archive contains both captures. A source-only checkout may
        # have only ignored results, so the offline data prerequisite is explicit.
        if not all((root / "manifest.json").is_file() for root in self.roots):
            self.skipTest("The two preserved live captures are required")
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.copy = Path(scratch.name) / "renamed-case"
        shutil.copytree(self.roots[1], self.copy)

    def predictions(self, root):
        report = paired.evaluate_runs([root])["runs"][0]
        return {
            name: {key: value for key, value in arm.items()
                   if key not in {"processing_ns", "metrics"}}
            for name, arm in report["arms"].items()
        }

    def test_common_candidates_and_exact_operational_mask(self):
        runs = paired.evaluate_runs(self.roots)["runs"]
        for row in runs:
            baseline, graph, policy = row["arms"].values()
            self.assertEqual(baseline["evidence"], graph["evidence"])
            self.assertEqual(graph["evidence"], [
                item for item in policy["evidence"] if not item["evidence_id"].startswith("P")
            ])
            for arm in row["arms"].values():
                self.assertEqual(set(paired.CATEGORIES), {item["cause"] for item in arm["candidates"]})
                ids = {item["evidence_id"] for item in arm["evidence"]}
                for candidate in arm["candidates"]:
                    self.assertLessEqual(set(candidate["supporting_evidence"] + candidate["contradicting_evidence"]), ids)
                    for rule in candidate["rule_contributions"]:
                        self.assertLessEqual(set(rule["evidence_ids"]), ids)
                self.assertGreaterEqual(arm["processing_ns"], 0)
        self.assertEqual(runs[0]["arms"]["operational_only"]["decision"], "backend_unavailable")
        self.assertEqual(runs[1]["arms"]["operational_dependencies_security"]["decision"], "network_policy_denial")
        self.assertFalse(runs[1]["arms"]["operational_dependencies"]["metrics"]["top1"])

    def test_valid_wrong_prediction_and_failed_recovery_are_retained(self):
        path = self.copy / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest.update(status="failed", recovery_verified=False, cleanup_errors=["recorded failure"])
        path.write_text(json.dumps(manifest))
        real_predict = paired.predict

        def wrong(*args, **kwargs):
            prediction = real_predict(*args, **kwargs)
            return {**prediction, "outcome": "ranked", "decision": "upstream_unavailable",
                    "supported_ranks": ["upstream_unavailable"]}

        with patch.object(paired, "predict", side_effect=wrong):
            row = paired.evaluate_runs([self.copy])["runs"][0]
        self.assertEqual(row["assessment"]["validity"], "valid")
        self.assertFalse(row["assessment"]["recovery"]["reported_verified"])
        for arm in row["arms"].values():
            self.assertFalse(arm["metrics"]["top1"])
            self.assertFalse(arm["metrics"]["classification_correct"])

    def test_manifest_comments_paths_and_log_payload_do_not_change_predictions(self):
        original = self.predictions(self.roots[1])
        manifest_path = self.copy / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest.update(expected_cause="backend_unavailable", expected_category="operational",
                        request_ids={"fault": "wrong"}, window_start="1900-01-01T00:00:00Z",
                        scenario="wrong")
        manifest_path.write_text(json.dumps(manifest))
        directory = self.copy / "evidence"
        for name in ("iptables-before-request.txt", "iptables-after-request.txt"):
            path = directory / name
            path.write_text(path.read_text().replace(self.roots[1].name, "different-comment"))
        path = directory / "service-logs.txt"
        lines = [json.dumps({**json.loads(line), "scenario": "different-scenario"})
                 for line in path.read_text().splitlines() if line.startswith("{")]
        self.assertTrue(lines)
        path.write_text("\n".join(lines))
        self.assertEqual(self.predictions(self.copy), original)
        manifest_path.write_text("{malformed")
        row = paired.evaluate_runs([self.copy])["runs"][0]
        self.assertEqual(row["assessment"]["validity"], "unverified")
        self.assertTrue(all(arm["metrics"]["top1"] is None for arm in row["arms"].values()))
        self.assertEqual(self.predictions(self.copy), original)

    def test_projection_order_and_identifiers_are_deterministic(self):
        directory = self.copy / "evidence"
        records = load_evidence(directory) + load_logs(directory / "service-logs.txt")
        result = paired.project(records)
        self.assertEqual(result, paired.project(list(reversed(records))))
        self.assertEqual(result, paired.project([
            replace(item, evidence_id="arbitrary", source="hidden-path") for item in records
        ]))

    def test_wrong_request_stale_and_undated_records_are_excluded(self):
        directory = self.copy / "evidence"
        records = load_evidence(directory) + load_logs(directory / "service-logs.txt")
        event = next(item for item in records if item.signal == "dependency_request_failed")
        projected, _, counts = paired.project(records + [
            replace(event, request_id="unrelated"),
            replace(event, timestamp="2001-01-01T00:00:00Z"),
            replace(event, timestamp=None, collected_at=event.timestamp),
        ])
        self.assertEqual(projected, paired.project(records)[0])
        self.assertEqual(counts["different_request"], 1)
        self.assertEqual(counts["outside_window"], 1)
        self.assertEqual(counts["missing_event_time_or_interval"], 1)

    def test_missing_and_malformed_prediction_inputs_do_not_drop_valid_case(self):
        directory = self.copy / "evidence"
        (directory / "service-logs.txt").unlink()
        (directory / "upstream-request.json").write_text("[]")
        row = paired.evaluate_runs([self.copy])["runs"][0]
        self.assertEqual(row["assessment"]["validity"], "valid")
        for arm in row["arms"].values():
            self.assertEqual(arm["outcome"], "insufficient_evidence")
            self.assertFalse(arm["metrics"]["top1"])

    def test_malformed_label_does_not_change_validity(self):
        path = self.copy / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["expected_cause"] = ["malformed"]
        path.write_text(json.dumps(manifest))
        row = paired.evaluate_runs([self.copy])["runs"][0]
        self.assertEqual(row["assessment"]["validity"], "valid")
        self.assertIsNone(row["assessment"]["expected_cause"])
        self.assertTrue(all(arm["metrics"]["top1"] is None for arm in row["arms"].values()))

    def test_false_security_attribution_and_cause_category_distinction(self):
        assessment = {"validity": "valid", "expected_cause": "backend_unavailable",
                      "expected_category": "operational"}
        policy = paired.score({"decision": "network_policy_denial",
                              "supported_ranks": ["network_policy_denial"]}, assessment)
        self.assertTrue(policy["false_security_attribution"])
        local = paired.score({"decision": "upstream_unavailable",
                             "supported_ranks": ["upstream_unavailable", "backend_unavailable"]}, assessment)
        self.assertEqual(local, {"top1": False, "top3": True, "classification_correct": True,
                                 "false_security_attribution": False})
