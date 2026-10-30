#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Ownership and observed-evidence regressions for the extended guest harness."""
import importlib.util
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import subprocess
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

FIXTURE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(FIXTURE))
spec = importlib.util.spec_from_file_location('extended_fixture', FIXTURE / 'extended.py')
EXTENDED = importlib.util.module_from_spec(spec)
spec.loader.exec_module(EXTENDED)


class FakeRun(EXTENDED.ExtendedRun):
    """Exercise real execute/start/down control flow without a daemon."""
    def __init__(self, output, *, existing_vm=None, existing_stack=None,
                 partial_start=False, cleanup_failure=False, fault_failure=False):
        super().__init__(output, 'vm', ('faults',) if fault_failure else ())
        self.calls = []
        self.present = {'unrelated-user-vm'}
        if existing_vm:
            self.present.add(existing_vm)
        self.existing_stack = existing_stack
        self.partial_start = partial_start
        self.cleanup_failure = cleanup_failure
        self.fault_failure = fault_failure

    def vm_command(self, name, *args, timeout=60):
        self.calls.append((name, args))
        if args[:2] == ('stack', 'list'):
            return 'NAME STATE\n' + (self.existing_stack + ' running\n' if self.existing_stack else '')
        if args[:2] == ('stack', 'up'):
            stack = EXTENDED.FAULT if name.startswith(EXTENDED.FAULT) else EXTENDED.MAIN
            self.present.update(self.owned[stack][1])
            if self.partial_start:
                raise RuntimeError('injected partial stack startup failure')
        if args[:2] == ('stack', 'down'):
            stack = EXTENDED.FAULT if name.startswith(EXTENDED.FAULT) else EXTENDED.MAIN
            if self.cleanup_failure or (self.fault_failure and stack == EXTENDED.FAULT):
                raise RuntimeError('injected owned-stack cleanup failure')
            self.present.difference_update(self.owned[stack][1])
        return '{}'

    def inventory(self, name):
        self.calls.append((name, ('inventory',)))
        return {'machines': [{'name': item} for item in sorted(self.present)]}

    def record_sources(self):
        self.calls.append(('record-sources', ()))

    def setup_hcas(self, names):
        for index, name in enumerate(names):
            self.devices[name] = {'port_guid': f'0x{index + 1:016x}'}

    def positive_pair(self, names, label):
        self.calls.append((label, ('positive-pair', *names)))

    def collect_logs(self, label, names):
        self.calls.append((label, ('collect', *names)))

    def advanced(self, server, client, scenario, label):
        raise RuntimeError('injected fault-probe failure')


