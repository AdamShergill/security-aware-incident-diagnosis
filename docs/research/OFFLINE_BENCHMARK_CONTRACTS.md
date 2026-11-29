# R3A offline benchmark contracts

This contract implements the offline portion of [matched-incident-v1](BENCHMARK_SPEC_V1.md). It supports the five common candidates in the [incident ontology](INCIDENT_ONTOLOGY.md) and preserves the earlier Milestone 1 evaluator as its own protocol.

```bash
python3 -m diagnosis.benchmark_replay episodes.json oracle.json
```

The command writes a deterministic JSON ledger to standard output. It reads episodes and completes all arm predictions before opening the oracle file. No execution times are included in this ledger because the contract tests replay determinism. Timing measurements belong in a separately versioned evaluation step.

## Versions and records

Each input document contains exactly `schema_version`, `protocol` and `records`. The protocol is `matched-incident-v1`. Unknown versions, extra keys, duplicate JSON keys or IDs, duplicate block positions, and malformed record structures fail with a validation error. Represent invalid or unavailable source measurements explicitly in a well-formed telemetry row. Malformed benchmark documents cannot establish a trustworthy attempt ledger.

| Identifier | Record |
|---|---|
| `r3a.episodes.v1` | Scheduled attempts and sanitized telemetry slots |
| `r3a.telemetry.v1` | Nested slot schema, fixed by the episode version |
| `r3a.oracle.v1` | Externally adjudicated validity, impact, cause, activity, recovery and cleanup |
| `r3a.candidates.v1` | Common candidate IDs, categories and localization targets |
| `r3a.outcome.v1` | Decision status, supported ranking and evidence references |
| `r3a.ledger.v1` | Attempt, source and arm states, oracle join, metrics and paired differences |

A semantic change to required fields, accepted values, eligibility, candidate scope or scoring requires a new version of the affected contract and explicit compatibility handling. V1 does not perform automatic migration. Changing data under a frozen protocol requires a separate dataset revision. Do not feed a historical manifest or the Milestone 1 replay JSON directly to the R3A CLI.

### Episode input example

This is synthetic contract data for a healthy control. The small slot set illustrates the format. It does not meet the full R2 collection budget.

```json
{
  "schema_version": "r3a.episodes.v1",
  "protocol": "matched-incident-v1",
  "records": [
    {
      "episode_id": "e101",
      "block_id": "b1",
      "position": 1,
      "execution": "completed",
      "telemetry": [
        {"slot":"t1","kind":"request_status","status":"observed","value":200,"scope":"target","port":null,"start_us":0,"end_us":150000,"collected_us":150000},
        {"slot":"t2","kind":"backend_health","status":"observed","value":true,"scope":"service","port":null,"start_us":4000000,"end_us":4100000,"collected_us":4100000},
        {"slot":"t3","kind":"policy_drop_delta","status":"zero","value":0,"scope":"shared","port":8080,"start_us":-1000000,"end_us":5000000,"collected_us":5100000}
      ]
    }
  ]
}
```

Episode, block and slot identifiers use the indicated prefix followed by digits. Positions are 1–5. A partial block is valid input. Include each scheduled slot using `not_attempted`, `preflight_failed`, `completed`, `interrupted` or `capture_failed`. Unattempted and preflight-failed rows have no telemetry and yield `not_run`. The remaining states replay whatever observations are available.

| Telemetry kind | Observed value | Scope |
|---|---|---|
| `request_status` | HTTP integer or 0 for transport failure | `target` or `other` |
| `dependency_result` | Boolean success/failure | `target` or `other` |
| `backend_state` | `running` or `exited` | `service` |
| `backend_health` | Boolean | `service` |
| `backend_probe_status` | HTTP integer or 0 for transport failure | `service` |
| `policy_drop_delta` | Nonnegative integer, with destination port | `target`, `shared` or `other` |

