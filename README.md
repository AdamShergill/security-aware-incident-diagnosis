# Security-aware incident diagnosis

The upstream service returns HTTP 502 when its backend stops, when a firewall drops the connection, and when the network delays it past the timeout. Which of those failures can we distinguish from the measurements collected during a failed call?

I built a two-service Docker Compose testbed for my BCIT applied computing major project. A Python ranker scores possible causes using service health, the dependency graph and firewall counters. When the evidence is too weak, it returns `insufficient_evidence`.

## Replay a failed request

From the repository root on Linux with Python 3.12, run the following command. Replay uses the standard library and saved measurements. It needs no containers, network access or root privileges.

```bash
python3 -m diagnosis.pilot_comparison evaluation/evidence/block-seed-17.json
```

Look at requests 3 and 4. Both failed while the backend was healthy.

| Request | Direct health checks | With policy evidence | Same ranker with policy evidence hidden |
| --- | --- | --- | --- |
| 3 | Abstain | Policy denial | Insufficient evidence |
| 4 | Abstain | Insufficient evidence | Insufficient evidence |

For request 3, the matching firewall counter increased during the failed call. The counter change and the failed call together added 65 points. The healthy backend added another 20. Run `python3 -m evaluation.explain_scores` to see the observations behind each score.

Request 4 was a network delay. The ranker had no way to tell where the time went. That led to a [follow-up study using TCP timestamps](evaluation/README.md#when-did-the-connection-arrive).

## Results

In the pilot, adding policy evidence increased correct first choices from **4 to 8 of 12 faults**. All three configurations recognized the eight healthy controls.

I then froze the ranker and ran five fresh blocks of five cases each.

| Held-out condition | Decision | Cases |
| --- | --- | ---: |
| Backend stopped | Backend unavailable | 5/5 |
| Firewall blocked the call | Network policy denial | 5/5 |
| Network delay | Insufficient evidence | 5/5 |
| Healthy request | No fault | 5/5 |
| Healthy request during a denial on another port | No fault | 5/5 |

All five delays remained unresolved. The timing study used a separate experimental rule and a different set of faults. Its results are reported [separately](evaluation/README.md).

## How replay works

```mermaid
flowchart TD
    U[Upstream] -->|HTTP request| B[Backend]
    U --> E[Request outcome and health probes]
    B --> E
    E --> R[Rule-based ranker]
    G[Service dependencies] --> R
    F[Firewall counter changes] --> R
    R --> D[Ranked cause or abstention]
    D --> S[Evaluation]
    L[Experiment labels] --> S
```

The [replay code](diagnosis/benchmark_replay.py) evaluates each evidence configuration on the same requests. The evaluator checks predictions against labels after replay. Scores are [rule weights](docs/ranking.md), not probabilities.

## Verify the results

```bash
python3 -m evaluation.verify_results
python3 -m evaluation.verify_replay
python3 -m unittest discover -s tests -q
```

The first command prints the study totals. The second checks archived pilot predictions. A clean checkout skips two live tests and eight tests that require earlier local captures.

See the [evaluation notes](evaluation/README.md) for the case selection and timing measurements. The [live experiment guide](docs/experiments.md) covers the original two Docker faults and cleanup.

## Limitations

The services ran on one Linux host with one target request at a time. The firewall counter covers a service port. It cannot identify which request lost a packet. In a [synthetic replay](evaluation/README.md#can-a-drop-be-tied-to-one-request), one extra drop on the shared port changed all nine recorded delays from unresolved to policy denial. The same change on another port left every decision unchanged.

## Future work

I plan to start with two overlapping requests to the same backend port. If one request is delayed and the other is blocked, can the ranker tell which one the firewall affected?

I’ll compare the current counter-based rules with a version that matches Linux connection events to individual requests using distributed traces. The main measures will be how often the ranker blames a delay on policy, how often it abstains and how long it takes to reach a decision.

The next step is to repeat the comparison on a multi-node Kubernetes testbed with different request rates and service topologies. The [research roadmap](docs/research/RESEARCH_ROADMAP.md) describes the proposed controls and baselines.
