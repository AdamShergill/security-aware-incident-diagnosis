"""Collect one opt-in R3B block. Dry-run is the default."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import re
import signal
import sys
import time
import uuid

from diagnosis import benchmark_contracts as contract
from diagnosis import benchmark_replay
from diagnosis.experiments import ROOT, write_json
from diagnosis.models import normalize_timestamp
from diagnosis.pilot_runtime import (
    COMPOSE_FILES, DECOY_PORT, MARKER_PORT, PILOT_HOST_PORTS, TARGET_PORT,
    Runtime, SafetyError, body_is,
)

VERSION = "r3b.block.v1"
CONDITIONS = ("B", "P", "T", "H", "I")
CAUSES = dict(zip(CONDITIONS, ("backend_unavailable", "network_policy_denial",
                              "non_policy_path_failure", "no_fault", "no_fault")))
# The slot budget is identical for each episode. Two counters share the same snapshots.
SLOTS = (
    ("t1", "request_status", "target", None),
    ("t2", "dependency_result", "target", None),
    ("t3", "backend_state", "service", None),
    ("t4", "backend_state", "service", None),
    ("t5", "backend_probe_status", "service", None),
    ("t6", "backend_probe_status", "service", None),
    ("t7", "policy_drop_delta", "shared", TARGET_PORT),
    ("t8", "policy_drop_delta", "other", DECOY_PORT),
)
OFFSETS = {
    "ingress": -3.1, "marker": -1.6, "policy_before": -1.0,
    "state_before": -0.5, "health_before": -0.5,
    "request": 0.0, "decoy": 0.5, "sockets_1": 0.55, "sockets_2": 1.25,
    "oracle_health": 2.8, "state_after": 4.5, "health_after": 4.5,
    "logs": 4.9, "policy_after": 5.0,
}
SLOT_TOLERANCE_US = 250_000
CLOCK_TOLERANCE_US = 50_000


def document(version, records):
    return {"schema_version": version, "protocol": contract.PROTOCOL, "records": records}


def plan(seed, *, healthy_only=False, backend_only=False):
    if type(healthy_only) is not bool or type(backend_only) is not bool or (healthy_only and backend_only):
        raise ValueError("Feasibility modes must be Boolean and mutually exclusive")
    order = random.Random(seed).sample(CONDITIONS, len(CONDITIONS))
    return {"schema_version": VERSION, "protocol": contract.PROTOCOL,
            "randomizer": "python.Random.sample.v1", "python_version": sys.version.split()[0],
            "seed": seed, "order": order,
            "mode": "healthy_only" if healthy_only else "backend_only" if backend_only else "matched_block",
            "execution_order": ["H"] if healthy_only else ["B"] if backend_only else order,
            "offset_seconds": OFFSETS, "slot_tolerance_us": SLOT_TOLERANCE_US,
            "clock_tolerance_us": CLOCK_TOLERANCE_US,
            "host_ports": dict(PILOT_HOST_PORTS), "compose_files": list(COMPOSE_FILES),
            "window_us": [contract.WINDOW_START_US, contract.WINDOW_END_US],
            "slots": SLOTS}


def utc_from_ns(wall_ns):
    return datetime.fromtimestamp(wall_ns / 1_000_000_000, timezone.utc).isoformat()


def capture(runtime):
    """Dispatch the same probes and observations under each applied condition."""
    clock_mono = time.monotonic_ns()
    clock_wall = time.time_ns()
    target = clock_mono + 4_000_000_000
    target_wall = clock_wall + (target - clock_mono)
    since = utc_from_ns(target_wall - 2_000_000_000)
    operations = {
        "ingress": runtime.ingress, "marker": lambda: runtime.connect(MARKER_PORT),
        "policy_before": runtime.counters, "policy_after": runtime.counters,
        "state_before": runtime.backend_running, "state_after": runtime.backend_running,
        "health_before": runtime.backend_probe, "health_after": runtime.backend_probe,
        "request": runtime.request, "decoy": lambda: runtime.connect(DECOY_PORT),
        "sockets_1": runtime.syn_sent_ports, "sockets_2": runtime.syn_sent_ports,
        "oracle_health": runtime.backend_probe, "logs": lambda: runtime.logs(since),
    }

    def sample(name, operation):
        scheduled = target + int(OFFSETS[name] * 1_000_000_000)
        time.sleep(max(0, (scheduled - time.monotonic_ns()) / 1_000_000_000))
        start = (time.monotonic_ns() - target) // 1000
        value = None
        status = "observed"
        detail = None
        try:
            value = operation()
            if value is None:
                status = "missing"
        except SafetyError as exc:
            status, detail = "unsafe", str(exc)
        except ValueError as exc:
            status, detail = "invalid", str(exc)
        except Exception as exc:
            status, detail = "missing", str(exc)
        end = (time.monotonic_ns() - target) // 1000
        if status == "observed" and abs(start - int(OFFSETS[name] * 1_000_000)) > SLOT_TOLERANCE_US:
            status, detail = "invalid", "Scheduled observation started outside tolerance"
        return {"status": status, "start_us": start, "end_us": end,
                "value": value, "detail": detail}

    with ThreadPoolExecutor(max_workers=len(operations)) as executor:
        futures = {name: executor.submit(sample, name, operation)
                   for name, operation in operations.items()}
        samples = {name: future.result() for name, future in futures.items()}
    elapsed_mono = time.monotonic_ns() - clock_mono
    elapsed_wall = time.time_ns() - clock_wall
    clock_ok = abs(elapsed_wall - elapsed_mono) <= CLOCK_TOLERANCE_US * 1000
    return {"samples": samples, "dispatch_wall_ns": target_wall,
            "clock_ok": clock_ok, "unsafe": any(row["status"] == "unsafe" for row in samples.values())}


def measured(sample):
    return sample["value"] if sample["status"] == "observed" else None


def app_event(request, logs, dispatch_wall_ns):
    if request is None or logs is None:
        return None
    if len(logs.encode("utf-8")) > 65_536:
        raise ValueError("Application logs exceeded byte budget")
    body = json.loads(request.get("body", "{}"))
    token = body.get("request_id") if isinstance(body, dict) else None
    if not isinstance(token, str) or not token:
        return None
    matches = []
    for line in logs.splitlines():
        if not line.startswith("{"):
            continue
        event = json.loads(line)
        if not isinstance(event, dict) or event.get("request_id") != token:
            continue
        name = event.get("event")
        if (event.get("service") == "upstream" and event.get("dependency") == "backend"
                and name in ("dependency_request_succeeded", "dependency_request_failed")):
            stamp = datetime.fromisoformat(normalize_timestamp(event["timestamp"]))
            relative = round(stamp.timestamp() * 1_000_000) - dispatch_wall_ns // 1000
            matches.append((name == "dependency_request_succeeded", relative))
    if len(matches) > 1:
        raise ValueError("Duplicate target dependency result")
    return matches[0] if matches else None


def telemetry(captured):
    samples = captured["samples"]
    result = []

    def add(slot, sample, value, start=None, end=None):
        _, kind, scope, port = SLOTS[slot - 1]
        status = sample["status"]
        if status == "unsafe":
            status = "invalid"
        if status == "observed" and value is None:
            status = "missing"
        if status == "observed" and not captured["clock_ok"]:
            status = "invalid"
        if status == "observed" and kind == "policy_drop_delta" and value == 0:
            status = "zero"
        row = {"slot": f"t{slot}", "kind": kind, "scope": scope, "port": port,
               "status": status, "value": value,
               "start_us": sample["start_us"] if start is None else start,
               "end_us": sample["end_us"] if end is None else end,
               "collected_us": sample["end_us"]}
        if status not in {"observed", "zero"}:
            row.update(value=None, start_us=None, end_us=None, collected_us=None)
        try:
            contract.parse_telemetry(row)
        except ValueError:
            row.update(status="invalid", value=None, start_us=None, end_us=None, collected_us=None)
        result.append(row)

    request = measured(samples["request"])
    add(1, samples["request"], request["status"] if request else None)
    logs = samples["logs"]
    try:
        event = app_event(request, measured(logs), captured["dispatch_wall_ns"])
    except (ValueError, KeyError, TypeError, OverflowError):
        logs, event = {**logs, "status": "invalid"}, None
    add(2, logs, event[0] if event else None,
        start=event[1] if event else None, end=event[1] if event else None)
    for slot, name in ((3, "state_before"), (4, "state_after")):
        row = samples[name]
        value = measured(row)
        add(slot, row, ("running" if value else "exited") if type(value) is bool else None)
    for slot, name in ((5, "health_before"), (6, "health_after")):
        row = samples[name]
        value = measured(row)
        add(slot, row, value["status"] if value else None)
    first, last = samples["policy_before"], samples["policy_after"]
    before, after = measured(first), measured(last)
    workload = [samples[name] for name in ("request", "decoy")]
    brackets_workload = (first["end_us"] <= min(item["start_us"] for item in workload)
                         and last["start_us"] >= max(item["end_us"] for item in workload))
    for slot, port in ((7, TARGET_PORT), (8, DECOY_PORT)):
        row = last
        value = None
        if (first["status"] in {"invalid", "unsafe"} or last["status"] in {"invalid", "unsafe"}
                or not brackets_workload):
            row = {**last, "status": "invalid"}
        elif before is not None and after is not None:
            value = after[port] - before[port]
        add(slot, row, value, start=first["start_us"])
    return result


def adjudicate(condition, captured, before, after):
    """Use intervention readback and independent path witnesses, with no ranker input."""
    samples = captured["samples"]
    request = measured(samples["request"])
    primary = request["status"] if request else None
    impact = {502: "http_502", 200: "healthy"}.get(primary, "off_signature")
    if primary is None:
        impact = "unobserved"
    activity = {"P": "target", "I": "unrelated"}.get(condition, "none") if before else "unknown"

    def verdict(validity, reason):
        return {"validity": validity, "impact": impact,
                "cause": CAUSES[condition] if validity == "valid" else None,
                "policy_activity": activity, "reason": reason}

    if not before or not after or not captured["clock_ok"] or captured["unsafe"]:
        return verdict("unverified", "Action readback or clock/scope validation unavailable")
    expected_action = {"backend_running": condition != "B",
                       "policy_active": condition in {"P", "I"}, "delay_active": condition == "T"}
    if before != expected_action or after != expected_action:
        return verdict("invalid", "Observed intervention differs from plan")
    direct = measured(samples["oracle_health"])
    request_sample = samples["request"]
    if (request is None or direct is None or request_sample["start_us"] < 0
            or request_sample["end_us"] > contract.WINDOW_END_US):
        return verdict("unverified", "Target or independent health probe missing or outside window")
    if primary != (200 if condition in {"H", "I"} else 502):
        return verdict("invalid", "Observed primary status differs from the planned signature")
    if condition == "B":
        return verdict("valid" if direct["status"] == 0 else "invalid",
                       "Backend stop and direct probe checked independently")
    if direct["status"] != 200 or not body_is(direct, service="backend", status="healthy"):
        return verdict("invalid", "Independent backend health check failed")
    ingress_sample = samples["ingress"]
    ingress = measured(ingress_sample)
    if (ingress is None or not ingress["covered"]
            or ingress_sample["end_us"] < contract.WINDOW_END_US + CLOCK_TOLERANCE_US):
        return verdict("unverified", "Independent ingress observation incomplete")
    # Read only parsed SYN metadata from tcpdump, not packet payloads.
    packets = []
    for line in ingress["stdout"].splitlines():
        if not line.strip():
            continue
        match = re.search(r"^(\d+\.\d+) .*?\bIP \d+\.\d+\.\d+\.\d+\.(\d+) > "
                          r"\d+\.\d+\.\d+\.\d+\.(\d+):.*Flags \[S\]", line)
        if not match:
            return verdict("unverified", "Unparseable ingress observation")
        stamp, source_port, dest_port = match.groups()
        relative = float(stamp) - captured["dispatch_wall_ns"] / 1e9
        packets.append((relative, int(source_port), int(dest_port)))
    if not any(-2 <= t < 0 and port == MARKER_PORT for t, _, port in packets):
        return verdict("unverified", "No pre-dispatch ingress coverage marker")
    uncertainty = CLOCK_TOLERANCE_US / 1e6
    request_start = request_sample["start_us"] / 1e6
    request_end = request_sample["end_us"] / 1e6
    target = [(t, source_port) for t, source_port, port in packets
              if request_start - uncertainty <= t <= 6 + uncertainty and port == TARGET_PORT]
    if condition in {"P", "T"}:
        socket_samples = [measured(samples[name]) for name in ("sockets_1", "sockets_2")]
        ports = {port for sample in socket_samples if sample is not None for port in sample}
        if len(ports) != 1:
            return verdict("unverified", "Unique in-flight target socket was not observed")
        if any(source_port not in ports for _, source_port in target):
            return verdict("unverified", "Unplanned application traffic reached the backend")
        if condition == "P":
            if target:
                return verdict("invalid", "Target SYN reached backend during planned denial")
            return verdict("valid", "Scoped policy readback, in-flight socket and covered absent ingress")
        if not target:
            return verdict("unverified", "No delayed ingress tied to the target socket")
        first_syn = min(t for t, _ in target)
        if first_syn < request_end - uncertainty:
            return verdict("invalid", "Target SYN reached backend before the failed response completed")
        if first_syn <= request_end + uncertainty:
            return verdict("unverified", "Ingress and response order overlap clock uncertainty")
        return verdict("valid", "Policy unchanged and target SYN observed after the failed response")
    if (not body_is(request, result="success") or len({port for _, port in target}) != 1
            or not any(t <= request_end + uncertainty for t, _ in target)):
        return verdict("unverified", "Healthy target path was not independently established")
    if condition == "I":
        first = measured(samples["policy_before"])
        last = measured(samples["policy_after"])
        decoy = samples["decoy"]
        if (first is None or last is None or measured(decoy) is None
                or samples["policy_before"]["end_us"] > decoy["start_us"]
                or samples["policy_after"]["start_us"] < decoy["end_us"]):
            return verdict("unverified", "Decoy attempt or activity observation unavailable")
        if measured(samples["decoy"]) == 0 or any(
            0 <= t <= 6 and port == DECOY_PORT for t, _, port in packets
        ):
            return verdict("invalid", "Decoy traffic reached the backend despite the rule")
        if last[DECOY_PORT] <= first[DECOY_PORT]:
            return verdict("invalid", "Off-target rule recorded no activity")
    return verdict("valid", "Target path remained healthy with the planned control action")


def run_block(root, project, seed, runtime=None, collector=capture, *, healthy_only=False, backend_only=False):
    """Write durable checkpoints before mutation and retain every scheduled slot."""
    schedule = plan(seed, healthy_only=healthy_only, backend_only=backend_only)
    runtime = runtime if runtime is not None else Runtime(project, healthy_only=healthy_only, backend_only=backend_only)
    if healthy_only:
        runtime.restrict_to_healthy()
    if backend_only:
        runtime.restrict_to_backend()
    root.mkdir(mode=0o700, exist_ok=False)
    schedule["project"] = project
    sources = (
        "compose.yaml", "compose.pilot.yaml", "services/Dockerfile", "services/upstream/app.py", "services/backend/app.py",
        "diagnosis/benchmark_pilot.py", "diagnosis/pilot_runtime.py", "diagnosis/benchmark_contracts.py",
        "diagnosis/benchmark_replay.py", "diagnosis/paired_evaluation.py", "diagnosis/engine.py",
    )
    schedule["source_sha256"] = {
        name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in sources
    }
    schedule["plan_sha256"] = hashlib.sha256(json.dumps(schedule, sort_keys=True).encode()).hexdigest()
    write_json(root / "schedule.private.json", schedule)
    episodes, oracles, attempts = [], [], []
    block_id = "b" + str(uuid.uuid4().int)
    for position, condition in enumerate(schedule["order"], 1):
        case = f"e{uuid.uuid4().int}"
        episodes.append({"episode_id": case, "block_id": block_id, "position": position,
                         "execution": "not_attempted", "telemetry": []})
        oracles.append({"episode_id": case, "condition": condition, "validity": "unverified",
                        "impact": "unobserved", "cause": None, "policy_activity": "unknown",
                        "cleanup": "not_applicable", "recovery": "not_applicable"})
        attempts.append({"episode_id": case,
                         "phase": "scheduled" if condition in schedule["execution_order"] else "not_selected",
                         "errors": []})

    def checkpoint():
        write_json(root / "episodes.json", document(contract.EPISODES_VERSION, episodes))
        write_json(root / "oracle.private.json", document(contract.ORACLE_VERSION, oracles))
        write_json(root / "attempts.private.json", {"schema_version": VERSION, "records": attempts})

    def finalize():
        predictions = benchmark_replay.replay(contract.parse_episodes(
            document(contract.EPISODES_VERSION, episodes)))
        write_json(root / "predictions.json", predictions)
        labels = contract.parse_oracles(contract.read_json(root / "oracle.private.json"))
        write_json(root / "evaluation.private.json", benchmark_replay.join_ledger(predictions, labels))

    checkpoint()
    try:
        write_json(root / "preflight.private.json", runtime.preflight())
    except (Exception, KeyboardInterrupt) as exc:
        selected = next(index for index, row in enumerate(oracles)
                        if row["condition"] in schedule["execution_order"])
        episodes[selected]["execution"] = "preflight_failed"
        attempts[selected].update(phase="preflight_failed", errors=[str(exc)])
        checkpoint()
        finalize()
        return False

    build_pending = True
    for episode, oracle, attempt in zip(episodes, oracles, attempts):
        condition = oracle["condition"]
        if condition not in schedule["execution_order"]:
            continue
        episode_dir = root / episode["episode_id"]
        episode_dir.mkdir(mode=0o700)
        intent = None
        captured = None
        stop = False
        prepared = False
        try:
            attempt["phase"] = "preparing"
            checkpoint()
            write_json(episode_dir / "baseline.private.json", runtime.prepare(build=build_pending))
            build_pending = False
            prepared = True
            marker = "r3b-" + uuid.uuid4().hex
            intent = runtime.intent(condition, marker)
            write_json(episode_dir / "intent.private.json", intent)
            episode["execution"] = "interrupted"
            oracle.update(cleanup="unknown", recovery="unknown")
            attempt["phase"] = "intervention_pending"
            checkpoint()
            before = runtime.apply(intent)
            write_json(episode_dir / "action.private.json", before)
            attempt["phase"] = "collecting"
            checkpoint()
            captured = collector(runtime)
            stop = captured["unsafe"]
            if stop:
                attempt["errors"].append("A capture operation detected unsafe scope")
            write_json(episode_dir / "capture.private.json", captured)
            episode["telemetry"] = telemetry(captured)
            episode["execution"] = "completed"
            checkpoint()
            after = runtime.action_state()
            write_json(episode_dir / "post_action.private.json", after)
            adjudication = adjudicate(condition, captured, before, after)
            attempt["validity_reason"] = adjudication.pop("reason")
            oracle.update(adjudication)
            if (healthy_only or backend_only) and oracle["validity"] != "valid":
                stop = True
                attempt["errors"].append("Selected feasibility condition was not independently validated")
        except (Exception, KeyboardInterrupt) as exc:
            attempt["errors"].append(str(exc) or type(exc).__name__)
            if not prepared:
                episode["execution"] = "preflight_failed"
            elif isinstance(exc, KeyboardInterrupt):
                episode["execution"] = "interrupted"
            else:
                episode["execution"] = "capture_failed"
            stop = stop or healthy_only or backend_only or not prepared or isinstance(exc, (SafetyError, KeyboardInterrupt))
        finally:
            if intent is not None:
                try:
                    runtime.cleanup()
                    oracle["cleanup"] = "passed"
                except (Exception, KeyboardInterrupt) as exc:
                    oracle["cleanup"] = "failed"
                    attempt["errors"].append(f"Cleanup: {exc}")
                    stop = True
                if oracle["cleanup"] == "passed":
                    try:
                        write_json(episode_dir / "recovery.private.json", runtime.ready())
                        oracle["recovery"] = "passed"
                    except (Exception, KeyboardInterrupt) as exc:
                        oracle["recovery"] = "failed"
                        attempt["errors"].append(f"Recovery: {exc}")
                        stop = True
            # Preserve a failed-cleanup namespace for explicitly reviewed recovery.
            if oracle["cleanup"] != "failed":
                try:
                    runtime.reset()
                    attempt["reset"] = "passed"
                except (Exception, KeyboardInterrupt) as exc:
                    attempt["reset"] = "failed"
                    attempt["errors"].append(f"Reset: {exc}")
                    stop = True
            if episode["execution"] in contract.ATTEMPTED and not episode["telemetry"]:
                episode["telemetry"] = missing_slots()
            attempt["phase"] = "finished"
            checkpoint()
        if stop:
            break
    # Replay the complete attempt ledger before opening oracle data for scoring.
    finalize()
    return not stop


def missing_slots():
    return [{"slot": slot, "kind": kind, "scope": scope, "port": port,
             "status": "missing", "value": None, "start_us": None, "end_us": None,
             "collected_us": None} for slot, kind, scope, port in SLOTS]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--run", action="store_true", help="Explicitly run one local pilot block")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--backend-only", action="store_true",
                           help="Execute only backend failure B; retain other conditions as not attempted")
    selection.add_argument("--healthy-only", action="store_true",
                        help="Execute only healthy sham H; retain other four slots as not attempted")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "r3b")
    args = parser.parse_args()
    if not args.preflight and not args.run:
        print(json.dumps(plan(args.seed, healthy_only=args.healthy_only, backend_only=args.backend_only), indent=2))
        return
    project = "r3b-" + uuid.uuid4().hex[:16]
    if args.preflight:
        try:
            print(json.dumps(Runtime(project, healthy_only=args.healthy_only, backend_only=args.backend_only).preflight(), indent=2))
        except (Exception, KeyboardInterrupt) as exc:
            parser.exit(1, f"{exc}\n")
        return

    def interrupted(signum, frame):
        raise KeyboardInterrupt(f"Received signal {signum}")

    signal.signal(signal.SIGTERM, interrupted)
    args.output.mkdir(parents=True, exist_ok=True)
    root = args.output / project
    print(f"Pilot artifacts: {root}", flush=True)
    if not run_block(root, project, args.seed, healthy_only=args.healthy_only, backend_only=args.backend_only):
        parser.exit(1, "Pilot stopped. Review the private attempt and recovery records.\n")


if __name__ == "__main__":
    main()
