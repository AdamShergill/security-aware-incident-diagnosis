# Directed service dependencies (Phase 2)

An edge **caller → dependency** means that the caller uses the dependency to
perform its work. The configured topology is:

```text
upstream → backend
```

Backend has no outgoing dependency on upstream. This direction matches the
upstream service's `BACKEND_URL` and Compose `depends_on` declaration. Compose
startup ordering is not used as runtime evidence of health or failure.

## Configuration and loading

`config/dependencies.json` explicitly declares unique services and directed edges:

```json
{
  "services": ["upstream", "backend"],
  "dependencies": [{"caller": "upstream", "dependency": "backend"}]
}
```

`load_dependency_graph()` reads this default file relative to the source tree,
independent of the working directory. It needs no Docker, network access, or
third-party Python libraries. An alternate JSON path can be passed directly or
through the CLI:

```bash
python3 -m diagnosis tests/fixtures/security --graph config/dependencies.json
```

The CLI validates configuration before evidence loading and includes a
`dependency_graph` object in the JSON report. The existing `diagnose()` API,
report dataclass, scores, and evidence loaders remain unchanged. Invalid graph
configuration produces an argparse error and exit status 2; graph errors are
not silently interpreted as an empty topology.

## Python API

```python
from diagnosis.dependencies import DependencyGraph, load_dependency_graph

graph = load_dependency_graph()
graph.dependencies("upstream")                 # ('backend',)
graph.dependencies("backend")                  # ()
graph.dependents("backend")                    # ('upstream',)
graph.dependencies("upstream", transitive=True)
graph.dependents("backend", transitive=True)
graph.paths("upstream", "backend")             # (('upstream', 'backend'),)
graph.to_dict()                                # JSON-compatible configuration
```

`DependencyGraph(services, edges)` accepts lists or tuples; each edge is a
`(caller, dependency)` pair. Construction copies inputs into immutable, sorted
tuples exposed as `services` and `edges`. `from_dict()` accepts the JSON schema;
`to_dict()` returns a fresh serializable representation.

Direct neighbor results are lexicographically ordered. Transitive results use
breadth-first traversal with lexicographically ordered neighbors, emitting each
reachable service once and excluding the queried service even in cycles.
Dependencies traverse outgoing edges; dependents traverse incoming edges.

`paths(caller, dependency)` returns all simple directed paths, ordered by length
and then lexicographically. Paths include both endpoints and never repeat a
service. Disconnected endpoints return an empty tuple. Self-to-self returns the
single zero-edge path `(service,)`; cycle walks are not enumerated. Traversals
are iterative, so multi-hop depth does not depend on Python's recursion limit.

## Validation and cycle policy

Service identifiers are case-sensitive ASCII strings matching
`[A-Za-z0-9][A-Za-z0-9_.-]*`. Whitespace, empty identifiers, and nonstrings are
rejected. Duplicate services, duplicate directed edges, unknown edge endpoints,
invalid edge shapes, missing or extra schema fields, duplicate JSON keys,
malformed JSON, unreadable files, and invalid UTF-8 raise `ValueError`.
Queries for unknown or invalid services also raise `ValueError`.

Disconnected services and an empty graph are valid. Reciprocal edges, larger
cycles, and self-loops are valid explicit topology declarations. Direct queries
include a declared self-loop; transitive queries exclude their starting node.
Visited-node and per-path checks prevent infinite traversal without removing
configured relationships.

## Intended diagnostic use and limits

The graph will allow later diagnosis phases to follow dependencies from a
symptomatic caller toward possible causes, and reverse edges to identify
callers potentially affected by a failed service. Reachability alone does not
prove causation. Phase 2 does not change ranking, reconcile evidence identities,
or implement temporal correlation.

The configuration is manually maintained and can drift from Compose or runtime
behavior. It describes service identities rather than instances, ports, or
request-specific calls. Synthetic services in tests exercise future multi-hop
topologies; no new application services are deployed.

For this small topology, queries scan the canonical edge tuple to find neighbors.
All-simple-path enumeration can produce exponentially many results in dense
graphs. Cycle handling guarantees termination, but path enumeration is intended
for small graphs; larger deployments may need bounded or shortest-path queries.
