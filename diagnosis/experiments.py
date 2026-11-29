"""Reproducible local Compose experiments; ground truth never enters diagnosis."""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener

from diagnosis.correlation import CorrelationWindow, correlate_evidence, load_logs
from diagnosis.dependencies import load_dependency_graph
from diagnosis.engine import diagnose
from diagnosis.evidence import load_evidence
from diagnosis.firewall import read_rules

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {
    "operational": {"expected_cause": "backend_unavailable", "expected_category": "operational"},
    "security": {"expected_cause": "network_policy_denial", "expected_category": "network_security"},
}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def command(args, *, check=True):
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=180)
    if check and result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {args!r}\n{result.stderr}")
    return result


def compose(*args):
    return command(["docker", "compose", "-f", str(ROOT / "compose.yaml"), *args])


def preflight(scenario):
    """Read-only prerequisites; require a local daemon and no interactive privilege prompt."""
    for executable in ("docker",):
        if shutil.which(executable) is None:
            raise RuntimeError(f"Missing executable: {executable}")
    endpoint = os.environ.get("DOCKER_HOST") or command([
        "docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
    ]).stdout.strip()
    if not endpoint.startswith("unix://"):
        raise RuntimeError("Only a local Unix-socket Docker daemon is supported")
    if command(["docker", "info", "--format", "{{.OSType}}" ]).stdout.strip() != "linux":
        raise RuntimeError("Linux Docker containers are required")
    compose("version")
    if scenario == "security":
        if sys.platform != "linux":
            raise RuntimeError("Security experiments require a native Linux host")
        for executable in ("nsenter", "iptables", "sudo", "readlink"):
            if shutil.which(executable) is None:
                raise RuntimeError(f"Missing executable: {executable}")
        command(["sudo", "-n", "true"])
    return {"docker_endpoint": endpoint, "scenario": scenario, "checked_at": utc_now()}


def http_request(url):
    """Preserve HTTP failures separately from connection failures, bypassing proxies."""
    start = utc_now()
    try:
        with build_opener(ProxyHandler({})).open(url, timeout=8) as response:
            status, body, error = response.status, response.read().decode("utf-8"), None
    except HTTPError as exc:
        status, body, error = exc.code, exc.read().decode("utf-8"), str(exc)
    except (URLError, OSError) as exc:
        status, body, error = 0, "", str(exc)
    return {"start": start, "end": utc_now(), "status": status, "body": body, "error": error}


def ready(timeout=45):
    deadline = time.monotonic() + timeout
    observations = []
    while True:
        observations = [http_request("http://127.0.0.1:18080/health"),
                        http_request("http://127.0.0.1:18081/health"),
                        http_request("http://127.0.0.1:18080/request")]
        try:
            identities_ok = (json.loads(observations[0]["body"]).get("service") == "upstream"
                             and json.loads(observations[1]["body"]).get("service") == "backend"
                             and json.loads(observations[2]["body"]).get("result") == "success"
                             and bool(json.loads(observations[2]["body"]).get("request_id")))
        except (ValueError, AttributeError):
            identities_ok = False
        if all(item["status"] == 200 for item in observations) and identities_ok:
            return observations
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Readiness/recovery deadline exceeded: {observations!r}")
        time.sleep(0.5)


def interval(start, end, service, dependency=None, request_id=None):
    result = {"observation_start": start, "observation_end": end,
              "collected_at": end, "service": service}
    if dependency is not None:
        result["dependency"] = dependency
    if request_id is not None:
        result["request_id"] = request_id
    return result


