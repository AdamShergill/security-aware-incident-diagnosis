"""Synthetic contradiction check using an archived seed-83 slow-backend case."""
import json
from pathlib import Path
from timing_study.matched import predictions
from timing_study.connection import guarded_decision

root = Path(__file__).resolve().parent / "results/seed83"
ledger = json.loads((root / "ledger.json").read_text())
i, attempt = next((i, a) for i, a in enumerate(ledger["attempts"], 1) if a["condition"] == "S")
data = json.loads((root / str(i) / "measurements.json").read_text())
end = attempt["failure_us"]
# Illustrative offsets only. A late SYN attached to an already-delivered HTTP
# request models bad attribution. It is not an observed TCP retransmission.
late = dict(name="matched_syn", event_us=end + 500_000, received_us=end + 600_000)
cases = {"recorded": data["events"],
         "missing_first_syn": [e for e in data["events"] if e["name"] != "matched_syn"]}
cases["missing_first_syn_plus_spurious_late_match"] = cases["missing_first_syn"] + [late]
for name, events in cases.items():
    for delay in (0, 600_000, ledger["later_us"]):
        value = predictions(data["slots"], events, end + delay, connection=True)
        print(name, delay / 1000, value["decisions"]["security_timing_connection"],
              guarded_decision(value, data["slots"], events, end + delay), sep="\t")