class OwnershipTests(unittest.TestCase):
    def test_existing_vm_refuses_ownership_without_cleanup(self):
        for existing in (*EXTENDED.IB, *EXTENDED.ETH, *EXTENDED.FAULT_VMS):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as directory:
                run = FakeRun(Path(directory), existing_vm=existing)
                self.assertFalse(run.execute())
                self.assertEqual(run.report['cleanup'], 'not_needed')
                self.assertIn('refusing ownership', run.report['error'])
                self.assertIn(existing, run.present)
                self.assertFalse(any(args[:2] in (('stack', 'up'), ('stack', 'down'))
                                     for _, args in run.calls))

    def test_existing_stack_refuses_ownership_without_cleanup(self):
        for existing in (EXTENDED.MAIN, EXTENDED.FAULT):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as directory:
                run = FakeRun(Path(directory), existing_stack=existing)
                self.assertFalse(run.execute())
                self.assertEqual(run.report['cleanup'], 'not_needed')
                self.assertFalse(any(args[:2] in (('stack', 'up'), ('stack', 'down'))
                                     for _, args in run.calls))

    def test_partial_stack_up_is_owned_and_cleaned_without_touching_unrelated_vm(self):
        with tempfile.TemporaryDirectory() as directory:
            run = FakeRun(Path(directory), partial_start=True)
            self.assertFalse(run.execute())
            self.assertEqual(run.report['error'], 'injected partial stack startup failure')
            self.assertEqual(run.report['cleanup'], 'passed')
            self.assertEqual(run.present, {'unrelated-user-vm'})
            self.assertEqual(run.owned, {})
            self.assertTrue(any(args[:2] == ('stack', 'down') for _, args in run.calls))
            stored = json.loads((Path(directory) / 'report.json').read_text())
            self.assertEqual(stored['status'], 'failed')
            self.assertEqual(stored['error'], run.report['error'])

    def test_cleanup_failure_preserves_original_start_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            run = FakeRun(Path(directory), partial_start=True, cleanup_failure=True)
            self.assertFalse(run.execute())
            self.assertEqual(run.report['error'], 'injected partial stack startup failure')
            self.assertEqual(run.report['cleanup'], 'failed')
            self.assertEqual(run.report['cleanup_errors'], ['injected owned-stack cleanup failure'])
            self.assertIn(EXTENDED.MAIN, run.owned)
            self.assertIn('unrelated-user-vm', run.present)

    def test_fault_cleanup_does_not_replace_original_probe_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            run = FakeRun(Path(directory), fault_failure=True)
            self.assertFalse(run.execute())
            self.assertIn('injected fault-probe failure', run.report['error'])
            self.assertEqual(run.report['cleanup'], 'failed')
            self.assertTrue(any('injected owned-stack cleanup failure' in error
                                for error in run.report['cleanup_errors']))

    def test_fault_collection_failure_does_not_prevent_cleanup_attempt(self):
        class FailedCollection(FakeRun):
            def collect_logs(self, label, names):
                if label.startswith('fault-'):
                    raise RuntimeError('injected phase log collection failure')
                return super().collect_logs(label, names)

        with tempfile.TemporaryDirectory() as directory:
            run = FailedCollection(Path(directory), fault_failure=True)
            self.assertFalse(run.execute())
            self.assertIn('injected fault-probe failure', run.report['error'])
            self.assertTrue(any(name == EXTENDED.FAULT + '-down' for name, _ in run.calls))
            self.assertEqual(run.report['phase_cleanup_errors'][0]['errors'],
                             ['injected phase log collection failure', 'injected owned-stack cleanup failure'])


