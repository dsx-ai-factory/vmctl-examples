# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Protect ownership/cleanup and reject incomplete stock-tool output."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    'acceptance', Path(__file__).resolve().parents[2] / 'acceptance.py')
ACCEPTANCE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ACCEPTANCE)


class StartupFailure(ACCEPTANCE.Run):
    def __init__(self, output, existing=False, cleanup_fails=False):
        super().__init__(output, 'unused-vm')
        self.calls = []
        self.existing = existing
        self.cleanup_fails = cleanup_fails

    def record_sources(self):
        pass  # This fake never launches a device and does not inspect other repositories.

    def vm_command(self, name, *args, timeout=60):
        self.calls.append(name)
        if name == 'inventory-before':
            names = [{'name': 'infiniband-a'}] if self.existing else []
            return json.dumps({'machines': names})
        if name == 'inventory-after':
            return '{"machines": []}'
        if name == 'up':
            raise RuntimeError('injected partial startup failure')
        if name == 'down' and self.cleanup_fails:
            raise RuntimeError('injected cleanup failure')
        return ''


def endpoints():
    return {name: {'device': 'mlx5_0', 'node_guid': f'node-{index}',
                   'port_guid': f'port-{index}', 'lid': index,
                   'state': '4: ACTIVE', 'physical_state': '5: LinkUp'}
            for index, name in enumerate(ACCEPTANCE.MACHINES, start=1)}


class Recovery(ACCEPTANCE.Run):
    def __init__(self, output, changed_guid=False):
        super().__init__(output, 'unused-vm')
        self.calls = []
        self.active = endpoints()
        self.changed_guid = changed_guid

    def vm_command(self, name, *args, timeout=60):
        self.calls.append((name, args))
        if name == 'before-restart-opensm':
            return 'timestamp 0x02 -> SUBNET UP\n'
        if '-ready-attempt-' in name:
            return ACCEPTANCE.READINESS_MARKER + '\n'
        if name == 'restart-b-setup':
            result = self.active['infiniband-b'].copy()
            if self.changed_guid:
                result['port_guid'] = 'unexpected-new-identity'
            return json.dumps(result)
        return ''

    def discover(self, machine, timeout=15):
        return dict(self.active[machine], state='1: DOWN', physical_state='2: Polling')

    def wait_subnet(self, phase, minimum_messages=1):
        self.calls.append(('wait-subnet', (phase, minimum_messages)))
        return self.active

    def native_logs(self, phase=''):
        self.calls.append(('native-logs', (phase,)))

    def pingpong(self, *args, **kwargs):
        self.calls.append(('pingpong', (args, kwargs)))

    def conformance(self, *args, **kwargs):
        self.calls.append(('conformance', (args, kwargs)))


class Clock:
    def __init__(self):
        self.now = 0

    def sleep(self, seconds):
        self.now += seconds


class ListenerProcess:
    def __init__(self, clock, stream, finish=8, code=0):
        self.clock, self.stream, self.finish, self.code = clock, stream, finish, code
        self.returncode = None

    def poll(self):
        if self.returncode is None and self.clock.now >= self.finish:
            self.returncode = self.code
            self.stream.write('LISTEN 0 1 0.0.0.0:18516 0.0.0.0:*\n' if self.code == 0
                              else 'guest-side readiness timed out\n')
            self.stream.flush()
        return self.returncode

    def terminate(self):
        self.returncode = -15
        self.stream.write('readiness command canceled\n')
        self.stream.flush()

    def wait(self, timeout=None):
        return self.returncode


