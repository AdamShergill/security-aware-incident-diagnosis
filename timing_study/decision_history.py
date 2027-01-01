"""Replay distinct decisions from caller response through the late cutoff."""
import argparse
import json
from pathlib import Path
from timing_study.replay import guarded_decision, predictions
from timing_study.score_cutoffs import ABSTAIN, CAUSE, evidence_times, require_complete_trial


def history(root):
    ledger = json.loads((root / "ledger.json").read_text())
    rows = []
    for index, attempt in enumerate(ledger["attempts"], 1):
        if not attempt.get("valid"):
            continue
        require_complete_trial(attempt)
        data = json.loads((root / str(index) / "measurements.json").read_text())
        slots, events = data["slots"], data["events"]
        start = attempt["failure_us"]
        end = start + ledger["later_us"]
        last = {}
        for t in evidence_times(slots, events, start, end):
            view = predictions(slots, events, t, connection=True)
            choices = dict(view["decisions"], guarded_connection=guarded_decision(view, slots, events, t))
            for method, decision in choices.items():
                if last.get(method) == decision:
                    continue
                last[method] = decision
                rows.append(dict(condition=attempt["condition"], method=method, decision=decision,
                                 after_response_ms=(t-start)/1000, wrong=decision not in ABSTAIN
                                 and decision != CAUSE[attempt["condition"]]))
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(history(parser.parse_args().run), indent=2))
