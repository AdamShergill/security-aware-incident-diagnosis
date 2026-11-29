"""Validation, negative-input, and compatibility tests for normalized evidence."""
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from diagnosis.models import Evidence, normalize_timestamp
from diagnosis.evidence import load_evidence
from diagnosis.correlation import correlate_logs
from diagnosis.engine import diagnose


class ModelTests(unittest.TestCase):
    def evidence(self, **kwargs):
        return Evidence("id", "test", "test", True, "test.json", **kwargs)

    def test_utc_conversion(self):
        self.assertEqual(normalize_timestamp("2026-01-01T01:00:00+01:00"), "2026-01-01T00:00:00+00:00")
        self.assertEqual(normalize_timestamp("2024-02-29T00:00:00.000001Z"), "2024-02-29T00:00:00.000001+00:00")

    def test_invalid_timestamps(self):
        for value in ("", 42, "2026-01-01", "2026-01-01T00:00:00", "2026-02-29T00:00:00Z", "2026-01-01T24:00:00Z", "2026-01-01T00:00:60Z", "2026-01-01T00:00:00.1234567Z", "2026-01-01T00:00:00+00:60", "2026-01-01T00:00:00+24:00"):
            with self.subTest(value=value):
                item = self.evidence(timestamp=value)
                self.assertEqual(item.state, "invalid")
                self.assertIsNone(item.timestamp)
                self.assertTrue(item.issues)

    def test_all_time_fields_validated(self):
        for name in ("timestamp", "collected_at", "observation_start", "observation_end"):
            with self.subTest(name=name):
                self.assertEqual(self.evidence(**{name: "bad"}).state, "invalid")

    def test_intervals(self):
        start, end = "2026-01-01T00:00:00Z", "2026-01-01T00:00:01Z"
        for a, b, valid in ((start, end, True), (start, start, True), (end, start, False), (start, None, False), (None, end, False)):
            with self.subTest(a=a, b=b):
                item = self.evidence(observation_start=a, observation_end=b)
                self.assertEqual(item.state == "invalid", not valid)

    def test_identity_validation(self):
        for name in ("service", "dependency", "request_id"):
            for value in ([], 1, " "):
                with self.subTest(name=name, value=value):
                    item = self.evidence(**{name: value})
                    self.assertEqual(item.state, "invalid")
                    self.assertIsNone(getattr(item, name))

    def test_states_and_serialization(self):
        for state in ("healthy", "unhealthy", "missing", "unknown", "invalid"):
            self.assertEqual(json.loads(json.dumps(asdict(self.evidence(state=state))))["state"], state)
        with self.assertRaises(ValueError):
            self.evidence(state="bad")


class LoaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, value):
        (self.root / name).write_text(value)

    def signal(self, name):
        return next(e for e in load_evidence(self.root) if e.signal == name)

    def test_missing_directory_and_files(self):
        for root in (self.root, self.root / "missing"):
            records = load_evidence(root)
            self.assertEqual(len(records), 6)
            self.assertTrue(all(e.state == "missing" for e in records))
            self.assertEqual(diagnose("empty", records).hypotheses[0].cause, "insufficient_evidence")

    def test_health_states(self):
        for raw, state, value in (({}, "missing", None), ({"status": None}, "missing", None), ({"status": "healthy"}, "healthy", True), ({"status": "unhealthy"}, "unhealthy", False), ({"status": "starting"}, "unknown", None), ({"status": False}, "invalid", None)):
            with self.subTest(raw=raw):
                self.write("backend-health.json", json.dumps(raw))
                item = self.signal("backend_healthy")
                self.assertEqual(item.state, state)
                self.assertIs(item.value, value)

    def test_malformed_json_and_nonobjects(self):
        for raw in ("{", "[]", "null", "42", '"text"'):
            for filename, signal in (("backend-health.json", "backend_healthy"), ("upstream-request.json", "request_id")):
                with self.subTest(raw=raw, filename=filename):
                    self.write(filename, raw)
                    self.assertEqual(self.signal(signal).state, "invalid")

    def test_http_boundaries(self):
        for raw, state in (("000", "unhealthy"), ("100", "unhealthy"), ("200", "healthy"), ("399", "healthy"), ("400", "unhealthy"), ("599", "unhealthy"), ("600", "invalid"), ("099", "invalid"), ("", "invalid"), ("abc", "invalid"), ("20", "invalid"), ("２００", "invalid")):
            with self.subTest(raw=raw):
                self.write("upstream-request-status.txt", raw)
                self.assertEqual(self.signal("upstream_http_status").state, state)

    def test_request_identity(self):
        for identity, state in ((None, "missing"), ("r", "unknown"), ([], "invalid"), ("", "invalid")):
            self.write("upstream-request.json", json.dumps({"request_id": identity}))
            self.assertEqual(self.signal("request_id").state, state)

    def test_metadata_and_provenance(self):
        self.write("backend-health.json", '{"status":"healthy","timestamp":"bad"}')
        item = self.signal("backend_healthy")
        self.assertEqual(item.state, "invalid")
        self.assertEqual(item.service, "backend")
        self.assertIn('"timestamp":"bad"', item.provenance["raw"])
        self.assertIsNone(item.collected_at)

    def test_unreadable_and_invalid_encoding(self):
        (self.root / "backend-health.json").write_bytes(b"\xff")
        self.assertEqual(self.signal("backend_healthy").state, "invalid")
        with patch("pathlib.Path.read_text", side_effect=PermissionError("denied")):
            self.assertTrue(all(e.state == "invalid" for e in load_evidence(self.root)))

    def test_log_errors_and_incomplete_records(self):
        path = self.root / "logs"
        self.assertEqual(correlate_logs(path, "r")[0].state, "missing")
        path.write_text('prefix {bad\n' + json.dumps({"request_id": "r"}) + '\n' + json.dumps({"request_id": "r", "event": "failed", "timestamp": "bad"}))
        records = correlate_logs(path, "r")
        self.assertEqual(len(records), 3)
        self.assertTrue(all(e.state == "invalid" for e in records))
        self.assertIsNone(records[0].request_id)
        self.assertEqual(records[1].provenance["line"], 2)

    def test_duplicate_observations_preserved(self):
        event = {"event": "dependency_request_failed", "request_id": "r", "service": "upstream", "dependency": "backend"}
        path = self.root / "logs"
        path.write_text((json.dumps(event) + '\n') * 2)
        records = correlate_logs(path, "r")
        self.assertEqual(len(records), 2)
        self.assertNotEqual(records[0].evidence_id, records[1].evidence_id)
        report = diagnose("duplicates", records)
        self.assertEqual(len(report.evidence), 2)
        self.assertEqual(records[0].dependency, "backend")

    def test_invalid_health_cannot_score(self):
        self.write("backend-health.json", '{"status":"healthy","timestamp":"bad"}')
        report = diagnose("invalid", load_evidence(self.root))
        self.assertTrue(all(h.score == 0 for h in report.hypotheses))

    def test_fixture_diagnoses(self):
        fixtures = Path(__file__).parent / "fixtures"
        for name, cause in (("operational", "backend_unavailable"), ("security", "network_policy_denial")):
            records = load_evidence(fixtures / name)
            report = diagnose(name, records)
            self.assertEqual(report.hypotheses[0].cause, cause)
            self.assertGreaterEqual(report.hypotheses[0].score, 40)
            self.assertEqual(len({e.evidence_id for e in records}), len(records))

    def test_source_identities_override_artifact_defaults(self):
        self.write("backend-health.json", '{"status":"healthy","service":"worker","dependency":"store"}')
        item = self.signal("backend_healthy")
        self.assertEqual((item.service, item.dependency), ("worker", "store"))

    def test_collection_and_interval_metadata(self):
        self.write("backend-health.json", json.dumps({
            "status": "healthy", "collected_at": "2026-01-01T01:00:00+01:00",
            "observation_start": "2026-01-01T00:00:00Z",
            "observation_end": "2026-01-01T00:00:00Z",
        }))
        item = self.signal("backend_healthy")
        self.assertEqual(item.state, "healthy")
        self.assertEqual(item.collected_at, item.observation_start)
        self.assertIsNone(item.timestamp)
