"""Small, explicit caller-to-dependency graph; independent of Docker and scoring."""

from collections import deque
from dataclasses import dataclass
import json
from pathlib import Path
import re

DEFAULT_GRAPH_PATH = Path(__file__).resolve().parents[1] / "config" / "dependencies.json"


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise ValueError(f"Invalid service identifier: {value!r}")
    return value


@dataclass(frozen=True)
class DependencyGraph:
    """Immutable canonical nodes and directed (caller, dependency) edges."""

    services: tuple[str, ...]
    edges: tuple[tuple[str, str], ...]

    def __post_init__(self):
        if not isinstance(self.services, (list, tuple)):
            raise ValueError("services must be a list or tuple")
        nodes = tuple(_identifier(node) for node in self.services)
        if len(set(nodes)) != len(nodes):
            raise ValueError("Duplicate service identifiers")
        if not isinstance(self.edges, (list, tuple)):
            raise ValueError("edges must be a list or tuple")
        edges = []
        for edge in self.edges:
            if not isinstance(edge, (list, tuple)) or len(edge) != 2:
                raise ValueError("Each edge must contain a caller and dependency")
            caller, dependency = map(_identifier, edge)
            if caller not in nodes or dependency not in nodes:
                raise ValueError(f"Unknown service in edge: {edge!r}")
            edges.append((caller, dependency))
        if len(set(edges)) != len(edges):
            raise ValueError("Duplicate dependency relationships")
        object.__setattr__(self, "services", tuple(sorted(nodes)))
        object.__setattr__(self, "edges", tuple(sorted(edges)))

    def _check_service(self, service):
        _identifier(service)
        if service not in self.services:
            raise ValueError(f"Unknown service: {service!r}")

    def _neighbors(self, service, reverse=False):
        return tuple(sorted(
            caller if reverse else dependency
            for caller, dependency in self.edges
            if (dependency if reverse else caller) == service
        ))

    def _related(self, service, transitive, reverse):
        self._check_service(service)
        if not transitive:
            return self._neighbors(service, reverse)
        visited = {service}
        pending = deque([service])
        result = []
        while pending:
            for neighbor in self._neighbors(pending.popleft(), reverse):
                if neighbor not in visited:
                    visited.add(neighbor)
                    result.append(neighbor)
                    pending.append(neighbor)
        return tuple(result)

    def dependencies(self, service: str, *, transitive: bool = False) -> tuple[str, ...]:
        """Direct dependencies, or breadth-first reachable services excluding self."""
        return self._related(service, transitive, False)

    def dependents(self, service: str, *, transitive: bool = False) -> tuple[str, ...]:
        """Direct callers, or breadth-first reverse reachability excluding self."""
        return self._related(service, transitive, True)

    def paths(self, caller: str, dependency: str) -> tuple[tuple[str, ...], ...]:
        """All simple directed paths, shortest first then lexicographic order.

        Self-to-self returns only the zero-edge path, even in cyclic graphs.
        """
        self._check_service(caller)
        self._check_service(dependency)
        pending = deque([(caller,)])
        result = []
        while pending:
            path = pending.popleft()
            if path[-1] == dependency:
                result.append(path)
                continue
            for neighbor in self._neighbors(path[-1]):
                if neighbor not in path:
                    pending.append(path + (neighbor,))
        return tuple(result)

    def to_dict(self) -> dict:
        return {
            "services": list(self.services),
            "dependencies": [
                {"caller": caller, "dependency": dependency}
                for caller, dependency in self.edges
            ],
        }

    @classmethod
    def from_dict(cls, config):
        if not isinstance(config, dict) or set(config) != {"services", "dependencies"}:
            raise ValueError("Graph requires exactly services and dependencies fields")
        if not isinstance(config["services"], list) or not isinstance(config["dependencies"], list):
            raise ValueError("services and dependencies must be JSON arrays")
        edges = []
        for relationship in config["dependencies"]:
            if not isinstance(relationship, dict) or set(relationship) != {"caller", "dependency"}:
                raise ValueError("Each dependency requires exactly caller and dependency fields")
            edges.append((relationship["caller"], relationship["dependency"]))
        return cls(config["services"], edges)


def load_dependency_graph(path: str | Path = DEFAULT_GRAPH_PATH) -> DependencyGraph:
    """Load local declarative JSON, reporting configuration errors as ValueError."""
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON field: {key}")
            result[key] = value
        return result

    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
        return DependencyGraph.from_dict(config)
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(f"Cannot load dependency graph {path}: {exc}") from exc
