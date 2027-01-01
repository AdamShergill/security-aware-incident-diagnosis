"""Print the signed ranking contributions for the seed-17 evidence views."""
from pathlib import Path

from diagnosis import benchmark_contracts as contract
from diagnosis import benchmark_replay as benchmark

episodes = contract.parse_episodes(contract.read_json(
    Path(__file__).resolve().parent / "evidence/block-seed-17.json"
))

for episode in episodes:
    print(f"\nEpisode position {episode.position}")

    def explain(rows, *, dependencies, security):
        outcome = benchmark.default_ranker(rows, dependencies=dependencies, security=security)
        arm = "policy + graph" if security else "graph" if dependencies else "operational"
        print(f"  {arm}: {outcome.status} {', '.join(outcome.ranked)}")
        if outcome.status == "healthy":
            print("    Healthy decision from request and backend health:", *outcome.evidence_ids)
        else:
            report = benchmark.predict(rows, benchmark.WINDOW, dependencies=dependencies, security=security)
            for candidate in report["candidates"]:
                rules = candidate["rule_contributions"]
                total = sum(rule["points"] for rule in rules)
                if total != candidate["score"]:
                    raise ValueError("Contribution total differs from ranker score")
                terms = ", ".join(
                    f"{rule['rule']} {rule['points']:+d} ({', '.join(rule['evidence_ids'])})"
                    for rule in rules
                )
                print(f"    {candidate['cause']} = {total} [{terms}]")
        return outcome

    result = benchmark.replay([episode], ranker=explain)[0]
    if any(arm["error_code"] for arm in result["arms"].values()):
        raise ValueError("Unable to reproduce a scored decision")
