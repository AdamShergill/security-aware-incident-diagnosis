"""Recompute all predictions and compare them with the archived pilot records."""
import hashlib
import json
from pathlib import Path

from diagnosis import benchmark_contracts as contract
from diagnosis.benchmark_replay import replay

data = Path(__file__).resolve().parent / "evidence"
for filename, expected in json.loads((data / "prediction-hashes.json").read_text()).items():
    episodes = contract.parse_episodes(contract.read_json(data / filename))
    predictions = replay(episodes)
    canonical = json.dumps(predictions, sort_keys=True, separators=(",", ":"))
    if hashlib.sha256(canonical.encode()).hexdigest() != expected:
        raise SystemExit(f"Prediction mismatch for {filename}")
    for row in predictions:
        if row["execution"] == "not_attempted":
            continue
        print(filename, row["execution"], row["capture_completeness"])
        for method, arm in row["arms"].items():
            print(" ", method, arm["outcome"])
print("All archived predictions reproduced.")
