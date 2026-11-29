# Temporal and service-aware correlation (Phase 3)

Correlation associates observations with a selected request or incident/service
window. An association is not proof of causation. Root-cause scoring remains in
`diagnosis/engine.py` and has no correlation logic.

## API

```python
from diagnosis.correlation import CorrelationWindow, correlate_evidence
from diagnosis.dependencies import load_dependency_graph

result = correlate_evidence(
    observations, load_dependency_graph(),
    service="upstream", request_id="selected-request",
    window=CorrelationWindow("2026-01-01T00:00:00Z", "2026-01-01T00:00:30Z"),
)
matching_evidence = result.evidence
```

`correlate_evidence` defaults to `mode="strict"`. It returns a `CorrelationResult`
containing the target request, affected service, mode, normalized window, and an
`Association` for every input. Each association retains the original `Evidence`
(including its ID, provenance, and issues), a `confirmed`, `legacy`, or `excluded`
status, a time status (`event`, `interval`, `missing`, `invalid`), and an explanation.
Only confirmed and legacy associations appear in `result.evidence`. Duplicate
signals survive; duplicate evidence IDs are rejected to avoid ambiguous references.

An explicit request ID excludes every different non-null request ID. Events
without request IDs can qualify using service and time. With `request_id=None`,
the API selects an incident/service window and excludes request-labelled records.
`select_request()` infers a request only when there is one distinct usable ID;
multiple requests require explicit selection. It never selects the first ID.

`load_logs(path)` loads all structured events, including events without request
IDs. Its `L` identifiers follow source position, independently of target selection.
Malformed JSON-looking lines remain invalid diagnostics. The existing
`correlate_logs(path, request_id)` extraction helper remains available for
compatibility; it filters IDs only and is not a temporal association API.

## Time and window semantics

Event timestamps and interval endpoints use the Phase 1 validated ISO 8601
contract and are parsed into timezone-aware UTC `datetime` objects for every
comparison and ordering operation. Offset-equivalent timestamps compare equally.
No timestamps are fabricated. Missing timestamps remain null; invalid supplied
timestamps remain recorded in provenance/issues and invalidate the observation.

`CorrelationWindow(start, end)` is a closed interval **[start, end]**, including
both endpoints. A zero-duration window is valid. A dated event must fall within
it. An observation interval must be fully contained in it; mere overlap is not
sufficient because a counter delta may include activity outside the request.
If both event time and an interval are supplied, both must qualify. Unpaired,
reversed, or invalid endpoints invalidate the evidence.

Collection time is retained independently. It cannot establish event occurrence,
rescue a stale event, or replace an interval. A valid in-window event may be
collected later. Strict mode requires a window and excludes every observation
without event time or an interval, even if it has a matching request ID.

`request_window(observations, request_id, service, seconds=30)` anchors a bounded
window at the earliest valid event for that request on the affected caller. The
finite nonnegative duration is configurable. This convenience is not a discovery
of the true request lifecycle; explicit bounds are preferable when request IDs
are reused or the first event is incomplete. No anchor is inferred from health,
collection time, another request, or another service.

## Service and endpoint relevance

A service is relevant if it is the affected caller or reachable through outgoing
caller → dependency edges, including multiple hops. Reverse callers, disconnected
services, unknown services, and missing service identities are excluded, even
when request IDs match. Cycles terminate using graph traversal's visited set.

When an observation names a dependency endpoint, both endpoints must be relevant
and the exact caller/dependency pair must be a declared directed edge. A
multi-hop reachable service can provide its own observations; reachability does
not invent a direct edge between distant services. Container and health evidence
can identify only a relevant service; firewall observations identify caller and
dependency. These relationships establish relevance, not failure propagation.

## Capture metadata for text snapshots

JSON health and request artifacts can carry normalized timestamp, interval,
collection, and identity fields. Text snapshots can use an optional
`evidence-metadata.json` file in the incident directory:

```json
{
  "firewall_drop_delta": {
    "service": "upstream",
    "dependency": "backend",
    "observation_start": "2026-01-01T00:00:01Z",
    "observation_end": "2026-01-01T00:00:03Z"
  },
  "backend_container_state": {
    "timestamp": "2026-01-01T00:00:02Z"
  }
}
```

This optional object maps existing artifact signal names to capture metadata.
Only `timestamp`, `collected_at`, `observation_start`, `observation_end`, `service`,
`dependency`, and `request_id` are allowed; measurements cannot be overridden.
Metadata is validated through the same Evidence constructor and retained in
provenance. A malformed sidecar invalidates the artifact batch rather than
silently accepting untrusted timing. Invalid fields on an individual observation
invalidate that observation. The sidecar applies to the fixed single-record
artifact loaders; repeated log events carry their own metadata.

## CLI and controlled legacy replay

```bash
python3 -m diagnosis tests/fixtures/security
python3 -m diagnosis INCIDENT --request-id REQUEST --correlation-mode strict \
  --window-start 2026-01-01T00:00:00Z --window-end 2026-01-01T00:00:30Z
python3 -m diagnosis INCIDENT --request-id REQUEST --window-seconds 10
```

The directory selects the incident; `--service` defaults to `upstream`. All logs
are inspected before automatic request selection; multiple distinct usable IDs
produce a clear error unless `--request-id` is supplied. Both explicit window
endpoints must be supplied together. Without endpoints, the bounded request
anchor policy above is used. Strict mode without an anchor or explicit window
fails with an actionable error.

For existing prototype captures, the CLI defaults to **legacy** mode and reports
that mode explicitly in the `correlation` object. `--correlation-mode strict`
disables this fallback. Legacy mode permits valid, related, undated observations
from the selected incident directory, labelled `legacy`; it does not claim their
time is confirmed. If no window can be derived, associations remain legacy even
for dated events. It never relaxes malformed metadata, service relevance, request
mismatch, or known out-of-window times. Missing and invalid input records are
retained as excluded diagnostics and cannot contribute scores.

Both original fixtures have two confirmed dated log events and legacy artifact
associations. Phase 4 preserves their supported leading diagnoses in legacy
mode; scores now follow the [explainable ranking policy](ranking.md). Strict replay excludes their undated artifact measurements and therefore
has insufficient evidence without direct initiating-failure support. This is an explicit
metadata limitation, not a temporal validation success for those measurements.

Reports retain all correlation decisions and explanations, while the ranking
engine receives the complete result, respects exclusions, and scores only accepted
associations in deterministic chronological order.
Ordering uses event time, otherwise interval start, with undated observations
last; ties use source then evidence ID. Reordering the same input records does
not change results or references. Rewriting source files can change line-based
log references, as in the original loader.

## Limits

Topology and capture metadata remain declarative and must be accurate. Legacy
mode assumes the selected directory describes one incident; undated shared
artifacts cannot be proven request-specific. Interval containment is conservative
and can exclude useful partial overlap. Correlation tolerates no implicit clock
skew, does not synchronize clocks, discover request lifecycles, or establish
causation. More detailed source/destination network identity and configurable skew remain
future work. Phase 4 ranking retains repeated observations and explicit
contradictions instead of selecting the last observation per signal.
