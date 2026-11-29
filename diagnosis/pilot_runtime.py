"""Local Compose operations for the opt-in R3B pilot."""

import http.client
import ipaddress
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time

from diagnosis.experiments import ROOT

TARGET_PORT = 8080
DECOY_PORT = 18082
MARKER_PORT = 18083
POLICY_PORTS = (TARGET_PORT, DECOY_PORT)
DELAY_MS = 3000
HANDLE = "52b:"
DELAY_HANDLE = "52c:"
SOCKET = "unix:///var/run/docker.sock"
PILOT_HOST_PORTS = {"upstream": 18180, "backend": 18181}
COMPOSE_FILES = ("compose.yaml", "compose.pilot.yaml")
SYSTEM_TOOLS = frozenset({
    "docker", "sudo", "nsenter", "python3", "iptables", "ip", "tc",
    "timeout", "tcpdump", "ss",
})

# Recheck after entering the namespace, before executing the requested binary.
NET_GUARD = """
import os, sys
expected, caller, executable, *args = sys.argv[1:]
current = os.readlink('/proc/self/ns/net')
if current != expected or current in (caller, os.readlink('/proc/1/ns/net')):
    print('Pilot namespace identity check failed', file=sys.stderr)
    sys.exit(125)
os.execv(executable, [executable, *args])
"""


class SafetyError(RuntimeError):
    """A scope or reset invariant failed. Do not continue the block."""


def local_command(args, *, timeout=3, allowed=(0,)):
    env = {key: value for key, value in os.environ.items()
           if key not in {"DOCKER_HOST", "DOCKER_CONTEXT"}
           and not key.startswith("COMPOSE_")}
    result = subprocess.run(args, cwd=ROOT, env=env, capture_output=True,
                            text=True, timeout=timeout)
    if result.returncode not in allowed:
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {result.stderr.strip()}")
    return result


