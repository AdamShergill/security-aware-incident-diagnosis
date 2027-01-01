"""Replay the seed-2 transport episode at both study cutoffs and show the first decision."""
import json
from pathlib import Path
from timing_study.matched import predictions
from timing_study.decision_history import history

root = Path(__file__).resolve().parent.parent / "timing_study/results/seed2"
ledger = json.loads((root / "ledger.json").read_text())
index, attempt = next((i, a) for i, a in enumerate(ledger["attempts"], 1) if a["condition"] == "T")
sample = json.loads((root / str(index) / "measurements.json").read_text())
print("Seed 2 | caller timeout | transport-delay episode")
for label, offset in (("At failure", 0), ("Four seconds later", ledger["later_us"])):
    cutoff = attempt["failure_us"] + offset
    view = predictions(sample["slots"], sample["events"], cutoff, connection=True)
    print(label)
    for method in ("security_plus_timing", "security_timing_connection"):
        print(f"  {method:28} {view['decisions'][method]}")
row = next(r for r in history(root) if r["condition"] == "T" and
           r["method"] == "security_timing_connection" and r["decision"] == "non_policy_path_failure")
print(f"First supported path diagnosis: {row['after_response_ms']/1000:.3f} s after failure")
