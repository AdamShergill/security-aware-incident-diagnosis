# R3B backend-only feasibility

Status: offline implementation ready for manual review; no live B execution performed in this change. This is a feasibility attempt, not a completed matched block or statistical experiment.

## Contract and safety

`--backend-only` is mutually exclusive with `--healthy-only`. It preserves the seeded full five-condition order and original positions; only B is in execution_order. H/P/T/I remain not_attempted, with no telemetry or scored predictions. All attempts receive unique directories, durable pre-action intent, failure records and the existing offline evaluation. Version r3b.block.v1 and the R3A projection remain unchanged; mode is backend_only. All eight slots, collection offsets, windows, five candidates, weights, masks and oracle isolation are unchanged.

The dedicated project uses both Compose files and ports 18180/18181. Baseline readiness requires upstream and backend health bodies and a successful dependency request. Existing project/port/bridge/namespace/route/interface checks remain mandatory. B-only allows exact project creation/reset and stop/start of the recorded full backend ID. Before stop/start it checks project/service ownership, configured publication, network mode, network ID and bridge ownership. Stop additionally rechecks the recorded backend PID/start time/namespace. No Compose service-name stop or foreign ID is permitted. Uncertain mutation outcomes latch a refusal of further automatic cleanup and teardown.

B-only rejects P/T/H/I intents/actions, all namespace mutation helpers, and every namespace command outside the exact read allowlist. iptables/tc writes, including cleanup fallbacks, are prohibited. Unexpected policy/queue state stops the attempt. Docker creation, stop/start and teardown still affect the disposable project's networking through Docker; this is not a promise of no Docker network activity. No milestone resource is an allowed stop/start target.

Independent oracle validity requires stopped backend readbacks before and after capture, primary HTTP 502 and a separate failed direct backend health probe. Unexpected healthy probes, successful primary requests or spontaneous recovery invalidate B; missing witnesses leave it unverified. Planned condition alone supplies no label. Oracle files, intent, manifest and raw filenames do not enter inference. Valid wrong predictions remain scored. Capture completeness, diagnosis accuracy, recovery and cleanup remain separate.

Upstream policy snapshots still occur at identical offsets on both target and decoy scopes. Successfully verified empty rules/counters yield measured zero. Read failures yield missing/invalid telemetry, never fabricated zero. Stopped-backend ingress is unavailable; its observer opportunity and missing status remain recorded privately. B validity uses its independent stopped-state/direct-probe checks rather than pretending packet coverage succeeded.

Cleanup verifies unchanged upstream policy/queue/filter/interface state, restarts only the checked backend ID, verifies bounded service/request readiness, and tears down only the verified project. Cleanup failure preserves the project for manual review; recovery failure remains recorded even if later project teardown succeeds. Exceptions/interruption fail the selected feasibility command and retain all ledger rows.

## Manual commands

Run from the repository in the authorized local terminal. These are proposed commands; only dry-run was executed during preparation.

```bash
python3 -m diagnosis.benchmark_pilot --backend-only --dry-run --seed 17
sudo -v
python3 -m diagnosis.benchmark_pilot --backend-only --preflight --seed 17
# Only after reviewing preflight and accepting a disposable pilot backend stop:
python3 -m diagnosis.benchmark_pilot --backend-only --run --seed 17
```

Review the printed unique directory: schedule, attempts, episodes, oracle, predictions, evaluation and private baseline/action/capture/post-action/recovery artifacts. Require baseline success, B validity, upstream impact, eight explicit slots, independent oracle, arm outcomes, successful recovery/cleanup/reset and four unattempted conditions. A process exit alone does not prove completeness or prediction correctness.

For interrupted recovery, first ensure pending daemon operations are quiescent. Inspect the recorded project, container IDs and bridge membership. Never reuse a stale PID. After verifying ownership, inspect and remove only that disposable project:

```bash
project=r3b-REPLACE_WITH_RECORDED_ID
docker --host unix:///var/run/docker.sock compose --project-name "$project" -f compose.yaml -f compose.pilot.yaml ps -a
# After verifying exact recorded IDs and no foreign bridge members:
docker --host unix:///var/run/docker.sock compose --project-name "$project" -f compose.yaml -f compose.pilot.yaml down --timeout 3
```

Do not flush firewall rules or delete host queues. If identity is uncertain, stop for manual inspection. Keep the failed directory unchanged after recovery.

## Offline verification and remaining gates

Safe suite: 227 passed, two opt-in live tests skipped (229 discovered), including 15 new B regressions. Tests cover good selection and prediction, misleading health, unexpected recovery, preflight refusal, interruption, uncertain stop/cleanup refusal, recovery failure, missing security, readonly allowlist, rejected network writes and wrappers, exact ID/namespace lifecycle checks and foreign service refusal. Existing isolation tests cover ports, foreign project resources and configured readiness endpoints.

Preserved H replay still has all eight slots, zero target/decoy counters, valid no_fault and three correct arms. Its directory hash remains b2a3a99f833c4ae3d3a86a4d23d64ee2188d0096bf42e9b1f87add289ee3ca8e. Failed H hash remains 15fd2380cd51dbdd16a7d061459b0b19a5e8cf2e1e709ac2933a8672faa67218. Hashes cover sorted relative filenames followed by contents. Milestone checksum and both original strict fixture/capture verifications passed.

PASS at code/mock level: selection, guarded scope, independent labels, failure retention, unchanged evaluator and recovery checks. UNVERIFIED live for B: stop/restart behavior, stopped-container Docker metadata shape, route/readback compatibility during stop, actual timing, direct probe transport behavior, restart readiness and teardown. The previous H success establishes collection feasibility on that host, not B validity. Trusted dedicated host, no concurrent operator changes, check/use races, lost sudo credentials, SIGKILL and host/daemon failure remain limitations. No live, privileged, or Docker operation was performed in preparation; no ranking weights or milestone artifacts changed.
