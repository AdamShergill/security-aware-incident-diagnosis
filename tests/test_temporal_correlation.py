"""Temporal associations are bounded, service-aware, explainable, and noncausal."""
from dataclasses import replace
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from diagnosis.correlation import (CorrelationWindow, correlate_evidence, load_logs,
                                   request_window, select_request)
from diagnosis.dependencies import DependencyGraph, load_dependency_graph
from diagnosis.evidence import load_evidence
from diagnosis.models import Evidence
from diagnosis.__main__ import main


class TemporalTests(unittest.TestCase):
    def setUp(self):
        self.graph = DependencyGraph(["upstream", "backend", "store", "other"],
                                     [("upstream", "backend"), ("backend", "store")])
        self.window = CorrelationWindow("2026-01-01T00:00:00Z", "2026-01-01T00:00:10Z")

    def item(self, identity="e", **kwargs):
        fields = dict(service="upstream", request_id="r", timestamp="2026-01-01T00:00:05Z")
        fields.update(kwargs)
        return Evidence(identity, "test", "repeated", True, "source", **fields)

    def correlate(self, records, **kwargs):
        fields = dict(service="upstream", request_id="r", window=self.window)
        fields.update(kwargs)
        return correlate_evidence(records, self.graph, **fields)

    def test_same_request_and_different_request(self):
        result = self.correlate([self.item(), self.item("other", request_id="s")])
        self.assertEqual([e.evidence_id for e in result.evidence], ["e"])
        self.assertIn("Different request", result.associations[1].explanation)

    def test_related_multihop_services(self):
        result = self.correlate([self.item(str(i), service=s) for i, s in enumerate(("upstream", "backend", "store"))])
        self.assertEqual(len(result.evidence), 3)
        self.assertTrue(all(a.status == "confirmed" for a in result.associations))

    def test_unrelated_unknown_and_missing_services(self):
        for service in ("other", "unknown", None):
            with self.subTest(service=service):
                self.assertEqual(self.correlate([self.item(service=service)]).evidence, [])

    def test_reverse_caller_not_relevant(self):
        self.assertEqual(self.correlate([self.item()], service="backend").evidence, [])

    def test_endpoint_validation(self):
        for service, dependency, matches in (("upstream", "backend", True), ("backend", "store", True), ("upstream", "store", False), ("backend", "upstream", False), ("upstream", "other", False), ("upstream", "unknown", False)):
            with self.subTest(service=service, dependency=dependency):
                self.assertEqual(bool(self.correlate([self.item(service=service, dependency=dependency)]).evidence), matches)

    def test_closed_event_boundaries(self):
        for instant, match in (("2025-12-31T23:59:59.999999Z", False), (self.window.start, True), (self.window.end, True), ("2026-01-01T00:00:10.000001Z", False)):
            with self.subTest(instant=instant):
                self.assertEqual(bool(self.correlate([self.item(timestamp=instant)]).evidence), match)

    def test_offsets_are_equivalent(self):
        item = self.item(timestamp="2025-12-31T19:00:05-05:00")
        self.assertEqual(self.correlate([item]).associations[0].status, "confirmed")
        self.assertEqual(CorrelationWindow("2026-01-01T01:00:00+01:00", self.window.end), self.window)

    def test_parsed_fractional_second_order(self):
        # A lexical comparison can misorder whole seconds against fractions.
        items = [self.item("fraction", timestamp="2026-01-01T00:00:00.1Z"), self.item("whole", timestamp=self.window.start)]
        self.assertEqual([e.evidence_id for e in self.correlate(items).evidence], ["whole", "fraction"])

    def test_missing_time_excluded_even_with_request_and_collection(self):
        item = self.item(timestamp=None, collected_at="2026-01-01T00:00:05Z")
        decision = self.correlate([item]).associations[0]
        self.assertEqual((decision.status, decision.time_status), ("excluded", "missing"))

    def test_invalid_time_never_legacy(self):
        item = self.item(timestamp="bad")
        for mode in ("strict", "legacy"):
            decision = self.correlate([item], mode=mode).associations[0]
            self.assertEqual((decision.status, decision.time_status), ("excluded", "invalid"))
            self.assertTrue(decision.evidence.issues)

    def test_missing_request_id_dated_event(self):
        self.assertEqual(self.correlate([self.item(request_id=None)]).associations[0].status, "confirmed")

    def test_health_and_firewall_intervals(self):
        for source_type, service, dependency in (("container_snapshot", "backend", None), ("health_response", "backend", None), ("firewall_counter_delta", "upstream", "backend")):
            item = self.item(timestamp=None, request_id=None, service=service, dependency=dependency,
                             source_type=source_type, observation_start=self.window.start, observation_end=self.window.end)
            decision = self.correlate([item]).associations[0]
            self.assertEqual((decision.status, decision.time_status), ("confirmed", "interval"))

    def test_interval_must_be_contained(self):
        for start, end, expected in ((self.window.start, self.window.start, True), (self.window.end, self.window.end, True), ("2025-12-31T23:59:59Z", self.window.start, False), (self.window.end, "2026-01-01T00:00:11Z", False), ("2025-12-31T00:00:00Z", "2026-01-02T00:00:00Z", False)):
            item = self.item(timestamp=None, request_id=None, observation_start=start, observation_end=end)
            self.assertEqual(bool(self.correlate([item]).evidence), expected)

    def test_event_and_interval_both_constrain(self):
        item = self.item(timestamp="2026-01-01T00:00:11Z", observation_start=self.window.start, observation_end=self.window.end)
        self.assertEqual(self.correlate([item]).evidence, [])

    def test_invalid_or_unpaired_interval(self):
        for start, end in ((self.window.end, self.window.start), (self.window.start, None), ("bad", self.window.end)):
            item = self.item(timestamp=None, observation_start=start, observation_end=end)
            self.assertEqual(self.correlate([item], mode="legacy").evidence, [])

    def test_legacy_is_labelled_and_stale_stays_excluded(self):
        items = [self.item("undated", timestamp=None), self.item("stale", timestamp="2025-12-31T00:00:00Z")]
        result = self.correlate(items, mode="legacy")
        self.assertEqual([e.evidence_id for e in result.evidence], ["undated"])
        self.assertEqual(next(a for a in result.associations if a.evidence.evidence_id == "undated").status, "legacy")

    def test_legacy_does_not_relax_service_or_request(self):
        items = [self.item("a", timestamp=None, service=None), self.item("b", timestamp=None, request_id="s")]
        self.assertEqual(self.correlate(items, mode="legacy").evidence, [])

    def test_no_window_requires_legacy(self):
        with self.assertRaises(ValueError):
            self.correlate([], window=None)
        self.assertEqual(self.correlate([self.item()], window=None, mode="legacy").associations[0].status, "legacy")

    def test_duplicates_deterministic_and_provenance_preserved(self):
        a = self.item("a", provenance={"line": 8})
        b = self.item("b", timestamp=self.window.start)
        c = self.item("c")
        first = self.correlate([c, a, b])
        self.assertEqual(first, self.correlate([b, a, c]))
        self.assertEqual([e.evidence_id for e in first.evidence], ["b", "a", "c"])
        self.assertIs(first.evidence[1], a)
        self.assertEqual(first.evidence[1].provenance, {"line": 8})
        with self.assertRaises(ValueError):
            self.correlate([a, a])

    def test_window_and_target_validation(self):
        for start, end in (("bad", self.window.end), (self.window.end, self.window.start)):
            with self.assertRaises(ValueError):
                CorrelationWindow(start, end)
        for kwargs in ({"mode": "invalid"}, {"request_id": ""}, {"service": "unknown"}, {"window": "bad"}):
            with self.assertRaises(ValueError):
                self.correlate([], **kwargs)

    def test_request_selection(self):
        self.assertEqual(select_request([self.item(), self.item("b")]), "r")
        self.assertIsNone(select_request([]))
        with self.assertRaises(ValueError):
            select_request([self.item(), self.item("b", request_id="s")])
        self.assertEqual(select_request([], "chosen"), "chosen")

    def test_incident_scope_without_request(self):
        items = [self.item(), self.item("unlabelled", request_id=None)]
        self.assertEqual([e.evidence_id for e in self.correlate(items, request_id=None).evidence], ["unlabelled"])

    def test_bounded_derived_window(self):
        items = [self.item("late", timestamp=self.window.end), self.item("early", timestamp=self.window.start), self.item("other", request_id="s", timestamp="2025-01-01T00:00:00Z")]
        self.assertEqual(request_window(items, "r", "upstream", 10), self.window)
        self.assertIsNone(request_window(items, "absent", "upstream"))
        for seconds in (-1, float("inf"), float("nan"), True):
            with self.assertRaises(ValueError):
                request_window(items, "r", "upstream", seconds)

    def test_logs_out_of_order_and_no_id_retained(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "logs"
            path.write_text('\n'.join(json.dumps({"event": "observed", "service": "backend", "timestamp": t, "request_id": r}) for t, r in ((self.window.end, "r"), (self.window.start, None))))
            records = load_logs(path)
            self.assertEqual(len(records), 2)
            self.assertEqual([e.evidence_id for e in self.correlate(records).evidence], ["L002", "L001"])

    def test_metadata_sidecar_for_snapshot_intervals(self):
        fixtures = Path(__file__).parent / "fixtures" / "security"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("iptables-before-request.txt", "iptables-after-request.txt"):
                (root / name).write_text((fixtures / name).read_text())
            (root / "evidence-metadata.json").write_text(json.dumps({"firewall_drop_delta": {"observation_start": self.window.start, "observation_end": self.window.end}}))
            result = self.correlate(load_evidence(root))
            self.assertEqual([e.signal for e in result.evidence], ["firewall_drop_delta"])
            self.assertIn("metadata_path", result.evidence[0].provenance)
            (root / "evidence-metadata.json").write_text('{')
            self.assertTrue(all(e.state == "invalid" for e in load_evidence(root)))

    def test_original_fixtures_confirmed_and_legacy(self):
        for name in ("operational", "security"):
            root = Path(__file__).parent / "fixtures" / name
            records = load_evidence(root) + load_logs(root / "service-logs.txt")
            request = select_request(records)
            window = request_window(records, request, "upstream")
            result = correlate_evidence(records, load_dependency_graph(), service="upstream", window=window, request_id=request, mode="legacy")
            self.assertEqual(sum(a.status == "confirmed" for a in result.associations), 2)
            self.assertTrue(any(a.status == "legacy" for a in result.associations))
            strict = correlate_evidence(records, load_dependency_graph(), service="upstream", window=window, request_id=request)
            self.assertEqual(len(strict.evidence), 2)

    def test_cli_ambiguous_request_and_explicit_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "service-logs.txt").write_text('\n'.join(json.dumps({"request_id": r, "event": "observed", "service": "upstream", "timestamp": self.window.start}) for r in ("r", "s")))
            with patch("sys.argv", ["diagnosis", folder]), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main()
            self.assertEqual(error.exception.code, 2)
            with patch("sys.argv", ["diagnosis", folder, "--request-id", "s", "--correlation-mode", "strict"]), contextlib.redirect_stdout(io.StringIO()) as output:
                main()
            report = json.loads(output.getvalue())
            self.assertEqual(report["correlation"]["request_id"], "s")
            self.assertEqual([e["request_id"] for e in report["evidence"]], ["s"])

    def test_collection_time_does_not_override_event_time(self):
        late_collection = self.item(collected_at="2026-02-01T00:00:00Z")
        stale_event = self.item("stale", timestamp="2025-12-01T00:00:00Z", collected_at=self.window.start)
        self.assertEqual([e.evidence_id for e in self.correlate([late_collection, stale_event]).evidence], ["e"])

    def test_cycle_relevance_terminates(self):
        graph = DependencyGraph(["upstream", "backend"], [("upstream", "backend"), ("backend", "upstream")])
        result = correlate_evidence([self.item(service="backend")], graph, service="upstream", window=self.window, request_id="r")
        self.assertEqual(len(result.evidence), 1)

    def test_invalid_sidecar_fields_and_times(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "backend-health.json").write_text('{"status":"healthy"}')
            sidecar = root / "evidence-metadata.json"
            for metadata in ({"not_a_signal": {}}, {"backend_healthy": {"value": False}}, {"backend_healthy": {"timestamp": "bad"}}):
                sidecar.write_text(json.dumps(metadata))
                item = next(e for e in load_evidence(root) if e.signal == "backend_healthy")
                self.assertEqual(item.state, "invalid")
                self.assertTrue(item.issues)

    def test_cli_strict_without_anchor_and_partial_window(self):
        with tempfile.TemporaryDirectory() as folder:
            for options in (["--correlation-mode", "strict"], ["--window-start", self.window.start]):
                with patch("sys.argv", ["diagnosis", folder, *options]), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                    main()
                self.assertEqual(error.exception.code, 2)
