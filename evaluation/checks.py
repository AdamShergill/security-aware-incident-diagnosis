"""Check the study design independently of the number of correct predictions."""

from diagnosis.benchmark_contracts import require
from diagnosis.benchmark_pilot import CAUSES, SLOTS, plan

# Original collection orders, kept independent of the replay ledger.
TIMING_ORDERS = {2: "PHST", 7: "SPTH", 101: "TSHP"}


def check_capture(row):
    """The matched protocol requires all eight slots, even when a counter is zero."""
    episode = row["episode_id"]
    slots = sorted((t["slot"], t["kind"], t["scope"], t["port"]) for t in row["telemetry"])
    require(slots == sorted(SLOTS), f"{episode}: telemetry slots differ from plan")
    require(row["execution"] == "completed" and row["capture_completeness"] == "complete",
            f"{episode}: incomplete capture")
    for method, arm in row["arms"].items():
        require(arm["error_code"] is None, f"{episode}: {method} prediction failed")


def check_pilot(seed, rows, labels):
    order = plan(seed)["order"]
    positions = sorted(row["position"] for row in rows)
    require(positions == list(range(1, len(order) + 1)), f"Seed {seed}: invalid pilot positions")
    for row in rows:
        episode = row["episode_id"]
        condition = order[row["position"] - 1]
        require(labels.get(episode) == CAUSES[condition],
                f"Seed {seed}: pilot label disagrees with schedule for {episode}")
        check_capture(row)


def check_timing(seed, ledger):
    require(ledger["seed"] == seed and ledger["connection"] is True,
            f"Seed {seed}: wrong timing block")
    require(ledger["later_us"] == 4_000_000, f"Seed {seed}: expected four-second cutoff")
    conditions = [row["condition"] for row in ledger["attempts"]]
    require(conditions == ledger["order"] == list(TIMING_ORDERS[seed]),
            f"Seed {seed}: invalid timing conditions")
    for row in ledger["attempts"]:
        case = f"Seed {seed}, condition {row['condition']}"
        require(row["execution"] == "collected" and row["valid"] is True, f"{case}: invalid trial")
        require(row["collector_errors"] == [], f"{case}: collector errors")
        for step in ("cleanup", "recovery", "reset"):
            require(row[step] == "passed", f"{case}: {step} failed")
