"""Normalize captured artifacts without interpreting absent data as failure."""

import json
from dataclasses import replace
from pathlib import Path

from diagnosis.containers import container_state
from diagnosis.firewall import firewall_drop_delta
from diagnosis.models import Evidence


def read_artifact(path: Path):
    """Return text and availability; never substitute a measurement for an I/O error."""
    try:
        return path.read_text(encoding="utf-8"), "unknown", ()
    except FileNotFoundError:
        return None, "missing", ()
    except (OSError, UnicodeError) as exc:
        return None, "invalid", (f"Cannot read artifact: {exc}",)


def load_evidence(incident_dir: str | Path) -> list[Evidence]:
    """Return ordered observations, including explicit unavailable artifacts."""
    root = Path(incident_dir)
    records = []

    def add(category, signal, filename, service, source_type, parse, dependency=None):
        path = root / filename
        text, state, issues = read_artifact(path)
        value, metadata = None, {}
        if text is not None:
            try:
                value, state, metadata = parse(text)
            except (ValueError, TypeError, KeyError, OSError, UnicodeError) as exc:
                state, issues = "invalid", (f"Invalid artifact: {exc}",)
        records.append(Evidence(
            evidence_id=f"E{len(records) + 1:03d}", category=category,
            signal=signal, value=value, source=str(path), service=metadata.pop("service", service),
            dependency=metadata.pop("dependency", dependency), source_type=source_type, state=state,
            provenance={"paths": [str(path)], "raw": text}, issues=issues,
            **metadata,
        ))

    def status(text, probe=False):
        raw = text.strip()
        if len(raw) != 3 or not raw.isascii() or not raw.isdigit():
            raise ValueError("Expected three-digit HTTP status")
        number = int(raw)
        if number != 0 and not 100 <= number <= 599:
            raise ValueError("HTTP status out of range")
        return (raw if probe else number), ("healthy" if 200 <= number < 400 else "unhealthy"), {}

    def document(text):
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object")
        return data

    def metadata(data):
        return {key: data[key] for key in (
            "timestamp", "collected_at", "observation_start", "observation_end",
            "service", "dependency", "request_id",
        ) if key in data}

    def request(text):
        data = document(text)
        identity = data.get("request_id")
        return identity, ("missing" if identity is None else "unknown"), {
            **metadata(data), "request_id": identity,
        }

    def health(text):
        data = document(text)
        raw = data.get("status")
        if raw is not None and not isinstance(raw, str):
            raise ValueError("Health status must be a string")
        state = {"healthy": "healthy", "unhealthy": "unhealthy"}.get(raw, "unknown")
        if raw is None:
            state = "missing"
        value = True if state == "healthy" else False if state == "unhealthy" else None
        return value, state, metadata(data)

    add("application", "upstream_http_status", "upstream-request-status.txt", "upstream", "http_status", status, "backend")
    add("application", "request_id", "upstream-request.json", "upstream", "http_response", request, "backend")
    add("service_health", "backend_healthy", "backend-health.json", "backend", "health_response", health)
    add("service_health", "backend_probe_http_status", "backend-health-status.txt", "backend", "http_status", lambda t: status(t, True))

    def container(text):
        state = container_state(root / "containers-during-fault.txt")
        return state, {"running": "healthy", "exited": "unhealthy"}.get(state, "unknown"), {}

    add("container", "backend_container_state", "containers-during-fault.txt", "backend", "container_snapshot", container)
    before = root / "iptables-before-request.txt"
    after = root / "iptables-after-request.txt"
    first, first_state, first_issues = read_artifact(before)
    last, last_state, last_issues = read_artifact(after)
    delta = None
    issues = first_issues + last_issues
    state = "invalid" if issues else "missing" if first is None or last is None else "unknown"
    if first is not None and last is not None:
        try:
            delta = firewall_drop_delta(before, after)
            if delta is not None:
                state = "unhealthy" if delta > 0 else "healthy"
        except (OSError, UnicodeError) as exc:
            state, issues = "invalid", (str(exc),)
    records.append(Evidence(
        evidence_id=f"E{len(records) + 1:03d}", category="network",
        signal="firewall_drop_delta", value=delta, source=str(after),
        service="upstream", dependency="backend", source_type="firewall_counter_delta",
        state=state, issues=issues,
        provenance={"paths": [str(before), str(after)], "raw_before": first, "raw_after": last},
    ))
    return _observation_metadata(root, records)


def _observation_metadata(root: Path, records: list[Evidence]) -> list[Evidence]:
    """Optional capture metadata keyed by signal; never infer time from file mtime."""
    path = root / "evidence-metadata.json"
    if not path.exists():
        return records
    text, state, issues = read_artifact(path)
    allowed = {"timestamp", "collected_at", "observation_start", "observation_end",
               "service", "dependency", "request_id"}
    try:
        if text is None:
            raise ValueError("Cannot read observation metadata")
        metadata = json.loads(text)
        if not isinstance(metadata, dict) or set(metadata) - {e.signal for e in records}:
            raise ValueError("Metadata must map known artifact signals to field objects")
        for fields in metadata.values():
            if not isinstance(fields, dict) or set(fields) - allowed:
                raise ValueError("Unsupported observation metadata fields")
    except ValueError as exc:
        # Capture metadata cannot be trusted: fail closed for all affected artifacts.
        return [replace(item, state="invalid", issues=item.issues + issues + (str(exc),),
                        provenance={**item.provenance, "metadata_path": str(path), "metadata_raw": text})
                for item in records]
    return [replace(item, **metadata.get(item.signal, {}),
                    provenance={**item.provenance, "metadata_path": str(path),
                                "metadata": metadata.get(item.signal, {})})
            for item in records]
