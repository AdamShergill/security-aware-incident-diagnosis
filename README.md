# Security-Aware Distributed System Incident Diagnosis

A proof-of-concept prototype developed for BCIT COMP 8800 — Major Project 1.

## Overview

Distributed applications can produce similar symptoms when failures originate from different causes. For example, an upstream service may return HTTP 502 because a dependent service has stopped running or because a network security policy prevents communication.

This prototype investigates whether evidence collected from multiple sources can distinguish between operational failures and network-security disruptions.

**Prototype research question:**

Can a lightweight evidence-correlation and rule-based diagnosis engine distinguish between operational service failures and network-security disruptions using application logs, health checks, container state, and network telemetry?

The prototype runs a two-service application using Docker Compose and processes incident evidence to generate ranked root-cause hypotheses.

## Architecture

The prototype contains:

- **Backend service:** An HTTP service providing application data and health checks.
- **Upstream service:** An HTTP service that requests data from the backend.
- **Docker Compose:** Runs the services on an isolated bridge network.
- **Evidence collection:** Captures HTTP responses, service health, container state, firewall counters, and application logs.
- **Correlation engine:** Associates application events using request IDs.
- **Diagnosis engine:** Evaluates the collected evidence using deterministic rules and produces ranked root-cause hypotheses.
- **Command-line interface:** Generates structured JSON diagnosis reports.

The diagnosis engine operates on captured evidence rather than continuously monitoring running services.

An explicit directed service graph models `upstream → backend` (caller → dependency). The CLI loads `config/dependencies.json` without Docker and includes the validated topology in reports. See [the dependency graph API and configuration](docs/dependency-graph.md) for traversal semantics, validation, and `--graph` usage. Graph loading itself does not change diagnosis scores; Phase 4 ranking now uses the graph explicitly.

Explainable dependency-aware ranking evaluates initiating component failures and directed network paths using health, propagation, temporal order, failed calls, enforcement activity, and contradictions. Scores are heuristic points. See [ranking rules, evidence policy, and ambiguity](docs/ranking.md).

Temporal and service-aware correlation selects evidence before ranking. The CLI defaults to labelled legacy compatibility for the original undated captures. Use `--correlation-mode strict`, `--request-id`, and explicit `--window-start` / `--window-end` UTC bounds for strict correlation; ambiguous requests require selection. See [correlation semantics and capture metadata](docs/correlation.md).

## Requirements

For core evidence replay:

- Linux, macOS, or Windows with a compatible Python environment
- Python 3.12 or later

For running the containerized application:

- Docker Engine
- Docker Compose v2
- Available localhost ports `18080` and `18081`

For reproducing the network-security experiment:

- Linux host
- `curl`
- `nsenter`
- `iptables`
- `sudo` privileges sufficient to modify firewall rules inside the isolated Docker container network namespace

The Docker images use `python:3.12-slim`.

The prototype's Python diagnosis modules use the Python standard library. The full test suite and experiment verifier currently require Unix `fcntl`; live namespace experiments require native Linux.

## Quick Start — Evidence Replay

Evidence replay is the simplest way to demonstrate the diagnosis engine and does not require running Docker containers.

From the project root, run:

```bash
python3 -m diagnosis tests/fixtures/operational
```

The highest-ranked hypothesis should have the cause:

`backend_unavailable`

Run the security incident:

```bash
python3 -m diagnosis tests/fixtures/security
```

The highest-ranked hypothesis should have the cause:

`network_policy_denial`

Both commands output JSON reports containing evidence records and ranked hypotheses.

Previously generated validation reports are available in:

- `validation/operational.json`
- `validation/security.json`

## Run the Containerized Application

Build and start the services:

```bash
docker compose up -d --build
```

Inspect container status:

```bash
docker compose ps
```

Check backend health:

```bash
curl http://127.0.0.1:18081/health
```

Check upstream health:

```bash
curl http://127.0.0.1:18080/health
```

Trigger a dependency request:

```bash
curl http://127.0.0.1:18080/request
```

Under normal operating conditions, the upstream service should communicate successfully with the backend.

## Live Operational and Network-Security Experiments

The shared workflow runs baseline readiness, a controlled fault, fresh evidence
collection, strict diagnosis, and verified recovery against the existing local
Docker Compose application.

```bash
python3 -m diagnosis.experiments operational --dry-run
python3 -m diagnosis.experiments operational --check
python3 -m diagnosis.experiments operational

# In the same terminal, authenticate before the namespace-scoped security run:
sudo -v
python3 -m diagnosis.experiments security --check
bash scripts/run_security_fault.sh
```

Each run creates a unique directory under `results/`, preserving evidence and
keeping expected cause/category in a separate manifest. Live runs require strict
UTC correlation and compare diagnosis with independent injection ground truth.
Cleanup restores the backend or removes the exact namespace-scoped rule, then
verifies both health checks and an end-to-end request.

See [experiment prerequisites, artifacts, live tests, and recovery](docs/experiments.md).
Both operational and security live runs passed, including strict temporal
correlation and recovery. Final QA replays the preserved captures independently;
a fresh privileged run requires credentials in the current terminal. Saved
fixture replay remains available through the Quick Start commands above.

## Automated Tests

From the project root, run:

```bash
python3 -m unittest discover -s tests -v
```

The test suite covers evidence normalization and validation, malformed and missing inputs, timestamp boundaries, repeated observations, event correlation, container-state parsing, firewall-rule matching, and incident diagnosis.

See [the normalized evidence schema](docs/evidence-schema.md) for field contracts, observation states, timestamp semantics, provenance, and compatibility changes.

## Prototype Validation Results

Two controlled incident scenarios were evaluated using previously captured evidence.

| Scenario | Expected top diagnosis | Observed top diagnosis | Result |
|---|---|---|---|
| Backend service failure | `backend_unavailable` | `backend_unavailable` | PASS |
| Network-security disruption | `network_policy_denial` | `network_policy_denial` | PASS |

The historical validation reports each contained six evidence records. Current reports also include explicit missing-artifact records; see the normalized evidence schema.

The network-security scenario included these observations:

- Upstream HTTP response: `502`
- Backend healthy: `True`
- Increase in firewall DROP counter: `2`

The historical results demonstrate that the prototype distinguished the two recorded incidents. Phase 4 preserves those supported top causes with explainable scoring; the historical scores and evidence counts are not current ranking contracts.

These results do not establish accuracy across arbitrary distributed systems or previously unseen incident types.

## Limitations

- The prototype uses a small, controlled two-service application.
- Diagnosis is based on deterministic rules rather than machine-learning models.
- Only two incident scenarios have been formally evaluated.
- Evidence is processed in batches rather than through a live streaming pipeline.
- The network fault experiment requires Linux networking tools and privileged access.
- Some experiment scripts depend on the default Docker Compose container names.
- The prototype provides a command-line JSON interface rather than a graphical dashboard.

## Cleanup

Stop and remove the Docker Compose containers:

```bash
docker compose down
```

The generated files under `results/` remain available locally and are excluded from Git.

## Project Status

This repository contains a working COMP 8800 technical feasibility prototype with reproducible evidence fixtures, automated regression tests, and recorded diagnosis validation results.

## Milestone 1 Submission

See [final QA](submission/milestone1/QA_REPORT.md), [technical summary](submission/milestone1/TECHNICAL_SUMMARY.md), and [reproducible demonstration](submission/milestone1/DEMO.md). The exact submission inventory is in `submission/milestone1/FILES.txt`; captured evidence remains unchanged.
