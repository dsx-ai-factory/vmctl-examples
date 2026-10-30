#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Reject pre-existing receiver failures before claiming a peer-stop result."""
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

FIXTURE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(FIXTURE))
SPEC = importlib.util.spec_from_file_location('infiniband_extended_lifecycle', FIXTURE / 'extended.py')
EXTENDED = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EXTENDED)


def readiness():
    common = dict(readiness_version=1, completed=1, completed_bytes=64, pending_wr_id=2,
                  pending_send_qpn=7, qp_state='RTS', rnr_retry=7, receiver_rq_empty=True,
                  pending_evidence='rnr-counter-roundtrip')
    first, second = dict(rx_packets=4, tx_packets=5), dict(rx_packets=8, tx_packets=9)
    third, fourth = dict(rx_packets=12, tx_packets=13), dict(rx_packets=16, tx_packets=17)
    client = dict(common, pid=123, role='client', local_qpn=7, peer_qpn=8, local_lid=1, peer_lid=2,
                  local_counters_before=first, local_counters_after=second,
                  peer_counters_before=third, peer_counters_after=fourth)
    server = dict(common, pid=124, role='server', local_qpn=8, peer_qpn=7, local_lid=2, peer_lid=1,
                  local_counters_before=third, local_counters_after=fourth,
                  peer_counters_before=first, peer_counters_after=second)
    return client, server


def live_processes():
    sending, serving = Mock(), Mock()
    for process in (sending, serving):
        process.process.poll.return_value = None
        process.log.read_bytes.return_value = b''
    return sending, serving


