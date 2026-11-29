# R2 matched incident benchmark specification v1

Status is **design proposed, pilot unexecuted**. The identifier is `matched-incident-v1`. Freeze a protocol revision and capture/scoring implementation hashes before issuing a schedule. Changes to labels, cohort rules, evidence budgets, or primary metrics require a versioned amendment and separate reporting. The preserved milestone captures are regression inputs. Pilot cases will be collected into a new namespace and receive fresh opaque IDs.

**Question.** Under a common operational evidence budget, does adding scoped policy telemetry improve cause-category decisions for target requests with the same external HTTP 502 symptom? How often does it cause false policy attribution on non-policy failures and successful requests? A secondary contrast toggles dependency ranking with the same operational inputs and fixed graph scope.

The first pilot keeps the existing Compose caller and backend, their shared network, and the upstream's two-second backend timeout. It estimates feasibility on one application and host. The fault types, decision targets and validity witnesses are specified in the [ontology](INCIDENT_ONTOLOGY.md). The [matrix](EXPERIMENT_MATRIX.md) specifies the proposed schedule and stop rules, and the [evaluation plan](EVALUATION_PLAN.md) defines denominators.

## Data and separation

| Stage | Required versioned records |
|---|---|
| Planned block | Opaque block and episode IDs, randomized slot, workload seed, image/collector hashes, timer settings, schedule hash. Condition mapping is sealed for inference. |
| Attempt ledger | One immutable row per scheduled slot, including failed preflight, no-effect, interrupted and unattempted slots. Record reason codes, observation intervals, source completeness, and the independent states below. |
| Oracle store | Intervention and read-back receipts, independent effect witnesses, validation probe outcomes, adjudication record, expected category and localization. Keep operation times, names and arguments outside the diagnosis view. |
| Capture store | Immutable source observations, collector receipts and hashes, including empty observations and source errors. Preserve raw data for audit with restricted access. |
| Evidence store | Allowlisted, request-scoped projections with opaque IDs, relative times, normalized endpoint and counter scope, and source availability. Store hashes and provenance mapping. The mapping back to raw paths stays outside inference. |
| Evaluation store | Per-episode, arm and view predictions, support references, score and timing, followed by oracle joins and block-level paired differences. Prediction exceptions become explicit rows. |

The ledger records **intervention validity**, **target impact**, **telemetry completeness**, **oracle label availability**, **recovery**, **cleanup**, and **diagnostic outcome** independently. An effect can be verified, contradicted, or unverified. Impact can match the target symptom, leave the request healthy, differ from the planned symptom, or be unobserved. Completeness is per source and sample slot. Recovery is measured service behavior. Cleanup is verified absence of trial-specific state. A valid miss or incomplete capture remains in the ledger even if cleanup also fails. Source outages become explicit availability states and abstentions remain scored on valid labelled cases.

## Symmetric evidence budget

All conditions use the same build, target route, timeout, seeded request schedule, observation horizon and collectors. Sample the same operational streams and the same firewall counter scope in each scheduled slot, including controls. For the first pilot the inference budget is one scheduled target request with its application events, two backend state reads, two direct backend health probes and two scoped policy snapshots. The latter bracket the same fixed window segment. A fixed decoy attempt is made in every episode. Its actuator receipts and effects stay in the oracle store. Scheduled collection applies to failures and successes.

Record observed source row counts, bytes, collection time, privilege requirements, and any dropped records. Budgets constrain scheduled opportunities and the source-specific payload limits, with fixed truncation and accounting. Different causal outcomes can naturally produce different numbers of events. An empty readable policy scope or verified zero delta is an observed negative under declared coverage. Timeout, parser failure, counter reset and unavailable scope are missing or invalid. A positive counter requires an identifiable source endpoint, destination endpoint/port, rule token and bracketed interval. Snapshot success alone does not establish enforcement coverage.

Use the client dispatch schedule for target selection before observing response status. No retrospective choice of the most diagnostic request or injection-aligned window. Admit eligible typed observations collected by the decision cutoff with event times inside the horizon or fully contained intervals. Request events must match the target token. Preserve receipt uncertainty and exclude timestamps that cannot be placed reliably. Retain scope distinctions for other port, flow or request. The benchmark uses the same eligibility filter before masking the graph and policy features used by each arm.

## Conflicts in the current design

| Current behavior | Consequence and v1 resolution |
|---|---|
| `experiments.py` uses an expected diagnosis match and a 502 check as pass criteria. | A research collector must write the episode before inference and retain valid misses. Keep successful controls and off-signature outcomes in the attempt ledger. |
| Firewall collection is security-only. The reader assumes one matching TCP/8080 DROP rule. | Schedule reads for every case, represent readable empty and unobserved separately, and preserve rule/endpoint scope with multiple tracked observations. Never map every counter to the target edge. |
| The paired evaluator derives a duration-dependent window from a captured response and assumes one failed-request format. | Bind the target and fixed horizon to a scheduled dispatch, including failed or missing replies. Keep source collection cutoffs and request errors explicit. |
| The scorer expects a ranked fault. The candidate set omits non-policy path impairment. | Score an explicit healthy decision on controls and include a non-policy path candidate in every arm. Keep abstention distinct. See the ontology. |
| Enforcement activity can contribute to the engine's failure flag even on an otherwise successful target. | Scope failure and healthy decisions to the target. A positive unrelated counter is a negative control, including cases where metadata causes accidental association. |
| A stopped backend may fail fast while a blocked path times out. | Match client status and run schedule. Preserve real duration and report an overlap/latency-masked sensitivity analysis. An apparent classifier gain from duration alone is a confound to investigate. |
| The operational ablation shares topology-scoped evidence and candidates. | Interpret it as a ranking-only toggle. A graph-free acquisition comparison is outside v1. |
| Current validity measurements include the same counter and health evidence used in prediction. | Use oracle-only witnesses for intervention and target effect, with their own receipt paths and collection schedule. Policy counters in inference are supporting observations. |

## Minimum software changes for a later phase

1. Add a new benchmark entry point with a versioned schedule, reset/cleanup state machine, separate oracle verifier and attempt ledger. Reuse readiness and namespace safeguards from [the existing runner](../../diagnosis/experiments.py). Keep Milestone 1 commands and artifacts intact.
2. Add adapters for one independently verifiable transport impairment, a sham action and an off-target policy activity. Use the existing isolated topology. Prove that these mechanisms and their cleanup can be independently observed before beginning pilot collection.
3. Add a symmetric collector and scoped counter reader, then export fixed-horizon typed observations with availability and provenance. Keep raw receipts out of the projection and retain distinct missing/zero semantics. Reuse common timestamp and evidence validation.
4. Extend the offline evaluator through an explicit versioned protocol. Add common candidate and healthy-decision support, validity/completeness joins, per-arm failure rows and paired block summaries. Register deterministic replay masks. Validate symmetry, wrong-prediction retention, oracle isolation, denominator logic, reset errors and preservation of historical replay.

Prioritize an offline schema and fake-collector ledger test before live adapters. The no-fault dry path and all replay checks can be built before requesting a separately authorized pilot. [Paired evaluator](../../diagnosis/paired_evaluation.py)
