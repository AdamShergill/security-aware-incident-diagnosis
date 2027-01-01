# Offline paired evaluation of Milestone 1 captures

This historical comparison requires two local capture directories that are excluded from Git. The [saved output](PAIRED_RESULTS.json) is available for inspection. For a clean checkout, use the [matched evaluation](../../evaluation/README.md).

With the original captures in place, run from the project root.

```bash
python3 -m diagnosis.paired_evaluation
python3 -m unittest discover -s tests -q
```

The evaluator prints JSON. It defaults to the two preserved live captures. Explicit run-directory arguments let reviewers replay relocated copies. The regression tests require the preserved captures and explicitly skip when they are absent. This is a development replay using selected, successful captures. It supplies a check of the evaluation design and descriptive within-case differences.

## Inputs and eligibility

Each case is read once into a common in-memory projection. The fixed scope is the upstream caller, backend dependency, and their directed edge. These are public benchmark constants. The three candidates are upstream unavailable, backend unavailable, and policy denial on that edge. All arms use the same candidates, thresholds, and case denominators. The existing loader maps the milestone file schema into typed observations. Raw artifacts remain the source of record.

- Require exactly one valid captured response identity with a measured request interval. Use that request and its interval padded by five seconds at either end for every arm. The symmetric padding is a design choice for this replay, which used already inspected development captures. Treat it as fixed here and predeclare or vary it on later data. The envelope has lookahead and makes this a retrospective, request-conditioned task.
- Admit only known signal/source/service combinations, valid typed measurements and in-window event times or fully contained intervals. Application signals must match the selected request. Health/container observations and policy intervals may be unlabelled by request. A policy counter requires a measured interval. Collection time alone cannot establish eligibility.
- Reject missing, malformed, unrelated and out-of-window observations with shared exclusion counts. Missing counters remain absent. An unavailable request anchor yields abstention on every arm. Validity is evaluated independently, so a valid incident with missing prediction evidence remains a miss.
- Export only a closed schema of measurements. Replace log payloads with an event-presence flag and rebase event times to a common clock origin. Replace request IDs and evidence IDs with stable local tokens. Raw filenames, source paths, rule comments, run IDs, error strings, manifest metadata and label fields are absent from the ranker view. Retain operational evidence IDs when policy is masked. References in the report resolve to projected rows, with original provenance retained in the preserved captures.
- Predict all cases before opening any manifest. The scorer reads expected labels after prediction. Capture names are added only to the output ledger. This is a program boundary for trusted local artifacts. It does not make source-dependent missingness, instrumented topology, or preselected failing requests blind.

| Arm | Ranking configuration |
|---|---|
| Operational only | Health, container, response and application event observations. Dependency propagation and its timing contributions are disabled. |
| Operational + dependencies | Same observations, with dependency propagation and its timing contributions enabled. |
| Operational + dependencies + security | Same dependency-aware ranker with eligible enforcement deltas added. |

The two operational arms share the benchmark topology scope and candidate definitions. This is an ablation of topology use in ranking within a fixed scope. It does not test topology-free acquisition or graph-discovery performance. Policy candidates remain in all arms, but the existing policy rule requires enforcement plus failed communication to reach a decision. The operational arms can abstain on ambiguous path symptoms. An improvement from adding policy telemetry does not isolate algorithm quality from access to an extra modality.

## Oracle and scoring

The evaluator records validity, prediction correctness, and recovery separately. The retrospective validity check uses the baseline, recorded action timing, measured upstream 502, and mechanism-specific observations. A backend stop requires a stopped container and failed direct backend probe. Policy denial requires a running healthy backend, an intervention record, and a positive matching counter delta. A missing or malformed validity record is unverified. A recorded conflicting observation can make the case invalid. The historical runner's pass flag and historical diagnosis are unused. Recovery probes, recorded recovery confirmation and cleanup are separate fields. Valid wrong predictions and valid cases with recovery failures remain in the ledger.

Some measurements used for validity also support prediction. The labels come from intervention records, with recorded corroboration. The captures do not support independent per-request packet attribution or a blinded external oracle. Policy collection was conditional on intervention, so the added-evidence arm can exploit modality availability and the original symptom filtering. There is no matched healthy-backend non-policy path fault or sham in this dataset.

- **Top-1** checks the emitted cause against the expected cause. **Classification correctness** checks the emitted category. Abstentions count as misses for valid labelled cases.
- **Top-3** checks the first three supported candidates for a ranked decision. A supported candidate meets the existing minimum score threshold. Zero-support padding and outcome markers cannot earn credit. This is a thresholded Top-3 with three possible causes, so it provides little resolution here. An abstention is a miss.
- **False security attribution** is a policy decision on a valid labelled non-security case. Its denominator is one here. It is inapplicable on true security cases.
- **Processing time** uses elapsed monotonic nanoseconds. Shared projection time includes loading all capture modalities. Per-arm time includes masking, correlation, ranking, and output preparation. Timings exclude oracle reads, scoring, JSON serialization and live collection. Report each measurement and signed paired differences. Fixed order, caching and timer noise prevent latency comparisons from two cases.
- Invalid, unverified or unlabelled cases retain predictions with null accuracy metrics. Paired differences use added arm minus prior arm per incident and remain null where scoring is unavailable.

## Descriptive replay

| Arm | Operational decision | Security decision | Top-1 / Top-3 / category hits | False policy decisions |
|---|---|---|---|---|
| Operational only | backend_unavailable, 80 points | Abstain | 1 / 1 / 1 of 2 | 0 of 1 |
| Operational + dependencies | backend_unavailable, 110 points | Abstain | 1 / 1 / 1 of 2 | 0 of 1 |
| Operational + dependencies + security | backend_unavailable, 110 points | network_policy_denial, 85 points | 2 / 2 / 2 of 2 | 0 of 1 |

Both captures were valid under the retrospective checks and both recorded successful recovery. Dependencies change the operational score by 30 without changing correctness. Adding policy evidence changes all three correctness indicators by +1 on the security capture and by 0 on the operational capture. These are paired observations on the same two cases, with no significance or generalization claim. The JSON record includes per-arm timing, support and contradiction references, projected evidence, validity and cleanup fields, and paired differences. [Paired replay record](PAIRED_RESULTS.json)

The [matched pilot](../../evaluation/README.md#matched-pilot) extended this comparison to four reset blocks with additional controls.
