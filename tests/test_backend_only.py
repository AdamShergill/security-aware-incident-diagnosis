"""Offline B-only feasibility selection and mutation boundary regressions."""
import io
import json
from contextlib import redirect_stdout
import unittest
from unittest.mock import patch

import test_healthy_sham as healthy
from test_benchmark_pilot import PROJECT, action, simulated_capture
from diagnosis import benchmark_pilot as pilot, pilot_runtime as live


class BackendBlockTests(unittest.TestCase):
    setUp = healthy.HealthyOnlyBlockTests.setUp
    rows = healthy.HealthyOnlyBlockTests.rows

    def run_b(self, collector=None):
        self.runtime.action_state.return_value = action('B')
        return pilot.run_block(self.root, PROJECT, 17, self.runtime,
                               collector or (lambda runtime: simulated_capture('B')),
                               backend_only=True)

    def label(self):
        return next(r for r in self.rows('oracle.private.json') if r['condition'] == 'B')

    def test_good_path_retains_randomization_slots_and_unattempted_conditions(self):
        self.assertTrue(self.run_b())
        schedule = json.loads((self.root / 'schedule.private.json').read_text())
        self.assertEqual(schedule['order'], pilot.plan(17)['order'])
        self.assertEqual(schedule['execution_order'], ['B'])
        self.assertEqual(schedule['mode'], 'backend_only')
        self.assertEqual(schedule['offset_seconds'], pilot.OFFSETS)
        self.assertEqual(schedule['slots'], json.loads(json.dumps(pilot.SLOTS)))
        self.runtime.restrict_to_backend.assert_called_once()
        self.runtime.prepare.assert_called_once_with(build=True)
        self.runtime.cleanup.assert_called_once()
        self.runtime.ready.assert_called_once()
        self.runtime.reset.assert_called_once()
        self.assertEqual(self.label()['cause'], 'backend_unavailable')
        self.assertEqual(self.label()['recovery'], 'passed')
        for condition, row in zip(schedule['order'], self.rows('episodes.json')):
            self.assertEqual(row['execution'], 'completed' if condition == 'B' else 'not_attempted')
            self.assertEqual(len(row['telemetry']), 8 if condition == 'B' else 0)
        b = next(r for r in self.rows('evaluation.private.json') if r['oracle']['condition'] == 'B')
        self.assertTrue(all(arm['metrics']['top1'] for arm in b['arms'].values()))

    def test_misleading_healthy_probe_invalidates_b(self):
        def collect(_):
            result = simulated_capture('B')
            result['samples']['oracle_health']['value'] = {'status': 200}
            return result
        self.assertFalse(self.run_b(collect))
        self.assertEqual(self.label()['validity'], 'invalid')
        self.runtime.cleanup.assert_called_once()

    def test_unexpected_recovery_during_capture_invalidates_b(self):
        def collect(_):
            self.runtime.action_state.return_value = action('H')
            return simulated_capture('B')
        self.assertFalse(self.run_b(collect))
        self.assertEqual(self.label()['validity'], 'invalid')

    def test_preflight_failure_only_marks_b(self):
        self.runtime.preflight.side_effect = live.SafetyError('foreign resource')
        self.assertFalse(self.run_b())
        self.assertEqual(sum(r['execution'] == 'preflight_failed' for r in self.rows('episodes.json')), 1)
        self.runtime.apply.assert_not_called()

    def test_interrupted_capture_retains_attempt_and_recovers(self):
        def collect(_):
            raise KeyboardInterrupt()
        self.assertFalse(self.run_b(collect))
        self.assertTrue(any(r['execution'] == 'interrupted' for r in self.rows('episodes.json')))
        self.runtime.cleanup.assert_called_once()
        self.assertEqual(self.label()['recovery'], 'passed')

    def test_uncertain_stop_retains_cleanup_failure_and_prevents_reset(self):
        self.runtime.apply.side_effect = TimeoutError('stop uncertain')
        self.runtime.cleanup.side_effect = live.SafetyError('uncertain')
        self.assertFalse(self.run_b())
        self.assertEqual(self.label()['cleanup'], 'failed')
        self.runtime.reset.assert_not_called()

    def test_failed_recovery_is_retained(self):
        self.runtime.ready.side_effect = live.SafetyError('not ready')
        self.assertFalse(self.run_b())
        self.assertEqual(self.label()['recovery'], 'failed')

    def test_missing_security_does_not_become_zero(self):
        def collect(_):
            result = simulated_capture('B')
            result['samples']['policy_after']['status'] = 'missing'
            return result
        self.assertTrue(self.run_b(collect))
        b = next(r for r in self.rows('episodes.json') if r['execution'] == 'completed')
        self.assertTrue(all(r['status'] == 'missing' for r in b['telemetry'][-2:]))

    def test_dry_run_no_host_access_and_exclusive_flags(self):
        with patch('sys.argv', ['pilot', '--backend-only', '--dry-run', '--seed', '17']), patch.object(pilot, 'Runtime') as runtime, redirect_stdout(io.StringIO()) as output:
            pilot.main()
        runtime.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())['execution_order'], ['B'])
        with self.assertRaises(ValueError):
            pilot.plan(17, healthy_only=True, backend_only=True)


