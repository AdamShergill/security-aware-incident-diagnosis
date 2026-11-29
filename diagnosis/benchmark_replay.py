"""Replay validated R3A evidence and join independent oracle labels afterwards."""

import argparse
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from diagnosis import benchmark_contracts as contract
from diagnosis.classification import classify
from diagnosis.correlation import CorrelationWindow
from diagnosis.models import Evidence
from diagnosis.paired_evaluation import ARMS, predict

ORIGIN = datetime(2000, 1, 1, tzinfo=timezone.utc)
WINDOW = CorrelationWindow(
    (ORIGIN + timedelta(microseconds=contract.WINDOW_START_US)).isoformat(),
    (ORIGIN + timedelta(microseconds=contract.WINDOW_END_US)).isoformat(),
)


def timestamp(offset):
    return (ORIGIN + timedelta(microseconds=offset)).isoformat()


def telemetry_view(item, security):
    if item.status not in {"observed", "zero"}:
        return item.status
    if not contract.WINDOW_START_US <= item.start_us <= item.end_us <= item.collected_us <= contract.WINDOW_END_US:
        return "outside_window"
    if item.kind in {"request_status", "dependency_result"} and item.start_us < 0:
        return "outside_window"
    if item.scope == "other" or (item.kind == "policy_drop_delta" and item.port != 8080):
        return "outside_scope"
    if item.kind == "policy_drop_delta" and not security:
        return "masked"
    return item.status


def evidence_row(item, evidence_id):
    kind, value = item.kind, item.value
    signal = {
        "request_status": "upstream_http_status",
        "dependency_result": "dependency_request_succeeded" if value else "dependency_request_failed",
        "backend_state": "backend_container_state",
        "backend_health": "backend_healthy",
        "backend_probe_status": "backend_probe_http_status",
        "policy_drop_delta": "firewall_drop_delta",
    }[kind]
    if kind in {"request_status", "dependency_result", "policy_drop_delta"}:
        service, dependency = "upstream", "backend"
    else:
        service, dependency = "backend", None
    category, source_type = {
        "request_status": ("application", "http_status"),
        "dependency_result": ("application_log", "application_log"),
        "backend_state": ("container", "container_snapshot"),
        "backend_health": ("service_health", "health_response"),
        "backend_probe_status": ("service_health", "http_status"),
        "policy_drop_delta": ("network", "firewall_counter_delta"),
    }[kind]
    if kind in {"request_status", "backend_probe_status"}:
        healthy = 200 <= value < 300
    elif kind == "backend_state":
        healthy = value == "running"
    else:
        healthy = not value if kind == "policy_drop_delta" else value
    if kind == "backend_probe_status":
        value = f"{value:03d}"
    elif kind == "dependency_result":
        value = True
    return Evidence(
        evidence_id, category, signal, value, "benchmark_projection",
        request_id="target" if item.scope == "target" else None,
        service=service, dependency=dependency, source_type=source_type,
        state="healthy" if healthy else "unhealthy",
        observation_start=timestamp(item.start_us), observation_end=timestamp(item.end_us),
    )


def default_ranker(rows, *, dependencies, security):
    """Adapt existing rules with a scoped healthy decision and no new weights."""
    facts = [(row, classify(row)) for row in rows]
    successes = [row.evidence_id for row, fact in facts
                 if fact == "communication_succeeded" and row.request_id == "target"]
    health = [row.evidence_id for row, fact in facts
              if row.service == "backend" and fact == "component_healthy"
              and row.source_type in {"http_status", "health_response"}]
    conflict = any(fact in {"communication_failed", "component_stopped",
                            "component_unhealthy", "probe_failed"} for _, fact in facts)
    if successes and health and not conflict:
        return contract.Outcome("healthy", ("no_fault",), tuple(sorted(successes + health)))
    result = predict(rows, WINDOW, dependencies=dependencies, security=security)
    if result["decision"] is None:
        status = "ambiguous" if result["outcome"] == "ambiguous" else "insufficient_evidence"
        return contract.Outcome(status)
    refs = set()
    supported = set(result["supported_ranks"])
    for candidate in result["candidates"]:
        if candidate["cause"] in supported:
            refs.update(candidate["supporting_evidence"])
    return contract.Outcome("ranked", tuple(result["supported_ranks"]), tuple(sorted(refs)))


def validate_outcome(outcome, evidence_ids):
    contract.require(isinstance(outcome, contract.Outcome), "Expected Outcome")
    contract.choice(outcome.status, ("ranked", "healthy", "ambiguous", "insufficient_evidence"),
                    "decision status")
    contract.require(isinstance(outcome.ranked, tuple) and isinstance(outcome.evidence_ids, tuple),
                     "Outcome candidates and references must be tuples")
    for candidate in outcome.ranked:
        contract.choice(candidate, contract.BY_ID, "candidate")
    contract.require(len(set(outcome.ranked)) == len(outcome.ranked), "Duplicate ranked candidate")
    if outcome.status == "healthy":
        contract.require(outcome.ranked == ("no_fault",), "Healthy decision requires no_fault")
    elif outcome.status == "ranked":
        contract.require(outcome.ranked and outcome.ranked[0] != "no_fault",
                         "Ranked fault requires a fault candidate")
    else:
        contract.require(not outcome.ranked, "Abstention cannot emit a rank")
    contract.require(all(isinstance(ref, str) and ref in evidence_ids for ref in outcome.evidence_ids),
                     "Unresolved evidence reference")
    contract.require(len(set(outcome.evidence_ids)) == len(outcome.evidence_ids),
                     "Duplicate evidence reference")
    contract.require(not outcome.ranked or outcome.evidence_ids, "Decision requires evidence")


