# R3B single-block pilot infrastructure

**Status: implementation and mocked validation complete. Live feasibility awaits manual review.** The pilot command implements `r3b.block.v1` for the [matched incident benchmark](BENCHMARK_SPEC_V1.md). One invocation schedules five episodes. The four-block confirmation plan and its balance constraints remain separate. Use this first block to assess feasibility, source completeness, scope verification and independent path witnesses.

## Manual review and commands

The proposed host is native Linux with the local Docker Unix socket, Docker Compose, and trusted system installations of sudo, nsenter, iptables, iproute2, GNU timeout, tcpdump and Python. The pilot merges `compose.yaml` with `compose.pilot.yaml`, replacing host publications with 127.0.0.1:18180 for upstream and 127.0.0.1:18181 for backend. Internal ports remain 8080. The override uses Compose's `!override` support, which is validated by rendering the merged configuration. Milestone services may continue using 18080/18081. Preflight and preparation refuse overlapping host listeners or Docker publications on the pilot ports. The pilot uses its own randomly named Compose project and recreates only that project's services between episodes. Image IDs must stay fixed after the first build. Docker may need to download build dependencies.

The dry-run prints the order, seed, Python version, windows and collection slots. It does not call Docker or write files. Preflight checks the local daemon, rendered Compose topology, alternate loopback bindings, host listener and Docker publication conflicts, trusted executable paths and noninteractive privilege availability. It performs no injection and creates no project or result directory. It cannot verify that a future isolated namespace can use the required kernel modules.

```bash
python3 -m diagnosis.benchmark_pilot --dry-run --seed 17

# In the authorized local lab terminal after reviewing this protocol:
sudo -v
python3 -m diagnosis.benchmark_pilot --preflight --seed 17

# Proposed manual execution of one block after approving the above:
python3 -m diagnosis.benchmark_pilot --run --seed 17
```

Use `--output /absolute/path` to select a parent directory. Each run creates a fresh private directory under the parent. Without `--run`, the command cannot launch containers or inject faults. A successful process exit indicates that collection reached the end of the schedule without a stop condition. Read the separate validity, completeness, recovery, cleanup and accuracy fields before drawing conclusions.

For the first H-only feasibility check use `--healthy-only` with dry-run,
preflight and run. The execution plan then contains only H and the other ledger
conditions remain not attempted. See the [H-only procedure](R3B_HEALTHY_SHAM_FEASIBILITY.md).

## Interventions and independent witnesses

| Condition | Mechanism | Oracle checks |
|---|---|---|
| B | Stop only the backend container of the pilot project. | Verify stopped runtime state before and after capture, a separate direct backend probe failure, and primary 502. |
| P | Add one uniquely marked OUTPUT DROP rule in the upstream namespace for backend IPv4 and TCP/8080. | Exact rule readback, healthy independent backend probe, unique in-flight upstream socket, backend SYN observer with an ingress coverage marker, and absence of the target SYN at the backend during the bounded capture. The prediction counter is unnecessary for this validity decision. |
| T | Add an owned priority queue and a transport delay child on the dedicated upstream link. A destination IPv4 and TCP/8080 classifier selects the delay band. Ordinary traffic uses the default band. | Verify policy state is unchanged, the scoped queue/filter is active, and a backend SYN for the independently observed in-flight socket arrives after the measured failed response, outside the clock uncertainty band. Direct backend health remains successful and primary response is 502. |
| H | Follow the same orchestration with no fault mutation. | Verify healthy endpoints, clean policy/queue state, and a successful primary request with backend ingress. |
| I | Add an exact rule only for decoy TCP/18082. | Verify healthy application traffic and its backend ingress, a decoy attempt that failed without decoy ingress, and a positive decoy counter delta. Retain the counter with off-target scope. |

T changes packet timing rather than enforcing a security rule. The same healthy-backend HTTP 502 signature can occur in P and T. The default ranker still has the five-candidate vocabulary and existing weights. It may abstain for T, which is a scored miss on a valid labelled case.

The observer collects bounded SYN headers in the backend namespace. It accepts absence as evidence only with a pre-dispatch marker, a successful bounded observation, and zero reported kernel drops. Socket/packet matching is by source port within the isolated single-request workload. These witnesses corroborate a controlled mechanism and path effect. The policy oracle does not observe a kernel per-packet verdict. The independent observations are withheld from replay features. I additionally checks the counter increase because observed activity defines that control.

If a scope, time, or independent witness cannot be established, the oracle records an unverified case. A contradictory observation can make the case invalid. The pilot does not promote a planned condition to a label merely because the actuator returned success. A valid label remains independent of ranker output, capture completeness and cleanup outcome.

## Scheduling and artifacts

The seed determines episode order. The schedule records the chosen order, source hashes, slot tolerances, and a hash of the recorded plan. The workload is a fixed primary request plus identical decoy and coverage-marker opportunities across conditions. It uses the existing two services. The schedule records both Compose files and host port bindings. Readiness, the primary request, direct backend health and recovery use the pilot bindings. The common inference window is −2 to +6 seconds about scheduled dispatch. The primary client timeout is four seconds, the existing upstream timeout is two seconds, and T proposes three seconds of transport delay. The independent observer continues past the inference cutoff to close its capture. The intervention remains active until capture completes. The proposed jitter tolerance is 250 ms and the clock drift bound is 50 ms. Real feasibility may require a versioned amendment before multi-block collection.

