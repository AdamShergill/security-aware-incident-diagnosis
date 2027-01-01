# Reproducible live fault experiments (Phase 5)

The runner keeps the existing `upstream → backend` Compose topology. Both scenarios
use baseline readiness → controlled fault → measured evidence → strict diagnosis →
recovery verification. This operates on the repository's fixed local Compose
project and localhost ports; use only the authorized disposable development setup.
The services remain running and healthy afterward, rather than restoring an
initially stopped deployment. No application services or Python dependencies were
added.

## Prerequisites and safe checks

Use Python 3.12+, native Linux, a local Unix-socket Docker daemon, Docker Compose
v2, and available ports 18080/18081. The runner builds the existing images by
default; image downloads may need network access. The security scenario additionally
requires `sudo`, `nsenter`, `iptables`, and noninteractive sudo credentials. Remote
Docker contexts are refused. A local Docker Desktop VM is not sufficient for the
security scenario: host PID and in-container namespace identities must agree.

```bash
python3 -m diagnosis.experiments operational --dry-run
python3 -m diagnosis.experiments security --dry-run
python3 -m diagnosis.experiments operational --check
sudo -v
python3 -m diagnosis.experiments security --check
```

Dry-run prints the workflow without commands, Docker access, or filesystem writes.
Check performs read-only prerequisite checks; it does not validate successful
injection. `sudo -v` must run in the same terminal/session as the security runner.
The runner itself uses `sudo -n` and never requests or stores a password. A failed
preflight exits before creating a run or mutating the deployment.

## Run the scenarios

```bash
python3 -m diagnosis.experiments operational
python3 -m diagnosis.experiments security
# Equivalent wrappers:
bash scripts/run_operational_fault.sh
bash scripts/run_security_fault.sh
```

Use `--no-build` only when the existing images match the current services. Use
`--output /absolute/path` to select an artifact parent directory. Each run creates
a UTC/UUID directory with `mkdir(exist_ok=False)`; previous run evidence is not
overwritten. A repository-local advisory lock prevents concurrent runner workflows
from modifying this fixed Compose project. External commands do not honor that
lock; do not run other fault injectors concurrently.

The operational fault stops only the Compose backend. The runner verifies the
container is not running, the backend probe fails, and an upstream dependency
request returns 502. It restarts the backend in cleanup.

The security fault verifies an otherwise running backend, then inserts a single
OUTPUT DROP rule in the upstream network namespace, restricted to its shared
network's backend IPv4 address and TCP port 8080. The unique run ID is the rule
comment. The runner refuses existing matching TCP/8080 DROP counters that would
make attribution ambiguous. It captures counters before and after the failed
request, verifies direct backend health is still 200, and requires the real
pipeline to produce a supported matching diagnosis. No host-wide firewall command
is issued.

Before every namespace operation, the runner validates the original container ID
and PID, requires its namespace to differ from the host namespace, and compares
the host PID namespace reference against `docker exec`'s in-container network
namespace identity. PID changes, namespace changes, and inaccessible identity
checks fail closed.

## Artifacts and independent ground truth

```text
results/RUN/
  manifest.json             # Injection ground truth, identifiers, status, cleanup
  baseline.json             # Separate healthy baseline requests
  evidence/                 # Only measured fault evidence and capture metadata
    upstream-request.json
    upstream-request-status.txt
    upstream-request-capture.json
    backend-health-status.txt
    backend-health.json     # Absent when no response body exists
    backend-health-capture.json
    upstream-health-capture.json
    container-inspect.json
    containers-during-fault.txt
    service-logs.txt
    evidence-metadata.json
    iptables-before-request.txt   # Security scenario only
    iptables-after-request.txt    # Security scenario only
    firewall-precheck.txt         # Security scenario only
  diagnosis.json
  evaluation.json            # Independent expected/observed comparison
  recovery.json              # Both health probes and successful dependency request
```

The manifest records scenario, run ID, affected services, expected cause/category,
baseline/fault/recovery request IDs, container IDs, measured fault window, injection
checkpoint, observed fault checks, final status, and recovery/errors. Security runs
checkpoint the exact rule, PID, namespace and container before insertion. JSON
checkpoints are replaced atomically. On caught errors, partial artifacts and a
failed manifest remain available; failure is never reported as a passing run.

Only `evidence/`, the explicit selected request ID, and measured window bounds enter
`diagnose_capture()`. Expected cause/category and injection actions never enter
the diagnosis API. The evaluator reads ground truth only after diagnosis returns,
compares both cause and category, and checks association counts. Tests change the
manifest's expected answer and verify diagnosis remains unchanged.

Source log events retain their service-generated UTC timestamps. HTTP requests,
Docker snapshots, and firewall counter observations are bracketed with actual UTC
start/end times. The counter interval conservatively spans both snapshots. End
capture time is separately recorded as collection time. No event times are inferred
from file modification times or experiment expectations. Host and container clocks
must be sufficiently aligned; no clock-skew correction is applied.

Strict correlation uses the explicit capture window, starting before injection and
ending after log collection, and the fault response's request ID. Baseline and
recovery data are kept outside the fault evidence directory. Non-request health,
container, and firewall observations qualify through measured intervals and graph
relationships. Operational runs intentionally collect no privileged firewall
snapshots, and no backend JSON body exists for a refused connection; these become
explicit missing/excluded records. There is no legacy fallback for live runs.

