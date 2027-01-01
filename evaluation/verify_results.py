"""Recompute the pilot, timing and held-out results from the archived inputs."""
import json
from collections import Counter
from pathlib import Path

from diagnosis import benchmark_contracts as contract
from diagnosis.benchmark_pilot import CAUSES, plan
from diagnosis.heldout import ARM, PRIMARY, SEEDS, summarize, verify_freeze
from diagnosis.benchmark_replay import replay
from evaluation.checks import TIMING_ORDERS, check_capture, check_pilot, check_timing
from timing_study.decision_history import history
from timing_study.score_cutoffs import summarize as score_timing
from timing_study.score_cutoffs import CAUSE

ROOT = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text())


def verify_pilot():
    totals = Counter()
    seen = set()
    labels = read(ROOT / "evaluation-labels.json")
    for seed in (17, 1, 43, 192):
        source = ROOT / "evidence" / f"block-seed-{seed}.json"
        rows = replay(contract.parse_episodes(contract.read_json(source)))
        check_pilot(seed, rows, labels)
        for row in rows:
            episode = row["episode_id"]
            contract.require(episode not in seen, "Repeated baseline episode")
            seen.add(episode)
            expected = labels[episode]
            for method, arm in row["arms"].items():
                ranked = arm["outcome"]["ranked"]
                correct = bool(ranked and ranked[0] == expected)
                totals[method, expected, correct] += 1
    contract.require(seen == set(labels), "Baseline label inventory differs")

    print("Pilot                             Faults   Healthy")
    for method in ("operational_only", "operational_dependencies", ARM):
        correct_by_fault = [totals[method, CAUSES[c], True] for c in ("B", "P", "T")]
        expected = [4, 4 if method == ARM else 0, 0]
        contract.require(correct_by_fault == expected, f"Pilot breakdown differs for {method}")
        hits = sum(correct_by_fault)
        healthy = totals[method, "no_fault", True]
        contract.require(len(seen) == 20 and healthy == 8,
                         f"Pilot result differs for {method}")
        print(f"{method:34} {hits}/12     {healthy}/8")


def verify_timing():
    timing = Counter()
    for seed in TIMING_ORDERS:
        folder = ROOT.parent / "timing_study" / "results" / f"seed{seed}"
        ledger = read(folder / "ledger.json")
        check_timing(seed, ledger)
        contract.require(history(folder) == read(folder / "history.json"), f"Seed {seed}: history mismatch")
        report = score_timing(folder)
        contract.require(report == read(folder / "scores.json"), f"Seed {seed}: score mismatch")
        for score in report["scores"]:
            key = (score["cutoff"], score["method"], score["condition"], score["correct"])
            timing[key] += 1

    print("\nTiming study                       Response   +4 s")
    for method, expected_hits in [("direct_health", 0), ("operational_only", 0),
                                  ("operational_dependencies", 0), (ARM, 3),
                                  ("security_plus_timing", 6), ("security_timing_connection", 9)]:
        counts = []
        for cutoff in ("failure", "later"):
            for condition in CAUSE:
                n = sum(timing[cutoff, method, condition, ok] for ok in (False, True))
                contract.require(n == 3, f"Timing inventory differs for {method}: {condition}")
            contract.require(timing[cutoff, method, "H", True] == 3, "Timing control mismatch")
            counts.append(sum(timing[cutoff, method, c, True] for c in ("P", "S", "T")))
        contract.require(counts == [0, expected_hits], f"Timing result differs for {method}")
        print(f"{method:34}   {counts[0]}/9       {counts[1]}/9")

    print("All scheduled cutoff decisions and decision histories reproduced.")


def verify_held_out():
    verify_freeze()
    archive = read(ROOT / "confirmation-results.json")
    labels = read(ROOT / "confirmation-labels.json")
    observations = []
    decisions_by_condition = Counter()
    seen_ids = set()
    for seed in SEEDS:
        order = plan(seed)["order"]
        source = ROOT / "evidence" / f"confirmation-{seed}.json"
        rows = replay(contract.parse_episodes(read(source)))
        contract.require(sorted(row["position"] for row in rows) == list(range(1, 6)),
                         f"Seed {seed}: missing or duplicate scheduled position")
        for row in rows:
            episode = row["episode_id"]
            contract.require(episode not in seen_ids, f"Repeated episode {episode}")
            seen_ids.add(episode)
            condition = order[row["position"] - 1]
            label = labels[episode]
            healthy = condition in {"H", "I"}
            contract.require(label["condition"] == condition and label["cause"] == CAUSES[condition],
                             f"Evaluator label differs from scheduled condition in {episode}")
            check_capture(row)
            eligible = (label["validity"] == "valid" and label["impact"] == ("healthy" if healthy else "http_502")
                        and label["reset"] == label["cleanup"] == label["recovery"] == "passed")
            contract.require(eligible, f"Reported complete confirmation cohort differs in {episode}")
            outcome = row["arms"][ARM]["outcome"]
            decision = next(iter(outcome["ranked"]), outcome["status"])
            decisions_by_condition[condition, decision] += 1
            if condition in PRIMARY:
                observations.append(dict(seed=seed, condition=condition, episode=episode,
                                         eligible=eligible, decision=decision, joint_correct=decision == label["cause"],
                                         false_security=condition == "B" and decision == "network_policy_denial"))

    contract.require(seen_ids == set(labels), "Held-out episode inventory differs from evaluator inventory")
    contract.require(observations == archive["observations"] and not archive["pending"],
                     "Primary decisions differ from the reported study")
    contract.require(summarize(observations) == archive["targets"], "Held-out acceptance totals differ")
    expected = {("H", "no_fault"): 5, ("I", "no_fault"): 5, ("T", "insufficient_evidence"): 5,
                ("B", "backend_unavailable"): 5, ("P", "network_policy_denial"): 5}
    contract.require(decisions_by_condition == expected, "Held-out decisions differ from the report")
    print("\nHeld-out cases")
    for (condition, decision), count in sorted(decisions_by_condition.items()):
        print(f"{condition}  {decision:26} {count}")
    false_policy = summarize(observations)["operational_false_security"]
    print(f"Backend stops attributed to policy: {false_policy['count']}/{false_policy['eligible']}")


if __name__ == "__main__":
    verify_pilot()
    verify_timing()
    verify_held_out()
