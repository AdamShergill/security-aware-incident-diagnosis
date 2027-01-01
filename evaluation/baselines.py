"""Retrospective comparisons on the existing blocks, separate from acceptance scoring."""
from collections import Counter
from pathlib import Path

from diagnosis import benchmark_contracts as contract
from diagnosis.benchmark_replay import replay, telemetry_view
from diagnosis.heldout import ARM, SEEDS
from diagnosis.pilot_comparison import direct_health
from evaluation.checks import TIMING_ORDERS, check_timing
from timing_study.replay import visible_slots

ROOT = Path(__file__).resolve().parent
PILOT = (17, 1, 43, 192)


def simple_rules(episode):
    """Compare a conservative rule with a deliberately closed set of explanations."""
    health = direct_health(episode)
    if health == "not_run":
        return None, None
    if health != "abstain":
        return health, health

    values = {}
    for item in episode.telemetry:
        if telemetry_view(item, True) in {"observed", "zero"}:
            values.setdefault(item.kind, set()).add(item.value)
    if values.get("request_status") != {502} or values.get("backend_probe_status") != {200}:
        return None, None
    drops = values.get("policy_drop_delta", set())
    if len(drops) == 1 and min(drops) > 0:
        return "network_policy_denial", "network_policy_denial"
    # Only the benchmark restricts the remaining explanation to a path fault.
    if drops == {0}:
        return None, "non_policy_path_failure"
    return None, None


def decisions(episodes):
    rows = {row["episode_id"]: row for row in replay(episodes)}
    results = {}
    for episode in episodes:
        key = episode.episode_id
        contract.require(key not in results, "Duplicate episode")
        choices = {}
        for name, arm in rows[key]["arms"].items():
            contract.require(arm["error_code"] is None, f"{name}: prediction error")
            choices[name] = next(iter(arm["outcome"]["ranked"]), None)
        health = direct_health(episode)
        choices["direct_health"] = None if health == "abstain" else health
        choices["health_and_counter"], choices["closed_set"] = simple_rules(episode)
        results[key] = choices
    return results


def load_cases(held_out):
    prefix, seeds = ("confirmation", SEEDS) if held_out else ("block-seed", PILOT)
    episodes = []
    blocks = set()
    for seed in seeds:
        path = ROOT / "evidence" / f"{prefix}-{seed}.json"
        block = contract.parse_episodes(contract.read_json(path))
        ids = {ep.block_id for ep in block}
        contract.require(len(block) == 5 and len(ids) == 1 and not blocks & ids,
                         f"Unexpected block for seed {seed}")
        blocks.update(ids)
        episodes.extend(block)
    return episodes


def compare(held_out):
    predictions = decisions(load_cases(held_out))
    path = "confirmation-labels.json" if held_out else "evaluation-labels.json"
    labels = contract.read_json(ROOT / path)
    contract.require(predictions.keys() == labels.keys(), "Label inventory differs")
    counts = {}
    for key, choices in predictions.items():
        expected = labels[key]["cause"] if held_out else labels[key]
        for name, choice in choices.items():
            stats = counts.setdefault(name, Counter())
            if choice == expected:
                stats["healthy" if expected == "no_fault" else "fault"] += 1
            elif choice is None:
                stats["abstain"] += 1
            else:
                stats["wrong"] += 1
            stats["agreement"] += int(choice == choices[ARM])
    return counts


def slow_backend_check():
    """Apply the two rules at +4 s to a fault outside the original menu."""
    outcomes = Counter()
    for seed in TIMING_ORDERS:
        folder = ROOT.parent / "timing_study" / "results" / f"seed{seed}"
        ledger = contract.read_json(folder / "ledger.json")
        check_timing(seed, ledger)
        for index, row in enumerate(ledger["attempts"], 1):
            if row["condition"] != "S":
                continue
            data = contract.read_json(folder / str(index) / "measurements.json")
            available = visible_slots(data["slots"], row["failure_us"] + ledger["later_us"])
            episode = contract.Episode("e1", "b1", 1, "completed", available)
            outcomes[simple_rules(episode)] += 1
    return outcomes


if __name__ == "__main__":
    for held_out in (False, True):
        print("Held-out cases" if held_out else "Pilot cases")
        print(f"{'Method':35} Fault hits  Healthy hits  Abstain  Wrong  Agree with ranker")
        for name, stats in compare(held_out).items():
            print(f"{name:35} {stats['fault']:10} {stats['healthy']:13} "
                  f"{stats['abstain']:8} {stats['wrong']:6} {stats['agreement']:18}")
    print("Slow backend at +4 s (conservative, closed set):", dict(slow_backend_check()))
