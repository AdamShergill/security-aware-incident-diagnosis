"""Directed topology, validation, traversal, and CLI integration regressions."""
import contextlib
from dataclasses import FrozenInstanceError, asdict
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from diagnosis.dependencies import DependencyGraph, load_dependency_graph
from diagnosis.__main__ import main
from diagnosis.engine import diagnose
from diagnosis.evidence import load_evidence


class DependencyGraphTests(unittest.TestCase):
    def graph(self):
        return DependencyGraph(
            ["upstream", "backend", "cache", "store", "isolated"],
            [("upstream", "cache"), ("upstream", "backend"),
             ("backend", "store"), ("cache", "store")],
        )

    def test_compose_topology_direction(self):
        graph = load_dependency_graph()
        self.assertEqual(graph.services, ("backend", "upstream"))
        self.assertEqual(graph.edges, (("upstream", "backend"),))
        self.assertEqual(graph.dependencies("upstream"), ("backend",))
        self.assertEqual(graph.dependencies("backend"), ())
        self.assertEqual(graph.dependents("backend"), ("upstream",))
        self.assertEqual(graph.dependents("upstream"), ())

    def test_multihop_dependencies(self):
        graph = self.graph()
        self.assertEqual(graph.dependencies("upstream"), ("backend", "cache"))
        self.assertEqual(graph.dependencies("upstream", transitive=True), ("backend", "cache", "store"))
        self.assertEqual(graph.dependencies("backend", transitive=True), ("store",))

    def test_reverse_transitive_dependents(self):
        graph = self.graph()
        self.assertEqual(graph.dependents("store"), ("backend", "cache"))
        self.assertEqual(graph.dependents("store", transitive=True), ("backend", "cache", "upstream"))

    def test_disconnected_service(self):
        graph = self.graph()
        for transitive in (False, True):
            self.assertEqual(graph.dependencies("isolated", transitive=transitive), ())
            self.assertEqual(graph.dependents("isolated", transitive=transitive), ())
        self.assertEqual(graph.paths("upstream", "isolated"), ())
        self.assertEqual(graph.paths("isolated", "upstream"), ())

    def test_all_dependency_paths(self):
        self.assertEqual(self.graph().paths("upstream", "store"), (
            ("upstream", "backend", "store"), ("upstream", "cache", "store")))
        self.assertEqual(self.graph().paths("store", "upstream"), ())

    def test_shortest_paths_first(self):
        graph = DependencyGraph(["a", "b", "c", "d"], [("a", "b"), ("b", "c"), ("c", "d"), ("a", "d")])
        self.assertEqual(graph.paths("a", "d"), (("a", "d"), ("a", "b", "c", "d")))

    def test_deterministic_input_order(self):
        graph = self.graph()
        other = DependencyGraph(list(reversed(graph.services)), list(reversed(graph.edges)))
        self.assertEqual(graph, other)
        self.assertEqual(graph.to_dict(), other.to_dict())
        self.assertEqual(graph.paths("upstream", "store"), other.paths("upstream", "store"))
        self.assertEqual(graph.dependencies("upstream", transitive=True), other.dependencies("upstream", transitive=True))

    def test_cycle(self):
        graph = DependencyGraph(["a", "b", "c", "d"], [("a", "b"), ("b", "c"), ("c", "a"), ("c", "d")])
        self.assertEqual(graph.dependencies("a", transitive=True), ("b", "c", "d"))
        self.assertEqual(graph.dependents("a", transitive=True), ("c", "b"))
        self.assertEqual(graph.paths("a", "d"), (("a", "b", "c", "d"),))
        self.assertEqual(graph.paths("a", "a"), (("a",),))

    def test_self_loop(self):
        graph = DependencyGraph(["a"], [("a", "a")])
        self.assertEqual(graph.dependencies("a"), ("a",))
        self.assertEqual(graph.dependents("a"), ("a",))
        self.assertEqual(graph.dependencies("a", transitive=True), ())
        self.assertEqual(graph.dependents("a", transitive=True), ())
        self.assertEqual(graph.paths("a", "a"), (("a",),))

    def test_empty_graph(self):
        self.assertEqual(DependencyGraph([], []).to_dict(), {"services": [], "dependencies": []})

    def test_invalid_identifiers(self):
        for node in (None, 1, True, [], {}, "", " ", "a b", "a/b", "-a", "a\n", "é"):
            with self.subTest(node=node), self.assertRaises(ValueError):
                DependencyGraph([node], [])
        self.assertEqual(DependencyGraph(["service-1.test_name"], []).services, ("service-1.test_name",))

    def test_duplicate_nodes_and_edges(self):
        for nodes, edges in ((["a", "a"], []), (["a", "b"], [("a", "b"), ("a", "b")])):
            with self.subTest(edges=edges), self.assertRaises(ValueError):
                DependencyGraph(nodes, edges)
        self.assertEqual(len(DependencyGraph(["a", "b"], [("a", "b"), ("b", "a")]).edges), 2)

    def test_unknown_edge_references(self):
        for edge in (("a", "missing"), ("missing", "a"), ("missing", "missing")):
            with self.subTest(edge=edge), self.assertRaises(ValueError):
                DependencyGraph(["a"], [edge])

    def test_invalid_edge_shapes_and_containers(self):
        for nodes, edges in (("a", []), (None, []), (["a"], None), (["a"], ["aa"]), (["a"], [("a",)]), (["a"], [("a", "a", "a")]), (["a"], [("a", 3)])):
            with self.subTest(nodes=nodes, edges=edges), self.assertRaises(ValueError):
                DependencyGraph(nodes, edges)

    def test_unknown_queries(self):
        graph = self.graph()
        for query in (lambda: graph.dependencies("missing"), lambda: graph.dependents("missing"), lambda: graph.paths("missing", "store"), lambda: graph.paths("upstream", "missing"), lambda: graph.dependencies([])):
            with self.assertRaises(ValueError):
                query()

    def test_immutable_snapshot(self):
        nodes, edges = ["a", "b"], [["a", "b"]]
        graph = DependencyGraph(nodes, edges)
        nodes.append("c")
        edges[0][1] = "c"
        self.assertEqual(graph.edges, (("a", "b"),))
        with self.assertRaises(FrozenInstanceError):
            graph.services = ()

    def test_configuration_schema(self):
        for data in (None, [], {}, {"services": []}, {"services": [], "dependencies": [], "extra": 1}, {"services": "a", "dependencies": []}, {"services": [], "dependencies": {}}, {"services": ["a"], "dependencies": [[]]}, {"services": ["a"], "dependencies": [{"caller": "a"}]}, {"services": ["a"], "dependencies": [{"caller": "a", "dependency": "a", "extra": 1}]}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                DependencyGraph.from_dict(data)
        graph = self.graph()
        self.assertEqual(DependencyGraph.from_dict(graph.to_dict()), graph)

    def test_loader_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "graph.json"
            with self.assertRaisesRegex(ValueError, "Cannot load dependency graph"):
                load_dependency_graph(path)
            for content in (b"{", b"\xff", b'{"services":[],"services":[],"dependencies":[]}', b'{"services":["a"],"dependencies":[{"caller":"a","caller":"a","dependency":"a"}]}'):
                path.write_bytes(content)
                with self.subTest(content=content), self.assertRaises(ValueError):
                    load_dependency_graph(path)

    def test_cli_graph_and_unchanged_diagnosis(self):
        fixtures = Path(__file__).parent / "fixtures"
        for incident in ("operational", "security"):
            folder = fixtures / incident
            expected = asdict(diagnose(incident, load_evidence(folder)))
            output = io.StringIO()
            with patch("sys.argv", ["diagnosis", str(folder)]), contextlib.redirect_stdout(output):
                main()
            report = json.loads(output.getvalue())
            self.assertEqual(report["dependency_graph"], load_dependency_graph().to_dict())
            self.assertEqual(report["hypotheses"][0]["cause"], expected["hypotheses"][0]["cause"])
            self.assertGreaterEqual(report["hypotheses"][0]["score"], 40)

    def test_cli_custom_graph_and_configuration_error(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            graph_path = root / "graph.json"
            graph_path.write_text(json.dumps(self.graph().to_dict()))
            with patch("sys.argv", ["diagnosis", str(root), "--graph", str(graph_path)]), contextlib.redirect_stdout(io.StringIO()) as output:
                main()
            self.assertEqual(json.loads(output.getvalue())["dependency_graph"], self.graph().to_dict())
            graph_path.write_text("{}")
            with patch("sys.argv", ["diagnosis", str(root), "--graph", str(graph_path)]), contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as raised:
                main()
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("Cannot load dependency graph", error.getvalue())
