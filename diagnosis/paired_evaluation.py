"""Offline, request-conditioned paired evaluation of the two milestone captures."""
import argparse
from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime, timedelta
import json
from pathlib import Path
from time import perf_counter_ns

from diagnosis.classification import classify
from diagnosis.correlation import CorrelationWindow, correlate_evidence, load_logs
from diagnosis.dependencies import DependencyGraph
from diagnosis.engine import THRESHOLD, diagnose
from diagnosis.evidence import load_evidence
from diagnosis.firewall import firewall_drop_delta
from diagnosis.models import Evidence, normalize_timestamp

ROOT = Path(__file__).resolve().parents[1]
RUNS = (
    "20261110T075622-operational-35ca6706def5",
    "20261110T080930-security-44351cfe034d",
)
# Public benchmark scope, shared by every arm and independent of the case label.
GRAPH = DependencyGraph(("upstream", "backend"), (("upstream", "backend"),))
CATEGORIES = {
    "backend_unavailable": "operational",
    "upstream_unavailable": "operational",
    "network_policy_denial": "network_security",
}
ARMS = (
    ("operational_only", False, False),
    ("operational_dependencies", True, False),
    ("operational_dependencies_security", True, True),
)
SECURITY_SOURCE = "firewall_counter_delta"
# The first five fields are fixed schema identifiers, not arbitrary captured text.
SCHEMA = {
    ("upstream_http_status", "application", "http_status", "upstream", "backend"),
    ("backend_healthy", "service_health", "health_response", "backend", None),
    ("backend_probe_http_status", "service_health", "http_status", "backend", None),
    ("backend_container_state", "container", "container_snapshot", "backend", None),
    ("firewall_drop_delta", "network", SECURITY_SOURCE, "upstream", "backend"),
    ("dependency_request_failed", "application_log", "application_log", "upstream", "backend"),
    ("dependency_request_succeeded", "application_log", "application_log", "upstream", "backend"),
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def instant(value):
    return datetime.fromisoformat(normalize_timestamp(value))


def bounded_request(records):
    requests = [item for item in records if item.signal == "request_id"
                and item.source_type == "http_response"
                and item.service == "upstream" and item.dependency == "backend"
                and item.state not in {"missing", "invalid"}
                and item.request_id and item.value == item.request_id
                and item.observation_start and item.observation_end]
    if len(requests) != 1:
        return None, None
    item = requests[0]
    pad = timedelta(seconds=5)
    try:
        window = CorrelationWindow(
            (instant(item.observation_start) - pad).isoformat(),
            (instant(item.observation_end) + pad).isoformat(),
        )
    except OverflowError:
        return None, None
    return item.request_id, window


def scalar(item):
    """Return only allowlisted typed measurements. Drop entire log payloads."""
    value = item.value
    if item.source_type == "application_log":
        return True if isinstance(value, dict) else None
    if item.source_type == "container_snapshot":
        return value if value in ("running", "exited") else None
    if item.source_type == "health_response":
        return value if type(value) is bool else None
    if item.source_type == SECURITY_SOURCE:
        return value if type(value) is int and value >= 0 else None
    if item.category == "service_health":
        return value if isinstance(value, str) and (
            value == "000" or (len(value) == 3 and value.isascii() and
                               value.isdigit() and 100 <= int(value) <= 599)
        ) else None
    return value if type(value) is int and (value == 0 or 100 <= value <= 599) else None


def project(records):
    """Project the capture once, before exposing any records to a ranker."""
    target, window = bounded_request(records)
    if window is None:
        return (), None, {"missing_or_invalid_request_anchor": len(records)}
    excluded = Counter()
    accepted = []
    origin = instant("2000-01-01T00:00:00+00:00")
    lower, upper = instant(window.start), instant(window.end)
    for item in records:
        fields = (item.signal, item.category, item.source_type, item.service, item.dependency)
        if item.state in {"invalid", "missing"}:
            excluded[item.state] += 1
            continue
        if fields not in SCHEMA:
            excluded["outside_feature_schema"] += 1
            continue
        value = scalar(item)
        if value is None or classify(item) is None:
            excluded["unusable_measurement"] += 1
            continue
        if item.request_id not in (None, target):
            excluded["different_request"] += 1
            continue
        request_specific = item.category in {"application", "application_log"}
        if request_specific and item.request_id != target:
            excluded["missing_request_match"] += 1
            continue
        times = (item.timestamp, item.observation_start, item.observation_end)
        if not any(times) or (item.source_type == SECURITY_SOURCE and not item.observation_start):
            excluded["missing_event_time_or_interval"] += 1
            continue
        if any(not lower <= instant(t) <= upper for t in times if t):
            excluded["outside_window"] += 1
            continue
        # Relative time preserves ordering and intervals without a case-specific wall clock.
        timestamp, start, end = (
            (origin + (instant(t) - lower)).isoformat() if t else None for t in times
        )
        accepted.append(Evidence(
            "pending", item.category, item.signal, value, "projected",
            request_id="target" if item.request_id else None,
            timestamp=timestamp, service=item.service, dependency=item.dependency,
            source_type=item.source_type, state=item.state,
            observation_start=start, observation_end=end,
        ))
    # Separate ID counters prevent masked observations from changing operational IDs.
    counts = Counter()
    projected = []
    for item in sorted(accepted, key=lambda row: (
        row.timestamp or row.observation_start, row.signal, row.service,
        row.observation_end or "", row.timestamp or "", row.observation_start or "",
        row.state, repr(row.value), row.request_id or "",
    )):
        prefix = "P" if item.source_type == SECURITY_SOURCE else "O"
        counts[prefix] += 1
        projected.append(replace(item, evidence_id=f"{prefix}{counts[prefix]:03d}"))
    relative = CorrelationWindow("2000-01-01T00:00:00+00:00",
                                 (origin + (upper - lower)).isoformat()) if accepted else None
    return tuple(projected), relative, dict(sorted(excluded.items()))


def predict(records, window, *, dependencies, security):
    """The ranker receives only projected records and the fixed public scope."""
    rows = [item for item in records if security or item.source_type != SECURITY_SOURCE]
    if window is None:
        return {"outcome": "insufficient_evidence", "candidates": [
            {"cause": cause, "score": 0, "rule_contributions": []}
            for cause in sorted(CATEGORIES)
        ], "evidence": [], "decision": None, "supported_ranks": []}
    correlation = correlate_evidence(rows, GRAPH, service="upstream", window=window,
                                    request_id="target", mode="strict")
    report = diagnose("offline", correlation, GRAPH, allow_legacy=False,
                      use_dependency_ranking=dependencies)
    candidates = [asdict(item) for item in report.hypotheses if item.cause in CATEGORIES]
    if sorted(item["cause"] for item in candidates) != sorted(CATEGORIES):
        raise RuntimeError("Candidate universe changed")
    supported = [item["cause"] for item in candidates if item["score"] >= THRESHOLD]
    ids = {item.evidence_id for item in report.evidence}
    if ids != {item.evidence_id for item in rows}:
        raise RuntimeError("Ranker eligibility differs from common projection")
    for item in candidates:
        refs = item["supporting_evidence"] + item["contradicting_evidence"]
        refs += [ref for rule in item["rule_contributions"] for ref in rule["evidence_ids"]]
        if not set(refs) <= ids:
            raise RuntimeError("Unresolved prediction evidence reference")
    return {"outcome": report.outcome, "candidates": candidates,
            "evidence": [asdict(item) for item in report.evidence],
            "decision": supported[0] if report.outcome == "ranked" and supported else None,
            "supported_ranks": supported}


def healthy_capture(path):
    try:
        rows = read_json(path)
        if not isinstance(rows, list) or len(rows) != 3:
            return None
        if any(type(item["status"]) is not int for item in rows):
            return None
        return all(item["status"] == 200 for item in rows)
    except (OSError, ValueError, TypeError, KeyError):
        return None


def assess_capture(root):
    """Read oracle and recovery records only after all arms finish predicting."""
    assessment = {"validity": "unverified", "validity_reason": "Missing or malformed oracle evidence",
                  "expected_cause": None, "expected_category": None,
                  "recovery": {"probe_success": healthy_capture(root / "recovery.json"),
                               "reported_verified": None, "firewall_rule_removed": None,
                               "cleanup_errors": None}}
    try:
        manifest = read_json(root / "manifest.json")
        if not isinstance(manifest, dict):
            return assessment
        cause = manifest.get("expected_cause")
        category = manifest.get("expected_category")
        if isinstance(cause, str) and cause in CATEGORIES and CATEGORIES[cause] == category:
            assessment.update(expected_cause=cause, expected_category=category)
        for key, source in (("reported_verified", "recovery_verified"),
                            ("firewall_rule_removed", "firewall_rule_removed"),
                            ("cleanup_errors", "cleanup_errors")):
            value = manifest.get(source)
            if type(value) is bool or (key == "cleanup_errors" and isinstance(value, list)):
                assessment["recovery"][key] = value
        if healthy_capture(root / "baseline.json") is not True:
            return assessment
        evidence = root / "evidence"
        request = read_json(evidence / "upstream-request-capture.json")
        health = read_json(evidence / "backend-health-capture.json")
        running = read_json(evidence / "container-inspect.json")["State"]["Running"]
        if type(running) is not bool or any(type(x["status"]) is not int for x in (request, health)):
            return assessment
        if instant(manifest["fault_applied_at"]) > instant(request["start"]):
            assessment.update(validity="invalid", validity_reason="Fault recorded after request began")
            return assessment
        # The two existing intervention mechanisms are the only ones validated here.
        scenario = manifest["scenario"]
        if scenario == "operational":
            mechanism = not running and health["status"] == 0
        elif scenario == "security":
            delta = firewall_drop_delta(evidence / "iptables-before-request.txt",
                                        evidence / "iptables-after-request.txt")
            if delta is None or not isinstance(manifest.get("firewall"), dict):
                return assessment
            mechanism = running and health["status"] == 200 and delta > 0
        else:
            return assessment
        valid = request["status"] == 502 and mechanism
        assessment.update(validity="valid" if valid else "invalid",
                          validity_reason="Recorded intervention and impact agree" if valid
                          else "Recorded measurements do not establish intended fault and impact")
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        pass
    return assessment


def score(prediction, assessment):
    if assessment["validity"] != "valid" or assessment["expected_cause"] is None:
        return dict.fromkeys(("top1", "top3", "classification_correct", "false_security_attribution"))
    cause = assessment["expected_cause"]
    category = assessment["expected_category"]
    decision = prediction["decision"]
    return {
        "top1": decision == cause,
        "top3": decision is not None and cause in prediction["supported_ranks"][:3],
        "classification_correct": CATEGORIES.get(decision) == category,
        "false_security_attribution": CATEGORIES.get(decision) == "network_security"
        if category != "network_security" else None,
    }


def evaluate_runs(roots):
    """Evaluate every supplied capture. Prediction errors never gate case retention."""
    roots = tuple(roots)
    runs = []
    for index, root in enumerate(roots, 1):
        started = perf_counter_ns()
        directory = root / "evidence"
        records = load_evidence(directory) + load_logs(directory / "service-logs.txt")
        projected, window, exclusions = project(records)
        entry = {"case_id": f"C{index:02d}", "projection_ns": perf_counter_ns() - started,
                 "eligibility_exclusions": exclusions, "arms": {}}
        for name, dependencies, security in ARMS:
            started = perf_counter_ns()
            prediction = predict(projected, window, dependencies=dependencies, security=security)
            entry["arms"][name] = {"processing_ns": perf_counter_ns() - started, **prediction}
        runs.append(entry)
    for root, entry in zip(roots, runs, strict=True):
        assessment = assess_capture(root)
        entry["capture"] = root.name  # Provenance for evaluation output only.
        entry["assessment"] = assessment
        for arm in entry["arms"].values():
            arm["metrics"] = score(arm, assessment)
        names = [name for name, _, _ in ARMS]
        entry["paired_differences"] = {}
        for base, added in zip(names, names[1:]):
            a, b = entry["arms"][base], entry["arms"][added]
            differences = {
                key: int(value) - int(a["metrics"][key])
                if value is not None and a["metrics"][key] is not None else None
                for key, value in b["metrics"].items()
            }
            differences["processing_ns"] = b["processing_ns"] - a["processing_ns"]
            entry["paired_differences"][f"{added}_minus_{base}"] = differences
    return {"protocol": "milestone1_offline_paired_v1", "runs": runs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", nargs="*", type=Path, default=[ROOT / "results" / name for name in RUNS])
    args = parser.parse_args()
    print(json.dumps(evaluate_runs(args.captures), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
