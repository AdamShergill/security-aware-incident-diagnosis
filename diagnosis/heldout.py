"""Run or score the five prospectively scheduled MP1 confirmation blocks."""
import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from diagnosis import benchmark_contracts as contract
from diagnosis import benchmark_replay
from diagnosis.benchmark_pilot import plan
from diagnosis.experiments import ROOT

SEEDS = (12041, 12042, 12043, 12044, 12045)
OUTPUT = ROOT.parent / "heldout-mp1"
PRIMARY = {"B": "backend_unavailable", "P": "network_policy_denial"}
ARM = "operational_dependencies_security"


def read(path):
    return json.loads(path.read_text())


def verify_freeze():
    files = read(ROOT / "config" / "mp1-confirmation-sha256.json")
    for name, digest in files.items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Frozen implementation changed: {name}")
    return files


def audit_block(folder, seed, frozen):
    schedule = read(folder / "schedule.private.json")
    if (schedule["seed"] != seed or schedule["mode"] != "matched_block"
            or schedule["order"] != plan(seed)["order"]):
        raise ValueError(f"Schedule mismatch in {folder}")
    for name, value in schedule["source_sha256"].items():
        if frozen.get(name) != value:
            raise ValueError(f"Capture source mismatch: {name}")
    episodes = contract.parse_episodes(read(folder / "episodes.json"))
    predictions = benchmark_replay.replay(episodes)
    if json.loads(json.dumps(predictions)) != read(folder / "predictions.json"):
        raise ValueError(f"Replay differs from the archived predictions in {folder}")
    labels = contract.parse_oracles(read(folder / "oracle.private.json"))
    ledger = benchmark_replay.join_ledger(predictions, labels)
    attempts = {a["episode_id"]: a for a in read(folder / "attempts.private.json")["records"]}
    if sorted(r["position"] for r in predictions) != list(range(1, 6)):
        raise ValueError(f"Incomplete schedule in {folder}")
    rows = []
    for row in ledger["records"]:
        condition = schedule["order"][row["position"] - 1]
        label = row["oracle"]
        if label and label["condition"] != condition:
            raise ValueError("Oracle condition differs from scheduled slot")
        if condition not in PRIMARY:
            continue
        eligible = bool(label and label["cause"] == PRIMARY[condition]
                        and label["validity"] == "valid" and label["impact"] == "http_502"
                        and label["recovery"] == label["cleanup"] == "passed"
                        and attempts[row["episode_id"]]["reset"] == "passed"
                        and row["execution"] == "completed" and row["capture_completeness"] == "complete")
        outcome = row["arms"][ARM]["outcome"]
        top = next(iter(outcome["ranked"]), None)
        # The coarse class is read from the first emitted candidate, as in benchmark_replay.score.
        rows.append(dict(seed=seed, condition=condition, episode=row["episode_id"],
                         eligible=eligible, decision=top or outcome["status"],
                         joint_correct=eligible and top == PRIMARY[condition],
                         false_security=eligible and top == "network_policy_denial" and condition == "B"))
    return rows


def summarize(rows):
    result = {}
    for condition in PRIMARY:
        group = [r for r in rows if r["condition"] == condition and r["eligible"]]
        n = len(group)
        correct = sum(r["joint_correct"] for r in group)
        result[condition] = dict(eligible=n, planned=5, joint_correct=correct,
                                 status="unevaluated" if n < 5 else "met" if correct >= 4 else "missed")
    false = sum(r["false_security"] for r in rows)
    result["operational_false_security"] = dict(count=false, eligible=result["B"]["eligible"],
        status="unevaluated" if result["B"]["eligible"] < 5 else "met" if false <= 1 else "missed")
    return result


def collect():
    OUTPUT.mkdir(mode=0o700, exist_ok=True)
    with (OUTPUT / "collection.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for seed in SEEDS:
            verify_freeze()
            slot = OUTPUT / str(seed)
            if (slot / "completed").exists():
                continue
            if slot.exists():
                raise ValueError(f"Prior incomplete slot: {slot}. Inspect its artifacts before further collection.")
            cmd = [sys.executable, "-m", "diagnosis.benchmark_pilot", "--seed", str(seed)]
            subprocess.run(cmd + ["--preflight"], cwd=ROOT, check=True)
            slot.mkdir(mode=0o700)
            subprocess.run(cmd + ["--run", "--output", str(slot)], cwd=ROOT, check=True)
            (slot / "completed").touch()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", action="store_true", help="Collect five new local blocks; default is offline scoring.")
    args = parser.parse_args()
    frozen = verify_freeze()
    if args.collect:
        collect()
    rows = []
    pending = []
    for seed in SEEDS:
        slot = OUTPUT / str(seed)
        folders = list(slot.glob("r3b-*"))
        if len(folders) > 1:
            raise ValueError(f"Multiple attempts in {slot}; refusing to select one")
        if not folders or not (folders[0] / "predictions.json").exists():
            pending.append(seed)
            continue
        rows.extend(audit_block(folders[0], seed, frozen))
    print(json.dumps(dict(targets=summarize(rows), pending=pending, observations=rows), indent=2))


if __name__ == "__main__":
    main()