class Firewall:
    """Mutate only one exact rule in the verified upstream network namespace."""
    def __init__(self, upstream, backend, run_id):
        self.container = upstream["Id"]
        self.pid = upstream["State"]["Pid"]
        self.namespace = None
        networks = backend["NetworkSettings"]["Networks"]
        addresses = [v["IPAddress"] for key, v in networks.items()
                     if key in upstream["NetworkSettings"]["Networks"] and v["IPAddress"]]
        if len(addresses) != 1:
            raise RuntimeError("Expected one shared network and one backend IPv4 address")
        address = str(ipaddress.IPv4Address(addresses[0]))
        self.rule = ["-d", address, "-p", "tcp", "--dport", "8080",
                     "-m", "comment", "--comment", run_id, "-j", "DROP"]
        self.attempted = False
        self.validate()

    def validate(self):
        if type(self.pid) is not int or self.pid <= 1:
            raise RuntimeError("Invalid upstream PID")
        actual = json.loads(command(["docker", "inspect", self.container]).stdout)[0]
        if not actual["State"]["Running"] or actual["State"]["Pid"] != self.pid:
            raise RuntimeError("Upstream container/PID changed; refusing namespace operation")
        host = command(["sudo", "-n", "readlink", "/proc/1/ns/net"]).stdout.strip()
        current = command(["sudo", "-n", "readlink", f"/proc/{self.pid}/ns/net"]).stdout.strip()
        if not current or current == host or (self.namespace is not None and self.namespace != current):
            raise RuntimeError("Unsafe or changed network namespace")
        inside = command(["docker", "exec", self.container, "python", "-c",
                          "import os; print(os.readlink('/proc/self/ns/net'))"]).stdout.strip()
        if inside != current:
            raise RuntimeError("Docker namespace does not match the host PID namespace reference")
        self.namespace = current

    def invoke(self, *args, check=True):
        self.validate()
        return command(["sudo", "-n", "nsenter", "-t", str(self.pid), "-n",
                        "iptables", *args], check=check)

    def snapshot(self):
        return self.invoke("-L", "OUTPUT", "-n", "-v", "-x", "--line-numbers").stdout

    def inject(self):
        self.attempted = True  # Register before attempting mutation, including uncertain failures.
        self.invoke("-I", "OUTPUT", "1", *self.rule)
        self.invoke("-C", "OUTPUT", *self.rule)

    def cleanup(self):
        if not self.attempted:
            return
        self.snapshot()  # Establish read access; a failed -C alone is not proof of absence.
        result = self.invoke("-C", "OUTPUT", *self.rule, check=False)
        if result.returncode == 0:
            self.invoke("-D", "OUTPUT", *self.rule)
        elif result.returncode != 1:
            raise RuntimeError(f"Cannot check cleanup rule: {result.stderr}")
        snapshot = self.snapshot()
        result = self.invoke("-C", "OUTPUT", *self.rule, check=False)
        marker = self.rule[self.rule.index("--comment") + 1]
        if result.returncode != 1 or marker in snapshot:
            raise RuntimeError("Injected firewall rule removal was not verified")
        self.attempted = False


def diagnose_capture(evidence_dir, request_id, start, end):
    """Only observed artifacts and explicit bounds enter diagnosis; no manifest input."""
    graph = load_dependency_graph()
    records = load_evidence(evidence_dir) + load_logs(evidence_dir / "service-logs.txt")
    correlation = correlate_evidence(records, graph, service="upstream", request_id=request_id,
                                    window=CorrelationWindow(start, end), mode="strict")
    report = diagnose(evidence_dir.parent.name, correlation, graph, allow_legacy=False)
    payload = asdict(report)
    payload["correlation"] = asdict(correlation)
    payload["dependency_graph"] = graph.to_dict()
    ids = {item["evidence_id"] for item in payload["evidence"]}
    for candidate in payload["hypotheses"]:
        refs = candidate["supporting_evidence"] + candidate["contradicting_evidence"]
        refs += [ref for rule in candidate["rule_contributions"] for ref in rule["evidence_ids"]]
        if not set(refs) <= ids:
            raise RuntimeError("Unresolved diagnosis evidence reference")
    return payload


def evaluate(manifest, report):
    """Independent experiment oracle; invoked only after diagnosis completes."""
    leader = report["hypotheses"][0]
    statuses = Counter(item["status"] for item in report["correlation"]["associations"])
    category = ("network_security" if leader["cause"] == "network_policy_denial" else
                "operational" if leader["cause"].endswith("_unavailable") else "unknown")
    return {"expected_cause": manifest["expected_cause"],
            "expected_category": manifest["expected_category"],
            "observed_cause": leader["cause"], "observed_category": category, "outcome": report["outcome"],
            "matches_ground_truth": report["outcome"] == "ranked" and leader["cause"] == manifest["expected_cause"] and category == manifest["expected_category"],
            "association_counts": dict(sorted(statuses.items())),
            "legacy_limitations": [a["explanation"] for a in report["correlation"]["associations"] if a["status"] == "legacy"]}


