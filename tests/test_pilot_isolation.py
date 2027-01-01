"""Alternate pilot publication and ownership checks, with mocked host operations."""

from copy import deepcopy
import json
import subprocess
import unittest
from unittest.mock import patch

from diagnosis import pilot_runtime as runtime

PROJECT = "r3b-0123456789abcdef"
CONTAINER = "a" * 64


def completed(stdout=""):
    return subprocess.CompletedProcess([], 0, stdout, "")


def container_data(service="upstream"):
    binding = {"8080/tcp": [{"HostIp": "127.0.0.1",
                            "HostPort": str(runtime.PILOT_HOST_PORTS[service])}]}
    return {
        "Id": CONTAINER,
        "Config": {"Labels": {"com.docker.compose.project": PROJECT,
                             "com.docker.compose.service": service}},
        "HostConfig": {"NetworkMode": PROJECT + "_incident-net", "PortBindings": binding},
        "NetworkSettings": {"Networks": {PROJECT + "_incident-net": {}}, "Ports": binding},
    }


class PilotIsolationTests(unittest.TestCase):
    def setUp(self):
        self.instance = runtime.Runtime(PROJECT)
        self.instance.tools = {"ss": "/usr/bin/ss", "docker": "/usr/bin/docker"}

    def test_compose_operations_always_include_override_and_distinct_project(self):
        with patch.object(self.instance, "docker", return_value="") as docker:
            self.instance.compose("config", "--format", "json")
            self.instance.compose("down", "--timeout", "3", timeout=30)
        for call in docker.call_args_list:
            args = call.args
            self.assertEqual(args[:3], ("compose", "--project-name", PROJECT))
            self.assertEqual(args[3:7], ("-f", str(runtime.ROOT / "compose.yaml"),
                                         "-f", str(runtime.ROOT / "compose.pilot.yaml")))

    def test_configured_requests_cover_baseline_capture_and_recovery(self):
        upstream = {"status": 200, "body": '{"service":"upstream","status":"healthy"}'}
        backend = {"status": 200, "body": '{"service":"backend","status":"healthy"}'}
        request = {"status": 200, "body": '{"result":"success","request_id":"opaque"}'}
        with patch.object(runtime, "probe", side_effect=[upstream, backend, request] * 2) as probe:
            self.instance.ready()
            self.instance.ready()  # Recovery uses the same readiness implementation.
        expected = [
            ((18180, "/health", 0.45), {}),
            ((18181, "/health", 0.45), {}),
            ((18180, "/request", 4), {}),
        ] * 2
        self.assertEqual([(call.args, call.kwargs) for call in probe.call_args_list], expected)

    def test_milestone_listeners_do_not_conflict(self):
        output = ("LISTEN 0 4096 127.0.0.1:18080 0.0.0.0:*\n"
                  "LISTEN 0 4096 127.0.0.1:18081 0.0.0.0:*\n")
        with patch.object(runtime, "local_command", return_value=completed(output)), \
             patch.object(self.instance, "docker", return_value=""):
            self.instance.check_ports()

    def test_pilot_tcp_listener_conflicts_fail_closed(self):
        for address, port in (("127.0.0.1", 18180), ("0.0.0.0", 18181),
                              ("[::]", 18180), ("[::ffff:7f00:1]", 18181)):
            listener = f"LISTEN 0 4096 {address}:{port} *:*\n"
            with self.subTest(address=address), \
                 patch.object(runtime, "local_command", return_value=completed(listener)), \
                 patch.object(self.instance, "docker") as docker:
                with self.assertRaises(runtime.SafetyError):
                    self.instance.check_ports()
                docker.assert_not_called()

    def test_docker_publication_detected_even_without_listener(self):
        bindings = {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18180"}]}
        with patch.object(runtime, "local_command", return_value=completed()), \
             patch.object(self.instance, "docker", side_effect=[CONTAINER, json.dumps(bindings)]):
            with self.assertRaisesRegex(runtime.SafetyError, "published by Docker"):
                self.instance.check_ports()

    def test_milestone_docker_publications_are_allowed(self):
        bindings = {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18080"}]}
        with patch.object(runtime, "local_command", return_value=completed()), \
             patch.object(self.instance, "docker", side_effect=[CONTAINER, json.dumps(bindings)]) as docker:
            self.instance.check_ports()
        self.assertTrue(all(call.args[0] in {"ps", "inspect"} for call in docker.call_args_list))

    def test_conflict_rechecked_before_creating_any_container(self):
        with patch.object(self.instance, "check_ports", side_effect=runtime.SafetyError("busy")), \
             patch.object(self.instance, "compose") as compose:
            with self.assertRaises(runtime.SafetyError):
                self.instance.prepare(build=False)
        self.assertFalse(self.instance.started)
        compose.assert_not_called()

    def test_actual_bindings_verified_after_creation(self):
        data = container_data()
        with patch.object(self.instance, "compose", return_value=CONTAINER), \
             patch.object(self.instance, "inspect", return_value=data):
            self.assertEqual(self.instance.identify("upstream"), data)
            wrong = deepcopy(data)
            wrong["NetworkSettings"]["Ports"]["8080/tcp"][0]["HostPort"] = "18080"
            with patch.object(self.instance, "inspect", return_value=wrong):
                with self.assertRaisesRegex(runtime.SafetyError, "port binding"):
                    self.instance.identify("upstream")

    def test_milestone_container_identity_is_refused(self):
        data = container_data()
        data["Config"]["Labels"]["com.docker.compose.project"] = "incident-prototype"
        with patch.object(self.instance, "docker", return_value=json.dumps([data])):
            with self.assertRaises(runtime.SafetyError):
                self.instance.inspect(CONTAINER)

    def test_foreign_resources_block_teardown(self):
        self.instance.started = True
        with patch.object(self.instance, "compose", return_value="foreign-id\n") as compose, \
             patch.object(self.instance, "project_networks", return_value=set()):
            with self.assertRaises(runtime.SafetyError):
                self.instance.reset()
        compose.assert_called_once_with("ps", "-a", "-q")

    def test_interrupted_start_blocks_teardown(self):
        with patch.object(self.instance, "check_ports"), \
             patch.object(self.instance, "project_networks", return_value=set()), \
             patch.object(self.instance, "compose", side_effect=["", KeyboardInterrupt()]) as compose:
            with self.assertRaises(KeyboardInterrupt):
                self.instance.prepare(build=False)
            with self.assertRaisesRegex(runtime.SafetyError, "uncertain"):
                self.instance.reset()
            self.assertTrue(self.instance.started)
            self.assertEqual(compose.call_count, 2)

    def test_remaining_network_keeps_project_registered(self):
        self.instance.started = True
        with patch.object(self.instance, "compose", return_value=""), \
             patch.object(self.instance, "project_networks", side_effect=[set(), {"remaining"}]):
            with self.assertRaisesRegex(runtime.SafetyError, "remain"):
                self.instance.reset()
            self.assertTrue(self.instance.started)

    def test_only_recorded_project_resources_are_torn_down(self):
        self.instance.started = True
        self.instance.upstream, self.instance.backend = "a" * 64, "b" * 64
        self.instance.network_id = "network-id"
        with patch.object(self.instance, "compose",
                          side_effect=["a" * 64 + "\n" + "b" * 64, "", ""]) as compose, \
             patch.object(self.instance, "project_networks", side_effect=[{"network-id"}, set()]), \
             patch.object(self.instance, "verify_bridge") as bridge:
            self.instance.reset()
        bridge.assert_called_once_with(allow_detached=True)
        self.assertEqual(compose.call_args_list[1].args, ("down", "--timeout", "3"))

    def test_unparseable_host_inventory_prevents_start(self):
        with patch.object(runtime, "local_command", return_value=completed("unexpected\n")), \
             patch.object(self.instance, "docker") as docker:
            with self.assertRaises(runtime.SafetyError):
                self.instance.check_ports()
        docker.assert_not_called()

    def test_preflight_rejects_accidentally_merged_milestone_publications(self):
        configuration = {"services": {}}
        for service, port in runtime.PILOT_HOST_PORTS.items():
            environment = {"PORT": "8080"}
            if service == "upstream":
                environment.update(BACKEND_URL="http://backend:8080/data", BACKEND_TIMEOUT="2")
            configuration["services"][service] = {
                "environment": environment,
                "ports": [{"host_ip": "127.0.0.1", "published": str(port),
                           "target": 8080, "protocol": "tcp"}],
            }
        configuration["services"]["upstream"]["ports"].append(
            {"host_ip": "127.0.0.1", "published": "18080", "target": 8080, "protocol": "tcp"}
        )
        with patch.object(runtime, "system_tool", side_effect=lambda name: "/usr/bin/" + name), \
             patch.object(self.instance, "docker", return_value="linux"), \
             patch.object(self.instance, "compose", return_value=json.dumps(configuration)), \
             patch.object(runtime, "local_command") as command:
            with self.assertRaisesRegex(runtime.SafetyError, "loopback publication"):
                self.instance.preflight()
        command.assert_not_called()

    def test_pilot_override_does_not_change_base_compose_arguments(self):
        with patch.object(runtime, "local_command", return_value=completed()) as command:
            self.instance.tools["docker"] = "/usr/bin/docker"
            self.instance.compose("config", "--format", "json")
        args = command.call_args.args[0]
        self.assertEqual(args[:3], ["/usr/bin/docker", "--host", runtime.SOCKET])
        self.assertNotIn("incident-prototype", args)
        self.assertEqual(runtime.PILOT_HOST_PORTS, {"upstream": 18180, "backend": 18181})
