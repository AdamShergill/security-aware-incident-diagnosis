# Explainable dependency-aware ranking (Phase 4)

The ranking engine evaluates possible initiating component and network-path
failures. A service reporting many errors is not automatically the cause. Scores
are deterministic heuristic points, not probabilities, calibrated confidence,
or proof of causation. Original fixture root-cause names remain supported; the
old fixed scores are superseded by the explicit policy below.

## Inputs and separation

```python
report = diagnose(incident_id, correlation_result, graph, allow_legacy=True)
```

`diagnosis/correlation.py` selects request/service/time-compatible observations.
`diagnosis/classification.py` maps valid source observations into facts, and
separately classifies the final incident outcome. `diagnosis/engine.py` evaluates
candidate rules and ranks scores; it does not discover request windows or learn
weights. The CLI passes the complete `CorrelationResult` and graph to ranking.

The engine revalidates the correlation envelope and respects original exclusions;
a forged confirmed status cannot rescue an out-of-window or unrelated record.
Invalid, missing, excluded, null-valued, unrelated, and policy-disallowed records
cannot contribute. Accepted evidence retains original IDs, identities, UTC times,
validation issues, and provenance. Full excluded-record decisions remain in the
CLI's `correlation` object; report `evidence` contains accepted observations.

The old `diagnose(incident_id, evidence_list)` call remains an explicit legacy
compatibility adapter: it loads the default graph, selects an unambiguous request,
uses the upstream caller and a bounded derived window, then correlates in legacy
mode. For other affected callers use the CorrelationResult API. The adapter does
not silently choose among multiple requests.

## Facts and candidates

Component facts come from container and service-health observations, not arbitrary
error text. Application dependency failures/successes and application HTTP outcome
artifacts identify communication facts when an endpoint is known. Firewall DROP
deltas identify enforcement activity on a directed edge; booleans, negative
counters, invalid data, and arbitrary application messages are not enforcement.

Candidates include `<service>_unavailable` for each relevant graph node and
`network_policy_denial` for each relevant directed edge. Network components are
named `caller → dependency`. Candidate names are generated from graph identities;
no fixture request IDs, timestamps, root-cause lookup tables, or expected scores
are encoded.

A failed component reachable downstream can explain communication failures aimed
at it or an intermediate dependency. Repeated caller failures are symptoms unless
direct component observations support an initiating cause. Topological depth
alone contributes nothing. Cycles do not grant a depth bonus or infinite traversal.

## Signed rule contributions

Each rule fires at most once per candidate. All matching evidence references are
retained; repeated observations do not multiply points. Each contribution names
the rule, signed points, IDs, explanation, and confirmed/legacy support status.
The score is exactly the sum of contributions, including negative contradictions.

| Component failure factor | Base points |
|---|---:|
| Observed stopped container | +60 |
| Explicit unhealthy component | +40 |
| Failed health probe | +20 |
| Healthy component observation | −40 |
| Direct failure can explain caller-to-dependency symptoms | +20 |
| Confirmed failure ends at/before caller symptom starts | +10 |
| Only confirmed symptom-before-failure ordering is observed | −10 |

A probe alone is below the support threshold because failure may reflect the
path or probe mechanism rather than a stopped component. Component health
contradictions remain visible rather than selecting the last record.

| Network-path policy factor | Base points |
|---|---:|
| Matching enforcement **and** failed communication | +65 |
| Healthy dependency, after the above conjunction is satisfied | +20 |
| Confirmed enforcement ends at/before failed communication starts | +10 |
| Unhealthy/stopped dependency or failed probe competing with path attribution | −30 |
| Successful communication on the same directed edge | −40 |

A positive counter alone, a healthy backend alone, and even a counter plus health
without a failed call receive no positive network-policy points. Enforcement and
failed calls must name the same explicit graph edge and survive correlation.
Independent health strengthens policy attribution but is not mandatory; its
absence yields an explicit limitation. Even with all factors, a DROP counter
does not prove which request was blocked, the policy's intent, or causation.

Temporal factors compare parsed UTC instants/intervals. A cause interval must end
at or before a symptom starts to earn ordering support. Overlap does not prove
precedence. Collection timestamps never supply ordering. Reverse ordering weakens
initiation rather than making a later failure impossible. Any observed confirmed
precedence suppresses the reverse-order penalty; mixed histories remain a
limitation of the simple rules.

## Confirmed and legacy policy

Confirmed observations receive full rule weight. A rule that needs legacy
association receives 75% of its base weight, truncated toward zero (for either
sign). All prerequisites of conjunctions must have confirmed witnesses for full
weight; alternative repeated observations do not dilute a confirmed fact. Rule
references can include legacy alternatives while the rule's prerequisite has a
confirmed witness. The original per-record status is available in correlation.
Temporal-order points use confirmed observations only. Reports and affected
candidates state when legacy support was used. `allow_legacy=False` removes
legacy associations entirely before ranking.

Legacy mode remains the CLI default to replay the original incomplete captures;
`--correlation-mode strict` excludes undated observations upstream. Old fixture
scores of 90 are historical prototype outputs, not acceptance targets for Phase 4.

## Ordering, outcomes, and ambiguity

Candidates sort by descending score, then cause and component identifiers. Rule
references sort by evidence ID. Accepted observations retain correlation's
chronological order. Input order and duplicate signal volume cannot break ties.
The support threshold is 40 points; competing supported candidates within 10
points produce an ambiguous outcome. These thresholds are declared heuristics.

`report.outcome` is separate from candidate scoring:

- `ranked`: a supported leader without unresolved component/communication conflicts
  or a close supported competitor.
- `healthy`: at least one associated healthy/successful observation and no observed
  failure/enforcement fact. This means observed health only, not global health.
- `ambiguous`: healthy and failed component observations coexist, failed and
  successful calls coexist on a scored policy edge, or supported leaders are close.
  Recovery, intermittency, and conflicting measurements are not silently resolved.
- `insufficient_evidence`: no supported initiating explanation, including empty
  evidence, caller-symptom-only evidence, and enforcement-only evidence.

For compatibility, non-ranked outcomes also appear as a leading hypothesis marker
with zero points and an explicit marker explanation; the scored candidates remain
visible below it. Markers are not root causes. Candidate fields include component,
dependency explanation, supporting/contradicting IDs, contributions, and limitations.

## Limits

Weights and outcome thresholds are hand-chosen research heuristics. The controlled
fixtures and synthetic tests do not establish general diagnostic accuracy. Source
families can be dependent measurements; bounding rule frequency reduces volume
bias but does not eliminate duplicated information across families. Legacy
association is weaker than confirmed observation time. Shared network counters
remain indirect evidence. Contradictions are conservative and may describe normal
recovery rather than a true conflict. Graph reachability identifies possible
propagation paths, not executed per-request paths. Clock skew, lifecycle state
estimation, rule scope attribution, and learned/calibrated probabilities are not
implemented.