def run_experiment(scenario, output=ROOT / "results", *, build=True):
    if scenario not in SCENARIOS:
        raise ValueError("Unknown scenario")
    preflight(scenario)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    # One workflow at a time for the fixed Compose project/ports.
    (ROOT / "results").mkdir(exist_ok=True)
    with (ROOT / "results" / ".experiment.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _run(scenario, output, build)


def _run(scenario, output, build):
    run_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{scenario}-{uuid.uuid4().hex[:12]}"
    root = output / run_id
    root.mkdir(exist_ok=False)
    evidence_dir = root / "evidence"
    evidence_dir.mkdir()
    manifest = {"schema_version": 1, "run_id": run_id, "scenario": scenario,
                "started_at": utc_now(), "affected_services": ["upstream", "backend"],
                "request_ids": {}, "status": "running", **SCENARIOS[scenario]}
    firewall = None
    backend_stop_attempted = False
    error = None
    metadata = {}
    write_json(root / "manifest.json", manifest)
    try:
        compose("up", "-d", *(["--build"] if build else []))
        baseline = ready()
        write_json(root / "baseline.json", baseline)
        manifest["request_ids"]["baseline"] = json.loads(baseline[2]["body"])["request_id"]
        backend_id = compose("ps", "-q", "backend").stdout.strip()
        upstream_id = compose("ps", "-q", "upstream").stdout.strip()
        if not backend_id or not upstream_id:
            raise RuntimeError("Compose service IDs are unavailable")
        inspected = json.loads(command(["docker", "inspect", backend_id, upstream_id]).stdout)
        manifest["container_ids"] = {"backend": backend_id, "upstream": upstream_id}
        manifest["window_start"] = utc_now()
        write_json(root / "manifest.json", manifest)
        if scenario == "operational":
            backend_stop_attempted = True
            compose("stop", "-t", "3", "backend")
        else:
            firewall = Firewall(inspected[1], inspected[0], run_id)
            existing = evidence_dir / "firewall-precheck.txt"
            existing.write_text(firewall.snapshot())
            if read_rules(existing) != {}:
                raise RuntimeError("Existing TCP/8080 DROP rules make counter attribution unsafe")
            manifest["firewall"] = {"container_id": firewall.container, "pid": firewall.pid,
                                    "namespace": firewall.namespace, "rule": firewall.rule}
            write_json(root / "manifest.json", manifest)
            firewall.inject()
        manifest["fault_applied_at"] = utc_now()
        # Capture stopped/running state before provoking the request.
        start = utc_now()
        observed = json.loads(command(["docker", "inspect", backend_id]).stdout)[0]
        end = utc_now()
        write_json(evidence_dir / "container-inspect.json", observed)
        state = "Up" if observed["State"]["Running"] else "Exited"
        (evidence_dir / "containers-during-fault.txt").write_text(f"NAME  SERVICE  STATUS\n{observed['Name']}  backend  {state}\n")
        metadata["backend_container_state"] = interval(start, end, "backend")
        if firewall:
            first_start = utc_now()
            (evidence_dir / "iptables-before-request.txt").write_text(firewall.snapshot())
        request = http_request("http://127.0.0.1:18080/request")
        write_json(evidence_dir / "upstream-request-capture.json", request)
        if request["status"] != 502:
            raise RuntimeError(f"Expected observable upstream failure, received {request['status']}")
        request_id = json.loads(request["body"])["request_id"]
        manifest["request_ids"]["fault"] = request_id
        (evidence_dir / "upstream-request.json").write_text(request["body"])
        (evidence_dir / "upstream-request-status.txt").write_text(f"{request['status']:03d}\n")
        for name in ("upstream_http_status", "request_id"):
            metadata[name] = interval(request["start"], request["end"], "upstream", "backend", request_id)
        if firewall:
            (evidence_dir / "iptables-after-request.txt").write_text(firewall.snapshot())
            metadata["firewall_drop_delta"] = interval(first_start, utc_now(), "upstream", "backend")
        health = http_request("http://127.0.0.1:18081/health")
        write_json(evidence_dir / "backend-health-capture.json", health)
        (evidence_dir / "backend-health-status.txt").write_text(f"{health['status']:03d}\n")
        metadata["backend_probe_http_status"] = interval(health["start"], health["end"], "backend")
        if health["body"]:
            (evidence_dir / "backend-health.json").write_text(health["body"])
            metadata["backend_healthy"] = interval(health["start"], health["end"], "backend")
        write_json(evidence_dir / "upstream-health-capture.json", http_request("http://127.0.0.1:18080/health"))
        manifest["fault_observed"] = {"upstream_status": request["status"], "backend_status": health["status"], "backend_running": observed["State"]["Running"]}
        if scenario == "operational" and (observed["State"]["Running"] or health["status"] != 0):
            raise RuntimeError("Backend unavailability was not independently observed")
        if scenario == "security" and (not observed["State"]["Running"] or health["status"] != 200):
            raise RuntimeError("Security fault requires an otherwise healthy backend")
        write_json(evidence_dir / "evidence-metadata.json", metadata)
        logs = compose("logs", "--no-color", "--no-log-prefix", "--since", manifest["window_start"], "upstream", "backend")
        (evidence_dir / "service-logs.txt").write_text(logs.stdout + logs.stderr)
        manifest["window_end"] = utc_now()
        report = diagnose_capture(evidence_dir, request_id, manifest["window_start"], manifest["window_end"])
        write_json(root / "diagnosis.json", report)
        evaluation = evaluate(manifest, report)
        write_json(root / "evaluation.json", evaluation)
        if not evaluation["matches_ground_truth"] or evaluation["association_counts"].get("legacy", 0):
            raise RuntimeError("Strict diagnosis did not match independent experiment ground truth")
        manifest["status"] = "passed"
    except BaseException as exc:
        error = exc
        manifest["status"] = "failed"
        manifest["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        failures = []
        try:
            if firewall is not None:
                firewall.cleanup()
                manifest["firewall_rule_removed"] = True
        except BaseException as exc:
            failures.append(f"Firewall cleanup failed: {exc}")
        try:
            if backend_stop_attempted:
                compose("start", "backend")
            recovery = ready()
            write_json(root / "recovery.json", recovery)
            manifest["request_ids"]["recovery"] = json.loads(recovery[2]["body"])["request_id"]
            manifest["recovery_verified"] = not failures
        except BaseException as exc:
            failures.append(f"Recovery verification failed: {exc}")
            manifest["recovery_verified"] = False
        manifest["finished_at"] = utc_now()
        if failures:
            manifest["status"] = "failed"
            manifest["cleanup_errors"] = failures
        write_json(root / "manifest.json", manifest)
    if error or manifest.get("cleanup_errors"):
        raise RuntimeError(f"Experiment failed; inspect {root}: {manifest.get('error', '')} {manifest.get('cleanup_errors', '')}") from error
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=SCENARIOS)
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    parser.add_argument("--no-build", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Read-only prerequisite checks")
    mode.add_argument("--dry-run", action="store_true", help="Print workflow; no commands or writes")
    args = parser.parse_args()
    if args.dry_run:
        print(json.dumps({"scenario": args.scenario, "steps": ["preflight", "baseline readiness", "fault", "strict capture and diagnosis", "restore exact fault", "verify recovery"],
                          "output": str(args.output), "ground_truth": "manifest.json outside evidence/"}, indent=2))
        return
    def interrupted(signum, frame):
        raise KeyboardInterrupt(f"Received signal {signum}")
    signal.signal(signal.SIGTERM, interrupted)
    try:
        result = preflight(args.scenario) if args.check else str(run_experiment(args.scenario, args.output, build=not args.no_build))
        print(json.dumps(result, indent=2))
    except (Exception, KeyboardInterrupt) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