def replay(episodes, ranker=default_ranker):
    """Predict without access to oracle objects, case IDs, or capture paths."""
    results = []
    for episode in episodes:
        telemetry = sorted(episode.telemetry, key=lambda item: item.slot)
        inventory = {item.slot: telemetry_view(item, True) for item in telemetry}
        if episode.execution not in contract.ATTEMPTED:
            completeness = "not_collected"
        else:
            # Off-target measurements can complete a collection slot.
            complete = bool(telemetry) and all(
                status in {"observed", "zero", "outside_scope"} for status in inventory.values()
            )
            completeness = "complete" if complete else "incomplete"
        entry = {
            "episode_id": episode.episode_id, "block_id": episode.block_id,
            "position": episode.position, "execution": episode.execution,
            "capture_completeness": completeness,
            "telemetry": [{**asdict(item), "eligibility": inventory[item.slot]}
                          for item in telemetry],
            "arms": {},
        }
        for name, dependencies, security in ARMS:
            view = {item.slot: telemetry_view(item, security) for item in telemetry}
            selected = [item for item in telemetry if view[item.slot] in {"observed", "zero"}]
            selected.sort(key=lambda item: (item.kind, item.start_us, item.end_us,
                                            repr(item.value), item.scope))
            mapping = {}
            rows = []
            counts = {"O": 0, "P": 0}
            for item in selected:
                prefix = "P" if item.kind == "policy_drop_delta" else "O"
                counts[prefix] += 1
                evidence_id = f"{prefix}{counts[prefix]:03d}"
                mapping[evidence_id] = item.slot
                rows.append(evidence_row(item, evidence_id))
            error_code = None
            if episode.execution not in contract.ATTEMPTED:
                outcome = contract.Outcome("not_run")
            else:
                try:
                    outcome = ranker(tuple(rows), dependencies=dependencies, security=security)
                except Exception:
                    # Exception text may contain raw source values.
                    outcome = contract.Outcome("prediction_error")
                    error_code = "ranker_exception"
                else:
                    try:
                        validate_outcome(outcome, mapping)
                    except ValueError:
                        outcome = contract.Outcome("prediction_error")
                        error_code = "invalid_outcome"
            entry["arms"][name] = {
                "outcome": asdict(outcome), "error_code": error_code,
                "telemetry_view": view, "evidence_slots": mapping,
            }
        results.append(entry)
    return results


def score(outcome, oracle, attempted):
    metrics = dict.fromkeys(("top1", "top3", "category_correct", "target_correct",
                            "false_security_attribution", "false_fault_alarm"))
    if not attempted or oracle is None or oracle.validity != "valid" or oracle.cause is None:
        return metrics
    ranked = outcome["ranked"]
    expected = contract.BY_ID[oracle.cause]
    decision = contract.BY_ID[ranked[0]] if ranked else None
    metrics.update(
        top1=decision == expected,
        top3=expected.id in ranked[:3],
        category_correct=decision is not None and decision.category == expected.category,
        target_correct=(decision is not None and decision.target == expected.target)
        if expected.target is not None else None,
        false_security_attribution=(decision is not None and decision.category == "policy_denial")
        if expected.category != "policy_denial" else None,
        false_fault_alarm=(decision is not None and decision.id != "no_fault")
        if expected.id == "no_fault" else None,
    )
    return metrics


def join_ledger(predictions, oracle):
    ids = {row["episode_id"] for row in predictions}
    contract.require(set(oracle) <= ids, "Oracle contains an unscheduled episode")
    entries = []
    for row in predictions:
        label = oracle.get(row["episode_id"])
        attempted = row["execution"] in contract.ATTEMPTED
        arms = {
            name: {**arm, "metrics": score(arm["outcome"], label, attempted)}
            for name, arm in row["arms"].items()
        }
        differences = {}
        names = [name for name, _, _ in ARMS]
        for base, added in zip(names, names[1:]):
            a, b = arms[base]["metrics"], arms[added]["metrics"]
            differences[f"{added}_minus_{base}"] = {
                key: int(value) - int(a[key]) if value is not None and a[key] is not None else None
                for key, value in b.items()
            }
        entries.append({**row, "oracle": asdict(label) if label else None, "arms": arms,
                        "paired_differences": differences})
    return {
        "schema_version": contract.LEDGER_VERSION, "protocol": contract.PROTOCOL,
        "outcome_schema": contract.OUTCOME_VERSION,
        "telemetry_schema": contract.TELEMETRY_VERSION,
        "candidate_schema": contract.CANDIDATES_VERSION,
        "candidates": [asdict(candidate) for candidate in contract.CANDIDATES],
        "records": entries,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("episodes", type=Path)
    parser.add_argument("oracle", type=Path)
    args = parser.parse_args()
    try:
        episodes = contract.parse_episodes(contract.read_json(args.episodes))
        predictions = replay(episodes)
        oracle = contract.parse_oracles(contract.read_json(args.oracle))
        ledger = join_ledger(predictions, oracle)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(ledger, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
