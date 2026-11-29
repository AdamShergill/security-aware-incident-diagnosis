"""H-only launch selection and namespace-command safety regressions."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from diagnosis import benchmark_pilot as pilot
from diagnosis import pilot_runtime as live
from test_benchmark_pilot import PROJECT, action, simulated_capture


class HealthyOnlyBlockTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / PROJECT
        self.runtime = Mock(spec=live.Runtime)
        self.runtime.preflight.return_value = {}
        self.runtime.prepare.return_value = {"health": "synthetic"}
        self.runtime.ready.return_value = {"health": "synthetic"}
        self.runtime.intent.side_effect = lambda condition, marker: {
            "condition": condition, "marker": marker, "rule": None}
        self.runtime.apply.side_effect = lambda intent: action(intent["condition"])
        self.runtime.action_state.return_value = action("H")

    def run_healthy(self, collector=None):
        return pilot.run_block(
            self.root, PROJECT, 17, self.runtime,
            collector or (lambda runtime: simulated_capture("H")), healthy_only=True,
        )

    def rows(self, filename):
        return json.loads((self.root / filename).read_text())["records"]

    def test_executes_h_once_preserves_all_five_ledger_slots_and_contracts(self):
        self.assertTrue(self.run_healthy())
        schedule = json.loads((self.root / "schedule.private.json").read_text())
        self.assertEqual(schedule["mode"], "healthy_only")
        self.assertEqual(schedule["execution_order"], ["H"])
        self.assertEqual(schedule["order"], pilot.plan(17)["order"])
        self.assertEqual(schedule["slots"], json.loads(json.dumps(pilot.SLOTS)))
        self.assertEqual(schedule["offset_seconds"], pilot.OFFSETS)
        self.runtime.restrict_to_healthy.assert_called_once()
        self.runtime.prepare.assert_called_once_with(build=True)
        self.runtime.cleanup.assert_called_once()
        self.runtime.reset.assert_called_once()
        self.assertEqual(self.runtime.intent.call_args.args[0], "H")
        self.assertEqual(self.runtime.apply.call_args.args[0]["condition"], "H")
        cases = dict(zip(schedule["order"], self.rows("episodes.json")))
        labels = dict(zip(schedule["order"], self.rows("oracle.private.json")))
        evaluations = dict(zip(schedule["order"], self.rows("evaluation.private.json")))
        self.assertEqual(cases["H"]["execution"], "completed")
        self.assertEqual(labels["H"]["validity"], "valid")
        self.assertEqual(labels["H"]["cause"], "no_fault")
        self.assertEqual(labels["H"]["recovery"], "passed")
        self.assertEqual(labels["H"]["cleanup"], "passed")
        self.assertEqual(len(cases["H"]["telemetry"]), 8)
        self.assertNotIn("private-request-token", json.dumps(cases))
        self.assertEqual(len(evaluations["H"]["arms"]), 3)
        for arm in evaluations["H"]["arms"].values():
            self.assertEqual(arm["outcome"]["status"], "healthy")
            self.assertTrue(arm["metrics"]["top1"])
        for condition in ("B", "P", "T", "I"):
            self.assertEqual(cases[condition]["execution"], "not_attempted")
            self.assertEqual(cases[condition]["telemetry"], [])
            self.assertIsNone(labels[condition]["cause"])
            self.assertEqual(labels[condition]["cleanup"], "not_applicable")
            for arm in evaluations[condition]["arms"].values():
                self.assertEqual(arm["outcome"]["status"], "not_run")
                self.assertIsNone(arm["metrics"]["top1"])

    def test_preflight_failure_applies_only_to_selected_h_slot(self):
        self.runtime.preflight.side_effect = RuntimeError("synthetic failure")
        self.assertFalse(self.run_healthy())
        rows = dict(zip(pilot.plan(17)["order"], self.rows("episodes.json")))
        self.assertEqual(rows["H"]["execution"], "preflight_failed")
        self.assertTrue(all(rows[key]["execution"] == "not_attempted"
                            for key in ("B", "P", "T", "I")))
        self.runtime.prepare.assert_not_called()
        self.runtime.apply.assert_not_called()

    def test_failed_or_unverified_health_cannot_pass_feasibility(self):
        def capture(_):
            data = simulated_capture("H")
            data["samples"]["request"]["value"]["status"] = 502
            return data

        self.assertFalse(self.run_healthy(capture))
        h = next(row for row in self.rows("oracle.private.json") if row["condition"] == "H")
        self.assertEqual(h["validity"], "invalid")
        self.runtime.cleanup.assert_called_once()
        self.runtime.reset.assert_called_once()

    def test_missing_security_is_retained_and_not_converted_to_zero(self):
        def capture(_):
            data = simulated_capture("H")
            data["samples"]["policy_after"]["status"] = "missing"
            return data

        self.assertTrue(self.run_healthy(capture))
        h = next(row for row in self.rows("episodes.json") if row["execution"] == "completed")
        self.assertTrue(all(row["status"] == "missing" for row in h["telemetry"][-2:]))
        evaluation = next(row for row in self.rows("evaluation.private.json")
                          if row["oracle"]["condition"] == "H")
        self.assertEqual(evaluation["capture_completeness"], "incomplete")

    def test_cleanup_failure_retained_without_fault_fallback(self):
        self.runtime.cleanup.side_effect = live.SafetyError("synthetic cleanup refusal")
        self.assertFalse(self.run_healthy())
        self.runtime.apply.assert_called_once()
        self.runtime.reset.assert_not_called()
        labels = self.rows("oracle.private.json")
        self.assertEqual(next(row for row in labels if row["condition"] == "H")["cleanup"], "failed")

    def test_dry_run_is_h_only_and_has_no_host_calls(self):
        with patch("sys.argv", ["pilot", "--healthy-only", "--dry-run", "--seed", "17"]), \
             patch.object(pilot, "Runtime") as runtime, redirect_stdout(io.StringIO()) as output:
            pilot.main()
        runtime.assert_not_called()
        printed = json.loads(output.getvalue())
        self.assertEqual(printed["execution_order"], ["H"])
        self.assertEqual(printed["host_ports"], {"upstream": 18180, "backend": 18181})


class HealthyOnlyRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.runtime = live.Runtime(PROJECT, healthy_only=True)
        self.runtime.upstream = "a" * 64
        self.runtime.backend = "b" * 64
        self.runtime.source = "172.19.0.3"
        self.runtime.destination = "172.19.0.2"
        self.runtime.interface = "eth0"
        self.runtime.tools = {"tcpdump": "/usr/bin/tcpdump"}
        self.runtime.scopes = {self.runtime.upstream: (234, "start", "net:[900]")}

    def test_fault_intents_actions_and_namespace_mutations_are_refused(self):
        with patch.object(self.runtime, "net") as net, \
             patch.object(self.runtime, "verify_endpoint") as verify:
            for condition in ("B", "P", "T", "I"):
                with self.subTest(condition=condition):
                    with self.assertRaises(live.SafetyError):
                        self.runtime.intent(condition, "r3b-" + "1" * 32)
                    with self.assertRaises(live.SafetyError):
                        self.runtime.apply({"condition": condition, "rule": None})
            for tool in ("iptables", "tc"):
                with self.assertRaises(live.SafetyError):
                    self.runtime.mutate_net(tool, "arbitrary")
        net.assert_not_called()
        verify.assert_not_called()

    def test_direct_namespace_api_rejects_writes_and_wrapper_bypasses(self):
        requests = [
            ("iptables", ("-I", "OUTPUT", "-j", "DROP")),
            ("iptables", ("-D", "OUTPUT", "-j", "DROP")),
            ("iptables", ("-F", "OUTPUT")),
            ("tc", ("qdisc", "add", "dev", "eth0", "root", "netem")),
            ("tc", ("qdisc", "del", "dev", "eth0", "root")),
            ("timeout", ("3", "/usr/sbin/iptables", "-F")),
        ]
        with patch.object(self.runtime, "namespace") as namespace, \
             patch.object(live, "local_command") as command:
            for tool, args in requests:
                with self.subTest(tool=tool, args=args), self.assertRaises(live.SafetyError):
                    self.runtime.net(self.runtime.upstream, tool, *args)
        namespace.assert_not_called()
        command.assert_not_called()

    def test_read_allowlist_preserves_symmetric_observation_operations(self):
        requests = [
            ("iptables", ("-S", "OUTPUT")),
            ("iptables", ("-L", "OUTPUT", "-n", "-v", "-x", "--line-numbers")),
            ("tc", ("-j", "qdisc", "show", "dev", "eth0")),
            ("tc", ("-j", "filter", "show", "dev", "eth0", "root")),
            ("ip", ("-j", "route", "get", self.runtime.destination)),
            ("ip", ("-j", "link", "show", "dev", "eth0")),
        ]
        for tool, args in requests:
            self.assertTrue(self.runtime.read_only_net_request(self.runtime.upstream, tool, args))
        self.assertTrue(self.runtime.read_only_net_request(
            self.runtime.backend, "timeout", self.runtime.ingress_arguments()))

    def test_suspect_fault_state_cannot_trigger_mutating_cleanup(self):
        self.runtime.rule = ["unexpected rule"]
        with patch.object(self.runtime, "net") as net:
            with self.assertRaises(live.SafetyError):
                self.runtime.cleanup()
        net.assert_not_called()

    def test_docker_fault_lifecycle_is_blocked_and_only_pilot_reset_allowed(self):
        with patch.object(self.runtime, "docker") as docker:
            with self.assertRaises(live.SafetyError):
                self.runtime.compose("stop", "backend")
            with self.assertRaises(live.SafetyError):
                self.runtime.mutate(self.runtime.docker, "stop", self.runtime.backend)
            self.runtime.mutate(self.runtime.compose, "down", "--timeout", "3")
        self.assertEqual(docker.call_count, 1)
        arguments = docker.call_args.args
        self.assertEqual(arguments[:3], ("compose", "--project-name", PROJECT))
        self.assertIn(str(live.ROOT / "compose.pilot.yaml"), arguments)

    def test_h_action_and_cleanup_execute_only_read_operations(self):
        self.runtime.interface_index = 2
        intent = self.runtime.intent("H", "r3b-" + "1" * 32)
        baseline = [("noqueue", "0:", True, None)]
        with patch.object(self.runtime, "verify_endpoint"), \
             patch.object(self.runtime, "verify_rules"), \
             patch.object(self.runtime, "verify_root_filters"), \
             patch.object(self.runtime, "qdisc", return_value=baseline), \
             patch.object(self.runtime, "action_state", return_value=action("H")), \
             patch.object(self.runtime, "link_index", return_value=2), \
             patch.object(self.runtime, "mutate_net") as mutate, \
             patch.object(self.runtime, "docker") as docker:
            self.runtime.baseline_qdisc = baseline
            self.runtime.interface_index = 2
            self.assertEqual(self.runtime.apply(intent), action("H"))
            self.runtime.cleanup()
        mutate.assert_not_called()
        docker.assert_not_called()
