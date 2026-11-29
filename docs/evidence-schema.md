# Normalized incident evidence (Phase 1)

Evidence remains an ordered list of `Evidence` dataclass records. Reports serialize
with `dataclasses.asdict` and the standard JSON encoder; no new dependencies are
required. Existing signal names and measured value types are retained.

| Field | Contract |
|---|---|
| `evidence_id` | Nonempty record identity, unique within each loader result (`E` artifacts, `L` logs). |
| `category`, `signal` | Nonempty evidence family and signal name. |
| `value` | Original compatible measurement; null when unavailable or uninterpretable. Invalid metadata can coexist with a measured value, but makes the record unusable for diagnosis. |
| `source`, `source_type` | Artifact path (with line for logs) and source format, such as `http_status`, `health_response`, `container_snapshot`, `firewall_counter_delta`, or `application_log`. Direct legacy construction defaults source type to `unknown`. |
| `service`, `dependency`, `request_id` | Optional nonempty strings. JSON identities take precedence over artifact-role defaults. Logs use explicit event identities. No identities are invented for malformed lines. |
| `state` | `healthy`, `unhealthy`, `unknown`, `missing`, or `invalid`. |
| `timestamp` | Event time supplied by the source. Retains the original public field name. |
| `collected_at` | Explicit source-reported collection instant, independently validated. Never the replay time or file modification time. |
| `observation_start`, `observation_end` | Paired inclusive endpoints for an observation interval. Start must be at or before end; equal endpoints are allowed. |
| `provenance` | Input paths, raw artifact content, and log line number where applicable. Firewall deltas retain both snapshots. |
| `issues` | Validation/read errors. Invalid original metadata remains available in raw provenance. |

All supplied times must be ISO 8601 instants with `T`, seconds, an explicit `Z`
or numeric timezone, and at most six fractional digits. They normalize to UTC
`+00:00` strings. Naive dates, impossible calendar dates, leap seconds, invalid
offsets, and excess precision are rejected rather than guessed or truncated.
Invalid times become null, add an issue, and invalidate the record. Absent times
remain null and do not invalidate a legacy observation. No event/collection clock
ordering is imposed because source clocks may differ. Event time is not
substituted for an interval endpoint or collection time.

The existing capture script's `fault_timestamp.txt` and
`observation_timestamp.txt` describe experiment milestones, not exact artifact
collection times or firewall snapshot boundaries. They are not assigned to
individual observations. Legacy snapshot intervals therefore remain unknown.

Healthy and unhealthy represent observed outcomes: explicit health values,
HTTP 200–399 versus other valid statuses, running versus exited containers, and
zero versus positive DROP deltas. Curl `000` remains an observed failed probe.
Unknown health strings are unknown, absent health fields are missing, and wrong
field types are invalid. Unknown does not imply failure. The request-ID signal
and request-start log event normally have unknown health because they describe
identity or activity rather than an outcome.

Each expected artifact yields a record even when its file is missing. Malformed
JSON, invalid UTF-8, read errors, invalid HTTP values, and bad metadata produce
invalid records without aborting replay. A missing incident directory yields
missing records. Container ambiguity and firewall comparisons that cannot be
established (including resets or unmatched rules) remain unknown, following the
existing parsers' conservative contracts. Missing files are distinct from these
unknown comparisons. Unstructured log lines are ignored; JSON-looking malformed
lines produce invalid `log_input` records without request attribution. Matching
JSON events with absent event names also produce invalid records. Unrelated
well-formed requests are excluded by correlation.

Repeated signals are retained in input order, with distinct record IDs and line
provenance. The diagnosis adapter explicitly selects the last usable observation
for each signal in loader order, preserving the prototype's selection behavior;
this is not a timestamp-based aggregation policy. Invalid, missing, and null-valued
records cannot contribute scores. All observations remain in the report.
Dependency graph construction, temporal aggregation, and scoring changes are
outside Phase 1.

Compatibility changes: missing records now appear explicitly, so evidence counts
and generated IDs differ from historical `validation/*.json` snapshots. Those
snapshots are historical outputs. At Phase 1 completion, both original incidents retained their top
causes and scores (90); Phase 4 later superseded those scores as documented in
[ranking](ranking.md). Fixtures remain unchanged. Missing health status no longer becomes false. Invalid input no
longer crashes replay. Consumers should use state and signal rather than assume
fixed evidence IDs or counts.

Raw provenance may contain application-sensitive content and increases report
size. Redaction, retention limits, richer text-parser diagnostics, and temporal
or conflicting-observation resolution remain future work.

Phase 3 adds optional capture metadata and a separate association result without
changing Evidence fields. See [temporal correlation](correlation.md) for strict
window rules, excluded diagnostics, deterministic ordering, and legacy replay.

Phase 4 supersedes the prototype last-observation scoring adapter with
[dependency-aware ranking](ranking.md), preserving repeated observations and
contradictory evidence. Historical scores are not current scoring contracts.
