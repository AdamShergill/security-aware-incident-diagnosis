# Incident ontology for matched-incident-v1

The unit is the scheduled primary dependency request in an intervention episode. A cause describes the mechanism affecting that request. Localization identifies a service or a directed communication edge. Category, mechanism, target and decision status are separate. Scope includes the endpoint/port and direction even though the pilot has one application edge.

| Mechanism ID | Category | Localized target | Oracle-only evidence required |
|---|---|---|---|
| `backend_unavailable` | `component_failure` | Backend service | Verified stop and runtime transition covering dispatch, failed independent backend availability check, matching primary impact, and no competing intervention. |
| `upstream_unavailable` | `component_failure` | Upstream service | Verified upstream unavailability and corresponding client effect. Common comparator candidate with no scheduled positive example in this pilot. |
| `network_policy_denial` | `policy_denial` | Upstream → backend application endpoint | Verified applicable active policy receipt, successful independent backend health check, and independent request-path witness linking target traffic to enforcement during dispatch. A counter increase without request attribution is insufficient for the oracle. |
| `non_policy_path_failure` | `non_policy_path_failure` | Same directed application endpoint | Verified transport impairment state, independent path timing or delivery witness for target traffic, healthy direct backend, and verified absence of a relevant policy change or enforced drop. A timeout alone is insufficient. |
| `no_fault` | `healthy` | No initiating component or edge | Expected successful primary dependency response plus independent health and path checks. A sham receipt or unrelated policy activity alone does not certify health. |

A successful request in the irrelevant-security condition has label `no_fault`. Oracle annotations separately record observed policy activity and its off-target endpoint. An irrelevant policy observation also remains irrelevant when paired with a real operational or non-policy failure in a derived replay view. Derived views inherit the original episode label.

All arms receive the same five output candidates. Ranking support and its evidence may differ. Use a dedicated healthy decision with a successful target and scoped supporting evidence. Healthy candidates must remain available on failure cases. Keep `ambiguous`, `insufficient_evidence` and `prediction_error` as decision states rather than causes. Missing policy telemetry cannot by itself support `non_policy_path_failure`. If the evidence leaves policy and non-policy mechanisms unresolved, return an abstention or a declared tie under the frozen scoring contract. Do not use a cause's prevalence or a zero-score tie-break as observed support.

## Adjudication

Use the scheduled condition to select required oracle checks. Validate effective action, endpoint, timing and target effect before confirming a label. Distinguish `valid`, `invalid`, and `unverified`. Confirmed no-effect and wrong-target trials have a separate impact/validation reason. Missing or conflicting oracle witnesses stay unverified unless a documented contradiction establishes invalidity. Record concurrent plausible causes as a compound or unresolved observation. The single-cause pilot retains these in the ledger and excludes them from the labelled primary cohort under the predeclared validity rule. An evaluator reviews disputed cases without arm predictions and records disagreement and final reason before the label join.

Oracle probes, independent path traces or scoped decision receipts must be separate observations from inference features. They may share the experiment clock and target identifiers for validation. No expected label, injection phase marker or adjudication reason is exported to an arm. If a trustworthy independent request-path witness is unavailable, mark the corresponding policy or path trial unverified and apply the pilot stop rule. [Benchmark specification](BENCHMARK_SPEC_V1.md)
