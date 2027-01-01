"""Replay a direct-health comparator and a policy-missingness sensitivity check."""
import argparse
from dataclasses import replace
from pathlib import Path

from diagnosis import benchmark_contracts as contract
from diagnosis.benchmark_replay import replay, telemetry_view


def direct_health(episode):
    """Use eligible target HTTP status and direct probe status on the backend."""
    if episode.execution not in contract.ATTEMPTED:
        return "not_run"
    caller = set()
    backend = set()
    for item in episode.telemetry:
        if telemetry_view(item, False) not in {"observed", "zero"}:
            continue
        if item.kind == "request_status" and item.scope == "target":
            caller.add(item.value)
        if item.kind == "backend_probe_status" and item.scope == "service":
            backend.add(item.value)
    if caller == {200} and backend == {200}:
        return "no_fault"
    if caller == {502} and backend == {0}:
        return "backend_unavailable"
    return "abstain"


def decisions(episodes):
    rows = replay(episodes)
    result = {}
    for row in rows:
        outcome = row["arms"]["operational_dependencies_security"]["outcome"]
        result[row["episode_id"]] = next(iter(outcome["ranked"]), outcome["status"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("episodes", type=Path)
    args = parser.parse_args()
    episodes = contract.parse_episodes(contract.read_json(args.episodes))
    degraded = [
        replace(ep, telemetry=tuple(
            replace(item, status="missing", value=None, start_us=None, end_us=None, collected_us=None)
            if item.kind == "policy_drop_delta" else item
            for item in ep.telemetry))
        for ep in episodes
    ]
    original = decisions(episodes)
    masked = decisions(degraded)
    print("position\tdirect_health\tsecurity_aware\tpolicy_missing")
    for episode in episodes:
        print(episode.position, direct_health(episode), original[episode.episode_id],
              masked[episode.episode_id], sep="\t")


if __name__ == "__main__":
    main()
