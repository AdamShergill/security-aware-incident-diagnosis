# Pilot experiment matrix for matched-incident-v1

Plan four independently reset blocks with one episode of each condition, for **20 scheduled episodes**. Reset the deployment and network state for each block. Reset again between episodes, keeping the block's workload seed and build constant. Start each episode with verified clean state, health and end-to-end readiness. Record host and session identity and treat same-host blocks as a limited replication design.

| Condition | Conceptual intervention | Planned primary observation | Negative control or oracle check |
|---|---|---|---|
| B | Stop backend after baseline | HTTP 502, backend stopped or unavailable | Path symptom with no applicable policy intervention |
| P | Scoped denial on target upstream → backend application traffic | HTTP 502, direct backend healthy | Independent target enforcement witness and verified policy scope |
| T | Scoped transport delay sufficient to exceed the existing dependency timeout, via non-policy network impairment | HTTP 502, direct backend healthy | Independent transport witness, policy state unchanged, and no attributable enforcement |
| H | Sham action with the same orchestration and telemetry schedule | Successful primary request and healthy endpoints | Healthy control with observable policy scope and no effective intervention |
| I | Policy activity confined to decoy traffic outside the application endpoint, with an actual observed counter increment | Successful primary request and healthy endpoints | Off-target activity and unaffected primary path independently verified |

The pilot design prefers a decoy destination port on the existing backend address. Its identity and positive counter must be distinguishable from the primary application's port. If that cannot be independently verified with the present topology and collector, defer I and the full pilot. An offline perturbation is a separate stress test and does not fill the measured I cell. Run the same harmless decoy attempt and telemetry collector in all five conditions. No new service is required by the design. The availability and attribution of a scoped non-policy delay and independent witnesses are pre-pilot feasibility gates.

## Proposed fixed schedule

Times below are target offsets from preassigned dispatch time `t0` on the monotonic clock. Record real UTC and monotonic bounds plus alignment uncertainty. Freeze tolerances and timeouts after a pre-pilot instrumentation check, before collecting the four blocks.

| Phase | Scheduled budget per episode |
|---|---|
| Preflight/reset | Fresh clean state, the same readiness checks and successful baseline request outside the evidence horizon. Refuse residual actions or failed readiness. |
| Action | Establish treatment or sham before the inference horizon starts. Verify action state independently. Maintain planned exposure through the decision cutoff, unless safety demands early cleanup. |
| Inference horizon | `[t0−2s, t0+6s]`, one scheduled primary call at `t0`, outer client deadline four seconds. Existing upstream backend timeout remains two seconds. Select the primary dispatch even if no request ID is returned. Log capture follows the same bounded horizon and cutoff. |
| Scheduled observations | Pre/post counter snapshots at approximately `−1s` and `+5s`. Direct backend health probes and container observations around `−0.5s` and `+4.5s`, captured under fixed deadlines before cutoff. Same decoy opportunity at `+0.5s` in every episode. No collection conditional on fault class or response status. |
| Oracle and cleanup | Same independent observer schedule across conditions, with its records held out. Remove trial state and verify clean runtime/network state. Check recovery by successful health and end-to-end requests outside the evidence horizon. |

The reference horizon is a design parameter, not a measured result. Instrumentation feasibility must show that probe timeouts and observer overhead can fit it without perturbing the primary workload. Freeze one tolerable jitter bound and one time-alignment uncertainty bound during that check. Log missed slots and exclude late evidence with a reason. Use a common cap and deterministic truncation for each stream. Any change after the schedule freezes requires a protocol amendment and a separate dataset revision.

## Assignment and dependence

Pre-generate a seeded schedule, hash it and seal condition assignment from inference. Randomize episode order in each block with constrained balance. Use four distinct positions for each condition across four blocks and minimize repeated ordered adjacencies when choosing among candidate schedules. Perfect position and carryover balance are unavailable with four blocks and five conditions. Record the candidate generation rule, seed, selected schedule and any deviations. Use a different workload seed per block and reuse that seed across its five conditions. All three methods replay every episode, so arm comparisons are paired within episode. Conditions are matched within block. Derived views, packets, requests and replays contribute no additional blocks.

## Noise and missingness matrix

Keep a pristine view and define deterministic derived views using registered seeds. Apply the same operational-source removal to all arms, including missing health or log data. Policy-only masks or perturbations are applied at the shared projection boundary before arm masks. Use separate runs of the analysis for each stressor.

- Remove policy observations entirely. Distinguish an unavailable policy sample from a verified zero or empty readable policy scope.
- Add off-port, wrong-edge, wrong-request or stale events. Check eligibility with their correct scope metadata.
- Add unrelated, concurrent positive deltas on the target edge without request provenance, and separately test explicit metadata misattribution. These deliberately stress attribution limits. Keep original label and mark the perturbation as synthetic.
- Perturb an interval across the fixed window boundary, or remove its timestamps. Test fail-closed filtering and coverage changes. Track all injected/rejected rows and realized noise budgets.

Apply stressors to all eligible parent episodes according to a rule fixed before scoring. Report unavailable perturbations with reasons. Keep measured I outcomes separate from derived noise results and keep all views together under the parent block.

## Stopping and release criteria

- **Before collection:** stop if reset, scoped observation, independent effect validation, symmetric sampling or exact cleanup cannot be verified during feasibility checks. Freeze schedules and thresholds only after those checks. Feasibility trials are development data.
- **During collection:** stop the batch on namespace drift, scope escape, unresolved cleanup, or failed recovery that prevents a clean reset. Preserve all attempted rows and mark unattempted slots. Invalid or incomplete observations are retained. No unscheduled replacement runs in v1.
- **End of pilot:** stop after the 20 planned slots or an earlier safety stop. Continue to confirmation planning only if at least three of four blocks have all five conditions valid, matched and complete under the frozen protocol, with verified recovery/cleanup and an independent oracle. Report even a failed feasibility outcome. Ranking accuracy is not a stop or promotion criterion. If the gate fails, revise the protocol and collect a separately identified pilot rather than reclassifying or topping up selected cases.