To independently replay a run, copy its **measured** fault request ID and window
bounds from the manifest (never its expected answer):

```bash
python3 -m diagnosis results/RUN/evidence --correlation-mode strict \
  --request-id FAULT_REQUEST_ID --window-start WINDOW_START --window-end WINDOW_END
```

The runner and live tests verify outcome, expected cause/category, zero legacy
associations, and resolving evidence references. Inspect signed contributions and
limitations in `diagnosis.json`; a matching expected answer alone is not proof of
causal correctness.

## Recovery and failures

Cleanup is registered before a stop/insertion attempt. Python `finally` executes
for command failures, timeouts, Ctrl-C, and handled SIGTERM. Operational cleanup
starts the backend. Security cleanup deletes only the exact run rule and verifies
its absence using successful namespace reads plus rule checks. Loss of privileges,
a changed namespace, or failed deletion produces a failed manifest and nonzero
exit. A successful HTTP request cannot hide a cleanup failure.

Recovery verifies both service identity/health responses and a successful
end-to-end dependency request, with bounded HTTP timeouts and readiness retries.
All recovery responses and their request ID are preserved separately.

SIGKILL, host shutdown, or loss of Docker/privileges can prevent cleanup. If needed:

```bash
# Operational recovery:
docker compose start backend
curl --fail http://127.0.0.1:18081/health
curl --fail http://127.0.0.1:18080/request
```

For a security run, authenticate with `sudo -v`, then remove only the recorded rule
using the same namespace safety checks (replace the run path):

```python
import json
from pathlib import Path
from diagnosis.experiments import Firewall, command, ready

manifest = json.loads(Path("results/RUN/manifest.json").read_text())
saved = manifest["firewall"]
ids = manifest["container_ids"]
backend, upstream = json.loads(command(["docker", "inspect", ids["backend"], ids["upstream"]]).stdout)
fault = Firewall(upstream, backend, manifest["run_id"])
assert fault.pid == saved["pid"] and fault.namespace == saved["namespace"]
assert fault.rule == saved["rule"]
fault.attempted = True
fault.cleanup()
ready()
```

If identity assertions fail, do not redirect a saved PID or rule into the host
namespace. Inspect the original containers and current namespace before further
manual action. These recovery commands do not rewrite the failed run as passing.

## Automated and live integration validation

Ordinary discovery performs no live faults:

```bash
python3 -m unittest discover -s tests -v
```

Workflow tests mock Docker/HTTP/injection while running the real normalized loader,
strict correlation, ranking, evaluator, manifest, and artifact paths. Safety tests
cover host/changed/mismatched namespace rejection, exact-rule cleanup, failed
insertion, command/diagnosis errors, interruption, recovery failure, wrong service
readiness, unique directories, and ground-truth isolation.

Explicitly authorize both real local integration checks with:

```bash
sudo -v
COMP8800_LIVE=1 python3 -m unittest discover -s tests -p test_live_experiments.py -v
# Operational check alone, without sudo:
COMP8800_LIVE=1 python3 -m unittest discover -s tests -p test_live_experiments.py -k operational -v
```

Without that environment flag, the two live tests are skipped. Once enabled,
missing prerequisites fail the test; they are not silently skipped.

## Integration checks in CI

Pull requests run the offline checks only. Pushes to `main` and manual runs on `main` also run both live tests on a fresh Ubuntu runner after replay succeeds. The tests use the two Compose services on that runner. Each test checks recovery before the final workflow step removes the services. Raw captures stay on the disposable runner.

A successful CI run checks the two original faults on the runner. It does not repeat the matched pilot, the held-out blocks or the timing study.

## Original two-service runs

The paths below identify local captures from November 2026. The repository includes the [paired results](research/PAIRED_RESULTS.json). For a replay from a clean checkout, use the [matched evaluation](../evaluation/README.md).

The safe suite has **132 passing tests plus 2 opt-in live tests skipped**. The
explicit live operational test also passed, with fresh artifacts in:

`results/20261110T075622-operational-35ca6706def5/`

Its strict diagnosis ranked `backend_unavailable` at 110 heuristic points, with
6 confirmed, 2 missing/excluded, and 0 legacy associations. Fault observations
showed upstream 502, backend unreachable, and backend not running. Both health
checks and the end-to-end request succeeded after recovery. Evidence references
and rule totals resolved. Scores are not probabilities.

The completed live security run is recorded in:

`results/20261110T080930-security-44351cfe034d/`

Final Milestone 1 QA independently reproduced its strict diagnosis:
`network_policy_denial`, score 85, eight confirmed associations, zero legacy.
The baseline passed, the fault returned upstream 502 while the running backend
remained healthy (200), the exact rule removal was recorded, and all recovery
checks returned 200. The captured rule targeted only the upstream namespace and
backend TCP/8080 destination. Both completed runs replay deterministically,
including contributions and evidence references.

Additional limitations: this is a fixed two-service, single-host laboratory;
readiness requests create additional log events that must remain outside the fault
window; counters are indirect and scoped by the experiment, not per-request packet
traces; observation intervals are conservative brackets; and cleanup cannot be
guaranteed through uncatchable process/host termination.