class HarnessTests(unittest.TestCase):
    def test_successful_binary_diagnostic_preserves_exact_bytes(self):
        raw = b'console\r\npartial UTF-8: \xe2\x28\xa1\x00\xff\n'
        with tempfile.TemporaryDirectory() as directory:
            run = ACCEPTANCE.Run(Path(directory), 'unused-vm')
            output = run.command('binary-diagnostic',
                                 [sys.executable, '-c', f'import os; os.write(1, {raw!r})'])
            self.assertEqual(output, raw.decode('utf-8', errors='replace'))
            self.assertEqual((Path(directory) / '001-binary-diagnostic.log').read_bytes(), raw)
            self.assertEqual(run.report['commands'][0]['exit_code'], 0)

    def test_failed_binary_diagnostic_preserves_bytes_and_failure(self):
        raw = b'failed command\r\n\xe2\x28\xa1\x00\xff\n'
        with tempfile.TemporaryDirectory() as directory:
            run = ACCEPTANCE.Run(Path(directory), 'unused-vm')
            with self.assertRaises(ACCEPTANCE.CommandFailure) as raised:
                run.command('binary-failure', [sys.executable, '-c',
                            f'import os, sys; os.write(1, {raw!r}); sys.exit(7)'])
            self.assertEqual(raised.exception.output, raw.decode('utf-8', errors='replace'))
            self.assertFalse(raised.exception.timed_out)
            self.assertEqual((Path(directory) / '001-binary-failure.log').read_bytes(), raw)
            self.assertEqual(run.report['commands'][0]['exit_code'], 7)

    def test_timed_out_binary_diagnostic_preserves_partial_bytes(self):
        raw = b'partial output\r\n\xe2\x28\xa1\x00\xff\n'
        with tempfile.TemporaryDirectory() as directory:
            run = ACCEPTANCE.Run(Path(directory), 'unused-vm')
            with self.assertRaises(ACCEPTANCE.CommandFailure) as raised:
                run.command('binary-timeout', [sys.executable, '-c',
                            f'import os, time; os.write(1, {raw!r}); time.sleep(10)'], timeout=.5)
            self.assertTrue(raised.exception.timed_out)
            self.assertEqual(raised.exception.output, raw.decode('utf-8', errors='replace'))
            self.assertEqual((Path(directory) / '001-binary-timeout.log').read_bytes(), raw)
            self.assertEqual(run.report['commands'][0]['status'], 'timed_out')

    def test_partial_startup_is_cleaned_up_and_preserves_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            run = StartupFailure(Path(directory))
            self.assertFalse(run.execute())
            self.assertIn('down', run.calls)
            self.assertEqual(run.report['cleanup'], 'passed')
            self.assertEqual(run.report['error'], 'injected partial startup failure')
            self.assertEqual(json.loads((Path(directory) / 'report.json').read_text())['status'],
                             'failed')

    def test_existing_machine_is_never_taken_over_or_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            run = StartupFailure(Path(directory), existing=True)
            self.assertFalse(run.execute())
            self.assertNotIn('up', run.calls)
            self.assertNotIn('down', run.calls)
            self.assertEqual(run.report['cleanup'], 'not_needed')

    def test_cleanup_failure_is_reported_separately(self):
        with tempfile.TemporaryDirectory() as directory:
            run = StartupFailure(Path(directory), cleanup_fails=True)
            self.assertFalse(run.execute())
            self.assertEqual(run.report['cleanup_errors'], ['injected cleanup failure'])
            self.assertEqual(run.report['cleanup'], 'failed')

    def test_successful_exit_without_expected_payload_count_is_rejected(self):
        ACCEPTANCE.check_pingpong('8192000 bytes in 1.00 seconds\n1000 iters in 1.00 seconds',
                                 4096, 1000)
        with self.assertRaises(RuntimeError):
            ACCEPTANCE.check_pingpong('1000 iters in 1.00 seconds', 4096, 1000)
        with self.assertRaises(RuntimeError):
            ACCEPTANCE.check_pingpong('8192000 bytes in 1.00 seconds\n999 iters in 1.00 seconds',
                                     4096, 1000)

    def test_negative_probe_requires_expected_error_completion(self):
        result = {'scenario': 'bad-rkey', 'role': 'client', 'status': 'passed',
                  'bytes': 1024, 'completion_status': 10}
        ACCEPTANCE.check_conformance(json.dumps(result), 'bad-rkey', 'client')
        result['completion_status'] = 0
        with self.assertRaises(RuntimeError):
            ACCEPTANCE.check_conformance(json.dumps(result), 'bad-rkey', 'client')
        with self.assertRaises(RuntimeError):
            ACCEPTANCE.check_conformance('{"status":"passed"}', 'write', 'server')
        with self.assertRaises(RuntimeError):
            ACCEPTANCE.check_conformance(json.dumps(result) + '\ntruncated', 'write', 'client')

    def test_revoked_key_requires_failure_then_valid_replacement_without_key_uniqueness(self):
        result = {'scenario': 'stale-rkey', 'role': 'client', 'status': 'passed',
                  'bytes': 1024, 'completion_status': 10, 'revoked_rkey': 0x14a,
                  'replacement_rkey': 0x14a, 'replacement_bytes': 1024,
                  'replacement_completion_status': 0}
        ACCEPTANCE.check_conformance(json.dumps(result), 'stale-rkey', 'client')
        result['replacement_rkey'] += 1
        ACCEPTANCE.check_conformance(json.dumps(result), 'stale-rkey', 'client')
        for field, invalid in (('completion_status', 0), ('replacement_completion_status', 10),
                               ('replacement_bytes', 0), ('revoked_rkey', -1)):
            changed = dict(result, **{field: invalid})
            with self.assertRaises(RuntimeError):
                ACCEPTANCE.check_conformance(json.dumps(changed), 'stale-rkey', 'client')

    def test_native_log_collection_uses_only_owned_fixture_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            source = output / 'qemu.log'
            source.write_text('mlx5 firmware trace\n')
            run = ACCEPTANCE.Run(output, 'unused-vm')
            run.inventory = lambda name: {'machines': [
                {'name': 'infiniband-a', 'runtime': {'log_path': str(source)}},
                {'name': 'unrelated', 'runtime': {'log_path': '/must/not/be/opened'}},
            ]}
            run.native_logs()
            self.assertEqual((output / 'infiniband-a-native.log').read_text(), source.read_text())
            self.assertEqual(len(run.report['native_logs']), 1)
            self.assertFalse(run.report['native_logs'][0]['truncated'])
            source.write_text('new runtime trace\n')
            run.native_logs('after-restart-')
            self.assertEqual((output / 'infiniband-a-native.log').read_text(),
                             'mlx5 firmware trace\n')
            self.assertEqual((output / 'after-restart-infiniband-a-native.log').read_text(),
                             'new runtime trace\n')
            source.unlink()
            source.symlink_to(output / 'infiniband-a-native.log')
            with self.assertRaises(OSError):
                run.native_logs()

    def test_snapshot_changes_with_source_and_ignores_runtime_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / 'devices/mlx5'
            fixture = root / 'examples/infiniband'
            model.mkdir(parents=True)
            (fixture / 'guest/build').mkdir(parents=True)
            (fixture / 'output').mkdir()
            (model / 'model.go').write_text('first source')
            (fixture / 'guest/build/Image.pkr.hcl').write_text('authored recipe')
            before = ACCEPTANCE.source_snapshot(root, fixture)
            self.assertEqual(len(before['files']), 2)
            (fixture / 'output/log').write_text('runtime log')
            self.assertEqual(before, ACCEPTANCE.source_snapshot(root, fixture))
            (model / 'model.go').write_text('updated source')
            self.assertNotEqual(before['sha256'], ACCEPTANCE.source_snapshot(root, fixture)['sha256'])

    def test_probe_image_must_match_working_source_and_built_binary(self):
        source = 'a' * 64
        binary = 'b' * 64
        manifest = f'{source}  /tmp/ib-conformance.c\n{binary}  /usr/local/bin/ib-conformance\n'
        actual = f'{binary}  /usr/local/bin/ib-conformance\n'
        ACCEPTANCE.check_probe_image(manifest, actual, source)
        with self.assertRaises(RuntimeError):
            ACCEPTANCE.check_probe_image(manifest, actual, 'c' * 64)
        with self.assertRaises(RuntimeError):
            ACCEPTANCE.check_probe_image(manifest, actual.replace(binary, 'd' * 64), source)

    def test_subnet_up_parser_requires_a_complete_success_record(self):
        self.assertEqual(ACCEPTANCE.subnet_up_count('Entering MASTER state\n'), 0)
        self.assertEqual(ACCEPTANCE.subnet_up_count('failed to report SUBNET UP\n'), 0)
        self.assertEqual(ACCEPTANCE.subnet_up_count('timestamp 0x02 -> SUBNET UP\n'), 1)
        self.assertEqual(ACCEPTANCE.subnet_up_count('timestamp 0x02 -> SUBNET UP (sweep disabled)\n'), 1)

    def test_pma_requires_complete_counters_and_increasing_traffic(self):
        output = ('# Port extended counters\nPortXmitPkts:..........123\n'
                  'PortRcvPkts: 124\nPortXmitData:.........1024\nPortRcvData:.......2048\n')
        before = ACCEPTANCE.parse_pma(output)
        after = {field: value + 1 for field, value in before.items()}
        ACCEPTANCE.check_counter_increase(before, after)
        for changed in (output.replace('PortRcvPkts: 124\n', ''),
                        output + 'PortXmitPkts: 999\n', output.replace(' 124', ' -1')):
            with self.assertRaises(RuntimeError):
                ACCEPTANCE.parse_pma(changed)
        for field in before:
            with self.assertRaises(RuntimeError):
                ACCEPTANCE.check_counter_increase(before, dict(after, **{field: before[field]}))

    def test_remote_pma_uses_discovered_peer_lid_and_rejects_zero_counters(self):
        with tempfile.TemporaryDirectory() as directory:
            run = ACCEPTANCE.Run(Path(directory), 'unused-vm')
            devices = endpoints()
            devices['infiniband-a']['device'] = 'ibp9s0'
            devices['infiniband-b']['lid'] = 85
            output = ('PortXmitPkts: 123\nPortRcvPkts: 124\n'
                      'PortXmitData: 1024\nPortRcvData: 2048\n')
            with patch.object(run, 'shell', return_value=output) as shell:
                result = run.pma_remote('infiniband-a', 'infiniband-b', devices)
                self.assertEqual(result['peer_lid'], 85)
                self.assertEqual(shell.call_args.args[-2:], ('85', '1'))
                self.assertIn('ibp9s0', shell.call_args.args)
                self.assertEqual(shell.call_args.kwargs['timeout'], 20)
            with patch.object(run, 'shell', return_value=output.replace(' 123', ' 0')):
                with self.assertRaisesRegex(RuntimeError, 'zero after verified traffic'):
                    run.pma_remote('infiniband-a', 'infiniband-b', devices)
            devices['infiniband-b']['lid'] = devices['infiniband-a']['lid']
            with self.assertRaisesRegex(RuntimeError, 'distinct usable peer LID'):
                run.pma_remote('infiniband-a', 'infiniband-b', devices)

    def test_listener_allows_ssh_delay_within_overall_deadline_and_preserves_failures(self):
        for name, finish, server_exit, code, expected in (
                ('slow-ssh', 8, None, 0, None),
                ('server-exit', 8, 1, 0, 'server exited before listening'),
                ('host-deadline', 30, None, 0, 'exceeded 20s including SSH'),
                ('guest-deadline', 15, None, 124, 'listener check exited 124')):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                run = ACCEPTANCE.Run(Path(directory), 'unused-vm')
                clock = Clock()
                server = type('Server', (), {'poll': lambda self:
                              1 if server_exit is not None and clock.now >= server_exit else None})()
                def start(_args, stdout, stderr):
                    return ListenerProcess(clock, stdout, finish, code)
                with patch.object(ACCEPTANCE.time, 'monotonic', side_effect=lambda: clock.now), \
                     patch.object(ACCEPTANCE.time, 'sleep', side_effect=clock.sleep), \
                     patch.object(ACCEPTANCE.subprocess, 'Popen', side_effect=start) as popen:
                    if expected:
                        with self.assertRaisesRegex(RuntimeError, expected):
                            run.wait_listener(name, 'infiniband-b', 18516, server,
                                              Path(directory) / 'server.log')
                    else:
                        run.wait_listener(name, 'infiniband-b', 18516, server,
                                          Path(directory) / 'server.log')
                        self.assertGreater(clock.now, 5)
                    popen.assert_called_once()
                self.assertLessEqual(clock.now, 20.1)
                record = run.report['commands'][-1]
                self.assertEqual(record['timeout_seconds'], 20)
                log = (Path(directory) / record['log']).read_text()
                if not expected:
                    self.assertEqual(record['status'], 'passed')
                    self.assertIn('LISTEN', log)
                elif name == 'host-deadline':
                    self.assertEqual(record['status'], 'timed_out')
                    self.assertIn('canceled', log)
                else:
                    self.assertEqual(record['status'], 'failed')
                    self.assertTrue(log)

    def test_active_ports_wait_for_later_opensm_sweep_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            run = ACCEPTANCE.Run(Path(directory), 'unused-vm')
            active = endpoints()
            run.discover = lambda machine, timeout=15: active[machine]
            logs = iter(('timestamp -> Entering MASTER state\n', 'timestamp -> SUBNET UP\n'))
            run.shell = lambda *args, **kwargs: next(logs)
            with patch.object(ACCEPTANCE.time, 'sleep') as sleep:
                self.assertEqual(run.wait_subnet('initial'), active)
                sleep.assert_called_once()
            run.shell = lambda *args, **kwargs: 'timestamp -> Entering MASTER state\n'
            with patch.object(ACCEPTANCE.time, 'monotonic', side_effect=(0, 1, 2, 3, 91)):
                with self.assertRaisesRegex(RuntimeError, 'SUBNET UP required within 90s'):
                    run.wait_subnet('initial')

    def test_restart_only_changes_owned_endpoint_b_and_preserves_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Recovery(Path(directory))
            run.restart_endpoint(endpoints())
            mutations = [(name, args) for name, args in run.calls
                         if name in ('stop-endpoint-b', 'start-endpoint-b')]
            self.assertEqual(mutations, [('stop-endpoint-b', ('stop', 'infiniband-b')),
                                        ('start-endpoint-b', ('start', '--accelerator', 'kvm', 'infiniband-b'))])
            self.assertEqual(run.calls[0], ('native-logs', ('before-restart-',)))
            self.assertEqual(run.calls[-1], ('native-logs', ('after-restart-',)))
            self.assertIn(('wait-subnet', ('restart', 2)), run.calls)
            self.assertEqual(sum(name == 'pingpong' for name, _ in run.calls), 4)
            self.assertEqual(sum(name == 'conformance' for name, _ in run.calls), 6)
            self.assertEqual(run.report['endpoint_restart']['status'], 'passed')
            self.assertFalse(any(args and args[0] == 'health' for _, args in run.calls))

    def test_guest_ssh_readiness_retries_only_connection_failures_within_five_minutes(self):
        unavailable = ('error: vsock endpoint could not be connected: '
                       'connect: connection refused\n')
        marker = ACCEPTANCE.READINESS_MARKER + '\n'
        for scenario in ('late-success', 'deadline', 'authentication', 'missing-machine',
                         'guest-failure', 'guest-timeout', 'unknown-health'):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                run = ACCEPTANCE.Run(Path(directory), 'unused-vm')
                clock = Clock()
                calls = []

                def command(args, stdout, stderr, text, timeout):
                    calls.append(args)
                    self.assertFalse(text)
                    self.assertEqual(args[1:4], ['shell', 'infiniband-b', '--'])
                    self.assertLessEqual(timeout, 20)
                    if scenario == 'deadline' or (scenario == 'late-success' and len(calls) == 2):
                        clock.sleep(timeout)
                        raise ACCEPTANCE.subprocess.TimeoutExpired(args, timeout, b'')
                    clock.sleep(8)
                    if scenario == 'late-success':
                        output, code = (unavailable, 1) if len(calls) == 1 else (marker, 0)
                    elif scenario == 'guest-timeout':
                        raise ACCEPTANCE.subprocess.TimeoutExpired(args, timeout, marker.encode())
                    else:
                        output, code = {
                            'authentication': ('Permission denied (publickey)\n', 255),
                            'missing-machine': ('machine not found: infiniband-b\n', 1),
                            'guest-failure': (marker + 'guest command failed\n', 3),
                            'unknown-health': ('unknown: no health probe registered\n', 1),
                        }[scenario]
                    return ACCEPTANCE.subprocess.CompletedProcess(args, code, output.encode())

                with patch.object(ACCEPTANCE.time, 'monotonic', side_effect=lambda: clock.now), \
                     patch.object(ACCEPTANCE.time, 'sleep', side_effect=clock.sleep), \
                     patch.object(ACCEPTANCE.subprocess, 'run', side_effect=command):
                    if scenario == 'late-success':
                        result = run.wait_guest_ready('infiniband-b')
                        self.assertEqual(result['attempts'], 3)
                        self.assertGreater(result['elapsed_seconds'], 5)
                    else:
                        message = 'exceeded 300s' if scenario == 'deadline' else '.'
                        with self.assertRaisesRegex(RuntimeError, message):
                            run.wait_guest_ready('infiniband-b')
                self.assertLessEqual(clock.now, 300)
                records = run.report['commands']
                self.assertEqual(len(records), len(calls))
                self.assertTrue(all((Path(directory) / record['log']).is_file() for record in records))
                if scenario == 'late-success':
                    self.assertEqual((Path(directory) / records[0]['log']).read_text(), unavailable)
                    self.assertEqual(records[1]['status'], 'timed_out')
                    self.assertEqual(records[-1]['exit_code'], 0)
                elif scenario == 'deadline':
                    self.assertEqual(clock.now, 300)
                    self.assertTrue(all(record['readiness_retry'] == 'guest_connection_unavailable'
                                        for record in records))
                else:
                    self.assertEqual(len(calls), 1)
                    self.assertNotIn('readiness_retry', records[0])

    def test_restart_rejects_changed_identity_before_data_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Recovery(Path(directory), changed_guid=True)
            with self.assertRaisesRegex(RuntimeError, 'changed port_guid'):
                run.restart_endpoint(endpoints())
            self.assertFalse(any(name == 'conformance' for name, _ in run.calls))
            self.assertEqual(run.report['endpoint_restart']['status'], 'failed')
            self.assertEqual(run.calls[-1], ('native-logs', ('after-restart-',)))


if __name__ == '__main__':
    unittest.main()
