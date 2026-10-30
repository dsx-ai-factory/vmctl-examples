#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Protect the host Ethernet controller's ownership, deadlines, and evidence."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

SPEC = importlib.util.spec_from_file_location(
    'coexistence_host', Path(__file__).resolve().parents[2] / 'coexistence_host.py')
HOST = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HOST)


def setup(role):
    return dict(HOST.ENDPOINTS[role], role=role, interface='enp2s0', driver='mlx5_core',
                pci='0000:02:00.0', kernel='7.0.0-test', status='configured')


def progress(role, rounds=8, status='passed'):
    forward, reverse = hashlib.sha256(), hashlib.sha256()
    size = 0
    for sequence in range(rounds):
        request = HOST.GUEST_MODULE.payload(HOST.GUEST_MODULE.REQUEST, sequence)
        response = HOST.GUEST_MODULE.payload(HOST.GUEST_MODULE.RESPONSE, sequence)
        forward.update(request)
        reverse.update(response)
        size += len(request)
    value = dict(setup(role), mode='client' if role == 'a' else 'server', status=status,
                 rounds=rounds, tx_bytes=size, rx_bytes=size, started='2026-10-30T00:00:00+00:00',
                 updated='2026-10-30T00:00:01+00:00', bound_interface='enp2s0')
    value['local_endpoint'] = [value['address'], 12345 if role == 'a' else HOST.PORT]
    value['peer_endpoint'] = [value['peer'], HOST.PORT if role == 'a' else 12345]
    value['tx_sha256'] = (forward if role == 'a' else reverse).hexdigest()
    value['rx_sha256'] = (reverse if role == 'a' else forward).hexdigest()
    return value


class FakeProcess:
    def __init__(self, pid=1000):
        self.pid = pid
        self.returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = 0
        return 0


class FakeRun:
    def __init__(self, output):
        self.output, self.vm = output, '/matching/vm'
        self.report = {'commands': []}
        self.calls = []
        self.rounds, self.done = 8, False
        self.only_a_advances = False

    def vm_command(self, name, *args, timeout=60):
        self.calls.append((name, args, timeout))
        return ''

    def shell(self, machine, name, *args, timeout=60):
        self.calls.append((name, args, timeout))
        role = 'a' if machine.endswith('-a') else 'b'
        if name.startswith('ethernet-setup-'):
            return json.dumps(setup(role))
        if name.startswith('ethernet-server-ready-'):
            return json.dumps(progress(role, 0, 'ready'))
        if name == 'ethernet-finish':
            self.done = True
            return ''
        rounds = 8 if self.only_a_advances and role == 'b' else self.rounds
        return json.dumps(progress(role, rounds, 'passed' if self.done else 'running'))


