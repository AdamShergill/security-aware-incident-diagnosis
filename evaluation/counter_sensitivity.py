"""Change one counter in memory and replay the same recorded delay."""
from collections import Counter
from dataclasses import replace
from pathlib import Path

from diagnosis import benchmark_contracts as contract
from diagnosis.benchmark_pilot import plan
from diagnosis.benchmark_replay import replay
from diagnosis.heldout import ARM, SEEDS

EVIDENCE = Path(__file__).resolve().parent / "evidence"


def delays():
    for seed in (17, 1, 43, 192, *SEEDS):
        prefix = "confirmation" if seed in SEEDS else "block-seed"
        episodes = contract.parse_episodes(contract.read_json(EVIDENCE / f"{prefix}-{seed}.json"))
        order = plan(seed)["order"]
        for episode in episodes:
            if order[episode.position - 1] == "T":
                yield episode


def add_drop(episode, scope):
    counter, = (item for item in episode.telemetry
                if item.kind == "policy_drop_delta" and item.scope == scope)
    changed = replace(counter, status="observed", value=counter.value + 1)
    return replace(episode, telemetry=tuple(
        changed if item == counter else item for item in episode.telemetry
    ))


def decision(episode):
    arm = replay([episode])[0]["arms"][ARM]
    contract.require(arm["error_code"] is None, "Counter replay failed")
    outcome = arm["outcome"]
    return next(iter(outcome["ranked"]), outcome["status"])


if __name__ == "__main__":
    episodes = list(delays())
    print("Recorded delays:", dict(Counter(map(decision, episodes))))
    for scope in ("other", "shared"):
        counts = Counter(decision(add_drop(ep, scope)) for ep in episodes)
        print(f"Synthetic +1 drop ({scope}):", dict(counts))
