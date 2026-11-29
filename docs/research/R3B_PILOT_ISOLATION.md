# R3B pilot environment isolation

The pilot now uses a dedicated Compose override and alternate host publications. This change addresses the occupied milestone ports observed during Gate 1.

| Property | Milestone | R3B pilot |
|---|---|---|
| Compose inputs | Original `compose.yaml` | Original file plus `compose.pilot.yaml` |
| Host upstream | 127.0.0.1:18080 | 127.0.0.1:18180 |
| Host backend | 127.0.0.1:18081 | 127.0.0.1:18181 |
| Application endpoint | backend:8080/data | backend:8080/data |
| Compose project | incident-prototype | Fresh r3b UUID-derived project |
| Bridge | incident-prototype_incident-net | Project-specific incident-net |
| Container identity | Preserved existing IDs | IDs inspected after a later authorized creation |
| Results | Preserved milestone runs and archive | Unique results/r3b/project directory |

`!override` replaces the base publications, preventing Compose's normal merge from retaining the milestone ports. The host's Compose 2.40.3 successfully rendered exactly one TCP publication per service on 18180 and 18181, with a project-specific bridge. Preflight requires this exact merged shape, the declared internal service ports, the dependency URL and timeout. The original Compose file is unchanged.

The runtime reads both host TCP listeners and Docker publications. The latter detects NAT publications even when no userland socket is listening. Conflicting loopback, wildcard or mapped loopback binds fail closed. Unreadable or malformed inventory also fails. This check runs before preflight privilege validation and immediately before episode preparation. Docker binding enforcement remains necessary for a process that acquires a port between inspection and creation.

After creation, service identification requires the inspected project's labels, exact actual host port bindings in both Docker configuration and runtime state, and the dedicated network. Existing namespace, endpoint, interface, queue, policy and cleanup guards remain active. Baseline readiness, capture health requests, the primary request and recovery all use the alternate port constants. Backend stop/start continue to use exact inspected pilot container IDs. Every Compose operation, including reset, passes the override and the explicit pilot project. Foreign containers or bridge resources prevent teardown.

## Read-only verification performed

- The alternate ports were available in the host listener and Docker publication inventories.
- Merged configuration used only 18180/18181, preserved the backend:8080 endpoint and two-second timeout, and named the sample project's own bridge.
- No R3B deployment was present.
- Existing milestone upstream/backend IDs, running states, start times and port bindings were identical before and after checks.
- The milestone archive checksum passed.
- Full preflight reached the sudo check, which failed because this execution session had no cached credentials.

This verifies configuration and availability at inspection time. Pilot-specific container IDs, namespaces, packet capture, qdisc/filter readback and live recovery still await a separately authorized deployment. Source-level safety and symmetric collection tests remain mocked.

## Review commands

```bash
python3 -m diagnosis.benchmark_pilot --dry-run --seed 17
docker --host unix:///var/run/docker.sock compose \
  --project-name r3b-0123456789abcdef \
  -f compose.yaml -f compose.pilot.yaml config --format json
python3 -m diagnosis.benchmark_pilot --preflight --seed 17
```

Authenticate in the execution terminal if the final read-only command requires it. The proposed block launch command remains `python3 -m diagnosis.benchmark_pilot --run --seed 17` after manual review. It schedules all five conditions. This task performed no launch or network mutation.

For later manual recovery, use the exact recorded project and verified pilot IDs with **both** Compose files. Follow the ownership and pending-operation checks in the [pilot recovery guide](MATCHED_INCIDENT_PILOT_R3B.md). The original milestone project is outside that recovery scope.
