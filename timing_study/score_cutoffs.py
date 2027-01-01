"""Recompute two-cutoff decisions and time to the first correct explanation."""
import argparse
import json
from pathlib import Path
from timing_study.replay import predictions

CAUSE = {
    "H": "no_fault",
    "P": "network_policy_denial",
    "T": "non_policy_path_failure",
    "S": "slow_backend_processing",
}
ABSTAIN = {"ambiguous", "insufficient_evidence", "abstain", "prediction_error", "not_run"}


def evidence_times(slots, events, start, end):
    """An observation becomes usable only after it happened and was collected."""
    times = {start, end}
    for slot in slots:
        if slot["collected_us"] is not None:
            times.add(max(slot["collected_us"], slot["end_us"]))
    for event in events:
        times.add(max(event["received_us"], event["event_us"]))
    return sorted(t for t in times if start <= t <= end)


def require_complete_trial(row):
    """A validated intervention alone does not establish a clean trial."""
    case = f"Condition {row['condition']}"
    if row.get("execution") != "collected" or row.get("valid") is not True or "error" in row:
        raise ValueError(f"{case}: invalid trial")
    if row.get("collector_errors") != []:
        raise ValueError(f"{case}: collector errors or missing collector status")
    for step in ("cleanup", "recovery", "reset"):
        if row.get(step) != "passed":
            raise ValueError(f"{case}: {step} failed or unverified")
    if "at_failure" not in row or "later" not in row:
        raise ValueError(f"{case}: missing cutoff predictions")


def summarize(path):
    ledger = json.loads((path / "ledger.json").read_text())
    scores = []
    for i, row in enumerate(ledger["attempts"], 1):
        if not row.get("valid"):
            continue
        require_complete_trial(row)
        data = json.loads((path / str(i) / "measurements.json").read_text())
        start = row["failure_us"]
        end = start + ledger["later_us"]
        slots, events = data["slots"], data["events"]
        history = [
            (t, predictions(slots, events, t, ledger.get("connection", False)))
            for t in evidence_times(slots, events, start, end)
        ]
        for name, expected in (("at_failure", history[0][1]), ("later", history[-1][1])):
            if row[name] != expected:
                raise ValueError(f"Replay mismatch for episode {i}, cutoff {name}")
        truth = CAUSE[row["condition"]]
        for method in history[0][1]["decisions"]:
            first = next((t for t, view in history if view["decisions"][method] == truth), None)
            for label, (cutoff, view) in (("failure", history[0]), ("later", history[-1])):
                decision = view["decisions"][method]
                resolved = first is not None and first <= cutoff
                scores.append({
                    "position": i,
                    "condition": row["condition"],
                    "method": method,
                    "cutoff": label,
                    "decision": decision,
                    "issued": decision not in ABSTAIN,
                    "correct": decision == truth,
                    "timing_complete": view["timing_complete"],
                    "first_correct_after_failure_ms": (first - start) / 1000 if resolved else None,
                })
    totals = {}
    for record in scores:
        key = (record["method"], record["cutoff"])
        counts = totals.setdefault(key, dict(eligible=0, correct=0, issued=0, timing_complete=0))
        counts["eligible"] += 1
        for field in ("correct", "issued", "timing_complete"):
            counts[field] += int(record[field])
    return {
        "scheduled": len(ledger["attempts"]),
        "valid": sum(bool(row.get("valid")) for row in ledger["attempts"]),
        "summary": [dict(method=method, cutoff=cutoff, **counts)
                    for (method, cutoff), counts in totals.items()],
        "scores": scores,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.run), indent=2))
