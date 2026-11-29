"""Initiating-cause ranking, independent classification, and explanation contracts."""
from dataclasses import asdict, replace
import contextlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from diagnosis.classification import classify
from diagnosis.correlation import (CorrelationWindow, correlate_evidence, load_logs,
                                   select_request, request_window)
from diagnosis.dependencies import DependencyGraph, load_dependency_graph
from diagnosis.engine import diagnose
from diagnosis.evidence import load_evidence
from diagnosis.models import Evidence
from diagnosis.__main__ import main


class RankingTests(unittest.TestCase):
    def setUp(self):
        self.graph = DependencyGraph(["upstream", "backend", "store", "other"],
                                     [("upstream", "backend"), ("backend", "store")])
        self.window = CorrelationWindow("2026-01-01T00:00:00Z", "2026-01-01T00:01:00Z")

    def item(self, identity, kind="stopped", service="backend", **kwargs):
        kinds = {
            "stopped": ("container", "container_snapshot", "container_state", "exited", "unhealthy"),
            "healthy": ("service_health", "health_response", "healthy", True, "healthy"),
            "unhealthy": ("service_health", "health_response", "healthy", False, "unhealthy"),
            "probe": ("service_health", "http_status", "probe_status", "000", "unhealthy"),
            "failed": ("application_log", "application_log", "dependency_request_failed", {}, "unhealthy"),
            "succeeded": ("application_log", "application_log", "dependency_request_succeeded", {}, "healthy"),
            "drop": ("network", "firewall_counter_delta", "firewall_drop_delta", 2, "unhealthy"),
        }
        category, source_type, signal, value, state = kinds[kind]
        fields = dict(service=service, timestamp="2026-01-01T00:00:10Z", request_id="r",
                      source_type=source_type, state=state, provenance={"line": identity})
        fields.update(kwargs)
        return Evidence(identity, category, signal, value, "source", **fields)

    def run_rank(self, items, **kwargs):
        result = correlate_evidence(items, self.graph, service="upstream", request_id="r",
                                    window=self.window, mode="legacy")
        return diagnose("incident", result, self.graph, **kwargs)

    def candidate(self, report, component, cause=None):
        return next(h for h in report.hypotheses if h.component == component
                    and (cause is None or h.cause == cause))

    def failed(self, identity="call", service="upstream", dependency="backend", **kwargs):
        return self.item(identity, "failed", service, dependency=dependency, **kwargs)

    def test_direct_failure_beats_many_caller_errors(self):
        items = [self.item("stopped")] + [self.failed(str(i), timestamp="2026-01-01T00:00:20Z") for i in range(20)]
        report = self.run_rank(items)
        self.assertEqual(report.outcome, "ranked")
        self.assertEqual(report.hypotheses[0].component, "backend")
        self.assertEqual(report.hypotheses[0].score, 90)
        self.assertEqual(self.candidate(report, "upstream").score, 0)

    def test_multihop_initiating_component(self):
        report = self.run_rank([self.item("root", service="store"),
                                self.failed("middle", "backend", "store", timestamp="2026-01-01T00:00:15Z"),
                                self.failed("caller", timestamp="2026-01-01T00:00:20Z")])
        self.assertEqual(report.hypotheses[0].component, "store")
        self.assertEqual(report.hypotheses[0].supporting_evidence, ["caller", "middle", "root"])
        self.assertIn("reachable", report.hypotheses[0].dependency_explanation)

    def test_symptoms_alone_are_insufficient(self):
        self.assertEqual(self.run_rank([self.failed()]).outcome, "insufficient_evidence")

    def test_network_requires_conjunction(self):
        drop = self.item("drop", "drop", "upstream", dependency="backend")
        healthy = self.item("healthy", "healthy")
        for items in ([drop], [healthy], [drop, healthy], [self.failed(), healthy]):
            with self.subTest(ids=[i.evidence_id for i in items]):
                network = self.candidate(self.run_rank(items), "upstream → backend")
                self.assertEqual(network.score, 0)
        report = self.run_rank([drop, healthy, self.failed()])
        self.assertEqual(report.hypotheses[0].cause, "network_policy_denial")
        self.assertEqual(report.hypotheses[0].score, 95)

    def test_network_without_health_is_tentative(self):
        report = self.run_rank([self.item("drop", "drop", "upstream", dependency="backend"), self.failed()])
        network = self.candidate(report, "upstream → backend")
        self.assertTrue(any("health is unavailable" in text for text in network.limitations))
        self.assertGreater(network.score, 0)

    def test_wrong_edge_firewall_cannot_support(self):
        report = self.run_rank([self.item("drop", "drop", "backend", dependency="store"), self.failed()])
        self.assertEqual(self.candidate(report, "upstream → backend").score, 0)
        self.assertEqual(self.candidate(report, "backend → store").score, 0)

    def test_stale_unrelated_and_invalid_firewall(self):
        for kwargs in ({"timestamp": "2025-01-01T00:00:00Z"}, {"request_id": "other"}, {"service": "other"}, {"timestamp": "bad"}):
            fields = dict(service="upstream", dependency="backend")
            fields.update(kwargs)
            drop = self.item("drop", "drop", **fields)
            report = self.run_rank([drop, self.failed(), self.item("health", "healthy")])
            self.assertEqual(self.candidate(report, "upstream → backend").score, 0)
            self.assertNotIn("drop", [e.evidence_id for e in report.evidence])

    def test_healthy_and_empty_outcomes(self):
        self.assertEqual(self.run_rank([]).outcome, "insufficient_evidence")
        report = self.run_rank([self.item("health", "healthy")])
        self.assertEqual(report.outcome, "healthy")
        self.assertEqual(report.hypotheses[0].cause, "healthy")

    def test_conflicting_component_observations(self):
        report = self.run_rank([self.item("bad"), self.item("good", "healthy")])
        self.assertEqual(report.outcome, "ambiguous")
        candidate = self.candidate(report, "backend")
        self.assertEqual(candidate.supporting_evidence, ["bad"])
        self.assertEqual(candidate.contradicting_evidence, ["good"])
        self.assertEqual(candidate.score, 20)

    def test_conflicting_communications(self):
        report = self.run_rank([self.item("drop", "drop", "upstream", dependency="backend"), self.failed(),
                                self.item("ok", "succeeded", "upstream", dependency="backend")])
        self.assertEqual(report.outcome, "ambiguous")
        self.assertIn("ok", self.candidate(report, "upstream → backend").contradicting_evidence)

    def test_duplicates_do_not_inflate_score(self):
        one = self.run_rank([self.item("a"), self.failed()])
        many = self.run_rank([self.item("a"), self.item("b"), self.failed(), self.failed("call2")])
        self.assertEqual(one.hypotheses[0].score, many.hypotheses[0].score)
        self.assertEqual(len(many.hypotheses[0].supporting_evidence), 4)
        self.assertEqual(len(many.evidence), 4)

    def test_temporal_precedence_and_collection_independence(self):
        early = self.run_rank([self.item("bad", collected_at="2026-02-01T00:00:00Z"), self.failed(timestamp="2026-01-01T00:00:20Z")])
        late = self.run_rank([self.item("bad", timestamp="2026-01-01T00:00:30Z"), self.failed(timestamp="2026-01-01T00:00:20Z")])
        self.assertGreater(early.hypotheses[0].score, late.hypotheses[0].score)
        self.assertIn("failure_observed_after_symptom", [c.rule for c in late.hypotheses[0].rule_contributions])

    def test_overlapping_intervals_do_not_establish_precedence(self):
        report = self.run_rank([self.item("bad", timestamp=None, observation_start=self.window.start,
                                         observation_end=self.window.end), self.failed()])
        self.assertNotIn("failure_precedes_symptom", [c.rule for c in report.hypotheses[0].rule_contributions])

    def test_legacy_downweight_and_reject_policy(self):
        confirmed = self.run_rank([self.item("bad")])
        legacy = self.run_rank([self.item("bad", timestamp=None)])
        rejected = self.run_rank([self.item("bad", timestamp=None)], allow_legacy=False)
        self.assertLess(legacy.hypotheses[0].score, confirmed.hypotheses[0].score)
        self.assertEqual(legacy.hypotheses[0].rule_contributions[0].association_status, "legacy")
        self.assertEqual(rejected.outcome, "insufficient_evidence")

    def test_legacy_duplicates_do_not_dilute_confirmed(self):
        report = self.run_rank([self.item("confirmed"), self.item("legacy", timestamp=None)])
        self.assertEqual(report.hypotheses[0].score, 60)
        self.assertEqual(report.hypotheses[0].rule_contributions[0].association_status, "confirmed")

    def test_excluded_status_is_respected(self):
        correlation = correlate_evidence([self.item("bad")], self.graph, service="upstream", request_id="r", window=self.window)
        correlation = replace(correlation, associations=(replace(correlation.associations[0], status="excluded"),))
        self.assertEqual(diagnose("excluded", correlation, self.graph).outcome, "insufficient_evidence")

    def test_forged_confirmation_rechecked(self):
        correlation = correlate_evidence([self.item("bad", timestamp="2025-01-01T00:00:00Z")], self.graph, service="upstream", request_id="r", window=self.window)
        correlation = replace(correlation, associations=(replace(correlation.associations[0], status="confirmed"),))
        self.assertEqual(diagnose("stale", correlation, self.graph).outcome, "insufficient_evidence")

    def test_ties_deterministic_and_ambiguous(self):
        items = [self.item("b"), self.item("s", service="store")]
        report = self.run_rank(items)
        self.assertEqual(report.outcome, "ambiguous")
        self.assertEqual(asdict(report), asdict(self.run_rank(list(reversed(items)))))
        self.assertEqual([h.component for h in report.hypotheses[1:3]], ["backend", "store"])

    def test_all_references_and_signed_totals_resolve(self):
        report = self.run_rank([self.item("bad"), self.failed(), self.item("healthy", "healthy")])
        ids = {e.evidence_id for e in report.evidence}
        for candidate in report.hypotheses:
            self.assertEqual(candidate.score, sum(c.points for c in candidate.rule_contributions))
            self.assertTrue(set(candidate.supporting_evidence + candidate.contradicting_evidence) <= ids)
            for rule in candidate.rule_contributions:
                self.assertTrue(set(rule.evidence_ids) <= ids)
                self.assertTrue(rule.explanation)

    def test_classification_separate_and_invalid_data(self):
        self.assertEqual(classify(self.item("bad")), "component_stopped")
        self.assertIsNone(classify(self.item("bad", timestamp="bad")))
        self.assertIsNone(classify(replace(self.item("drop", "drop"), value=True)))
        report = self.run_rank([self.item("bad", timestamp="bad")])
        self.assertEqual(report.outcome, "insufficient_evidence")

    def test_unrelated_component_excluded(self):
        report = self.run_rank([self.item("other", service="other")])
        self.assertEqual(report.outcome, "insufficient_evidence")
        self.assertNotIn("other", [h.component for h in report.hypotheses])

    def test_original_fixtures_and_cli_explanations(self):
        for name, cause in (("operational", "backend_unavailable"), ("security", "network_policy_denial")):
            root = Path(__file__).parent / "fixtures" / name
            with patch("sys.argv", ["diagnosis", str(root)]), contextlib.redirect_stdout(io.StringIO()) as output:
                main()
            report = json.loads(output.getvalue())
            self.assertEqual(report["outcome"], "ranked")
            self.assertEqual(report["hypotheses"][0]["cause"], cause)
            self.assertTrue(report["hypotheses"][0]["rule_contributions"])
            self.assertTrue(report["hypotheses"][0]["dependency_explanation"])
            ids = {e["evidence_id"] for e in report["evidence"]}
            for candidate in report["hypotheses"]:
                self.assertTrue(set(candidate["supporting_evidence"] + candidate["contradicting_evidence"]) <= ids)
            self.assertTrue(any("Legacy" in text for text in report["limitations"]))
