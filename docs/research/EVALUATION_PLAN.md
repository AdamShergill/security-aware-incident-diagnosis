# Evaluation plan for matched-incident-v1

The pilot is a feasibility and failure-analysis study. There are four planned reset blocks and up to 20 episodes, with 12 planned fault episodes and eight controls. These are planned denominators. The [matrix](EXPERIMENT_MATRIX.md) governs admission and stopping. The [ontology](INCIDENT_ONTOLOGY.md) governs labels.

## Comparisons and denominators

| Arm | Inputs and ranker |
|---|---|
| O | Common operational projection. Same public candidate scope and base rules. Disable dependency propagation and its temporal contribution. |
| D | Same operational projection and base rules. Enable dependency propagation and its temporal contribution. |
| S | Same dependency-aware method as D plus eligible scoped policy telemetry. |

Freeze features, candidate universe, thresholds, ties, abstention semantics and code hashes before scoring. Common eligibility and an identical candidate set constrain all comparisons. O is topology-scoped and graph-blind only with respect to the toggled ranking contributions. D versus O estimates a ranking ablation. S versus D measures the added modality and its decision rules together. Acquisition overhead and additional telemetry are reported separately. A simple shared-input comparator should also be frozen for pilot error analysis, such as direct health plus failed-call evidence with explicit abstention for indistinguishable path symptoms. If implementing the comparator is deferred, limit claims to the three within-ranker ablations.

**Primary metric** is the paired difference S minus D in exact top-1 **cause-category correctness** on validated, labelled B/P/T cases with the planned upstream 502. Give equal weight to each fault condition within a block and each complete matched block. A complete primary block has a valid labelled symptom-matched case for each of B/P/T. Missing model evidence, a prediction exception or abstention is a miss. Capture completeness and recovery do not gate the accuracy denominator. The stricter completeness/recovery requirement is a pilot feasibility gate only. Report excluded or incomplete blocks, and an additional per-condition view over all eligible cases, including those from incomplete blocks. Never include only cases where all methods issued predictions.

Report signed paired indicators and discordant counts for D minus O and S minus D. Show each block, aggregate descriptive counts, and block-level differences. With four planned blocks, no significance test, power claim or confidence claim is warranted. Future confirmation sizing should use observed discordance, cluster dependence and a prespecified meaningful difference. Label the two milestone episodes as development examples outside pilot denominators.

## Secondary measures

- Exact top-1 mechanism and component/edge localization. Report a joint mechanism-and-target hit when the oracle provides both. Category correctness and localization are separate columns. For supported candidate lists, compute Top-3 and reciprocal rank. Exclude zero-support padding and preserve the list length. For abstention or prediction error use a miss and zero reciprocal rank under the prespecified decision-conditioned metric.
- False security attribution is a policy decision on a validated non-policy case. Report separate numerators and denominators for B, T, H and I, plus pooled counts. Controls earn a correct healthy decision only through an explicit `no_fault` output. Record abstention and false fault alarms separately. Include policy recall, a category confusion table with an abstention/error column, decision coverage, and error among emitted decisions.
- Report the attempt funnel by condition and block. Show scheduled, attempted, valid, invalid, unverified, impact match, complete capture, recovery and cleanup as independent fields. Include missingness reasons per source and the number of still-scored valid cases with incomplete evidence. Never infer an invalid injection from a wrong diagnosis.
- Record source observations and bytes, projection time, and wall-clock replay processing time on a controlled host. Counterbalance arm replay order or use isolated timed repeats with fixed warm-up and randomized order. Keep timing repetitions within the same case. Report collection overhead, privileges, and timing variability separately from algorithm time. Avoid interpreting timing differences caused by caching, workload drift or timeout duration as algorithm improvements.
- Report the latency-only baseline and a replay masking direct response duration, while retaining the same eligibility and matched cases. Preserve strict time windows and use a declared transformation of duration features. Describe residual duration cues in event timing. Compare noisy views to pristine within episode and report rejection rates, decision changes, false policy attribution, and coverage loss. Synthetic noise does not estimate population prevalence.

## Audit and leakage checks

1. Keep receipts, validation probes, label manifests, intervention state, raw rule comments, case names and scheduling order outside ranker inputs. Freeze projections before joining the oracle. Label or filename permutation and opaque identifier substitution should leave projected facts and predictions unchanged, ignoring declared local ID remapping.
2. Require an input inventory per arm with equal operational rows and eligibility. Verify masking does not change operational identities, timestamps, availability or truncation. Inspect condition-dependent row counts, slot success, raw path leaks, and policy scope presence. Symmetric collection creates equal observation opportunities while retaining real outcome differences.
3. Use readable empty counters as observations only under verified scope coverage. Test missing, malformed, stale, wrong-scope and concurrent same-edge records. Check that all evidence references resolve to the exact view replayed. Keep ground-truth linkage external to the diagnostic runtime.
4. Lock code/configuration and store oracle decisions before opening predictions for evaluation. Preserve predictions from valid misses and exceptions. For pilot development, document any changes after seeing outcomes. Reserve separate held-out blocks and a different application family for later confirmation.

Success means the protocol yields auditable matched cases, defensible denominators and informative disagreement across arms. Accuracy improvement remains an empirical question. [Benchmark specification](BENCHMARK_SPEC_V1.md)
