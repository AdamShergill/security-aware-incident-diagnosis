"""Correlate structured service events to one request, preserving observations."""

import json
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math

from diagnosis.dependencies import DependencyGraph

from diagnosis.evidence import read_artifact
from diagnosis.models import Evidence, normalize_timestamp


def load_logs(log_path: str | Path, request_id: str | None = None) -> list[Evidence]:
    """Retain malformed input as diagnostics without attributing it to a request."""
    path = Path(log_path)
    text, state, issues = read_artifact(path)
    records = []

    def add(signal, value, line=None, state="unknown", issues=(), **metadata):
        records.append(Evidence(
            evidence_id=f"L{len(records) + 1:03d}", category="application_log",
            signal=signal, value=value, source=f"{path}:{line}" if line else str(path),
            source_type="application_log", state=state, issues=issues,
            provenance={"paths": [str(path)], "line": line, "raw": value},
            **metadata,
        ))

    if text is None:
        add("log_input", None, state=state, issues=issues)
        return records
    for line_number, line in enumerate(text.splitlines(), 1):
        start = line.find("{")
        if start == -1:
            continue  # Non-JSON Docker/access-log output is outside this loader's contract.
        try:
            event = json.loads(line[start:])
            if not isinstance(event, dict):
                raise ValueError("Expected event object")
        except ValueError as exc:
            add("log_input", line, line_number, "invalid", (str(exc),))
            continue
        if request_id is not None and event.get("request_id") != request_id:
            continue
        signal = event.get("event")
        valid_signal = isinstance(signal, str) and bool(signal.strip())
        state = {"dependency_request_succeeded": "healthy", "dependency_request_failed": "unhealthy"}.get(signal, "unknown") if valid_signal else "invalid"
        add(signal if valid_signal else "log_input", event, line_number, state,
            () if valid_signal else ("Missing or invalid event name",),
            request_id=event.get("request_id"), service=event.get("service"),
            dependency=event.get("dependency"), timestamp=event.get("timestamp"),
            collected_at=event.get("collected_at"),
            observation_start=event.get("observation_start"), observation_end=event.get("observation_end"))
    return records


# Keep the original extraction API for callers that only need request filtering.
# Temporal association is performed by correlate_evidence, not this legacy helper.
def correlate_logs(log_path: str | Path, request_id: str) -> list[Evidence]:
    return load_logs(log_path, request_id)


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(normalize_timestamp(value))


@dataclass(frozen=True)
class CorrelationWindow:
    """Closed UTC interval [start, end]; both boundaries are inclusive."""

    start: str
    end: str

    def __post_init__(self):
        start, end = _instant(self.start), _instant(self.end)
        if start > end:
            raise ValueError("Correlation window start must not exceed end")
        object.__setattr__(self, "start", start.isoformat())
        object.__setattr__(self, "end", end.isoformat())


@dataclass(frozen=True)
class Association:
    evidence: Evidence
    status: str  # confirmed, legacy, excluded
    time_status: str  # event, interval, missing, invalid
    explanation: str


@dataclass(frozen=True)
class CorrelationResult:
    request_id: str | None
    service: str
    mode: str
    window: CorrelationWindow | None
    associations: tuple[Association, ...]

    @property
    def evidence(self) -> list[Evidence]:
        return [item.evidence for item in self.associations if item.status != "excluded"]


def select_request(evidence: list[Evidence], request_id: str | None = None) -> str | None:
    """Infer only an unambiguous request. Explicit IDs can select absent requests."""
    if request_id is not None:
        if not isinstance(request_id, str) or not request_id.strip():
            raise ValueError("Target request ID must be a nonempty string")
        return request_id
    identities = {item.request_id for item in evidence
                  if item.request_id is not None and item.state not in {"invalid", "missing"}}
    if len(identities) > 1:
        raise ValueError("Multiple requests found; select --request-id explicitly")
    return next(iter(identities), None)


def request_window(evidence: list[Evidence], request_id: str | None,
                   service: str, seconds: float = 30) -> CorrelationWindow | None:
    """Anchor a bounded window at the earliest valid target request event."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Window seconds must be finite and nonnegative")
    anchors = [_instant(item.timestamp) for item in evidence
               if request_id is not None and item.request_id == request_id
               and item.service == service and item.timestamp is not None
               and item.state not in {"invalid", "missing"}]
    if not anchors:
        return None
    start = min(anchors)
    try:
        return CorrelationWindow(start.isoformat(), (start + timedelta(seconds=seconds)).isoformat())
    except OverflowError as exc:
        raise ValueError("Correlation window exceeds datetime range") from exc


def correlate_evidence(evidence: list[Evidence], graph: DependencyGraph, *,
                       service: str, window: CorrelationWindow | None,
                       request_id: str | None = None, mode: str = "strict") -> CorrelationResult:
    """Associate by request, downstream topology and time; never infer causation.

    A None request ID selects an incident/service window, excluding all explicitly
    request-labelled records. Legacy mode relaxes only absent time metadata.
    """
    if mode not in {"strict", "legacy"}:
        raise ValueError("Correlation mode must be strict or legacy")
    if mode == "strict" and window is None:
        raise ValueError("Strict correlation requires an explicit or derived window")
    if window is not None and not isinstance(window, CorrelationWindow):
        raise ValueError("window must be a CorrelationWindow")
    if request_id is not None:
        select_request([], request_id)
    related = {service, *graph.dependencies(service, transitive=True)}
    ids = [item.evidence_id for item in evidence]
    if len(set(ids)) != len(ids):
        raise ValueError("Evidence IDs must be unique for correlation references")
    associations = []
    for item in evidence:
        time_status = ("invalid" if any("timestamp" in issue or "interval" in issue or "observation_" in issue for issue in item.issues)
                       else "interval" if item.observation_start is not None
                       else "event" if item.timestamp is not None else "missing")
        reason = None
        if item.state in {"invalid", "missing"}:
            reason = f"Evidence state is {item.state}"
        elif item.request_id is not None and item.request_id != request_id:
            reason = "Different request identifier"
        elif item.service is None:
            reason = "Missing service identity"
        elif item.service not in related:
            reason = "Unknown or unrelated service"
        elif item.dependency is not None and (
            item.dependency not in related or (item.service, item.dependency) not in graph.edges
        ):
            reason = "Endpoint relationship is not a relevant directed graph edge"
        # An interval represents the entire observation, not its collection time.
        if reason is None and window is not None:
            lower, upper = _instant(window.start), _instant(window.end)
            if item.timestamp is not None and not lower <= _instant(item.timestamp) <= upper:
                reason = "Event time is outside the correlation window"
            if item.observation_start is not None and not (
                lower <= _instant(item.observation_start) <= _instant(item.observation_end) <= upper
            ):
                reason = "Observation interval is not fully contained in the correlation window"
        if reason is not None:
            status = "excluded"
        elif time_status == "missing" or window is None:
            status = "legacy" if mode == "legacy" else "excluded"
            reason = "Incomplete temporal metadata; incident-directory legacy association" if status == "legacy" else "Missing event time or observation interval"
        else:
            status = "confirmed"
            reason = "Request-compatible identity, directed service relationship and time within inclusive window"
        associations.append(Association(item, status, time_status, reason))

    def order(association):
        item = association.evidence
        instant = item.timestamp or item.observation_start
        return (instant is None, _instant(instant) if instant else datetime.max.replace(tzinfo=timezone.utc),
                item.source, item.evidence_id)

    return CorrelationResult(request_id, service, mode, window, tuple(sorted(associations, key=order)))