Every attempted episode has the same eight telemetry slots: primary response, matched application outcome, two backend state readings, two direct health probes, and target/decoy deltas derived from the same two policy snapshots. Observed zero is distinct from missing or invalid. The offline arms apply masking after eligibility, with identical operational IDs. An out-of-window sample remains auditable and cannot enter ranking. A failed response without an application request ID can still supply a primary HTTP/transport result, with the application event slot missing.

| Artifact | Contents |
|---|---|
| `schedule.private.json` | Seed, order, settings, project and source hashes |
| `attempts.private.json` | All scheduled slots, checkpoint phases, failures, validity reasons and resets |
| `e…/intent.private.json` | Exact recovery intent, namespace identity, container IDs, rule or queue scope |
| `e…/capture.private.json` and other private files | Raw measurements, observer metadata, action readbacks, baseline and recovery |
| `episodes.json` | R3A-compatible sanitized evidence with opaque IDs |
| `oracle.private.json` | R3A-compatible independent labels and recovery/cleanup states |
| `predictions.json` | Offline arm predictions and evidence-slot references before the oracle join |
| `evaluation.private.json` | Joined run-level scores and paired differences |

The ranker receives the same closed R3A projection as before. Oracle fields, action markers, packet witnesses, raw rule comments, error text, and paths stay private. Raw data includes local container/network identifiers and application logs. Share the sanitized projection and reviewed results. A block with an invalid trial, an abstention or a capture error can continue after verified cleanup and reset. A scope or recovery failure stops the block and leaves subsequent slots marked unattempted.

To replay a completed block independently:

```bash
python3 -m diagnosis.benchmark_replay BLOCK_DIRECTORY/episodes.json BLOCK_DIRECTORY/oracle.private.json
```

## Safety and recovery

The runtime pins the Docker endpoint and verifies the isolated project, service IDs, bridge membership, route and namespace identity. The privileged wrapper rechecks the entered network namespace before executing its system binary, including a refusal of the host namespace. The mutation receipt is checkpointed before applying a rule, queue or backend stop. Policy reads require the expected OUTPUT inventory. The queue path accepts a clean noqueue baseline and adds its own hierarchy. Cleanup verifies the exact rule or owned queue/filter scope before removal and checks the clean baseline afterward. The runtime then verifies application health and tears down the pilot project for the next reset.

On interrupted cleanup, retain the stopped block and private intent. Do not resume or reuse the schedule directory. Review the recorded project and service IDs. Verify the currently listed containers belong to that exact disposable pilot project before tearing it down. A failed or timed-out mutation may have left a daemon operation pending. Wait for operations to quiesce and inspect the exact project, recorded container IDs and bridge members before manual teardown. Destroying the verified isolated project releases its namespace-local state once its owners exit:

```bash
# Replace with the exact project from schedule.private.json after checking its IDs.
project=r3b-REPLACE_WITH_RECORDED_ID
docker --host unix:///var/run/docker.sock compose --project-name "$project" -f compose.yaml -f compose.pilot.yaml ps -a
docker --host unix:///var/run/docker.sock compose --project-name "$project" -f compose.yaml -f compose.pilot.yaml down --timeout 3
docker --host unix:///var/run/docker.sock compose --project-name "$project" -f compose.yaml -f compose.pilot.yaml ps -a
```

If ownership or project identity is uncertain, stop for manual inspection. Avoid a host firewall flush, broad queue deletion, or reusing a recorded PID for recovery. A failed cleanup remains failed in the historical ledger even if later manual recovery succeeds.

## Safety review findings and remaining gates

Mocked tests cover the five-condition schedule, durable pre-mutation intent, independent path validation, identical slot inventory, legitimate zero deltas, invalid and missing observations, valid diagnostic misses, namespace drift, exact cleanup, late/absent witnesses, preflight failure, interrupted execution, and retention of unattempted slots. The dry-run was exercised without host operations. The original Milestone 1 verifier and archive checksum passed.

Host-specific risks remain. Kernel qdisc/classifier availability, iproute2 JSON readback, iptables formatting, observer start/stop timing, Docker output latency, clock alignment and packet/sock correlation all require manual feasibility validation. Readback differences fail closed. The scoped delay filter follows iproute2's class and key representation. [iproute2 flower implementation](https://github.com/iproute2/iproute2/blob/main/tc/f_flower.c)

A verified empty OUTPUT scope is a zero only for that declared policy coverage. It does not certify absence of other possible enforcement layers. Single-request correlation assumes a dedicated lab with no concurrent external workload on the project. A process crash, host failure, lost privileges or a readback/use race can prevent cleanup. A single block supplies feasibility observations, with no significance or generalization claim.

The [pre-live safety audit](R3B_PRELIVE_SAFETY_AUDIT.md) records the guard changes and remaining live verification gates.

The [alternate-port isolation report](R3B_PILOT_ISOLATION.md) records read-only verification alongside the running milestone services.

For B-only backend-stop feasibility, use the mutually exclusive `--backend-only` selection. Only B executes; full randomized ledger positions remain intact. See [B-only safety and manual procedure](R3B_BACKEND_FEASIBILITY.md).
