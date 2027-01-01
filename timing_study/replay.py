"""Diagnose a single recorded request using observations available by a cutoff."""
from diagnosis import benchmark_contracts as contract
from diagnosis.benchmark_replay import replay, telemetry_view
from diagnosis.pilot_comparison import direct_health
from timing_study.connection import extend

STAGES = {
    "dependency_request_started", "dependency_request_failed",
    "dependency_request_succeeded", "request_received", "response_ready",
}


def visible_slots(slots, cutoff):
    return tuple(
        contract.parse_telemetry(slot) for slot in slots
        if slot["collected_us"] is not None and slot["collected_us"] <= cutoff
        and slot["end_us"] <= cutoff
    )


def target_failure_end(available):
    requests = [
        item for item in available
        if item.kind == "request_status" and telemetry_view(item, False) == "observed"
    ]
    if len(requests) == 1 and requests[0].value == 502:
        return requests[0].end_us
    return None


def predictions(slots, events, cutoff, connection=False):
    available = visible_slots(slots, cutoff)
    episode = contract.Episode("e1", "b1", 1, "completed", available)
    arms = replay([episode])[0]["arms"]
    choices = {}
    for name, arm in arms.items():
        outcome = arm["outcome"]
        choices[name] = next(iter(outcome["ranked"]), outcome["status"])
    choices["direct_health"] = direct_health(episode)

    seen = {}
    for event in events:
        if event["name"] in STAGES and max(event["received_us"], event["event_us"]) <= cutoff:
            seen.setdefault(event["name"], []).append(event["event_us"])

    timing = choices["operational_dependencies_security"]
    required = ("dependency_request_started", "request_received", "response_ready")
    complete = all(len(seen.get(name, [])) == 1 for name in required)
    failure_end = target_failure_end(available)
    if failure_end is not None and complete and timing == "insufficient_evidence":
        start, arrival, ready = (seen[name][0] for name in required)
        ingress, processing = arrival - start, ready - arrival
        if 0 <= ingress <= 30_000 and processing >= 90_000:
            timing = "slow_backend_processing"
        elif ingress >= 90_000 and 0 <= processing <= 30_000:
            timing = "non_policy_path_failure"
    choices["security_plus_timing"] = timing
    result = dict(decisions=choices, timing_complete=complete, visible_events=sorted(seen))
    if connection:
        return extend(result, failure_end, events, cutoff)
    return result


def guarded_decision(result, slots, events, cutoff):
    """Early HTTP delivery contradicts a late first arrival."""
    baseline = result["decisions"]["security_timing_connection"]
    if baseline != "non_policy_path_failure":
        return baseline

    end = target_failure_end(visible_slots(slots, cutoff))
    if end is not None and any(
        e["name"] == "request_received" and max(e["event_us"], e["received_us"]) <= cutoff
        and e["event_us"] < end - 50_000 for e in events
    ):
        return result["decisions"]["security_plus_timing"]
    return baseline
