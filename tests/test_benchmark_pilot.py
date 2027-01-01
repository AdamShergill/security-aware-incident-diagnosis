"""Mocked R3B tests. This module never starts Docker or privileged tools."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from diagnosis import benchmark_contracts as contract
from diagnosis import benchmark_pilot as pilot
from diagnosis import pilot_runtime as live

PROJECT = "r3b-0123456789abcdef"
WALL = 1_800_000_000_000_000_000


def action(condition):
    return {"backend_running": condition != "B", "policy_active": condition in {"P", "I"},
            "delay_active": condition == "T"}


def simulated_capture(condition):
    def row(name, value, elapsed=100_000):
        start = int(pilot.OFFSETS[name] * 1_000_000)
        return {"status": "observed", "start_us": start, "end_us": start + elapsed,
                "value": value, "detail": None}

    is_healthy = condition in {"I", "H"}
    healthy_body = json.dumps({"service": "backend", "status": "healthy"})
    health = {"status": 200, "body": healthy_body} if condition != "B" else {"status": 0}
    request_body = {"request_id": "private-request-token"}
    if is_healthy:
        request_body["result"] = "success"
    reply = {"status": 200 if is_healthy else 502, "body": json.dumps(request_body)}
    log = json.dumps({"timestamp": pilot.utc_from_ns(WALL + 100_000_000),
                      "event": "dependency_request_succeeded" if is_healthy else "dependency_request_failed",
                      "service": "upstream", "dependency": "backend", **request_body})
    packets = ["1799999998.4 eth0 In IP 172.18.0.3.40000 > 172.18.0.2.18083: Flags [S]"]
    if condition in {"T", "H", "I"}:
        time = "1800000003.1" if condition == "T" else "1800000000.05"
        packets.append(f"{time} eth0 In IP 172.18.0.3.41000 > 172.18.0.2.8080: Flags [S]")
    return {"clock_ok": True, "unsafe": False, "dispatch_wall_ns": WALL, "samples": {
        "request": row("request", reply, 200_000 if is_healthy else 2_100_000),
        "logs": row("logs", log), "state_before": row("state_before", condition != "B"),
        "state_after": row("state_after", condition != "B"),
        "health_before": row("health_before", health), "health_after": row("health_after", health),
        "oracle_health": row("oracle_health", health),
        "policy_before": row("policy_before", {live.TARGET_PORT: 0, live.DECOY_PORT: 0}),
        "policy_after": row("policy_after", {live.TARGET_PORT: 2 if condition == "P" else 0,
                                             live.DECOY_PORT: 1 if condition == "I" else 0}),
        "ingress": row("ingress", {"covered": True, "stdout": "\n".join(packets)}, 10_000_000),
        "marker": row("marker", 111), "decoy": row("decoy", 110 if condition == "I" else 111),
        "sockets_1": row("sockets_1", [41000] if condition in {"P", "T"} else []),
        "sockets_2": row("sockets_2", [41000] if condition in {"P", "T"} else []),
    }}


class BlockTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name) / PROJECT
        self.runtime = Mock(spec=live.Runtime)
        self.runtime.preflight.return_value = {"local": True}
        self.runtime.prepare.return_value = {"healthy": True}
        self.runtime.ready.return_value = {"healthy": True}
        self.runtime.intent.side_effect = lambda condition, marker: {"condition": condition, "marker": marker}
        self.runtime.apply.side_effect = self.apply
        self.runtime.action_state.side_effect = lambda: action(self.condition)

    def apply(self, intent):
        self.condition = intent["condition"]
        # The recovery intent and interrupted checkpoint exist before mutation.
        case_dirs = list(self.root.glob("e*"))
        intent_files = [p / "intent.private.json" for p in case_dirs if p.is_dir()]
        self.assertIn(intent, [contract.read_json(path) for path in intent_files if path.exists()])
        self.assertIn("interrupted", [row["execution"] for row in self.records("episodes.json")])
        return action(self.condition)

    def records(self, name):
        return contract.read_json(self.root / name)["records"]

    def run_mock(self, collector=None):
        if collector is None:
            collector = lambda _: simulated_capture(self.condition)
        return pilot.run_block(self.root, PROJECT, 17, self.runtime, collector)

    def test_all_five_conditions_share_budget_and_retain_diagnostic_miss(self):
        self.assertTrue(self.run_mock())
        episodes = self.records("episodes.json")
        labels = self.records("oracle.private.json")
        evaluation = self.records("evaluation.private.json")
        self.assertEqual([row["condition"] for row in labels], pilot.plan(17)["order"])
        self.assertEqual({row["condition"] for row in labels}, set(pilot.CONDITIONS))
        self.assertTrue(all(row["validity"] == "valid" for row in labels))
        self.assertTrue(all(row["cleanup"] == row["recovery"] == "passed" for row in labels))
        for row in episodes:
            budget = [(t["slot"], t["kind"], t["scope"], t["port"]) for t in row["telemetry"]]
            self.assertEqual(tuple(budget), pilot.SLOTS)
            self.assertNotIn("private-request-token", json.dumps(row))
            self.assertNotIn("condition", row)
        self.assertEqual(self.runtime.cleanup.call_count, 5)
        self.assertEqual(self.runtime.reset.call_count, 5)
        self.assertEqual([call.kwargs["build"] for call in self.runtime.prepare.call_args_list],
                         [True, False, False, False, False])
        indexed = {row["oracle"]["condition"]: row for row in evaluation}
        arm = "operational_dependencies_security"
        self.assertTrue(indexed["P"]["arms"][arm]["metrics"]["top1"])
        self.assertFalse(indexed["T"]["arms"][arm]["metrics"]["top1"])
        self.assertEqual(indexed["I"]["arms"][arm]["outcome"]["status"], "healthy")
        self.assertEqual(indexed["I"]["arms"][arm]["telemetry_view"]["t8"], "outside_scope")
        self.assertTrue(all(row["capture_completeness"] == "complete" for row in evaluation))

    def test_invalid_injection_is_retained_and_does_not_select_episodes(self):
        def collect(_):
            capture = simulated_capture(self.condition)
            if self.condition == "P":
                capture["samples"]["request"]["value"]["status"] = 200
            return capture

        self.assertTrue(self.run_mock(collect))
        row = next(row for row in self.records("evaluation.private.json")
                   if row["oracle"]["condition"] == "P")
        self.assertEqual(row["oracle"]["validity"], "invalid")
        self.assertTrue(all(arm["metrics"]["top1"] is None for arm in row["arms"].values()))

    def test_cleanup_failure_stops_and_keeps_remaining_slots(self):
        self.runtime.cleanup.side_effect = live.SafetyError("scope drift")
        self.assertFalse(self.run_mock())
        episodes = self.records("episodes.json")
        self.assertEqual([row["execution"] for row in episodes],
                         ["completed"] + ["not_attempted"] * 4)
        self.assertEqual(self.records("oracle.private.json")[0]["cleanup"], "failed")
        self.runtime.reset.assert_not_called()
        self.assertEqual(len(self.records("evaluation.private.json")), 5)

    def test_collector_error_retains_fixed_missing_slots_and_continues_after_reset(self):
        def collect(_):
            if self.condition == "P":
                raise RuntimeError("capture error")
            return simulated_capture(self.condition)

        self.assertTrue(self.run_mock(collect))
        row = next(row for row in self.records("episodes.json") if row["execution"] == "capture_failed")
        self.assertEqual(row["telemetry"], pilot.missing_slots())
        self.assertEqual(self.runtime.reset.call_count, 5)

    def test_reset_failure_preserves_unattempted_cases(self):
        self.runtime.reset.side_effect = live.SafetyError("resources remain")
        self.assertFalse(self.run_mock())
        self.runtime.prepare.assert_called_once()
        attempts = self.records("attempts.private.json")
        self.assertEqual(attempts[0]["reset"], "failed")
        self.assertIn("Reset: resources remain", attempts[0]["errors"])
        self.assertEqual([r["execution"] for r in self.records("episodes.json")],
                         ["completed"] + ["not_attempted"] * 4)

    def test_failed_preparation_attempts_reset_without_injection(self):
        self.runtime.prepare.side_effect = live.SafetyError("identity mismatch")
        self.assertFalse(self.run_mock())
        self.runtime.apply.assert_not_called()
        self.runtime.cleanup.assert_not_called()
        self.runtime.reset.assert_called_once()
        self.assertEqual(self.records("episodes.json")[0]["execution"], "preflight_failed")

    def test_preflight_failure_retains_ledger_without_mutation(self):
        self.runtime.preflight.side_effect = RuntimeError("privilege unavailable")
        self.assertFalse(self.run_mock())
        self.runtime.prepare.assert_not_called()
        self.runtime.apply.assert_not_called()
        rows = self.records("evaluation.private.json")
        self.assertEqual([row["execution"] for row in rows],
                         ["preflight_failed"] + ["not_attempted"] * 4)

    def test_interrupt_and_recovery_failure_stop_after_cleanup(self):
        self.runtime.ready.side_effect = RuntimeError("unhealthy after cleanup")

        def interrupt(_):
            raise KeyboardInterrupt

        self.assertFalse(self.run_mock(interrupt))
        self.assertEqual(self.records("episodes.json")[0]["execution"], "interrupted")
        self.assertEqual(self.records("oracle.private.json")[0]["recovery"], "failed")
        self.runtime.cleanup.assert_called_once()
        self.runtime.reset.assert_called_once()

    def test_unsafe_capture_stops_even_when_export_fails(self):
        def collect(_):
            capture = simulated_capture(self.condition)
            capture["unsafe"] = True
            del capture["samples"]["request"]
            return capture

        self.assertFalse(self.run_mock(collect))
        episodes = self.records("episodes.json")
        self.assertEqual([row["execution"] for row in episodes],
                         ["capture_failed"] + ["not_attempted"] * 4)
        case = self.root / episodes[0]["episode_id"]
        self.assertTrue((case / "capture.private.json").is_file())
        self.runtime.cleanup.assert_called_once()

    def test_unique_output_refuses_overwrite(self):
        self.root.mkdir()
        with self.assertRaises(FileExistsError):
            self.run_mock()
        self.runtime.preflight.assert_not_called()


class ObservationTests(unittest.TestCase):
    def test_policy_oracle_requires_path_witness_and_not_prediction_counter(self):
        capture = simulated_capture("P")
        capture["samples"]["policy_after"]["status"] = "missing"
        self.assertEqual(pilot.telemetry(capture)[6]["status"], "missing")
        self.assertEqual(pilot.adjudicate("P", capture, action("P"), action("P"))["validity"], "valid")
        capture["samples"]["ingress"]["value"]["covered"] = False
        self.assertEqual(pilot.adjudicate("P", capture, action("P"), action("P"))["validity"], "unverified")

    def test_non_policy_path_needs_late_correlated_syn(self):
        capture = simulated_capture("T")
        self.assertEqual(pilot.adjudicate("T", capture, action("T"), action("T"))["validity"], "valid")
        ingress = capture["samples"]["ingress"]["value"]
        ingress["stdout"] = ingress["stdout"].replace("1800000003.1", "1800000000.2")
        self.assertEqual(pilot.adjudicate("T", capture, action("T"), action("T"))["validity"], "invalid")

    def test_zeros_invalid_and_missing_stay_distinct(self):
        capture = simulated_capture("H")
        rows = pilot.telemetry(capture)
        self.assertEqual((rows[6]["status"], rows[6]["value"]), ("zero", 0))
        capture["samples"]["policy_before"]["value"][live.TARGET_PORT] = 2
        self.assertEqual(pilot.telemetry(capture)[6]["status"], "invalid")
        capture["samples"]["policy_after"]["status"] = "missing"
        self.assertEqual(pilot.telemetry(capture)[6]["status"], "missing")
        capture["clock_ok"] = False
        self.assertEqual(pilot.telemetry(capture)[0]["status"], "invalid")

    def test_dry_run_has_no_host_calls(self):
        output = io.StringIO()
        with patch("sys.argv", ["pilot", "--seed", "9"]), patch.object(pilot, "Runtime") as runtime:
            with redirect_stdout(output):
                pilot.main()
        runtime.assert_not_called()
        self.assertEqual(json.loads(output.getvalue()), json.loads(json.dumps(pilot.plan(9))))


class NamespaceTests(unittest.TestCase):
    def setUp(self):
        self.runtime = live.Runtime(PROJECT)
        self.runtime.tools = {name: "/usr/bin/" + name for name in
                              ("sudo", "nsenter", "python3", "iptables", "tc")}
        self.runtime.upstream = "a" * 64
        self.runtime.scopes = {self.runtime.upstream: (234, "start", "net:[900]")}
        self.runtime.destination = "172.18.0.2"
        self.runtime.interface = "eth0"
        self.runtime.interface_index = 7
        self.runtime.link_index = Mock(return_value=7)
        self.runtime.verify_root_filters = Mock()
        self.runtime.verify_endpoint = Mock()
        self.runtime.baseline_qdisc = [("noqueue", "0:", True, None)]

    def test_namespace_mutation_refuses_changed_identity(self):
        with patch.object(self.runtime, "namespace", return_value=(234, "changed", "net:[900]")):
            with patch.object(live, "local_command") as command, self.assertRaises(live.SafetyError):
                self.runtime.net(self.runtime.upstream, "iptables", "-D", "OUTPUT")
        command.assert_not_called()

    def test_namespace_guard_precedes_tool_exec(self):
        expected = self.runtime.scopes[self.runtime.upstream]
        response = subprocess.CompletedProcess([], 0, "", "")
        with patch.object(self.runtime, "namespace", return_value=expected):
            with patch.object(live, "local_command", return_value=response) as command:
                self.runtime.net(self.runtime.upstream, "iptables", "-S", "OUTPUT")
        args = command.call_args.args[0]
        self.assertIn("--net=/proc/234/ns/net", args)
        self.assertIn("net:[900]", args)
        self.assertIn(live.NET_GUARD, args)
        self.assertEqual(args[-3:], ["/usr/bin/iptables", "-S", "OUTPUT"])

    def test_firewall_cleanup_uses_exact_rule_and_refuses_foreign_inventory(self):
        rule = ["-d", self.runtime.destination, "-p", "tcp", "--dport", "8080",
                "-m", "comment", "--comment", "unique", "-j", "DROP"]
        self.runtime.rule = rule
        unexpected = subprocess.CompletedProcess([], 0, "-P OUTPUT ACCEPT\n-A OUTPUT -j ACCEPT\n", "")
        with patch.object(self.runtime, "net", return_value=unexpected) as net:
            with self.assertRaises(live.SafetyError):
                self.runtime.cleanup()
            self.assertEqual(net.call_count, 1)
        with patch.object(self.runtime, "verify_rules", side_effect=[True, False]), \
             patch.object(self.runtime, "mutate_net") as net, \
             patch.object(self.runtime, "qdisc", return_value=self.runtime.baseline_qdisc):
            self.runtime.cleanup()
        net.assert_called_once_with("iptables", "-D", "OUTPUT", *rule)

    def test_delay_install_targets_only_backend_application_port(self):
        intent = self.runtime.intent("T", "r3b-" + "1" * 32)
        with patch.object(self.runtime, "verify_rules"), \
             patch.object(self.runtime, "qdisc", return_value=self.runtime.baseline_qdisc), \
             patch.object(self.runtime, "action_state"), patch.object(self.runtime, "mutate_net") as net:
            self.runtime.apply(intent)
        args = net.call_args_list[-1].args
        self.assertEqual(args[:4], ("tc", "filter", "add", "dev"))
        self.assertIn(self.runtime.destination + "/32", args)
        self.assertEqual(args[args.index("dst_port") + 1], "8080")
        self.assertEqual(args[args.index("classid") + 1], live.HANDLE + "3")

    def test_delay_cleanup_refuses_unexpected_queue(self):
        self.runtime.action = "T"
        with patch.object(self.runtime, "verify_rules"), \
             patch.object(self.runtime, "qdisc", return_value=[("fq_codel", "22:", True, None)]), \
             patch.object(self.runtime, "net") as net:
            with self.assertRaises(live.SafetyError):
                self.runtime.cleanup()
        net.assert_not_called()

    def test_readable_empty_policy_scope_produces_zero_both_ports(self):
        result = subprocess.CompletedProcess([], 0,
            "Chain OUTPUT (policy ACCEPT 0 packets, 0 bytes)\n"
            "num pkts bytes target prot opt in out source destination\n", "")
        with patch.object(self.runtime, "verify_rules", return_value=False), \
             patch.object(self.runtime, "net", return_value=result):
            self.assertEqual(self.runtime.counters(), {8080: 0, 18082: 0})

    def test_delay_readback_rejects_broader_filter(self):
        queue = [("prio", live.HANDLE, True, None), ("netem", live.DELAY_HANDLE, False, live.HANDLE + "3")]
        row = {"kind": "flower", "pref": 52, "protocol": "ip", "options": {
            "classid": live.HANDLE + "3", "keys": {"eth_type": "ipv4", "ip_proto": "tcp",
            "dst_ip": self.runtime.destination, "dst_port": 8080}}}
        with patch.object(self.runtime, "qdisc", return_value=queue), patch.object(self.runtime, "net") as net:
            net.return_value.stdout = json.dumps([row])
            self.assertTrue(self.runtime.delay_scope())
            row["options"]["keys"].pop("dst_ip")
            net.return_value.stdout = json.dumps([row])
            with self.assertRaises(live.SafetyError):
                self.runtime.delay_scope(partial=True)

    def test_caller_namespace_and_inner_guard_failure_refuse_commands(self):
        with patch.object(self.runtime, "namespace", return_value=(234, "start", "net:[900]")), \
             patch.object(live.os, "readlink", return_value="net:[900]"), \
             patch.object(live, "local_command") as command:
            with self.assertRaises(live.SafetyError):
                self.runtime.net(self.runtime.upstream, "iptables", "-S", "OUTPUT")
            command.assert_not_called()
        refused = subprocess.CompletedProcess([], 125, "", "Pilot namespace identity check failed")
        with patch.object(self.runtime, "namespace", return_value=(234, "start", "net:[900]")), \
             patch.object(live, "local_command", return_value=refused):
            with self.assertRaises(live.SafetyError):
                self.runtime.net(self.runtime.upstream, "iptables", "-S", "OUTPUT")

    def test_mutated_intent_and_replaced_interface_refused(self):
        intent = self.runtime.intent("I", "r3b-" + "1" * 32)
        self.assertEqual(intent["rule"][intent["rule"].index("--dport") + 1], "18082")
        intent["rule"][intent["rule"].index("--dport") + 1] = "8080"
        with patch.object(self.runtime, "mutate_net") as mutate:
            with self.assertRaises(live.SafetyError):
                self.runtime.apply(intent)
            mutate.assert_not_called()
        self.runtime.link_index.return_value = 19
        with patch.object(self.runtime, "net") as net:
            with self.assertRaises(live.SafetyError):
                self.runtime.mutate_net("tc", "qdisc", "del", "dev", "eth0")
            net.assert_not_called()

    def test_uncertain_mutation_prevents_cleanup_and_teardown(self):
        def timed_out():
            raise subprocess.TimeoutExpired("simulated mutation", 3)

        with self.assertRaises(subprocess.TimeoutExpired):
            self.runtime.mutate(timed_out)
        self.runtime.started = True
        with patch.object(self.runtime, "net") as net, patch.object(self.runtime, "compose") as compose:
            with self.assertRaises(live.SafetyError):
                self.runtime.cleanup()
            with self.assertRaises(live.SafetyError):
                self.runtime.reset()
            net.assert_not_called()
            compose.assert_not_called()

    def test_unverified_project_resource_prevents_down(self):
        self.runtime.started = True
        with patch.object(self.runtime, "compose", return_value="foreign-container\n") as compose, \
             patch.object(self.runtime, "project_networks", return_value=set()):
            with self.assertRaises(live.SafetyError):
                self.runtime.reset()
            compose.assert_called_once_with("ps", "-a", "-q")

    def test_wrong_child_parent_prevents_queue_removal(self):
        queue = [("prio", live.HANDLE, True, None),
                 ("netem", live.DELAY_HANDLE, False, live.HANDLE + "2")]
        self.runtime.action = "T"
        with patch.object(self.runtime, "verify_rules"), \
             patch.object(self.runtime, "qdisc", return_value=queue), \
             patch.object(self.runtime, "mutate_net") as mutate:
            with self.assertRaises(live.SafetyError):
                self.runtime.cleanup()
            mutate.assert_not_called()


class TimingSafetyTests(unittest.TestCase):
    def test_partial_or_unparseable_ingress_cannot_support_absence(self):
        capture = simulated_capture("P")
        ingress = capture["samples"]["ingress"]
        ingress["end_us"] = 5_000_000
        self.assertEqual(pilot.adjudicate("P", capture, action("P"), action("P"))["validity"],
                         "unverified")
        ingress["end_us"] = 6_900_000
        ingress["value"]["stdout"] += "\nunparseable SYN line"
        self.assertEqual(pilot.adjudicate("P", capture, action("P"), action("P"))["validity"],
                         "unverified")

    def test_delay_between_nominal_timeout_and_response_end_does_not_validate(self):
        capture = simulated_capture("T")
        capture["samples"]["request"]["end_us"] = 3_300_000
        self.assertEqual(pilot.adjudicate("T", capture, action("T"), action("T"))["validity"],
                         "invalid")
        capture["samples"]["request"]["end_us"] = 3_100_000
        self.assertEqual(pilot.adjudicate("T", capture, action("T"), action("T"))["validity"],
                         "unverified")

    def test_counter_snapshots_must_bracket_actual_workload(self):
        capture = simulated_capture("P")
        capture["samples"]["policy_before"]["end_us"] = 100
        self.assertEqual(pilot.telemetry(capture)[6]["status"], "invalid")


class CaptureTests(unittest.TestCase):
    def test_observation_failures_remain_distinguishable(self):
        runtime = Mock(spec=live.Runtime)
        runtime.request.side_effect = live.SafetyError("scope changed")
        runtime.backend_probe.side_effect = ValueError("malformed response")
        runtime.logs.side_effect = TimeoutError("logs unavailable")
        runtime.ingress.return_value = None

        # Dispatch together so this tests classification, independent of host timing.
        with patch.object(pilot, "OFFSETS", dict.fromkeys(pilot.OFFSETS, -4)), \
             patch.object(pilot, "SLOT_TOLERANCE_US", 5_000_000):
            capture = pilot.capture(runtime)

        self.assertTrue(capture["unsafe"])
        samples = capture["samples"]
        self.assertEqual(samples["request"]["status"], "unsafe")
        self.assertEqual(samples["health_after"]["status"], "invalid")
        self.assertEqual(samples["logs"]["status"], "missing")
        self.assertEqual(samples["ingress"]["status"], "missing")
        self.assertEqual(samples["state_before"]["status"], "observed")
