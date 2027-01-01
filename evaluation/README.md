# Evaluation notes

The [pilot](#matched-pilot) and [held-out runs](#held-out-runs) use the same five conditions. The [timing study](#when-did-the-connection-arrive) replaces the stopped backend with a slow one and tests a new rule. Its cases stay separate.

## Matched pilot

Each block contains a backend stop, a policy denial, a transport delay and two healthy requests. One healthy request coincides with a denial on an unrelated path. That control checks whether a busy firewall is enough to trigger a false alarm.

The four scheduled orders used seeds 17, 1, 43 and 192. For each request the replay engine varies the evidence it can see. A fault counts as correct when the known cause ranks first. Abstentions count as misses. A healthy case requires a no-fault decision.

| Evidence | Backend stop | Policy denial | Delay | Healthy |
| --- | ---: | ---: | ---: | ---: |
| Operational | 4/4 | 0/4 | 0/4 | 8/8 |
| Operational and dependencies | 4/4 | 0/4 | 0/4 | 8/8 |
| Operational, dependencies and policy | 4/4 | 4/4 | 0/4 | 8/8 |

All three configurations use the same graph to select relevant services and evidence. The operational baseline disables propagation and temporal-order scoring for service candidates. Enabling those rules changed no first-choice counts on this single dependency. This comparison cannot tell us how the ranker would perform without topology information.

The [evidence directory](evidence/) includes early attempts and a repeated seed 43 for regression checks. Only the four `block-seed-*.json` files enter the table. The direct-health and masked-policy comparisons in the main README were developed after inspecting seed 17.

## Held-out runs

Seeds 12041 through 12045 each contributed one fresh block. The verifier checks the [frozen source hashes](../config/mp1-confirmation-sha256.json), replays the measurements and checks each episode against the [evaluation labels](confirmation-labels.json). The labels record validity, impact, reset, recovery and cleanup. The private collection logs are excluded, so replay cannot independently establish what fault was injected.

The acceptance criteria covered two faults. At least four of five cases for each had to receive the right top-ranked cause. Each cause maps to a fixed class, so a correct cause also gives the correct class. At most one backend stop could be attributed to security. The ranker identified all five stops and all five denials, with zero false security attributions on stops. It returned no fault for all ten controls and abstained on every delay.

The [acceptance record](confirmation-results.json) contains the ten primary cases. [The verifier](verify_results.py) checks all 25. Changing a frozen source file will fail the historical check. Use the original revision to reproduce these results before evaluating a new ranker.

## Would a simpler rule work?

Run `python3 -m evaluation.baselines` to replay the comparisons below. I added the last two rules after examining the results. The 25 cases were held out for the original ranker. They are development data for these new rules.

| Method | Pilot faults correct | Held-out faults correct | Held-out controls correct | Held-out abstentions |
| --- | ---: | ---: | ---: | ---: |
| Caller status and backend probes | 4/12 | 5/15 | 10/10 | 10 |
| Operational scoring | 4/12 | 5/15 | 10/10 | 10 |
| Operational scoring with dependency rules | 4/12 | 5/15 | 10/10 | 10 |
| Frozen ranker with policy counters | 8/12 | 10/15 | 10/10 | 5 |
| Health checks and a drop counter | 8/12 | 10/15 | 10/10 | 5 |
| Same rule with elimination | 12/12 | 15/15 | 10/10 | 0 |

The simple rule uses the [direct health checks](../diagnosis/pilot_comparison.py). When a 502 coincides with healthy backend probes, it checks for a positive drop count on the backend port. If the counter does not establish a denial, it abstains. This matched every first choice and abstention from the full ranker across all 45 cases. The experiment shows the value of the counter here. It leaves the benefit of weighted ranking unresolved.

The elimination rule makes one extra assumption. Given a 502, a healthy backend and an observed zero drop count, it chooses a non-policy path failure. That guess works because the original fault set leaves only one possibility. On the three slow-backend trials in the separate timing study, it blamed the network all three times at the four-second cutoff. The conservative rule abstained on all three. Neither rule treats a missing counter as zero.

## What the comparison controls

The [ranker](../diagnosis/paired_evaluation.py) can name an unavailable service or a policy denial. The original candidate list has no non-policy path failure. The policy rule requires enforcement evidence, which the two operational configurations cannot see. Their misses on denials and the frozen ranker's misses on delays follow from the rules. The comparison measures what changes when this implementation receives a counter. It cannot establish that other operational methods would fail.

The [audit tests](../tests/test_methodology.py) change case IDs, block IDs, positions, slot names and observation order on copies of all 45 cases. The ranker receives identical evidence after those changes. Removing both counters reproduces the dependency baseline. The evaluator reads labels separately. These checks cover direct leakage through the replay inputs. The validation procedure still selects cases with the intended HTTP response, and both validation and diagnosis observe backend health. The timing observer and validator also see the same underlying connection event.

There are four pilot blocks and five held-out blocks on one host. The cases have distinct IDs and measurement records, but they share services, collection code and fault definitions. The seeds vary order. They do not sample new deployments. Counts here describe repeatability on this workload. A future comparison should freeze the simple rules first, keep whole blocks together and reserve unseen fault types and topologies for testing.

## Reading the run records

The [original experiment runner](../diagnosis/experiments.py) checks one fault and its recovery. Its pass condition includes agreement with the expected diagnosis. The [matched pilot](../diagnosis/benchmark_pilot.py) keeps the whole schedule, including missed diagnoses and attempts that never started. A completed block can contain a failed capture. Check each case before counting it.

The [pilot runtime](../diagnosis/pilot_runtime.py) checks that it still owns the resources before removing them. If an operation times out and its effect is unknown, the runtime leaves the project in place for inspection. A failed cleanup stops the block.

For timing trials, `valid` describes the intervention and observed response. Both the score report and decision history also require the two cutoff predictions, an empty collector error list and recorded success for cleanup, recovery and reset. An incomplete trial marked valid stops the report so that its missing evidence is visible.

## Can a drop be tied to one request?

The unrelated denial in the healthy control uses port 18082. The backend uses port 8080. A drop on the other port is easy to exclude. A counter shared by several requests to port 8080 gives no indication of which request lost a packet.

To test how much that distinction matters, run `python3 -m evaluation.counter_sensitivity`. It reuses the four pilot delays and five held-out delays. It changes one counter in memory and leaves the request, logs and health measurements alone.

| Counter change | Unresolved | Policy denial |
| --- | ---: | ---: |
| Original measurements | 9 | 0 |
| One extra drop on port 18082 | 9 | 0 |
| One extra drop on port 8080 | 0 | 9 |

The extra drop on the shared port satisfies the same rule as an actual denial. These synthetic edits show what can change the decision. They cannot estimate how often unrelated drops occur in live traffic. The nine reused delays are separate from the nine fault trials below.

A live follow-up could run two requests against the same backend port, delay one and block the other. The key measurement would be how often the ranker attributes the blocked request's drop to the delayed request.

## When did the connection arrive?

A healthy probe can succeed while a particular request is still waiting for the backend. To distinguish time spent reaching the backend from time spent processing the request, I recorded when the first matching TCP SYN reached the backend.

The [Linux observer](../timing_study/connection_backend.py) uses kernel receive timestamps. The [join](../timing_study/connection.py) matches the client and server addresses and ports to a request ID. Replay waits until both records have reached the collector. An ambiguous mapping yields no match.

If a 502 is still unexplained and the earliest matched arrival is more than 50 ms after the caller failed, the experimental rule reports a non-policy path failure. The experiment label identifies delay as the specific cause. A missing SYN alone cannot establish that diagnosis.

Three fresh blocks (2, 7 and 101) each included a denial, a slow backend, a transport delay and one healthy control. Seed 83 was used for development. The caller timeout was two seconds.

| Evidence | Faults explained at response | Four seconds later |
| --- | ---: | ---: |
| Operational and dependencies | 0/9 | 0/9 |
| Add policy counters | 0/9 | 3/9 |
| Also include application timestamps | 0/9 | 6/9 |
| Also include connection timestamps | 0/9 | 9/9 |

All three controls were correct at both cutoffs. The extra time includes collection latency. In seed 2 the first supported path diagnosis appeared 1.097 seconds after the caller failed.

```bash
python3 -m evaluation.demo_timing
python3 -m timing_study.stress_connection
```

The second command demonstrates a failure mode. If the observer misses the first SYN and a later event is incorrectly matched, the rule can briefly blame the network for slow backend processing. This synthetic check gives no estimate of how often that happens. See the [per-block timings](../timing_study/results/REPLICATION.md).