The fixed topology has an upstream/backend edge on port 8080. A positive counter on another port or in `other` scope is retained in the ledger and excluded from inference. A shared counter on port 8080 supplies weak attribution evidence under the existing ranker. Its scope cannot establish which request was blocked.

Measured times are integer microseconds relative to scheduled dispatch. Ordered observation and collection times must fit the inclusive window from −2 to +6 seconds to enter replay. Target request observations cannot precede dispatch. A counter uses a positive-length interval. `observed` represents a measured value and `zero` a verified zero policy delta under the producer's declared coverage. A readable empty covered policy scope can be exported as zero after verification by the producer. `missing`, `invalid` and `masked` use null value and time fields. The arm mask retains the original capture status in the ledger. An excluded observation retains its eligibility reason.

Capture completeness describes the slots declared by the input. A timed, measured off-target slot can be complete even when it is ineligible for diagnosis. An attempted episode with missing, invalid, masked, late or empty telemetry is incomplete. The contract cannot detect omitted planned slots without a schedule manifest. R3B must supply that inventory and enforce the symmetric R2 budget.

### Oracle input example

```json
{
  "schema_version": "r3a.oracle.v1",
  "protocol": "matched-incident-v1",
  "records": [
    {
      "episode_id": "e101",
      "condition": "H",
      "validity": "valid",
      "impact": "healthy",
      "cause": "no_fault",
      "policy_activity": "none",
      "recovery": "passed",
      "cleanup": "passed"
    }
  ]
}
```

The condition is B, P, T, H or I. Validity is `valid`, `invalid` or `unverified`. Impact is `http_502`, `healthy`, `off_signature` or `unobserved`. Cause is a common candidate ID or null. Policy activity is `none`, `target`, `unrelated`, `mixed` or `unknown`. Recovery and cleanup independently accept `passed`, `failed`, `unknown` or `not_applicable`. Missing oracle rows stay null in the ledger. Extra oracle rows for unscheduled episodes are rejected. The contract records external adjudication. It does not derive validity or confirm a label from the condition name or from model evidence.

## Decisions and ledger

Replay sends only typed evidence and the arm's switches to a ranker. It regenerates evidence IDs from the admitted values and timing, with separate operational and policy sequences. It does not forward schedule IDs, source paths, raw payloads, oracle fields or slot names. The output maps each evidence ID back to its source slot. This is an allowlisted data boundary for trusted local code. It does not sandbox arbitrary ranker code.

The default adapter reuses the previous ranking logic and weights. Its healthy decision requires an observed successful target request or dependency result, direct backend health support, and no admitted conflicting failure observations. Counter activity alone does not override a successful target. The adapter exposes the non-policy path candidate through the common vocabulary but provides no new positive support for it. A ranker plugged into the Python replay API can emit that candidate using the same output contract. The current default may abstain on a healthy backend with an unexplained path symptom.

An outcome has a status, an ordered supported candidate list, and resolving evidence IDs. `healthy` emits `no_fault`, `ranked` emits a supported fault leader, and `ambiguous` and `insufficient_evidence` abstain. A ranker exception or malformed output produces a `prediction_error` row with a bounded error code. Error text is excluded from the ledger. Support and ordering are ranker responsibilities. The contract checks candidate identity, list consistency and reference resolution.

Score all attempted, valid, labelled rows even when evidence is incomplete or recovery/cleanup failed. Wrong predictions, abstentions and prediction errors are misses. Other rows retain predictions and null metrics. Top-1 and thresholded Top-3 use the emitted supported list. Category and target are scored separately. Target correctness is inapplicable for healthy labels. False security attribution is applicable on non-policy labels and false fault alarm on healthy labels. Signed paired differences compare adjacent arms and remain null if the metric is inapplicable. R3A records these rows. The block-balanced cohort, feasibility gate and timing analysis in the [evaluation plan](EVALUATION_PLAN.md) remain later work.

R3A tests use synthetic contract data to exercise positive, negative and malformed cases. They establish replay and scoring behavior. The live pilot, independent oracle witnesses and symmetric collection remain unimplemented.
