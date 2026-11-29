from dataclasses import dataclass, field
from typing import Any
from datetime import datetime, timezone
import re


def normalize_timestamp(value: str) -> str:
    """Accept timezone-qualified ISO 8601 instants and serialize in UTC."""
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", value
    ):
        raise ValueError("Expected ISO 8601 timestamp with timezone and at most six fractional digits")
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return instant.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class Evidence:
    """A normalized observation from an incident evidence source."""

    evidence_id: str
    category: str
    signal: str
    value: Any
    source: str
    request_id: str | None = None
    timestamp: str | None = None
    service: str | None = None
    dependency: str | None = None
    source_type: str = "unknown"
    state: str = "unknown"
    collected_at: str | None = None
    observation_start: str | None = None
    observation_end: str | None = None
    provenance: dict[str, Any] = field(default_factory=dict)
    issues: tuple[str, ...] = ()

    def __post_init__(self):
        issues = list(self.issues)
        for name in ("evidence_id", "category", "signal", "source", "source_type"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ValueError(f"{name} must be a nonempty string")
        if self.state not in {"healthy", "unhealthy", "unknown", "missing", "invalid"}:
            raise ValueError("Invalid evidence state")
        for name in ("service", "dependency", "request_id"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                issues.append(f"Invalid {name}: {value!r}")
                object.__setattr__(self, name, None)
        for name in ("timestamp", "collected_at", "observation_start", "observation_end"):
            value = getattr(self, name)
            if value is not None:
                try:
                    object.__setattr__(self, name, normalize_timestamp(value))
                except (ValueError, OverflowError):
                    issues.append(f"Invalid {name}: {value!r}")
                    object.__setattr__(self, name, None)
        start, end = self.observation_start, self.observation_end
        if (start is None) != (end is None) or (
            start is not None and datetime.fromisoformat(start) > datetime.fromisoformat(end)
        ):
            issues.append("Observation interval requires ordered, paired endpoints")
            object.__setattr__(self, "observation_start", None)
            object.__setattr__(self, "observation_end", None)
        if issues:
            object.__setattr__(self, "state", "invalid")
        object.__setattr__(self, "issues", tuple(issues))


@dataclass(frozen=True)
class RuleContribution:
    """Signed heuristic points with resolving evidence references."""

    rule: str
    points: int
    evidence_ids: list[str]
    explanation: str
    association_status: str


@dataclass
class Hypothesis:
    """A candidate explanation with supporting and opposing evidence."""

    cause: str
    score: int = 0
    supporting_evidence: list[str] = field(default_factory=list)
    contradicting_evidence: list[str] = field(default_factory=list)
    component: str | None = None
    dependency_explanation: str = ""
    rule_contributions: list[RuleContribution] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


@dataclass
class DiagnosisReport:
    """Evidence and ranked hypotheses for a diagnosed incident."""

    incident_id: str
    outcome: str = field(init=False, default="insufficient_evidence")
    hypotheses: list[Hypothesis]
    evidence: list[Evidence]
    limitations: list[str] = field(default_factory=list)