class BackendRuntimeTests(unittest.TestCase):
    def setUp(self):
        healthy.HealthyOnlyRuntimeTests.setUp(self)
        self.runtime.healthy_only = False
        self.runtime.backend_only = True

    test_direct_namespace_api_rejects_writes_and_wrapper_bypasses = healthy.HealthyOnlyRuntimeTests.test_direct_namespace_api_rejects_writes_and_wrapper_bypasses
    test_read_allowlist_preserves_symmetric_observation_operations = healthy.HealthyOnlyRuntimeTests.test_read_allowlist_preserves_symmetric_observation_operations
    test_suspect_fault_state_cannot_trigger_mutating_cleanup = healthy.HealthyOnlyRuntimeTests.test_suspect_fault_state_cannot_trigger_mutating_cleanup

    def test_only_b_intent_and_action_allowed(self):
        for condition in ('H', 'P', 'T', 'I'):
            with self.assertRaises(live.SafetyError):
                self.runtime.intent(condition, 'r3b-' + '1' * 32)
            with self.assertRaises(live.SafetyError):
                self.runtime.apply({'condition': condition, 'rule': None})
        for tool in ('iptables', 'tc'):
            with self.assertRaises(live.SafetyError):
                self.runtime.mutate_net(tool, 'anything')

    def test_exact_backend_lifecycle_checks_namespace_and_rejects_foreign_ids(self):
        r = self.runtime
        with patch.object(r, 'docker') as docker, patch.object(r, 'verify_backend_identity') as identity, patch.object(r, 'namespace', return_value=(1, 'start', 'net:[2]')):
            r.scopes[r.backend] = (1, 'start', 'net:[2]')
            r.mutate(r.docker, 'stop', '--time', '2', r.backend)
            r.mutate(r.docker, 'start', r.backend)
            self.assertEqual(identity.call_count, 2)
            for args in [('stop', '--time', '2', r.upstream), ('start', 'foreign'), ('stop', r.backend)]:
                with self.assertRaises(live.SafetyError):
                    r.mutate(r.docker, *args)
            self.assertEqual(docker.call_count, 2)
            r.scopes[r.backend] = (2, 'changed', 'net:[3]')
            with self.assertRaises(live.SafetyError):
                r.mutate(r.docker, 'stop', '--time', '2', r.backend)

    def test_foreign_backend_service_refused_before_start(self):
        with patch.object(self.runtime, 'inspect', return_value={'Config': {'Labels': {'com.docker.compose.service': 'upstream'}}, 'NetworkSettings': {'Networks': {}}, 'HostConfig': {}}), patch.object(self.runtime, 'docker') as docker:
            with self.assertRaises(live.SafetyError):
                self.runtime.mutate(self.runtime.docker, 'start', self.runtime.backend)
        docker.assert_not_called()