def system_tool(name):
    if not isinstance(name, str) or name not in SYSTEM_TOOLS:
        raise SafetyError("Unsupported system tool frontend")
    path = shutil.which(name, path="/usr/sbin:/usr/bin:/sbin:/bin")
    if path is None:
        raise RuntimeError(f"Missing system executable {name}")
    if not os.path.isabs(path) or os.path.basename(path) != name:
        raise SafetyError(f"Invalid system frontend for {name}")
    # Validate the actual binary, but execute its frontend name. Multicall tools
    # such as xtables select their operation from argv[0].
    target = os.path.realpath(path)
    info = os.stat(target)
    entry = os.lstat(path)
    if (info.st_uid != 0 or entry.st_uid != 0
            or not stat.S_ISREG(info.st_mode)
            or not info.st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
        raise SafetyError(f"Untrusted system executable {name}")
    return path


def probe(port, path, timeout):
    # Direct localhost HTTP with no redirects or proxy and a bounded payload.
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read(16_385)
        if len(body) > 16_384:
            raise ValueError("HTTP sample exceeded byte budget")
        return {"status": response.status, "body": body.decode("utf-8")}
    except (OSError, http.client.HTTPException) as exc:
        return {"status": 0, "error_type": type(exc).__name__}
    finally:
        connection.close()


def body_is(sample, **expected):
    try:
        body = json.loads(sample["body"])
        return isinstance(body, dict) and all(body.get(key) == value for key, value in expected.items())
    except (KeyError, TypeError, ValueError):
        return False


def overlaps_pilot_loopback(address):
    if address in {"", "*"}:
        return True
    try:
        parsed = ipaddress.ip_address(address)
    except (ValueError, TypeError) as exc:
        raise SafetyError("Cannot verify a listener bind address") from exc
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    return parsed.is_unspecified or parsed == ipaddress.IPv4Address("127.0.0.1")


class Runtime:
    def __init__(self, project, *, healthy_only=False, backend_only=False):
        if not re.fullmatch(r"r3b-[a-f0-9]{16}", project):
            raise ValueError("Invalid isolated project name")
        if type(healthy_only) is not bool or type(backend_only) is not bool or (healthy_only and backend_only):
            raise ValueError("Feasibility modes must be Boolean and mutually exclusive")
        self.healthy_only = healthy_only
        self.backend_only = backend_only
        self.project = project
        self.tools = {}
        self.upstream = self.backend = None
        self.scopes = {}
        self.rule = None
        self.action = None
        self.interface = None
        self.baseline_qdisc = None
        self.started = False
        self.images = None
        self.network_id = None
        self.interface_index = None
        self.mutation_uncertain = False

    def restrict_to_healthy(self):
        """Enable the H-only guard before preparing a disposable deployment."""
        if self.started or self.action is not None or self.backend_only:
            raise SafetyError("H-only restriction must be set before deployment")
        self.healthy_only = True

    def restrict_to_backend(self):
        """Enable B-only guards before creating the isolated deployment."""
        if self.started or self.action is not None or self.healthy_only:
            raise SafetyError("B-only restriction must be set before deployment")
        self.backend_only = True

    def verify_backend_identity(self):
        if not isinstance(self.backend, str) or not re.fullmatch(r"[a-f0-9]{64}", self.backend):
            raise SafetyError("Missing exact backend ID")
        data = self.inspect(self.backend)
        network = self.project + "_incident-net"
        networks = data["NetworkSettings"]["Networks"]
        expected = {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18181"}]}
        if (data["Config"]["Labels"].get("com.docker.compose.service") != "backend"
                or data["HostConfig"].get("PortBindings") != expected
                or data["HostConfig"].get("NetworkMode") != network
                or set(networks) != {network}
                or networks[network].get("NetworkID") != self.network_id):
            raise SafetyError("Backend identity changed before lifecycle operation")
        self.verify_bridge(allow_detached=True)

    def docker(self, *args, timeout=3):
        return local_command([self.tools["docker"], "--host", SOCKET, *args], timeout=timeout).stdout

    def compose(self, *args, timeout=3):
        if (self.healthy_only or self.backend_only) and (not args or args[0] not in {"config", "ps", "up", "down"}):
            raise SafetyError("Feasibility mode refuses fault-related Compose commands")
        files = [argument for filename in COMPOSE_FILES
                 for argument in ("-f", str(ROOT / filename))]
        return self.docker("compose", "--project-name", self.project,
                           *files, *args, timeout=timeout)

    def check_ports(self):
        """Inspect listeners and Docker NAT publications without binding a port."""
        listeners = local_command([self.tools["ss"], "-H", "-ltn"]).stdout
        for line in listeners.splitlines():
            fields = line.split()
            if len(fields) < 5:
                raise SafetyError("Cannot parse the host TCP listener inventory")
            local = fields[3]
            address, separator, port = local.rpartition(":")
            if not separator or not port.isdigit():
                raise SafetyError("Cannot parse a TCP listener endpoint")
            address = address.strip("[]")
            if (int(port) in PILOT_HOST_PORTS.values()
                    and overlaps_pilot_loopback(address)):
                raise SafetyError(f"Pilot host TCP port {port} is already listening")
        # Docker may publish through NAT without creating a userspace listener.
        containers = self.docker("ps", "--quiet", "--no-trunc").splitlines()
        for container in containers:
            if not re.fullmatch(r"[a-f0-9]{64}", container):
                raise SafetyError("Cannot verify the Docker container inventory")
            ports = json.loads(self.docker(
                "inspect", "--format", "{{json .NetworkSettings.Ports}}", container))
            if ports is None:
                continue
            if not isinstance(ports, dict):
                raise SafetyError("Cannot verify Docker port publications")
            for endpoint, bindings in ports.items():
                if not endpoint.endswith("/tcp") or bindings is None:
                    continue
                if not isinstance(bindings, list):
                    raise SafetyError("Cannot verify Docker port bindings")
                for binding in bindings:
                    if not isinstance(binding, dict):
                        raise SafetyError("Cannot verify a Docker port binding")
                    try:
                        port = int(binding["HostPort"])
                        address = binding["HostIp"]
                    except (KeyError, TypeError, ValueError) as exc:
                        raise SafetyError("Cannot verify a Docker port binding") from exc
                    if (port in PILOT_HOST_PORTS.values()
                            and overlaps_pilot_loopback(address)):
                        raise SafetyError(f"Pilot host TCP port {port} is already published by Docker")

    def preflight(self):
        if sys.platform != "linux":
            raise SafetyError("The pilot requires native Linux")
        for name in ("docker", "sudo", "nsenter", "python3", "iptables", "ip", "tc",
                     "timeout", "tcpdump", "ss"):
            self.tools[name] = system_tool(name)
        if self.docker("info", "--format", "{{.OSType}}").strip() != "linux":
            raise SafetyError("Expected a local Linux Docker daemon")
        config = json.loads(self.compose("config", "--format", "json"))
        if set(config["services"]) != {"backend", "upstream"}:
            raise SafetyError("Unexpected Compose service inventory")
        for service, port in PILOT_HOST_PORTS.items():
            settings = config["services"][service]
            if any(settings.get(key) for key in ("privileged", "network_mode", "cap_add", "volumes", "devices")):
                raise SafetyError("Unexpected Compose privileges, devices or mounts")
            ports = settings.get("ports", [])
            if (len(ports) != 1 or ports[0].get("host_ip") != "127.0.0.1"
                    or str(ports[0].get("published")) != str(port)
                    or ports[0].get("target") != TARGET_PORT
                    or ports[0].get("protocol") != "tcp"):
                raise SafetyError("Expected only the declared pilot loopback publication")
            environment = settings.get("environment", {})
            if environment.get("PORT") != str(TARGET_PORT):
                raise SafetyError("Unexpected internal service port")
            if service == "upstream" and (
                environment.get("BACKEND_URL") != "http://backend:8080/data"
                or environment.get("BACKEND_TIMEOUT") != "2"
            ):
                raise SafetyError("Unexpected dependency endpoint or timeout")
        self.check_ports()
        if self.compose("ps", "-a", "-q").strip() or self.project_networks():
            raise SafetyError("The pilot project already has containers or networks")
        local_command([self.tools["sudo"], "-n", "true"])
        return {"project": self.project, "docker_endpoint": SOCKET,
                "tools": dict(self.tools), "compose_services": sorted(config["services"]),
                "host_ports": dict(PILOT_HOST_PORTS), "compose_files": list(COMPOSE_FILES)}

    def project_networks(self):
        return set(self.docker("network", "ls", "--no-trunc", "--quiet", "--filter",
                               f"label=com.docker.compose.project={self.project}").splitlines())

    def inspect(self, container):
        data = json.loads(self.docker("inspect", container))[0]
        if data["Id"] != container or data["Config"]["Labels"].get("com.docker.compose.project") != self.project:
            raise SafetyError("Container is outside the pilot project")
        return data

    def identify(self, service):
        ids = self.compose("ps", "-q", service).splitlines()
        if len(ids) != 1 or not re.fullmatch(r"[a-f0-9]{64}", ids[0]):
            raise SafetyError("Expected exactly one full service container ID")
        data = self.inspect(ids[0])
        if data["Config"]["Labels"].get("com.docker.compose.service") != service:
            raise SafetyError("Compose service identity mismatch")
        expected_ports = {f"{TARGET_PORT}/tcp": [
            {"HostIp": "127.0.0.1", "HostPort": str(PILOT_HOST_PORTS[service])}
        ]}
        if (data["NetworkSettings"].get("Ports") != expected_ports
                or data["HostConfig"].get("PortBindings") != expected_ports):
            raise SafetyError("Actual pilot port binding differs from the configured endpoint")
        if data["HostConfig"]["NetworkMode"] != self.project + "_incident-net":
            raise SafetyError("Unexpected container network mode")
        if set(data["NetworkSettings"]["Networks"]) != {self.project + "_incident-net"}:
            raise SafetyError("Expected only the dedicated pilot network")
        return data

    def namespace(self, container):
        data = self.inspect(container)
        pid = data["State"]["Pid"]
        if not data["State"]["Running"] or type(pid) is not int or pid <= 1:
            raise SafetyError("Container namespace unavailable")
        expected = self.docker("exec", container, "python", "-c",
                               "import os; print(os.readlink('/proc/self/ns/net'))").strip()
        if not re.fullmatch(r"net:\[[0-9]+\]", expected):
            raise SafetyError("Invalid namespace identity")
        return (pid, data["State"]["StartedAt"], expected)

    def read_only_net_request(self, container, tool, args):
        if container == self.upstream:
            allowed = {
                "iptables": {
                    ("-S", "OUTPUT"),
                    ("-L", "OUTPUT", "-n", "-v", "-x", "--line-numbers"),
                },
                "ip": {
                    ("-j", "route", "get", self.destination),
                    ("-j", "link", "show", "dev", self.interface),
                },
                "tc": {
                    ("-j", "qdisc", "show", "dev", self.interface),
                    ("-j", "filter", "show", "dev", self.interface, "root"),
                },
            }
            return args in allowed.get(tool, set())
        return (container == self.backend and tool == "timeout"
                and args == self.ingress_arguments())

    def net(self, container, tool, *args, timeout=3, allowed=(0,)):
        if (self.healthy_only or self.backend_only) and not self.read_only_net_request(container, tool, args):
            raise SafetyError("Feasibility mode permits only allowlisted namespace reads")
        try:
            current = self.namespace(container)
            caller = os.readlink("/proc/self/ns/net")
        except Exception as exc:
            raise SafetyError("Cannot verify the container namespace") from exc
        if current != self.scopes.get(container) or current[2] == caller:
            raise SafetyError("Container PID, start time or namespace changed, or shares caller network")
        pid, _, expected = current
        command = [
            self.tools["sudo"], "-n", self.tools["nsenter"], f"--net=/proc/{pid}/ns/net",
            self.tools["python3"], "-I", "-S", "-c", NET_GUARD, expected, caller, self.tools[tool], *args,
        ]
        result = local_command(command, timeout=timeout, allowed=(*allowed, 125))
        if result.returncode == 125:
            raise SafetyError("Namespace entry or command supervision refused")
        return result

    def mutate(self, operation, *args, **kwargs):
        if self.healthy_only or self.backend_only:
            lifecycle = {
                ("up", "-d", "--build"),
                ("up", "-d", "--no-build"),
                ("down", "--timeout", "3"),
            }
            if operation == self.compose and args in lifecycle:
                pass
            elif (self.backend_only and operation == self.docker
                  and args in {("stop", "--time", "2", self.backend), ("start", self.backend)}):
                self.verify_backend_identity()
                if args[0] == "stop" and self.namespace(self.backend) != self.scopes.get(self.backend):
                    raise SafetyError("Backend namespace changed before stop")
            else:
                raise SafetyError("Feasibility mode refuses this mutation")
        # A timeout or interrupt can leave the outcome of a privileged or daemon
        # operation uncertain. Avoid competing cleanup and preserve the project.
        self.mutation_uncertain = True
        result = operation(*args, **kwargs)
        self.mutation_uncertain = False
        return result

    def mutate_net(self, tool, *args):
        if self.healthy_only or self.backend_only:
            raise SafetyError("Feasibility mode refuses all namespace mutations")
        if tool == "tc" and self.link_index() != self.interface_index:
            raise SafetyError("Pilot interface changed before queue mutation")
        return self.mutate(
            self.net, self.upstream, "timeout", "--signal=TERM", "--kill-after=1", "3",
            self.tools[tool], *args, timeout=6,
        )

    def backend_probe(self):
        return probe(PILOT_HOST_PORTS["backend"], "/health", 0.45)

    def request(self):
        return probe(PILOT_HOST_PORTS["upstream"], "/request", 4)

    def ready(self, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            upstream = probe(PILOT_HOST_PORTS["upstream"], "/health", 0.45)
            backend = self.backend_probe()
            if (upstream["status"] == backend["status"] == 200
                    and body_is(upstream, service="upstream", status="healthy")
                    and body_is(backend, service="backend", status="healthy")):
                request = self.request()
                if request["status"] == 200 and body_is(request, result="success"):
                    return {"upstream": upstream, "backend": backend, "request": request}
            time.sleep(0.2)
        raise SafetyError("Readiness/recovery deadline exceeded")

    def prepare(self, *, build):
        self.check_ports()
        if self.compose("ps", "-a", "-q").strip() or self.project_networks():
            raise SafetyError("Previous episode containers or networks still exist")
        # Register teardown before Docker can create any containers.
        self.started = True
        self.mutate(self.compose, "up", "-d", "--build" if build else "--no-build", timeout=180)
        up, back = self.identify("upstream"), self.identify("backend")
        self.upstream, self.backend = up["Id"], back["Id"]
        images = {"upstream": up["Image"], "backend": back["Image"]}
        if self.images is not None and self.images != images:
            raise SafetyError("Service image changed within the block")
        self.images = images
        network = json.loads(self.docker("network", "inspect", self.project + "_incident-net"))[0]
        if (network["Driver"] != "bridge"
                or network["Labels"].get("com.docker.compose.project") != self.project
                or set(network["Containers"]) != {self.upstream, self.backend}):
            raise SafetyError("Expected a dedicated two-container bridge")
        self.network_id = network["Id"]
        self.scopes = {cid: self.namespace(cid) for cid in (self.upstream, self.backend)}
        if self.scopes[self.upstream][2] == self.scopes[self.backend][2]:
            raise SafetyError("Services share a network namespace")
        name = self.project + "_incident-net"
        self.source = str(ipaddress.IPv4Address(up["NetworkSettings"]["Networks"][name]["IPAddress"]))
        self.destination = str(ipaddress.IPv4Address(back["NetworkSettings"]["Networks"][name]["IPAddress"]))
        self.interface = self.route_interface()
        self.interface_index = self.link_index()
        self.baseline_qdisc = self.qdisc()
        if self.baseline_qdisc != [("noqueue", "0:", True, None)]:
            raise SafetyError("Refusing to replace an existing qdisc")
        self.verify_root_filters()
        self.verify_rules()
        return {"health": self.ready(), "images": images, "upstream": self.upstream,
                "backend": self.backend, "scopes": self.scopes}

    def route_interface(self):
        route = json.loads(self.net(self.upstream, "ip", "-j", "route", "get", self.destination).stdout)
        if (len(route) != 1 or route[0].get("gateway") or route[0].get("prefsrc") != self.source
                or not re.fullmatch(r"eth[0-9]+", route[0].get("dev", ""))):
            raise SafetyError("Backend is outside the dedicated upstream link")
        return route[0]["dev"]

    def link_index(self):
        rows = json.loads(self.net(self.upstream, "ip", "-j", "link", "show",
                                   "dev", self.interface).stdout)
        if (len(rows) != 1 or rows[0].get("ifname") != self.interface
                or type(rows[0].get("ifindex")) is not int):
            raise SafetyError("Cannot verify the dedicated interface identity")
        return rows[0]["ifindex"]

    def verify_bridge(self, *, allow_detached=False):
        bridge = json.loads(self.docker("network", "inspect", self.network_id))[0]
        expected = {self.upstream, self.backend}
        members = set(bridge["Containers"] or {})
        if (bridge["Id"] != self.network_id or bridge["Driver"] != "bridge"
                or bridge["Labels"].get("com.docker.compose.project") != self.project
                or members - expected or (not allow_detached and members != expected)):
            raise SafetyError("Pilot bridge ownership or membership changed")

    def verify_endpoint(self):
        self.verify_bridge()
        network = self.project + "_incident-net"
        for cid, service, address in ((self.upstream, "upstream", self.source),
                                      (self.backend, "backend", self.destination)):
            data = self.inspect(cid)
            networks = data["NetworkSettings"]["Networks"]
            if (data["Config"]["Labels"].get("com.docker.compose.service") != service
                    or set(networks) != {network}
                    or networks[network].get("NetworkID") != self.network_id
                    or networks[network].get("IPAddress") != address
                    or not data["State"]["Running"]):
                raise SafetyError("Pilot service or endpoint changed before injection")
        if self.route_interface() != self.interface or self.link_index() != self.interface_index:
            raise SafetyError("Pilot route or interface changed before injection")

    def verify_root_filters(self):
        output = self.net(self.upstream, "tc", "-j", "filter", "show",
                          "dev", self.interface, "root").stdout
        if json.loads(output) != []:
            raise SafetyError("Unexpected pre-existing root filters")

    def qdisc(self):
        rows = json.loads(self.net(self.upstream, "tc", "-j", "qdisc", "show",
                                   "dev", self.interface).stdout)
        return sorted((row["kind"], row["handle"], row.get("root", False),
                       row.get("parent")) for row in rows)

    def expected_rule(self):
        if self.rule is None:
            return []
        rule = list(self.rule)
        rule[1] += "/32"
        rule[4:4] = ["-m", "tcp"]
        return ["-A", "OUTPUT", *rule]

    def verify_rules(self, *, allow_absent=False):
        output = self.net(self.upstream, "iptables", "-S", "OUTPUT").stdout
        lines = [shlex.split(line) for line in output.splitlines() if line.strip()]
        clean = [["-P", "OUTPUT", "ACCEPT"]]
        if lines == clean and (self.rule is None or allow_absent):
            return False
        if self.rule is not None and lines == clean + [self.expected_rule()]:
            return True
        raise SafetyError("Unexpected OUTPUT policy or rule inventory")

    def counters(self):
        # Verify coverage even when the known scope is empty.
        active = self.verify_rules()
        text = self.net(self.upstream, "iptables", "-L", "OUTPUT", "-n", "-v", "-x",
                        "--line-numbers").stdout
        lines = text.splitlines()
        if len(lines) < 2 or not lines[0].startswith("Chain OUTPUT (policy ACCEPT "):
            raise ValueError("Malformed OUTPUT counter listing")
        if lines[1].split()[:4] != ["num", "pkts", "bytes", "target"]:
            raise ValueError("Malformed OUTPUT counter header")
        rows = [line for line in lines[2:] if line.strip()]
        values = dict.fromkeys(POLICY_PORTS, 0)
        if not active and not rows:
            return values
        if active and len(rows) == 1:
            port = int(self.rule[self.rule.index("--dport") + 1])
            marker = self.rule[self.rule.index("--comment") + 1]
            fields = rows[0].split()
            if (len(fields) > 10 and fields[3] == "DROP" and fields[9] in
                    {self.destination, self.destination + "/32"}
                    and re.search(rf"\bdpt:{port}\b", rows[0]) and marker in fields
                    and fields[1].isdigit()):
                values[port] = int(fields[1])
                return values
        raise SafetyError("Counter listing does not match verified rule scope")

    def intent(self, condition, marker):
        """Return exact mutation intent for the durable recovery checkpoint."""
        if self.healthy_only and condition != "H":
            raise SafetyError("H-only mode refuses fault intents")
        if self.backend_only and condition != "B":
            raise SafetyError("B-only mode refuses other condition intents")
        if condition not in {"B", "P", "T", "H", "I"}:
            raise ValueError("Unknown condition")
        if not re.fullmatch(r"r3b-[a-f0-9]{32}", marker):
            raise ValueError("Invalid rule marker")
        rule = None
        if condition in {"P", "I"}:
            port = TARGET_PORT if condition == "P" else DECOY_PORT
            rule = ["-d", self.destination, "-p", "tcp", "--dport", str(port),
                    "-m", "comment", "--comment", marker, "-j", "DROP"]
        return {"condition": condition, "upstream": self.upstream, "backend": self.backend,
                "namespace": self.scopes[self.upstream], "rule": rule,
                "interface": self.interface, "interface_index": self.interface_index,
                "handle": HANDLE if condition == "T" else None, "marker": marker}

    def apply(self, intent):
        if self.backend_only and (intent.get("condition") != "B" or intent.get("rule") is not None):
            raise SafetyError("B-only mode refuses other condition actions")
        if self.healthy_only and (intent.get("condition") != "H" or intent.get("rule") is not None):
            raise SafetyError("H-only mode refuses fault actions")
        if intent != self.intent(intent["condition"], intent["marker"]):
            raise SafetyError("Mutation does not match the current exact intent")
        self.verify_endpoint()
        self.verify_rules()
        self.verify_root_filters()
        if self.qdisc() != self.baseline_qdisc:
            raise SafetyError("Queue state changed before injection")
        self.action = intent["condition"]
        self.rule = intent["rule"]
        if self.action == "B":
            self.mutate(self.docker, "stop", "--time", "2", self.backend, timeout=12)
        elif self.rule is not None:
            self.mutate_net("iptables", "-I", "OUTPUT", "1", *self.rule)
        elif self.action == "T":
            # Keep host-facing responses and the decoy on the ordinary band.
            self.mutate_net("tc", "qdisc", "add", "dev", self.interface,
                     "root", "handle", HANDLE, "prio", "bands", "3",
                     "priomap", *(["0"] * 16))
            self.mutate_net("tc", "qdisc", "add", "dev", self.interface,
                     "parent", HANDLE + "3", "handle", DELAY_HANDLE, "netem",
                     "delay", f"{DELAY_MS}ms")
            self.mutate_net("tc", "filter", "add", "dev", self.interface,
                     "parent", HANDLE, "protocol", "ip", "pref", "52", "flower",
                     "skip_hw", "dst_ip", self.destination + "/32", "ip_proto", "tcp",
                     "dst_port", str(TARGET_PORT), "classid", HANDLE + "3")
        return self.action_state()

    def delay_scope(self, *, partial=False):
        queue = self.qdisc()
        root = ("prio", HANDLE, True, None)
        child = ("netem", DELAY_HANDLE, False, HANDLE + "3")
        if partial and queue == self.baseline_qdisc:
            return False
        if root not in queue or any(item not in {root, child} for item in queue):
            raise SafetyError("Unexpected queue inventory")
        filters = json.loads(self.net(
            self.upstream, "tc", "-j", "filter", "show", "dev", self.interface,
            "parent", HANDLE,
        ).stdout)
        rules = [item for item in filters if item.get("options")]
        for item in filters:
            if (item.get("kind") != "flower" or item.get("pref") != 52
                    or item.get("protocol") != "ip" or item.get("chain", 0) != 0):
                raise SafetyError("Unexpected filter inventory")
        if partial and not rules:
            return True
        if len(rules) != 1 or child not in queue:
            raise SafetyError("Expected one scoped delay filter")
        options = rules[0]["options"]
        keys = options.get("keys", {})
        if (options.get("classid") != HANDLE + "3"
                or keys.get("dst_ip") not in {self.destination, self.destination + "/32"}
                or keys.get("ip_proto") != "tcp" or keys.get("dst_port") != TARGET_PORT
                or keys.get("eth_type", "ipv4") != "ipv4"
                or set(keys) - {"dst_ip", "ip_proto", "dst_port", "eth_type"}
                or options.get("actions")):
            raise SafetyError("Delay filter scope cannot be verified")
        return True

    def action_state(self):
        active_rule = self.verify_rules()
        delayed = self.delay_scope() if self.action == "T" else False
        if self.action != "T" and self.qdisc() != self.baseline_qdisc:
            raise SafetyError("Queue differs from the expected intervention")
        return {"backend_running": self.backend_running(), "policy_active": active_rule,
                "delay_active": delayed}

    def backend_running(self):
        running = self.inspect(self.backend)["State"]["Running"]
        if type(running) is not bool:
            raise ValueError("Invalid backend running state")
        return running

    def cleanup(self):
        if self.backend_only and (self.rule is not None or self.action not in {None, "B"}):
            raise SafetyError("Unexpected fault state in B-only mode. Manual review required")
        if self.healthy_only and (self.rule is not None or self.action not in {None, "H"}):
            raise SafetyError("Unexpected fault state in H-only mode. Manual review required")
        if self.mutation_uncertain:
            raise SafetyError("Mutation outcome uncertain. Preserve project for manual recovery")
        if self.link_index() != self.interface_index:
            raise SafetyError("Pilot interface changed before cleanup")
        if self.rule is not None and self.verify_rules(allow_absent=True):
            self.mutate_net("iptables", "-D", "OUTPUT", *self.rule)
        self.rule = None
        self.verify_rules()
        if self.action == "T" and self.delay_scope(partial=True):
            self.mutate_net("tc", "qdisc", "del", "dev", self.interface,
                     "root", "handle", HANDLE)
        if self.qdisc() != self.baseline_qdisc:
            raise SafetyError("Queue cleanup not verified")
        self.verify_root_filters()
        if self.action == "B":
            backend = self.inspect(self.backend)
            if backend["Config"]["Labels"].get("com.docker.compose.service") != "backend":
                raise SafetyError("Backend identity changed before restart")
            self.mutate(self.docker, "start", self.backend, timeout=12)
        self.action = None

    def reset(self):
        if self.started:
            if self.mutation_uncertain:
                raise SafetyError("Mutation outcome uncertain. Refusing automatic teardown")
            current = set(self.compose("ps", "-a", "-q").splitlines())
            networks = self.project_networks()
            if current - {self.upstream, self.backend} or networks - {self.network_id}:
                raise SafetyError("Unverified project resources. Refusing automatic teardown")
            if self.network_id in networks:
                self.verify_bridge(allow_detached=True)
            self.mutate(self.compose, "down", "--timeout", "3", timeout=30)
            if self.compose("ps", "-a", "-q").strip() or self.project_networks():
                raise SafetyError("Pilot resources remain after reset")
            self.started = False
        self.upstream = self.backend = self.interface = self.baseline_qdisc = None
        self.scopes = {}
        self.network_id = self.interface_index = None
        self.action = self.rule = None

    def connect(self, port):
        # The marker and decoy use fixed ports on the same private backend IP.
        text = self.docker("exec", self.upstream, "python", "-c",
                           "import socket,sys; s=socket.socket(); s.settimeout(.4); "
                           "print(s.connect_ex((sys.argv[1], int(sys.argv[2])))); s.close()",
                           self.destination, str(port), timeout=1.5)
        return int(text.strip())

    def syn_sent_ports(self):
        text = self.docker("exec", self.upstream, "cat", "/proc/net/tcp", timeout=1)
        remote = ipaddress.IPv4Address(self.destination).packed[::-1].hex().upper()
        ports = set()
        for line in text.splitlines()[1:]:
            fields = line.split()
            if len(fields) > 3 and fields[2] == f"{remote}:{TARGET_PORT:04X}" and fields[3] == "02":
                ports.add(int(fields[1].split(":")[1], 16))
        return sorted(ports)

    def ingress_arguments(self):
        return (
            "--signal=INT", "--kill-after=1", "10", self.tools["tcpdump"],
            "-i", "any", "-Q", "in", "-nn", "-tt", "-l", "-c", "128",
            f"ip and src host {self.source} and dst host {self.destination} and tcp "
            f"and (dst port {TARGET_PORT} or dst port {DECOY_PORT} or dst port {MARKER_PORT}) "
            "and tcp[tcpflags] & (tcp-syn|tcp-ack) = tcp-syn",
        )

    def ingress(self):
        if not self.backend_running():
            return None
        result = self.net(self.backend, "timeout", *self.ingress_arguments(),
                          timeout=12, allowed=(0, 124))
        return {"stdout": result.stdout, "stderr": result.stderr,
                "covered": result.returncode == 124 and "listening on" in result.stderr
                and bool(re.search(r"(?m)^0 packets dropped by kernel\s*$", result.stderr))}

    def logs(self, since):
        result = local_command([self.tools["docker"], "--host", SOCKET, "logs",
                                "--since", since, self.upstream], timeout=0.85)
        return result.stdout + result.stderr