class ControllerTests(unittest.TestCase):
    def test_final_results_reject_tampered_counts_digests_and_interface_identity(self):
        identities = {role: setup(role) for role in HOST.MACHINES}
        good = {role: progress(role) for role in HOST.MACHINES}
        HOST.valid_final(good, identities)
        with self.assertRaisesRegex(RuntimeError, 'both endpoint results'):
            HOST.valid_final({'a': good['a']}, identities)
        for role, field, value in (
                ('a', 'status', 'running'), ('a', 'rounds', 7), ('a', 'rounds', True),
                ('b', 'tx_bytes', 0), ('b', 'rx_bytes', -1),
                ('a', 'tx_sha256', '0' * 64), ('b', 'rx_sha256', 'truncated'),
                ('a', 'bound_interface', 'management0'), ('b', 'driver', 'virtio_net'),
                ('b', 'local_endpoint', ['198.18.49.2', HOST.PORT]),
                ('a', 'peer_endpoint', ['198.18.50.2', 12345]),
                ('a', 'pci', '0000:03:00.0'), ('b', 'updated', 'invalid')):
            with self.subTest(role=role, field=field):
                changed = copy.deepcopy(good)
                changed[role][field] = value
                with self.assertRaises(RuntimeError):
                    HOST.valid_final(changed, identities)
        mismatched = {'a': progress('a', 9), 'b': progress('b', 8)}
        with self.assertRaisesRegex(RuntimeError, 'results disagree'):
            HOST.valid_final(mismatched, identities)
        empty = {role: progress(role, 0) for role in HOST.MACHINES}
        with self.assertRaisesRegex(RuntimeError, 'no verified traffic'):
            HOST.valid_final(empty, identities)

    def test_start_checkpoint_finish_owns_exact_guests_and_closes_logs(self):
        with tempfile.TemporaryDirectory() as directory:
            run = FakeRun(Path(directory))
            controller = HOST.Ethernet(run)
            processes = []

            def launch(args, **kwargs):
                self.assertEqual(kwargs['stdin'], HOST.subprocess.DEVNULL)
                self.assertTrue(kwargs['start_new_session'])
                self.assertEqual(args[0], '/matching/vm')
                self.assertIn(args[2], HOST.MACHINES.values())
                process = FakeProcess(1000 + len(processes))
                processes.append(process)
                return process

            with patch.object(HOST.subprocess, 'Popen', side_effect=launch):
                controller.start()
                run.rounds = 12
                controller.checkpoint('after-IB-reset')
                controller.finish()
                controller.close()
            self.assertEqual(run.report['ethernet']['status'], 'passed')
            self.assertEqual(len(run.report['ethernet']['checkpoints']), 2)
            self.assertTrue(all(stream.closed for stream in controller.streams.values()))
            self.assertEqual(len(run.report['commands']), 2)
            for record in run.report['commands']:
                self.assertEqual(record['timeout_seconds'], 1900)
                self.assertEqual(record['guest_deadline_seconds'], 1800)
                self.assertEqual(record['exit_code'], 0)
                self.assertTrue((Path(directory) / record['log']).is_file())
            stop = [call for call in run.calls if call[0] == 'ethernet-finish']
            self.assertEqual(stop[0][1], ('sudo', 'touch', '--', controller.paths['stop']))
            labels = [call[0] for call in run.calls]
            self.assertLess(labels.index('ethernet-server-ready-b'), labels.index('ethernet-started-a'))

    def test_checkpoint_requires_both_endpoints_advance_within_deadline(self):
        with tempfile.TemporaryDirectory() as directory:
            run = FakeRun(Path(directory))
            controller = HOST.Ethernet(run)
            clock = [0.0]

            def sleep(seconds):
                clock[0] += seconds

            with patch.object(HOST.subprocess, 'Popen', side_effect=lambda *a, **k: FakeProcess()), \
                 patch.object(HOST.time, 'monotonic', side_effect=lambda: clock[0]), \
                 patch.object(HOST.time, 'sleep', side_effect=sleep):
                controller.start()
                run.rounds, run.only_a_advances = 12, True
                with self.assertRaisesRegex(RuntimeError, 'deadline|advance within 10s'):
                    controller.checkpoint('stalled-b')
            self.assertLessEqual(clock[0], 10.001)
            self.assertEqual(controller.state['status'], 'failed')
            self.assertEqual(controller.state['checkpoints'][-1]['status'], 'failed')
            for process in controller.processes.values():
                process.returncode = 0
            controller.close()

    def test_early_process_exit_is_terminal_and_logs_are_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            run = FakeRun(Path(directory))
            controller = HOST.Ethernet(run)
            exited = FakeProcess()
            exited.returncode = 7
            with patch.object(HOST.subprocess, 'Popen', return_value=exited):
                with self.assertRaisesRegex(RuntimeError, 'exited 7'):
                    controller.start()
            controller.close()
            self.assertEqual(controller.state['status'], 'failed')
            self.assertEqual(controller.records['b']['exit_code'], 7)
            self.assertTrue(controller.streams['b'].closed)

    def test_cleanup_escalates_only_owned_groups_and_reports_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = HOST.Ethernet(FakeRun(Path(directory)))
            process = FakeProcess(123456)
            process.wait = Mock(side_effect=[HOST.subprocess.TimeoutExpired('vm', 5), 0])
            controller.processes = {'a': process}
            controller.records = {'a': {}}
            stream = (Path(directory) / 'stream.log').open('w')
            controller.streams = {'a': stream}
            with patch.object(HOST.os, 'killpg') as kill:
                controller.close()
            self.assertEqual(kill.call_args_list[0].args, (123456, HOST.signal.SIGTERM))
            self.assertEqual(kill.call_args_list[1].args, (123456, HOST.signal.SIGKILL))
            self.assertTrue(stream.closed)
            with patch.object(HOST.os, 'killpg', side_effect=OSError('injected cleanup failure')):
                with self.assertRaisesRegex(RuntimeError, 'cleanup failed'):
                    controller.close()
            self.assertIn('injected cleanup failure', controller.state['cleanup_errors'][0])


if __name__ == '__main__':
    unittest.main()
