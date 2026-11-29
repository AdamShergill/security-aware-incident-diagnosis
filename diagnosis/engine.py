"""Explainable heuristic ranking of initiating failures, separate from correlation."""

from datetime import datetime

from diagnosis.classification import classify, classify_outcome
from diagnosis.correlation import (CorrelationResult, correlate_evidence, select_request,
                                   request_window)
from diagnosis.dependencies import DependencyGraph, load_dependency_graph
from diagnosis.models import DiagnosisReport, Evidence, Hypothesis, RuleContribution

THRESHOLD = 40
AMBIGUITY_MARGIN = 10


def _bounds(item):
    """Bounds for temporal precedence; collection time is deliberately unused."""
    if item.observation_start is not None:
        return datetime.fromisoformat(item.observation_start), datetime.fromisoformat(item.observation_end)
    if item.timestamp is not None:
        point = datetime.fromisoformat(item.timestamp)
        return point, point
    return None


def diagnose(incident_id: str, evidence: CorrelationResult | list[Evidence],
             graph: DependencyGraph | None = None, *, allow_legacy: bool = True,
             use_dependency_ranking: bool = True) -> DiagnosisReport:
    """Rank correlated observations. Legacy list input is a compatibility adapter.

    Every rule fires at most once per candidate, regardless of repeated records.
    Scores are signed heuristic points, not probabilities or calibrated confidence.
    Disable dependency ranking for a shared-scope ablation of propagation and
    temporal-order contributions to service candidates.
    """
    graph = graph if graph is not None else load_dependency_graph()
    if isinstance(evidence, list):
        target = select_request(evidence)
        evidence = correlate_evidence(
            evidence, graph, service="upstream", request_id=target,
            window=request_window(evidence, target, "upstream"), mode="legacy")
    # Recheck the correlation envelope, even for programmatically constructed results.
    checked = correlate_evidence(
        [a.evidence for a in evidence.associations], graph, service=evidence.service,
        request_id=evidence.request_id, window=evidence.window, mode=evidence.mode)
    original = {a.evidence.evidence_id: a for a in evidence.associations}
    associations = []
    for a in checked.associations:
        old = original[a.evidence.evidence_id]
        if old.status not in {"confirmed", "legacy", "excluded"}:
            raise ValueError("Unknown association status")
        if old.status == "excluded" or a.status == "excluded":
            continue
        # A claimed confirmation cannot promote a legacy observation.
        status = "legacy" if "legacy" in {old.status, a.status} else "confirmed"
        if status == "legacy" and not allow_legacy:
            continue
        associations.append((a.evidence, status))
    records = [a.evidence for a in checked.associations]
    status_by_id = {item.evidence_id: status for item, status in associations}
    facts = [(item, classify(item)) for item, _ in associations]
    limitations = ["Heuristic ranking does not establish causation or probabilities."]
    if any(status == "legacy" for _, status in associations):
        limitations.append("Legacy associations receive 75% rule weight; their temporal association is unconfirmed.")
    if not allow_legacy:
        limitations.append("Legacy associations were excluded by ranking policy.")
    if len(associations) < len(records):
        limitations.append("Excluded, invalid, missing, or policy-disallowed observations do not contribute.")

    def matching(kind, service=None, edge=None):
        return [item for item, fact in facts if fact == kind
                and (service is None or item.service == service)
                and (edge is None or (item.service, item.dependency) == edge)]

    def contribute(candidate, rule, points, items, explanation, groups=None):
        if not items:
            return
        items = sorted({item.evidence_id: item for item in items}.values(), key=lambda x: x.evidence_id)
        groups = groups if groups is not None else [items]
        status = "confirmed" if all(any(status_by_id[x.evidence_id] == "confirmed" for x in group)
                                    for group in groups) else "legacy"
        # Repeated alternative observations do not dilute confirmed witnesses;
        # every prerequisite of a conjunction must have confirmed support.
        actual = int(points * (0.75 if status == "legacy" else 1))
        refs = [item.evidence_id for item in items]
        candidate.rule_contributions.append(RuleContribution(rule, actual, refs, explanation, status))
        candidate.score += actual
        target = candidate.supporting_evidence if points >= 0 else candidate.contradicting_evidence
        target[:] = sorted(set(target + refs))
        if status == "legacy":
            candidate.limitations.append(f"{rule} relies on incomplete legacy association metadata.")

    def precedes(causes, symptoms):
        pairs = []
        for cause in causes:
            for symptom in symptoms:
                if status_by_id[cause.evidence_id] == status_by_id[symptom.evidence_id] == "confirmed":
                    a, b = _bounds(cause), _bounds(symptom)
                    if a and b and a[1] <= b[0]:
                        pairs.extend((cause, symptom))
        return pairs

    candidates = []
    conflicts = set()
    relevant = {evidence.service, *graph.dependencies(evidence.service, transitive=True)}
    for service in sorted(relevant):
        candidate = Hypothesis(cause=f"{service}_unavailable", component=service)
        stopped = matching("component_stopped", service)
        unhealthy = matching("component_unhealthy", service)
        probes = matching("probe_failed", service)
        healthy = matching("component_healthy", service)
        direct = stopped + unhealthy + probes
        symptoms = [item for item, fact in facts if fact == "communication_failed"
                    and item.dependency is not None
                    and (item.dependency == service or service in graph.dependencies(item.dependency, transitive=True))
                    and item.service != service] if use_dependency_ranking else []
        candidate.dependency_explanation = (
            f"{service} is the affected caller." if service == evidence.service else
            f"{service} is reachable from {evidence.service} along caller → dependency edges; caller communication errors may be propagated symptoms.")
        contribute(candidate, "component_stopped", 60, stopped, "Observed stopped component is direct failure evidence.")
        contribute(candidate, "component_unhealthy", 40, unhealthy, "Explicit unhealthy component observation.")
        contribute(candidate, "probe_failed", 20, probes, "A failed probe supports unavailability but does not identify its mechanism.")
        contribute(candidate, "component_healthy", -40, healthy, "Observed healthy component contradicts unavailability.")
        if direct:
            contribute(candidate, "dependency_propagation", 20, direct + symptoms if symptoms else [],
                       "Direct component failure can explain failed calls toward this dependency, including multi-hop paths.", groups=[direct, symptoms])
            contribute(candidate, "failure_precedes_symptom", 10, precedes(direct, symptoms),
                       "Confirmed failure ends at or before a caller symptom; collection time is not used.")
            reverse = precedes(symptoms, direct)
            if reverse and not precedes(direct, symptoms):
                contribute(candidate, "failure_observed_after_symptom", -10, reverse,
                           "Failure was observed after caller symptoms; initiation is less well supported.")
        if direct and healthy:
            conflicts.add(service)
            candidate.limitations.append("Healthy and unhealthy observations coexist; recovery, intermittency, or measurement conflict is unresolved.")
        if not direct:
            candidate.limitations.append("No direct component failure observation; caller errors alone do not identify this service as the cause.")
        if use_dependency_ranking and direct and not precedes(direct, symptoms):
            candidate.limitations.append("Confirmed initiating temporal order is not established.")
        candidates.append(candidate)

    for caller, dependency in graph.edges:
        if caller not in relevant or dependency not in relevant:
            continue
        edge = (caller, dependency)
        candidate = Hypothesis(cause="network_policy_denial", component=f"{caller} → {dependency}",
                               dependency_explanation=f"A policy disruption on {caller} → {dependency} can prevent calls while the dependency remains healthy.")
        drops = matching("enforcement", edge=edge)
        failed = matching("communication_failed", edge=edge)
        succeeded = matching("communication_succeeded", edge=edge)
        healthy = matching("component_healthy", dependency)
        broken = sum((matching(kind, dependency) for kind in ("component_stopped", "component_unhealthy", "probe_failed")), [])
        if drops and failed:
            contribute(candidate, "enforcement_with_failed_communication", 65, drops + failed,
                       "Matching directed enforcement activity and failed communication jointly support policy disruption; a counter alone is insufficient.", groups=[drops, failed])
            contribute(candidate, "healthy_dependency", 20, healthy + drops + failed if healthy else [],
                       "A healthy dependency supports a path-level explanation only after enforcement and failed-call evidence coexist.", groups=[healthy, drops, failed])
            contribute(candidate, "enforcement_precedes_failure", 10, precedes(drops, failed),
                       "Confirmed enforcement observation precedes a failed call on the same directed edge.")
            contribute(candidate, "unhealthy_dependency", -30, broken,
                       "Dependency failure offers an operational explanation competing with policy disruption.")
            contribute(candidate, "successful_communication", -40, succeeded,
                       "Successful calls on the same edge contradict a persistent policy denial.")
            if succeeded:
                conflicts.add(candidate.component)
                candidate.limitations.append("Failed and successful communications coexist; intermittency or policy scope is unresolved.")
        else:
            candidate.limitations.append("Policy denial requires both matching enforcement evidence and failed communication.")
        if not healthy:
            candidate.limitations.append("Independent dependency health is unavailable; policy attribution remains tentative.")
        if not precedes(drops, failed):
            candidate.limitations.append("Confirmed enforcement-before-failure ordering is not established.")
        candidate.limitations.append("DROP counters do not alone prove which request was blocked or why the rule existed.")
        candidates.append(candidate)

    candidates.sort(key=lambda item: (-item.score, item.cause, item.component or ""))
    any_failure = any(fact in {"component_stopped", "component_unhealthy", "probe_failed", "communication_failed", "enforcement"} for _, fact in facts)
    any_healthy = any(fact in {"component_healthy", "communication_succeeded"} for _, fact in facts)
    # Outcome classification is a separate step from numeric candidate ordering.
    outcome = classify_outcome([c.score for c in candidates], conflict=bool(conflicts),
                               failure=any_failure, healthy=any_healthy,
                               threshold=THRESHOLD, margin=AMBIGUITY_MARGIN)
    if outcome != "ranked":
        limitations.append({"healthy": "Healthy means no failure was observed in the associated evidence, not proof of global health.",
                            "ambiguous": "Competing candidates or contradictory observations prevent a unique initiating explanation.",
                            "insufficient_evidence": "No candidate meets the heuristic support threshold."}[outcome])
        # Retain the prototype's leading outcome marker for non-ranked reports.
        candidates.insert(0, Hypothesis(cause=outcome, component=evidence.service,
                                       dependency_explanation="Outcome classification; this marker is not a root-cause candidate."))
    report = DiagnosisReport(incident_id=incident_id, hypotheses=candidates, evidence=[item for item, _ in associations],
                             limitations=limitations)
    report.outcome = outcome
    return report
