"""Classify observed facts independently of candidate ranking."""
from diagnosis.models import Evidence


def classify(item: Evidence) -> str | None:
    """Use source semantics and explicit outcomes, never error volume or root causes."""
    if item.state in {"missing", "invalid"} or item.value is None:
        return None
    if item.source_type == "firewall_counter_delta":
        if type(item.value) is int and item.value >= 0:
            return "enforcement" if item.value > 0 else "no_enforcement"
        return None
    if item.source_type == "application_log":
        return {"dependency_request_failed": "communication_failed",
                "dependency_request_succeeded": "communication_succeeded"}.get(item.signal)
    if item.category == "application" and item.source_type == "http_status" and item.dependency:
        return {"unhealthy": "communication_failed", "healthy": "communication_succeeded"}.get(item.state)
    if item.category in {"container", "service_health"}:
        if item.state not in {"healthy", "unhealthy"}:
            return None
        if item.state == "healthy":
            return "component_healthy"
        if item.source_type == "container_snapshot":
            return "component_stopped"
        if item.source_type == "http_status":
            return "probe_failed"
        return "component_unhealthy"
    return None


def classify_outcome(scores: list[int], *, conflict: bool, failure: bool,
                     healthy: bool, threshold: int, margin: int) -> str:
    """Classify an incident from ranked support, independently of rule weights."""
    if not failure and healthy:
        return "healthy"
    supported = sorted((score for score in scores if score >= threshold), reverse=True)
    if conflict or (len(supported) > 1 and supported[0] - supported[1] <= margin):
        return "ambiguous"
    if supported:
        return "ranked"
    return "insufficient_evidence"
