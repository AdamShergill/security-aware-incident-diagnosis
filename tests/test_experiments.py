"""Safe experiment orchestration tests; no Docker or privilege changes are performed."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from diagnosis import experiments as exp
from diagnosis.models import normalize_timestamp


def result(stdout="", code=0, stderr=""):
    return subprocess.CompletedProcess([], code, stdout, stderr)


def snapshot(packets):
    return ("Chain OUTPUT (policy ACCEPT 0 packets, 0 bytes)\n"
            "num pkts bytes target prot opt in out source destination\n"
            f"1 {packets} 0 DROP tcp -- * * 0.0.0.0/0 172.18.0.2 tcp dpt:8080\n")


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name)
        self.stopped = False
        self.call_time = None
        self.commands = []
        self.firewall = Mock()
        self.firewall.container = "upstream-id"
        self.firewall.pid = 234
        self.firewall.namespace = "net:[2]"
        self.firewall.rule = ["--comment", "mock-run", "-j", "DROP"]
        self.firewall.snapshot.side_effect = ["Chain OUTPUT (policy ACCEPT 0 packets, 0 bytes)\n", snapshot(0), snapshot(2)]
        self.recovery = [{"status": 200, "body": '{"service":"upstream"}'},
                         {"status": 200, "body": '{"service":"backend"}'},
                         {"status": 200, "body": '{"result":"success","request_id":"recovery"}'}]
        for name, replacement in (("compose", self.compose), ("command", self.command),
                                  ("http_request", self.http), ("ready", Mock(return_value=self.recovery)),
                                  ("Firewall", Mock(return_value=self.firewall))):
            manager = patch.object(exp, name, replacement)
            manager.start()
            self.addCleanup(manager.stop)

    def compose(self, *args):
        self.commands.append(args)
        if args[0] == "ps":
            return result(args[-1] + "-id")
        if args[0] == "stop":
            self.stopped = True
        if args[0] == "start":
            self.stopped = False
        if args[0] == "logs":
            event = {"event": "dependency_request_failed", "request_id": "fault-request", "service": "upstream", "dependency": "backend", "timestamp": self.call_time}
            return result(json.dumps(event) + "\n")
        return result()

    def command(self, args, **kwargs):
        if len(args) == 4:
            return result(json.dumps([{"Id": "backend-id"}, {"Id": "upstream-id"}]))
        return result(json.dumps([{"Name": "/backend", "State": {"Running": not self.stopped}}]))

    def http(self, url):
        start = exp.utc_now()
        if url.endswith("/request"):
            self.call_time = start
            status, body = 502, '{"request_id":"fault-request","error":"dependency_unavailable"}'
        elif "18081" in url:
            status, body = (0, "") if self.stopped else (200, '{"service":"backend","status":"healthy"}')
        else:
            status, body = 200, '{"service":"upstream","status":"healthy"}'
        return {"start": start, "end": exp.utc_now(), "status": status, "body": body, "error": None}

    def manifest(self, root):
        return json.loads((root / "manifest.json").read_text())

    def test_operational_full_strict_pipeline_and_recovery(self):
        root = exp._run("operational", self.output, False)
        manifest = self.manifest(root)
        self.assertEqual(manifest["status"], "passed")
        self.assertTrue(manifest["recovery_verified"])
        self.assertFalse(self.stopped)
        self.assertIn(("start", "backend"), self.commands)
        self.assertEqual(manifest["request_ids"]["fault"], "fault-request")
        for name in ("started_at", "fault_applied_at", "window_start", "window_end", "finished_at"):
            normalize_timestamp(manifest[name])
        evaluation = json.loads((root / "evaluation.json").read_text())
        self.assertTrue(evaluation["matches_ground_truth"])
        self.assertNotIn("legacy", evaluation["association_counts"])
        self.assertEqual(evaluation["observed_cause"], "backend_unavailable")
        self.assertTrue((root / "baseline.json").is_file())
        self.assertTrue((root / "recovery.json").is_file())
        self.assertTrue((root / "evidence" / "evidence-metadata.json").is_file())

    def test_security_full_strict_pipeline_and_cleanup(self):
        root = exp._run("security", self.output, False)
        self.firewall.inject.assert_called_once()
        self.firewall.cleanup.assert_called_once()
        manifest = self.manifest(root)
        self.assertTrue(manifest["firewall_rule_removed"])
        self.assertTrue(manifest["recovery_verified"])
        self.assertEqual(manifest["fault_observed"]["backend_status"], 200)
        report = json.loads((root / "diagnosis.json").read_text())
        self.assertEqual(report["hypotheses"][0]["cause"], "network_policy_denial")
        self.assertTrue(all(a["status"] == "confirmed" for a in report["correlation"]["associations"]))
        ids = {e["evidence_id"] for e in report["evidence"]}
        for candidate in report["hypotheses"]:
            for contribution in candidate["rule_contributions"]:
                self.assertTrue(set(contribution["evidence_ids"]) <= ids)

    def test_ground_truth_does_not_enter_diagnosis(self):
        root = exp._run("operational", self.output, False)
        manifest = self.manifest(root)
        original = json.loads((root / "diagnosis.json").read_text())
        manifest["expected_cause"] = "invented-answer"
        exp.write_json(root / "manifest.json", manifest)
        exp.write_json(root / "evidence" / "ground-truth.json", manifest)
        repeated = exp.diagnose_capture(root / "evidence", "fault-request", manifest["window_start"], manifest["window_end"])
        self.assertEqual(original, json.loads(json.dumps(repeated)))
        self.assertFalse(exp.evaluate(manifest, repeated)["matches_ground_truth"])

    def test_unique_run_directories_preserve_previous_capture(self):
        first = exp._run("operational", self.output, False)
        before = (first / "diagnosis.json").read_bytes()
        second = exp._run("operational", self.output, False)
        self.assertNotEqual(first, second)
        self.assertEqual(before, (first / "diagnosis.json").read_bytes())

    def test_diagnosis_failure_still_recovers_backend(self):
        with patch.object(exp, "diagnose_capture", side_effect=RuntimeError("diagnosis failed")):
            with self.assertRaises(RuntimeError):
                exp._run("operational", self.output, False)
        self.assertFalse(self.stopped)
        manifest = self.manifest(next(self.output.iterdir()))
        self.assertEqual(manifest["status"], "failed")
        self.assertTrue(manifest["recovery_verified"])

    def test_injection_failure_still_attempts_rule_cleanup(self):
        self.firewall.inject.side_effect = RuntimeError("uncertain insertion")
        with self.assertRaises(RuntimeError):
            exp._run("security", self.output, False)
        self.firewall.cleanup.assert_called_once()
        self.assertTrue(self.manifest(next(self.output.iterdir()))["recovery_verified"])

    def test_cleanup_failure_cannot_pass_recovery(self):
        self.firewall.cleanup.side_effect = RuntimeError("permission lost")
        with self.assertRaises(RuntimeError):
            exp._run("security", self.output, False)
        manifest = self.manifest(next(self.output.iterdir()))
        self.assertFalse(manifest["recovery_verified"])
        self.assertEqual(manifest["status"], "failed")
        self.assertTrue(manifest["cleanup_errors"])

    def test_manifest_keeps_original_failure_and_both_recovery_errors(self):
        self.firewall.inject.side_effect = RuntimeError("application failed")
        self.firewall.cleanup.side_effect = RuntimeError("cleanup failed")
        exp.ready.side_effect = [self.recovery, RuntimeError("still unhealthy")]
        with self.assertRaises(RuntimeError):
            exp._run("security", self.output, False)
        manifest = self.manifest(next(self.output.iterdir()))
        self.assertIn("application failed", manifest["error"])
        self.assertFalse(manifest["recovery_verified"])
        self.assertEqual(len(manifest["cleanup_errors"]), 2)
        self.assertIn("cleanup failed", manifest["cleanup_errors"][0])
        self.assertIn("still unhealthy", manifest["cleanup_errors"][1])

    def test_interrupt_runs_cleanup(self):
        with patch.object(exp, "http_request", side_effect=KeyboardInterrupt()):
            with self.assertRaises(RuntimeError):
                exp._run("operational", self.output, False)
        self.assertFalse(self.stopped)
        self.assertIn(("start", "backend"), self.commands)

    def test_failed_fault_assertion_cannot_pass(self):
        with patch.object(exp, "http_request", return_value={"start": exp.utc_now(), "end": exp.utc_now(), "status": 200, "body": "{}", "error": None}):
            with self.assertRaises(RuntimeError):
                exp._run("operational", self.output, False)
        self.assertTrue(self.manifest(next(self.output.iterdir()))["recovery_verified"])

    def test_readiness_failure_retains_failed_manifest(self):
        with patch.object(exp, "ready", side_effect=RuntimeError("not ready")):
            with self.assertRaises(RuntimeError):
                exp._run("operational", self.output, False)
        self.assertFalse(self.manifest(next(self.output.iterdir()))["recovery_verified"])


class SafetyTests(unittest.TestCase):
    def test_dry_run_has_no_side_effects(self):
        with patch("sys.argv", ["experiments", "security", "--dry-run"]), patch.object(exp, "command") as command, patch.object(exp, "run_experiment") as run, contextlib.redirect_stdout(io.StringIO()) as output:
            exp.main()
        command.assert_not_called()
        run.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["scenario"], "security")

    def test_remote_docker_refused(self):
        with patch.dict(exp.os.environ, {"DOCKER_HOST": "ssh://remote"}), patch.object(exp.shutil, "which", return_value="tool"), patch.object(exp, "command") as command:
            with self.assertRaisesRegex(RuntimeError, "local Unix"):
                exp.preflight("operational")
            command.assert_not_called()

    def test_preflight_failure_does_not_create_run(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(exp, "preflight", side_effect=RuntimeError("sudo unavailable")):
            output = Path(folder) / "new"
            with self.assertRaises(RuntimeError):
                exp.run_experiment("security", output)
            self.assertFalse(output.exists())

    def test_namespace_operations_always_use_nsenter(self):
        firewall = object.__new__(exp.Firewall)
        firewall.pid = 234
        with patch.object(firewall, "validate") as validate, patch.object(exp, "command", return_value=result()) as command:
            firewall.invoke("-L", "OUTPUT")
        validate.assert_called_once()
        args = command.call_args.args[0]
        self.assertEqual(args[:8], ["sudo", "-n", "nsenter", "-t", "234", "-n", "iptables", "-L"])

    def test_host_namespace_refused(self):
        firewall = object.__new__(exp.Firewall)
        firewall.pid, firewall.container, firewall.namespace = 234, "upstream-id", None
        with patch.object(exp, "command", side_effect=[result(json.dumps([{"State": {"Running": True, "Pid": 234}}])), result("net:[1]"), result("net:[1]")]):
            with self.assertRaisesRegex(RuntimeError, "Unsafe"):
                firewall.validate()

    def test_pid_change_refused(self):
        firewall = object.__new__(exp.Firewall)
        firewall.pid, firewall.container, firewall.namespace = 234, "upstream-id", None
        with patch.object(exp, "command", return_value=result(json.dumps([{"State": {"Running": True, "Pid": 999}}]))):
            with self.assertRaisesRegex(RuntimeError, "PID changed"):
                firewall.validate()

    def test_exact_rule_cleanup_and_absence_verification(self):
        firewall = object.__new__(exp.Firewall)
        firewall.rule = ["-m", "comment", "--comment", "unique-run", "-j", "DROP"]
        firewall.attempted = True
        with patch.object(firewall, "snapshot", return_value=""), patch.object(firewall, "invoke", side_effect=[result(), result(), result(code=1, stderr="Bad rule")]) as invoke:
            firewall.cleanup()
        self.assertEqual(invoke.call_args_list[1].args, ("-D", "OUTPUT", *firewall.rule))
        self.assertFalse(firewall.attempted)

    def test_cleanup_absence_not_inferred_from_permission_failure(self):
        firewall = object.__new__(exp.Firewall)
        firewall.rule, firewall.attempted = ["--comment", "unique-run"], True
        with patch.object(firewall, "snapshot", side_effect=RuntimeError("permission denied")), patch.object(firewall, "invoke") as invoke:
            with self.assertRaises(RuntimeError):
                firewall.cleanup()
            invoke.assert_not_called()

    def test_readiness_rejects_wrong_services_and_times_out(self):
        response = {"status": 200, "body": '{"service":"unrelated","result":"success","request_id":"r"}'}
        with patch.object(exp, "http_request", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "deadline"):
                exp.ready(timeout=0)

    def test_container_namespace_must_match_host_pid_reference(self):
        for inside, accepted in (("net:[2]", True), ("net:[3]", False)):
            firewall = object.__new__(exp.Firewall)
            firewall.pid, firewall.container, firewall.namespace = 234, "upstream-id", None
            responses = [result(json.dumps([{"State": {"Running": True, "Pid": 234}}])),
                         result("net:[1]"), result("net:[2]"), result(inside)]
            with patch.object(exp, "command", side_effect=responses):
                if accepted:
                    firewall.validate()
                    self.assertEqual(firewall.namespace, "net:[2]")
                else:
                    with self.assertRaisesRegex(RuntimeError, "does not match"):
                        firewall.validate()

    def test_category_is_checked_independently(self):
        report = {"hypotheses": [{"cause": "backend_unavailable"}], "outcome": "ranked",
                  "correlation": {"associations": []}}
        manifest = {"expected_cause": "backend_unavailable", "expected_category": "network_security"}
        evaluated = exp.evaluate(manifest, report)
        self.assertEqual(evaluated["observed_category"], "operational")
        self.assertFalse(evaluated["matches_ground_truth"])