class ArtifactProvenanceTests(unittest.TestCase):
    def test_combined_resources_and_faults_keep_checkpoints_and_background_logs_distinct(self):
        class NamingRun(EXTENDED.ExtendedRun):
            def pair(self, label, server, client, port, server_args, client_args, check):
                # Exercise the real Background filename and record creation,
                # without starting a VM or depending on guest payload results.
                process = EXTENDED.Background(self, label + '-server', [label])
                try:
                    process.finish()
                    return {}
                finally:
                    process.close()

            def start_stack(self, name, document):
                self.profile = next(iter(document['devices'].values()))['parameters']

            def setup_hcas(self, names):
                pass

            def discover(self, name):
                return {'state': '4: ACTIVE'}

            def collect_native(self, label, names):
                record = dict(mode=self.profile['fault_mode'], target=self.profile['fault_target'],
                              attachment=self.profile['fault_port'], action=self.profile['fault_mode'],
                              applied=True, psn=1, second_psn=2)
                return {'receiver': 'mlx5-ib-fault ' + json.dumps(record)}

            def collect_logs(self, label, names):
                pass

            def down(self, name):
                pass

        def background_process(args, **kwargs):
            kwargs['stdout'].write(args[0] + '\n')
            return SimpleNamespace(returncode=0, poll=lambda: 0, wait=lambda timeout: 0)

        with tempfile.TemporaryDirectory() as directory:
            run = NamingRun(Path(directory), 'vm', ('resources', 'faults', 'coexistence'))
            run.devices = {name: {'device': 'test-hca'} for name in (*EXTENDED.IB, *EXTENDED.FAULT_VMS)}
            checkpoints = []
            run.ethernet = SimpleNamespace(checkpoint=checkpoints.append)
            with patch.object(EXTENDED.subprocess, 'Popen', side_effect=background_process):
                run.resources()
                run.faults()
            checks = [record['name'] for record in run.report['checks']]
            logs = [record['log'] for record in run.report['commands']]
            self.assertEqual(len(set(checkpoints)), len(checkpoints), 'cross-group Ethernet checkpoint collision')
            self.assertEqual(len(set(checks)), len(checks), 'cross-group check name collision')
            self.assertEqual(len(set(logs)), len(logs), 'cross-group background log overwrite')
            self.assertIn('after-retry-exhaustion', checkpoints)
            self.assertIn('after-fault-retry-exhaustion', checkpoints)
            for record in run.report['commands']:
                self.assertEqual((run.output / record['log']).read_text(), record['argv'][0] + '\n')

    def test_repeated_native_capture_preserves_every_raw_file_and_recorded_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            live = output / 'live-native.log'
            run = EXTENDED.ExtendedRun(output, 'vm', ())
            run.inventory = lambda label: {'machines': [{'name': 'endpoint',
                                                         'runtime': {'log_path': str(live)}}]}
            captures = (b'initial fault evidence\xff\n', b'initial fault evidence\xff\nrecovery evidence\n')
            for data in captures:
                live.write_bytes(data)
                run.collect_native('same-phase', ('endpoint',))
            records = run.report['native_logs']
            self.assertEqual(len(records), 2)
            self.assertEqual(len({record['log'] for record in records}), 2)
            for record, original in zip(records, captures):
                saved = (output / record['log']).read_bytes()
                self.assertEqual(saved, original)
                self.assertEqual(hashlib.sha256(saved).hexdigest(), record['sha256'])
                self.assertFalse(record['truncated'])

    def test_repeated_fault_stack_preserves_each_profile_and_cleans_its_own_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            run = FakeRun(output)
            profiles = [EXTENDED.topology(Path('/tmp/source'), 'amd64', fault=fault)
                        for fault in (EXTENDED.FAULTS[0], EXTENDED.FAULTS[-1])]
            paths = []
            for document in profiles:
                run.start_stack(EXTENDED.FAULT, document)
                paths.append(run.owned[EXTENDED.FAULT][0])
                run.down(EXTENDED.FAULT)
            self.assertEqual(len(set(paths)), 2)
            records = run.report['stack_manifests']
            self.assertEqual(len(records), 2)
            for path, document, record in zip(paths, profiles, records):
                self.assertEqual(json.loads(path.read_text()), document)
                self.assertEqual(path.name, record['file'])
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), record['sha256'])
            downs = [args for _, args in run.calls if args[:2] == ('stack', 'down')]
            self.assertEqual([args[-1] for args in downs], [str(path) for path in paths])