class LifecycleTests(unittest.TestCase):
    def test_sender_readiness_requires_exact_positive_pid_and_admitted_wr_evidence(self):
        client, server = readiness()
        sending, serving = live_processes()
        result = EXTENDED.lifecycle_ready(client, server, sending, serving)
        self.assertEqual(result['client']['pid'], 123)
        self.assertTrue(result['client_alive'])
        self.assertTrue(result['server_alive'])
        for key, value in (('pid', 0), ('pid', -1), ('pid', True), ('pid', '123'),
                           ('completed', 0), ('completed', True), ('pending_wr_id', 3),
                           ('rnr_retry', 2), ('receiver_rq_empty', False), ('pending_send_qpn', 8),
                           ('local_lid', 3), ('pending_evidence', 'posted-only')):
            with self.subTest(key=key, value=value):
                with self.assertRaises(RuntimeError):
                    EXTENDED.lifecycle_ready(dict(client, **{key: value}), server, sending, serving)
        with self.assertRaises(RuntimeError):
            EXTENDED.lifecycle_ready({'completed': 1, 'pending_wr_id': 2}, server, sending, serving)

    def test_pending_proof_requires_growth_and_matching_reciprocal_counters(self):
        client, server = readiness()
        sending, serving = live_processes()
        for field, values in (
                ('local_counters_after', dict(client['local_counters_before'])),
                ('local_counters_before', dict(rx_packets=1, tx_packets=2)),
                ('peer_counters_after', dict(rx_packets=16, tx_packets=13)),
                ('local_counters_after', dict(rx_packets=True, tx_packets=9))):
            with self.subTest(field=field, values=values):
                with self.assertRaises(RuntimeError):
                    EXTENDED.lifecycle_ready(dict(client, **{field: values}), server, sending, serving)

    def test_failed_receiver_or_finished_sender_cannot_be_relabelled_as_peer_shutdown(self):
        client, server = readiness()
        for role, code in (('server', 1), ('server', 0), ('client', 1), ('client', 0)):
            with self.subTest(role=role, code=code):
                sending, serving = live_processes()
                failed = serving if role == 'server' else sending
                failed.process.poll.return_value = code
                with self.assertRaisesRegex(RuntimeError, f'{role} exited {code} before peer shutdown'):
                    EXTENDED.lifecycle_ready(client, server, sending, serving)

    def test_pre_stop_diagnostics_cannot_be_hidden_by_later_transport_disconnect(self):
        client, server = readiness()
        sending, serving = live_processes()
        serving.log.read_bytes.return_value = b'Peer-loss SEND workload had duplicate or corrupt data\n'
        with self.assertRaisesRegex(RuntimeError, 'diagnostics before peer shutdown'):
            EXTENDED.lifecycle_ready(client, server, sending, serving)

    def test_post_stop_only_accepts_transport_or_remote_signal_termination(self):
        disconnect = 'Connection to vm-01234567-89ab-cdef-0123-456789abcdef closed by remote host.\n'
        for code, output in ((255, disconnect), (143, ''), (137, ''), (129, ''),
                             (255, 'client_loop: send disconnect: Broken pipe\n')):
            EXTENDED.lifecycle_server_shutdown(output, code)
        for code, output in ((0, ''), (1, disconnect), (124, ''),
                             (255, 'Peer-loss SEND workload had duplicate or corrupt data\n' + disconnect),
                             (143, 'No work completion within 10 seconds\n'),
                             (255, 'TCP send: Broken pipe\n'),
                             (255, 'Unrecognized disconnect wording\n')):
            with self.subTest(code=code, output=output):
                with self.assertRaises(RuntimeError):
                    EXTENDED.lifecycle_server_shutdown(output, code)

    def test_post_stop_accepts_exact_vsock_reset_block_only_with_ssh_disconnect(self):
        observed = ('vm: vsock stream failed\n'
                    '  direction: guest to standard output\n'
                    '  system error: read vsock-1531222635-22: connection reset by peer\n'
                    'client_loop: send disconnect: Broken pipe\n')
        evidence = EXTENDED.lifecycle_server_shutdown(observed, 255)
        self.assertEqual(evidence['vsock_reset'], dict(cid=1531222635, port=22,
                         direction='guest to standard output', reason='connection reset by peer'))
        self.assertEqual(evidence['transport_diagnostics'], observed.splitlines())
        invalid = (
            observed + 'Peer-loss SEND workload had duplicate or corrupt data\n',
            'CQ polling failed\n' + observed,
            observed.replace('connection reset by peer', 'permission denied'),
            observed.replace('connection reset by peer', 'No work completion within 10 seconds'),
            observed.replace('guest to standard output', 'standard input to guest'),
            observed.replace('vsock-1531222635-22', 'vsock-1531222635-23'),
            observed.replace('vsock-1531222635-22', 'vsock-2-22'),
            observed.replace('vsock-1531222635-22', 'vsock-4294967295-22'),
            observed.replace('vsock-1531222635-22', 'vsock-1531222635oops-22'),
            observed.replace('  system error:', 'system error:'),
            observed.replace('client_loop: send disconnect: Broken pipe\n', ''),
            observed + observed,
        )
        for output in invalid:
            with self.subTest(output=output):
                with self.assertRaises(RuntimeError):
                    EXTENDED.lifecycle_server_shutdown(output, 255)
        with self.assertRaises(RuntimeError):
            EXTENDED.lifecycle_server_shutdown(observed, 143)

    def test_pair_activation_cannot_pass_after_the_shared_ninety_second_deadline(self):
        run = EXTENDED.ExtendedRun.__new__(EXTENDED.ExtendedRun)
        run.devices = {}
        now, budgets = [0.0], []

        def discover(name, timeout):
            budgets.append(timeout)
            now[0] += 15
            return {'state': '4: ACTIVE', 'lid': 1 if name == 'a' else 2}

        def shell(*args, timeout):
            budgets.append(timeout)
            now[0] += 15 if now[0] < 40 else 14.1
            return '' if now[0] < 50 else 'SUBNET UP\n'

        run.discover, run.shell = discover, shell
        with patch.object(EXTENDED.time, 'monotonic', side_effect=lambda: now[0]), \
             patch.object(EXTENDED.time, 'sleep', side_effect=lambda seconds: now.__setitem__(0, now[0] + seconds)):
            with self.assertRaisesRegex(RuntimeError, 'within 90 seconds'):
                run.wait_pair(('a', 'b'), 'late-sweep')
        self.assertEqual(budgets, [15, 15, 15, 15, 15, 14])
        self.assertEqual(run.devices, {})

    def test_pair_activation_accepts_complete_sweep_within_deadline(self):
        run = EXTENDED.ExtendedRun.__new__(EXTENDED.ExtendedRun)
        run.devices = {}
        run.discover = lambda name, timeout: {'state': '4: ACTIVE', 'lid': 1 if name == 'a' else 2}
        run.shell = lambda *args, timeout: 'SUBNET UP\n'
        with patch.object(EXTENDED.time, 'monotonic', return_value=0):
            result = run.wait_pair(('a', 'b'), 'successful-sweep')
        self.assertEqual(set(result), {'a', 'b'})
        self.assertEqual(result, run.devices)

    def test_lifecycle_force_stops_only_owned_peer_and_resumes_sm_on_failure(self):
        for failure in (None, 'kill', 'server-diagnostic'):
            with self.subTest(failure=failure):
                run = EXTENDED.ExtendedRun.__new__(EXTENDED.ExtendedRun)
                run.vm, run.report = '/matching/vm', {'checks': []}
                calls, state = [], {'stopped': False, 'paused': False}
                before = {name: dict(device='mlx5_0', lid=index, state='4: ACTIVE',
                                    physical_state='5: LinkUp', node_guid=f'node{index}',
                                    port_guid=f'port{index}')
                          for index, name in enumerate(EXTENDED.IB[:2], 1)}
                run.devices = before.copy()
                run.addresses = {name: f'198.18.49.{index}' for index, name in enumerate(EXTENDED.IB[:2], 1)}

                def discover(name):
                    if state['stopped'] and name == EXTENDED.IB[0]:
                        return dict(before[name], state='1: DOWN', physical_state='2: Polling')
                    return before[name].copy()

                def shell(machine, label, *args, **kwargs):
                    calls.append((label, args))
                    if '--signal=STOP' in args:
                        state['paused'] = True
                    if '--signal=CONT' in args:
                        state['paused'] = False
                    return 'SUBNET UP\n' if label == 'inflight-before-sm-log' else ''

                def vm_command(label, *args, **kwargs):
                    calls.append((label, args))
                    if label == 'inflight-kill-peer':
                        self.assertEqual(args, ('kill', EXTENDED.IB[1]))
                        if failure == 'kill':
                            raise RuntimeError('injected kill failure')
                        state['stopped'] = True
                    if label == 'inflight-start-peer':
                        state['stopped'] = False

                def checkpoint(label):
                    self.assertTrue(state['paused'])
                    calls.append((label, ()))

                def wait_pair(*args):
                    self.assertFalse(state['paused'])
                    return before

                class Background:
                    def __init__(self, owner, label, args, timeout):
                        self.role = 'server' if label.endswith('-server') else 'client'
                        self.log, self.process = Mock(), Mock()
                        self.log.read_bytes.return_value = b''
                        self.process.poll.return_value = None

                    def finish(self, expected=0):
                        self.process.returncode = 255 if self.role == 'server' else 0
                        if self.role == 'server':
                            return 'CQ polling failed\n' if failure == 'server-diagnostic' else ''
                        return json.dumps(dict(scenario='peer-loss', role='client', status='passed',
                            operations=2, bytes=64, completions=2, completion_status=12,
                            ready_after_completions=1, pending_wr_id=2,
                            pending_evidence='rnr-counter-roundtrip', pending_admitted=True))

                    def close(self):
                        calls.append(('close-' + self.role, ()))

                run.discover, run.shell, run.vm_command = discover, shell, vm_command
                run.collect_native = run.wait_listener = run.wait_guest_ready = lambda *a, **k: None
                run.wait_file = lambda machine, *a, **k: readiness()[0 if machine == EXTENDED.IB[0] else 1]
                run.wait_pair, run.checkpoint = wait_pair, checkpoint
                run.positive_pair = run.save = lambda *a, **k: None
                run.passed = lambda name, **data: run.report['checks'].append(dict(name=name, **data))
                with patch.object(EXTENDED, 'Background', Background):
                    if failure:
                        with self.assertRaisesRegex(RuntimeError, 'kill failure|probe error'):
                            run.lifecycle()
                    else:
                        run.lifecycle()
                self.assertFalse(state['paused'])
                self.assertIn(('close-client', ()), calls)
                self.assertIn(('close-server', ()), calls)
                if failure:
                    self.assertEqual(run.report['checks'], [])
                    self.assertTrue(any(label == 'inflight-resume-sm-cleanup' for label, _ in calls))
                else:
                    self.assertEqual(run.report['checks'][0]['action'], 'kill')
                    self.assertEqual(run.report['checks'][0]['server_shutdown']['exit_code'], 255)


if __name__ == '__main__':
    unittest.main()
