# R3B healthy-sham-only feasibility mode

The explicit `--healthy-only` flag enables the H-only feasibility path. The mode is implemented and covered by mocked regressions. Live execution remains a manual step.

## Proposed manual procedure

Use the same terminal in which pilot preflight has passed and privileged observation credentials are available.

```bash
python3 -m diagnosis.benchmark_pilot --healthy-only --dry-run --seed 17
python3 -m diagnosis.benchmark_pilot --healthy-only --preflight --seed 17

# Manual launch after reviewing the dry-run and preflight:
python3 -m diagnosis.benchmark_pilot --healthy-only --run --seed 17
```

The dedicated override publishes upstream on 127.0.0.1:18180 and backend on 127.0.0.1:18181. The runner verifies the configured and actual bindings, exact project/service identities, isolated bridge membership, endpoint IPs, namespaces, route, interface, clean queues and policy inventory. It reuses baseline and recovery readiness checks through the alternate ports. Existing milestone publications on 18080/18081 are outside the pilot project.

The schedule records `mode=healthy_only` and `execution_order=["H"]`. The seeded five-condition `order` is retained only to assign the same ledger positions as the matched block. B, P, T and I remain `not_attempted` with empty telemetry and unscored `not_run` decisions. No preparation, fault intent or action is executed for those four conditions. H receives the first build even when its ledger position is later than one.

## Safety boundary

H-only is enforced at runtime as well as in scheduling.

- Fault intents and actions for B, P, T and I are rejected before network operations.
- The namespace mutation helper is disabled.
- The lower-level namespace command API accepts exact read-only iptables, tc and route/interface queries, plus the fixed backend packet observer. Wrapping a write inside timeout cannot bypass this list.
- Fault-related Compose commands and direct stop/start operations are refused. The permitted mutating lifecycle consists of creating and resetting the verified disposable pilot project.
- Unexpected rule or fault state during H cleanup causes a refusal and a retained failure record. It does not invoke fault deletion as a fallback.

H-only issues no iptables or tc mutation commands. Docker project creation and removal still configure the project's bridge and published-port networking through Docker's normal daemon behavior. This mode does not certify byte-for-byte equality of the host's complete network state. Its isolation guarantees depend on the existing project ownership, port-conflict, container and namespace guards. The milestone artifacts and application definitions are preserved.

## Evidence and successful feasibility

H uses exactly the same eight evidence slots, timing, client timeout, marker and decoy opportunities, and independent observer schedule as the matched block. Both policy scopes are sampled symmetrically. A verified zero remains zero. Missing or invalid policy data remains explicit and the offline arms retain masked statuses as before.

Oracle-only data includes action readbacks, the independent direct health probe, ingress coverage marker and primary-path witness. The primary request and backend health must succeed, and the independent H adjudication must be valid, for the H-only command to complete successfully. Invalid or unverified health is retained and causes a failed feasibility return. Collection completeness remains separately reported. A valid healthy case can have incomplete diagnostic telemetry and still require investigation of its failed slots before a broader pilot.

The ledger retains all five condition rows, the complete H attempt, all arm diagnoses, oracle validity, telemetry completeness, recovery and cleanup. No candidate or scoring weight changes are made. H is scored through the existing explicit `no_fault` decision contract. A mismatch or abstention remains in the record.

## Review artifacts and recovery

Inspect the printed unique run directory. Check `schedule.private.json`, `attempts.private.json`, `episodes.json`, `oracle.private.json`, `predictions.json` and `evaluation.private.json`, along with H's private baseline, capture, oracle and recovery files. Raw private files contain local environment details and must remain outside model inputs.

Normal cleanup verifies unchanged queue/policy state, checks readiness and tears down only the recorded pilot project. If cleanup refuses or the process terminates, inspect recorded IDs and pending operations before manual recovery. Use the exact project from its schedule and both Compose files.

```bash
project=r3b-REPLACE_WITH_RECORDED_ID
docker --host unix:///var/run/docker.sock compose --project-name "$project" \
  -f compose.yaml -f compose.pilot.yaml ps -a
# After verifying that all listed resources belong to that recorded pilot:
docker --host unix:///var/run/docker.sock compose --project-name "$project" \
  -f compose.yaml -f compose.pilot.yaml down --timeout 3
```

The historical ledger retains any failure even after successful manual recovery. The [pilot safety audit](R3B_PRELIVE_SAFETY_AUDIT.md) and [isolation report](R3B_PILOT_ISOLATION.md) apply to this path.

Mocked tests cover selection, unchanged slots/timing, healthy scoring, missing security telemetry, preflight failure, invalid health, cleanup failure, guarded namespace reads, rejected writes, and isolated teardown. Dry-run verification performs no Docker access. Actual packet capture coverage, timing feasibility, host readback compatibility and live cleanup remain unverified until the manual H run.