class ReadinessTests(unittest.TestCase):
    @staticmethod
    def local_runner(output):
        run = FakeRun(output)

        def shell(_machine, _label, *args, timeout=60):
            # Execute exactly the guest readiness script against local temporary
            # files. No VM command or privileged shell is run in these tests.
            assert args[:2] == ('sudo', 'timeout')
            assert args[3:5] == ('python3', '-c')
            return subprocess.run([sys.executable, '-c', args[5], args[6]],
                                  capture_output=True, text=True, check=True,
                                  timeout=float(args[2])).stdout

        run.shell = shell
        return run

    def test_empty_then_partial_json_does_not_become_readiness(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'ready.json'
            path.write_text('')
            evidence = {'pid': 123, 'local_qpn': 8, 'local_lid': 2, 'guard_state': 'INIT'}

            def publish():
                time.sleep(.05)
                path.write_text('{"pid":')
                time.sleep(.05)
                path.write_text(json.dumps(evidence))

            writer = threading.Thread(target=publish)
            writer.start()
            try:
                run = self.local_runner(Path(directory))
                process = SimpleNamespace(process=SimpleNamespace(poll=lambda: None), log=path)
                self.assertEqual(run.wait_file('unused', str(path), 'ready', process, timeout=2), evidence)
            finally:
                writer.join(timeout=2)

    def test_malformed_record_remains_bounded_and_never_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'ready.json'
            path.write_text('{"partial":')
            run = self.local_runner(Path(directory))
            process = SimpleNamespace(process=SimpleNamespace(poll=lambda: None), log=path)
            with self.assertRaises(subprocess.TimeoutExpired):
                run.wait_file('unused', str(path), 'ready', process, timeout=.2)

    def test_record_from_an_exited_probe_does_not_authorize_the_action(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'ready.json'
            path.write_text('{"pid":123}')
            run = self.local_runner(Path(directory))
            process = SimpleNamespace(process=SimpleNamespace(poll=lambda: 1), log=path)
            with self.assertRaisesRegex(RuntimeError, 'probe exited before the action'):
                run.wait_file('unused', str(path), 'ready', process, timeout=2)


class IsolationCounterTests(unittest.TestCase):
    @staticmethod
    def counters(packets=20000, data=40000, errors=0):
        return dict(port_rcv_packets=packets, port_rcv_data=data, port_rcv_errors=errors)

    def test_rejected_local_requests_and_no_foreign_arrivals_prove_containment(self):
        before = {'local': self.counters(), 'foreign': self.counters()}
        after = {'local': self.counters(errors=3), 'foreign': self.counters()}
        deltas = EXTENDED.isolation_counter_evidence(before, after, 'local', 'foreign')
        self.assertEqual(deltas['local']['port_rcv_errors'], 3)
        self.assertEqual(deltas['local']['port_rcv_packets'], 0)
        self.assertEqual(set(deltas['foreign'].values()), {0})

    def test_foreign_rejection_is_leakage_even_when_accepted_packets_do_not_change(self):
        before = {'local': self.counters(), 'foreign': self.counters()}
        for counters in (self.counters(errors=1), self.counters(packets=20001),
                         self.counters(data=40001)):
            after = {'local': self.counters(errors=3), 'foreign': counters}
            with self.subTest(counters=counters), self.assertRaisesRegex(RuntimeError, 'Cross-fabric target'):
                EXTENDED.isolation_counter_evidence(before, after, 'local', 'foreign')

    def test_perfquery_self_traffic_is_never_subtracted_or_tolerated(self):
        before = {'local': self.counters(), 'foreign': self.counters()}
        after = {'local': self.counters(packets=20008, errors=3),
                 'foreign': self.counters(packets=20008)}
        with self.assertRaisesRegex(RuntimeError, 'Cross-fabric target'):
            EXTENDED.isolation_counter_evidence(before, after, 'local', 'foreign')

    def test_unchanged_guards_or_accepted_traffic_alone_do_not_prove_request_arrival(self):
        before = {'local': self.counters(), 'foreign': self.counters()}
        for local in (self.counters(), self.counters(packets=20008)):
            with self.subTest(local=local), self.assertRaisesRegex(RuntimeError, 'No local-cable rejection'):
                EXTENDED.isolation_counter_evidence(before, dict(before, local=local), 'local', 'foreign')

    def test_missing_invalid_and_saturated_counters_cannot_prove_absence(self):
        malformed = [None, {}, dict(self.counters(), extra=0)]
        for name, bits in EXTENDED.ISOLATION_COUNTER_BITS.items():
            for value in (True, '0', 0.0, -1, 1 << bits):
                malformed.append(dict(self.counters(), **{name: value}))
            missing = self.counters()
            del missing[name]
            malformed.append(missing)
        malformed.append(self.counters(errors=65535))
        for snapshot in malformed:
            with self.subTest(snapshot=snapshot), self.assertRaises(RuntimeError):
                EXTENDED.validate_isolation_snapshot(snapshot, 'test')

    def test_reset_or_wrap_cannot_look_like_no_foreign_traffic(self):
        before = {'local': self.counters(errors=1), 'foreign': self.counters(errors=1)}
        for name in ('local', 'foreign'):
            for field in EXTENDED.ISOLATION_COUNTER_BITS:
                after = {'local': self.counters(errors=4), 'foreign': self.counters(errors=1)}
                after[name][field] = before[name][field] - 1
                with self.subTest(name=name, field=field), self.assertRaisesRegex(RuntimeError, 'decreased or reset'):
                    EXTENDED.isolation_counter_evidence(before, after, 'local', 'foreign')

    def test_query_only_samples_must_stabilize_and_are_retained(self):
        with tempfile.TemporaryDirectory() as directory:
            run = FakeRun(Path(directory))
            samples = iter((self.counters(packets=1), self.counters(packets=2), self.counters(packets=2)))
            run.isolation_snapshot = lambda *args, **kwargs: next(samples)
            evidence = run.quiet_isolation_counters(('local',), 'observe', timeout=1)
            self.assertEqual(len(evidence), 3)
            self.assertEqual(evidence[-2], evidence[-1])
            self.assertNotEqual(evidence[0], evidence[-1])

    def test_observer_self_traffic_never_reaches_quiet_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            run = FakeRun(Path(directory))
            calls = []

            def perturbed(*args, **kwargs):
                calls.append(1)
                return self.counters(packets=8 * len(calls))

            run.isolation_snapshot = perturbed
            with self.assertRaisesRegex(RuntimeError, 'did not become quiescent'):
                run.quiet_isolation_counters(('local',), 'observe', timeout=.25)
            self.assertGreaterEqual(len(calls), 2)

    def test_query_only_counter_reset_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            run = FakeRun(Path(directory))
            samples = iter((self.counters(errors=3), self.counters(errors=0)))
            run.isolation_snapshot = lambda *args, **kwargs: next(samples)
            with self.assertRaisesRegex(RuntimeError, 'decreased or reset'):
                run.quiet_isolation_counters(('local',), 'observe', timeout=1)


class ResourceRecoveryTests(unittest.TestCase):
    def test_each_peer_reset_has_immediate_same_fabric_fresh_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            run = FakeRun(Path(directory))
            calls = []
            run.advanced = lambda server, client, scenario, label: calls.append(('probe', scenario, server, client))
            run.positive_pair = lambda names, label: calls.append(('recovery', *names))
            run.checkpoint = lambda label: calls.append(('independent', label))
            run.resources()
            resets = [index for index, entry in enumerate(calls) if entry[:2] == ('probe', 'peer-qp-reset')]
            self.assertEqual(len(resets), 2)
            for index in resets:
                self.assertEqual(calls[index + 1], ('recovery', *calls[index][2:]))
            self.assertIn(('independent', 'after-peer-qp-reset'), calls)


class FaultEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.profile = next(profile for profile in EXTENDED.FAULTS if profile[1] == 'reorder')
        self.record = dict(mode='reorder', target='rc-read-response', attachment='a',
                           action='reorder', applied=True, psn=0x102030, second_psn=0x102031)

    @staticmethod
    def log(record):
        return 'native runtime: mlx5-ib-fault ' + json.dumps(record) + '\n'

    def test_distinct_observed_reorder_passes(self):
        self.assertEqual(EXTENDED.fault_evidence(self.log(self.record), self.profile), [self.record])

    def test_configuration_and_timed_out_hold_do_not_prove_reordering(self):
        for changes in ({'action': 'configured'}, {'action': 'hold-timeout'},
                        {'action': 'hold'}, {'applied': False}, {'applied': 1}):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                EXTENDED.fault_evidence(self.log(dict(self.record, **changes)), self.profile)

    def test_mismatched_mode_target_or_port_is_rejected(self):
        for changes in ({'mode': 'drop'}, {'target': 'rc-request'}, {'attachment': 'b'}):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                EXTENDED.fault_evidence(self.log(dict(self.record, **changes)), self.profile)

    def test_both_sequence_numbers_must_be_real_distinct_24_bit_integers(self):
        for changes in ({'second_psn': self.record['psn']}, {'psn': None}, {'second_psn': None},
                        {'psn': '1'}, {'second_psn': True}, {'psn': -1}, {'second_psn': 0x1000000}):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                EXTENDED.fault_evidence(self.log(dict(self.record, **changes)), self.profile)
        for missing in ('psn', 'second_psn'):
            record = dict(self.record)
            del record[missing]
            with self.subTest(missing=missing), self.assertRaises(RuntimeError):
                EXTENDED.fault_evidence(self.log(record), self.profile)


class TopologyTests(unittest.TestCase):
    def test_arm_guests_use_the_existing_native_firmware_profile(self):
        document = EXTENDED.topology(Path('/tmp/source'), 'arm64', ethernet=True)
        for vm in document['vms'].values():
            self.assertEqual(vm['arch'], 'aarch64')
            self.assertEqual(vm['firmware'], '/usr/share/AAVMF/AAVMF_CODE.fd')
            self.assertEqual(vm['accelerator'], 'kvm')

    def test_independent_fabrics_use_native_hcas_and_existing_stack_fields(self):
        root = Path('/tmp/composed-source')
        document = EXTENDED.topology(root, 'amd64', ethernet=True)
        self.assertEqual(set(document), {'version', 'name', 'networks', 'devices', 'vms'})
        self.assertEqual(document['version'], '0.6')
        self.assertEqual(set(document['vms']), set((*EXTENDED.IB, *EXTENDED.ETH)))
        for index, name in enumerate(EXTENDED.IB):
            vm = document['vms'][name]
            self.assertEqual(vm['arch'], 'x86_64')
            self.assertEqual(vm['accelerator'], 'kvm')
            self.assertEqual(vm['cpu_model'], 'host')
            self.assertEqual(vm['devices'], {'hca': {'source': 'cable-' + str(index // 2),
                                                   'port': 'ab'[index % 2]}})
            self.assertEqual(vm['nics'][0]['network'], EXTENDED.MAIN + '-management')
            self.assertNotIn('network', vm['devices']['hca'])
        for cable in ('cable-0', 'cable-1'):
            self.assertEqual(document['devices'][cable],
                             {'build': str(root / 'devices/mlx5/cmd/mlx5-ib')})
        for name in EXTENDED.ETH:
            vm = document['vms'][name]
            self.assertEqual(vm['nics'], [])
            self.assertEqual(vm['devices']['nic']['port'], 'dpu')
            self.assertEqual(vm['devices']['nic']['network'], EXTENDED.MAIN + '-ethernet')

    def test_fault_parameters_change_only_the_native_device_profile(self):
        for profile in EXTENDED.FAULTS:
            with self.subTest(profile=profile):
                document = EXTENDED.topology(Path('/tmp/source'), 'amd64', fault=profile)
                self.assertEqual(set(document['vms']), set(EXTENDED.FAULT_VMS))
                self.assertEqual(set(document['devices']), {'cable-0'})
                self.assertEqual(document['devices']['cable-0']['parameters'],
                                 dict(fault_mode=profile[1], fault_target=profile[2],
                                      fault_port=profile[3], fault_count=str(profile[4])))
                for vm in document['vms'].values():
                    self.assertEqual(set(vm['devices']['hca']), {'source', 'port'})
                    self.assertNotIn('forward', vm)
                    self.assertNotIn('command', vm)


if __name__ == '__main__':
    unittest.main(verbosity=2)
