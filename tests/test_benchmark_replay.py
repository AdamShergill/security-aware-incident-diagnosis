"""R3A tests use synthetic contract inputs and the real offline replay adapter."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from diagnosis import benchmark_contracts as c
from diagnosis import benchmark_replay as r


def document(version, rows):
    return {"schema_version": version, "protocol": c.PROTOCOL, "records": rows}


def sample(slot, kind, value, *, status="observed", scope="target", port=None,
           start=0, end=100, collected=200):
    if status in {"missing", "invalid", "masked"}:
        start = end = collected = None
    return dict(slot=slot, kind=kind, status=status, value=value, scope=scope, port=port,
                start_us=start, end_us=end, collected_us=collected)


def episode(number, rows, execution="completed"):
    return dict(episode_id=f"e{number}", block_id="b1", position=number,
                execution=execution, telemetry=rows)


def oracle(number, cause, *, condition="H", validity="valid", impact="healthy",
           activity="none", recovery="passed", cleanup="passed"):
    return dict(episode_id=f"e{number}", condition=condition, cause=cause, validity=validity,
                impact=impact, policy_activity=activity, recovery=recovery, cleanup=cleanup)


def healthy():
    return [sample("t1", "request_status", 200),
            sample("t2", "backend_health", True, scope="service")]


def execute(episodes, oracles, ranker=r.default_ranker):
    parsed = c.parse_episodes(document(c.EPISODES_VERSION, episodes))
    predictions = r.replay(parsed, ranker)
    return r.join_ledger(predictions, c.parse_oracles(document(c.ORACLE_VERSION, oracles)))


class ContractTests(unittest.TestCase):
    def test_closed_schema_and_versions(self):
        payload = document(c.EPISODES_VERSION, [episode(1, healthy())])
        for key, value in (("schema_version", "r3a.episodes.v2"), ("protocol", "other")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                c.parse_episodes({**payload, key: value})
        for key in ("manifest", "cause", "filename", "condition"):
            bad = deepcopy(payload)
            bad["records"][0][key] = "injected"
            with self.subTest(key=key), self.assertRaises(ValueError):
                c.parse_episodes(bad)
        bad = deepcopy(payload)
        bad["records"][0]["telemetry"][0]["raw"] = "injected"
        with self.assertRaises(ValueError):
            c.parse_episodes(bad)

    def test_invalid_measurement_encodings(self):
        rows = [
            sample("t1", "policy_drop_delta", 0, port=8080),
            sample("t1", "policy_drop_delta", 1, port=8080, status="zero"),
            sample("t1", "policy_drop_delta", True, port=8080),
            sample("t1", "policy_drop_delta", -1, port=8080),
            sample("t1", "policy_drop_delta", 1, port=8080, end=0),
            sample("t1", "request_status", True),
            sample("t1", "request_status", 200, status="missing"),
            sample("t1", "request_status", 200, end=-1),
            sample("t1", "request_status", 200, collected=10),
        ]
        for row in rows:
            with self.subTest(row=row), self.assertRaises(ValueError):
                c.parse_telemetry(row)

    def test_duplicate_ids_positions_and_slots(self):
        first = episode(1, healthy())
        for rows in ([first, first], [first, {**first, "episode_id": "e2"}],
                     [{**first, "telemetry": healthy() + healthy()}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                c.parse_episodes(document(c.EPISODES_VERSION, rows))
        with self.assertRaises(ValueError):
            execute([first], [oracle(2, "no_fault")])
        with self.assertRaises(ValueError):
            execute([first], [oracle(1, "no_fault"), oracle(1, "no_fault")])

    def test_duplicate_json_fields_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.json"
            path.write_text('{"records": [], "records": []}')
            with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
                c.read_json(path)


class ReplayTests(unittest.TestCase):
    def test_healthy_sham_and_irrelevant_activity(self):
        decoy = sample("t3", "policy_drop_delta", 4, scope="other", port=8081)
        ledger = execute(
            [episode(1, healthy()), episode(2, healthy() + [decoy])],
            [oracle(1, "no_fault"), oracle(2, "no_fault", condition="I", activity="unrelated")],
        )
        self.assertEqual(len(ledger["candidates"]), 5)
        for record in ledger["records"]:
            for arm in record["arms"].values():
                self.assertEqual(arm["outcome"]["status"], "healthy")
                self.assertTrue(arm["metrics"]["top1"])
                self.assertFalse(arm["metrics"]["false_fault_alarm"])
                self.assertFalse(arm["metrics"]["false_security_attribution"])
                self.assertLessEqual(set(arm["outcome"]["evidence_ids"]), set(arm["evidence_slots"]))
        self.assertEqual(ledger["records"][1]["oracle"]["policy_activity"], "unrelated")
        self.assertEqual(ledger["records"][1]["telemetry"][2]["eligibility"], "outside_scope")

    def test_positive_target_counter_supports_policy_only_with_failed_call(self):
        delta = sample("t3", "policy_drop_delta", 4, scope="shared", port=8080)
        broken = [sample("t1", "request_status", 502), healthy()[1], delta]
        label = oracle(1, "network_policy_denial", condition="P", impact="http_502", activity="target")
        row = execute([episode(1, broken)], [label])["records"][0]
        base, graph, policy = row["arms"].values()
        self.assertFalse(base["metrics"]["top1"])
        self.assertFalse(graph["metrics"]["top1"])
        self.assertTrue(policy["metrics"]["top1"])
        self.assertEqual(policy["outcome"]["ranked"][0], "network_policy_denial")
        success = execute([episode(1, healthy() + [delta])], [oracle(1, "no_fault")])
        self.assertEqual(success["records"][0]["arms"][r.ARMS[-1][0]]["outcome"]["status"], "healthy")

    def test_statuses_masking_and_common_operational_ids(self):
        extra = [
            sample("t3", "policy_drop_delta", 0, status="zero", port=8080),
            sample("t4", "policy_drop_delta", None, status="missing", port=8080),
            sample("t5", "policy_drop_delta", None, status="invalid", port=8080),
            sample("t6", "policy_drop_delta", None, status="masked", port=8080),
            sample("t7", "policy_drop_delta", 5, port=8080, collected=6_000_001),
            sample("t8", "request_status", 502, start=-200, end=-100, collected=0),
        ]
        row = execute([episode(1, healthy() + extra)], [oracle(1, "no_fault")])["records"][0]
        self.assertEqual(row["capture_completeness"], "incomplete")
        base, graph, policy = row["arms"].values()
        self.assertEqual(base["telemetry_view"]["t3"], "masked")
        self.assertEqual(policy["telemetry_view"]["t3"], "zero")
        for slot, status in (("t4", "missing"), ("t5", "invalid"), ("t6", "masked"),
                             ("t7", "outside_window"), ("t8", "outside_window")):
            self.assertEqual(policy["telemetry_view"][slot], status)
        self.assertEqual(base["evidence_slots"], graph["evidence_slots"])
        self.assertEqual(base["evidence_slots"], {
            key: value for key, value in policy["evidence_slots"].items() if key.startswith("O")
        })

    def test_all_attempt_states_and_denominators_are_retained(self):
        rows = [episode(1, [], "not_attempted"), episode(2, [], "preflight_failed"),
                episode(3, [], "interrupted"), episode(4, healthy()), episode(5, [])]
        labels = [oracle(3, "no_fault", validity="invalid"),
                  oracle(4, "backend_unavailable", condition="B", impact="http_502",
                         recovery="failed", cleanup="failed")]
        entries = execute(rows, labels)["records"]
        self.assertEqual(len(entries), 5)
        self.assertEqual([entry["capture_completeness"] for entry in entries],
                         ["not_collected", "not_collected", "incomplete", "complete", "incomplete"])
        for index in (0, 1, 2, 4):
            self.assertTrue(all(arm["metrics"]["top1"] is None for arm in entries[index]["arms"].values()))
        wrong = entries[3]
        self.assertEqual(wrong["oracle"]["recovery"], "failed")
        self.assertEqual(wrong["oracle"]["cleanup"], "failed")
        self.assertTrue(all(arm["metrics"]["top1"] is False for arm in wrong["arms"].values()))

    def test_path_label_is_scoreable_and_default_abstains(self):
        rows = [episode(1, [sample("t1", "request_status", 502), healthy()[1]],
                        "capture_failed")]
        labels = [oracle(1, "non_policy_path_failure", condition="T", impact="http_502")]
        baseline = execute(rows, labels)["records"][0]
        self.assertTrue(all(arm["metrics"]["top1"] is False for arm in baseline["arms"].values()))

        def ranker(evidence, **kwargs):
            return c.Outcome("ranked", ("non_policy_path_failure",), (evidence[0].evidence_id,))

        custom = execute(rows, labels, ranker)["records"][0]
        self.assertTrue(all(arm["metrics"]["top1"] and arm["metrics"]["target_correct"]
                            for arm in custom["arms"].values()))

    def test_exceptions_and_invalid_predictions_become_scored_rows(self):
        def raises(*args, **kwargs):
            raise RuntimeError("sensitive source path")

        def bad(*args, **kwargs):
            return c.Outcome("healthy", ("no_fault",), ("unresolved",))

        for ranker, code in ((raises, "ranker_exception"), (bad, "invalid_outcome")):
            ledger = execute([episode(1, healthy())], [oracle(1, "no_fault")], ranker)
            self.assertNotIn("sensitive source path", json.dumps(ledger))
            for arm in ledger["records"][0]["arms"].values():
                self.assertEqual(arm["outcome"]["status"], "prediction_error")
                self.assertEqual(arm["error_code"], code)
                self.assertFalse(arm["metrics"]["top1"])

    def test_determinism_and_oracle_isolation(self):
        rows = [episode(1, healthy()), episode(2, [])]
        original = execute(rows, [oracle(1, "no_fault"), oracle(2, "no_fault")])
        shuffled = [dict(item, telemetry=list(reversed(item["telemetry"]))) for item in reversed(rows)]
        self.assertEqual(original, execute(shuffled, [oracle(2, "no_fault"), oracle(1, "no_fault")]))
        seen = []

        def observe(evidence, **options):
            seen.append((evidence, options))
            return r.default_ranker(evidence, **options)

        execute(rows, [oracle(1, "no_fault")], observe)
        changed = deepcopy(rows)
        changed[0].update(episode_id="e991", block_id="b913")
        changed[0]["telemetry"][0]["slot"] = "t999"
        expected_calls = seen.copy()
        seen.clear()
        execute(changed, [oracle(991, "network_policy_denial", condition="P", activity="target")], observe)
        # Only episode ordering changes after renaming the block.
        self.assertEqual(expected_calls[:3], seen[3:])
        self.assertEqual(expected_calls[3:], seen[:3])

    def test_cli_emits_versioned_json(self):
        with tempfile.TemporaryDirectory() as folder:
            episodes = Path(folder) / "episodes.json"
            labels = Path(folder) / "oracle.json"
            episodes.write_text(json.dumps(document(c.EPISODES_VERSION, [episode(1, healthy())])))
            labels.write_text(json.dumps(document(c.ORACLE_VERSION, [oracle(1, "no_fault")])))
            result = subprocess.run([sys.executable, "-m", "diagnosis.benchmark_replay",
                                     str(episodes), str(labels)], check=True, capture_output=True,
                                    text=True)
        self.assertEqual(json.loads(result.stdout)["schema_version"], c.LEDGER_VERSION)
