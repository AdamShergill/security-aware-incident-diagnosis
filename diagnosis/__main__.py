"""Command-line entry point for incident diagnosis."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from diagnosis.correlation import (load_logs, select_request, request_window,
                                   CorrelationWindow, correlate_evidence)
from diagnosis.engine import diagnose
from diagnosis.evidence import load_evidence
from diagnosis.dependencies import DEFAULT_GRAPH_PATH, load_dependency_graph


def main():
    parser = argparse.ArgumentParser(
        description="Diagnose incidents using collected evidence."
    )
    parser.add_argument("incident_dir", type=Path)
    parser.add_argument("--graph", type=Path, default=DEFAULT_GRAPH_PATH,
                        help="Declarative service dependency graph JSON")
    parser.add_argument("--request-id", help="Required when more than one request is present")
    parser.add_argument("--service", default="upstream", help="Affected caller service")
    parser.add_argument("--correlation-mode", choices=("strict", "legacy"), default="legacy",
                        help="Legacy replay permits undated, service-related artifacts")
    parser.add_argument("--window-start", help="Inclusive ISO 8601 window start")
    parser.add_argument("--window-end", help="Inclusive ISO 8601 window end")
    parser.add_argument("--window-seconds", type=float, default=30,
                        help="Window duration from earliest target event (default: 30)")
    args = parser.parse_args()
    try:
        graph = load_dependency_graph(args.graph)
    except ValueError as exc:
        parser.error(str(exc))

    incident_dir = args.incident_dir
    evidence = load_evidence(incident_dir)

    log_file = incident_dir / "service-logs-complete.txt"
    if not log_file.exists():
        log_file = incident_dir / "service-logs.txt"
    if log_file.exists():
        evidence.extend(load_logs(log_file))
    try:
        target = select_request(evidence, args.request_id)
        if (args.window_start is None) != (args.window_end is None):
            raise ValueError("Supply both --window-start and --window-end")
        window = (CorrelationWindow(args.window_start, args.window_end)
                  if args.window_start is not None else
                  request_window(evidence, target, args.service, args.window_seconds))
        correlation = correlate_evidence(evidence, graph, service=args.service,
                                        window=window, request_id=target,
                                        mode=args.correlation_mode)
    except ValueError as exc:
        parser.error(str(exc))
    report = diagnose(incident_dir.name, correlation, graph)

    payload = asdict(report)
    payload["correlation"] = asdict(correlation)
    payload["dependency_graph"] = graph.to_dict()
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
