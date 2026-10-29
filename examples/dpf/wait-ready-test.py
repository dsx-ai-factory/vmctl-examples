#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
import importlib.util
import json
import pathlib
import subprocess
import unittest
from unittest import mock

from dpf_poll import retryable_read

spec = importlib.util.spec_from_file_location('wait_ready', pathlib.Path(__file__).with_name('wait-ready.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def dpus(phase='Ready'):
    return [{'metadata': {'name': f'dpu-{number}', 'ownerReferences': [
        {'kind': 'DPUSet', 'name': 'stock-bfb'}]}, 'status': {'phase': phase}}
        for number in (1, 2)]


class ReadyPollingTests(unittest.TestCase):
    def test_transient_reads_and_incomplete_objects_recover(self):
        unavailable = subprocess.CalledProcessError(
            1, ['kubectl', 'get'], stderr='Unable to connect to the server: connection refused')
        incomplete = dpus()
        incomplete[0].pop('status')
        read = mock.Mock(side_effect=[unavailable, [{}], incomplete, dpus()])
        with mock.patch.object(module.time, 'sleep'):
            self.assertEqual(module.wait_ready(read, report=lambda value: None), dpus())
        self.assertEqual(read.call_count, 4)

    def test_authentication_and_configuration_errors_are_terminal(self):
        for message in ('Forbidden', 'Unauthorized', 'Permission denied (publickey)',
                        'Unable to connect to the server: x509: certificate expired',
                        'error: no context exists with the name fixture', 'fixture guest failure'):
            with self.subTest(message=message):
                error = subprocess.CalledProcessError(1, ['kubectl', 'get'], stderr=message)
                read = mock.Mock(side_effect=error)
                with self.assertRaises(subprocess.CalledProcessError), \
                        mock.patch.object(module.time, 'sleep') as sleep:
                    module.wait_ready(read)
                read.assert_called_once()
                sleep.assert_not_called()

    def test_transient_outage_has_one_bounded_deadline_and_preserves_diagnostic(self):
        error = subprocess.CalledProcessError(1, ['kubectl', 'get'], stderr='connection reset by peer')
        read = mock.Mock(side_effect=error)
        with mock.patch.object(module.time, 'monotonic', side_effect=[0, 2699, 2700]), \
                mock.patch.object(module.time, 'sleep') as sleep:
            with self.assertRaisesRegex(TimeoutError, 'connection reset by peer'):
                module.wait_ready(read)
        self.assertEqual(read.call_count, 1)
        sleep.assert_called_once_with(1)

    def test_readiness_failure_is_terminal_and_unrelated_dpus_are_ignored(self):
        failed = dpus('Error')
        read = mock.Mock(return_value=failed)
        with self.assertRaisesRegex(RuntimeError, 'provisioning error'):
            module.wait_ready(read, report=lambda value: None)
        read.assert_called_once()
        failed[0]['metadata']['ownerReferences'][0]['name'] = 'unrelated'
        self.assertEqual(module.wait_ready(lambda: [failed[0], *dpus()],
                                          report=lambda value: None), dpus())

    def test_non_ready_dpus_expire_without_claiming_success(self):
        with mock.patch.object(module.time, 'monotonic', side_effect=[0, 2700]):
            with self.assertRaisesRegex(TimeoutError, 'Rebooting'):
                module.wait_ready(lambda: dpus('Rebooting'), report=lambda value: None)

    def test_each_guest_command_is_a_single_bounded_read(self):
        with mock.patch.object(module.subprocess, 'run', return_value=subprocess.CompletedProcess(
                [], 0, stdout=json.dumps({'items': dpus()}))) as run:
            self.assertEqual(module.read_dpus(), dpus())
        args = run.call_args.args[0]
        self.assertEqual(args[:4], ['vm', 'shell', 'dpf-stock-management', '--'])
        self.assertEqual(args[-4:], ['get', 'dpus', '-o', 'json'])
        self.assertIn('--request-timeout=20s', args)
        self.assertEqual(run.call_args.kwargs['timeout'], 30)
        self.assertNotIn('input', run.call_args.kwargs)

    def test_invalid_json_is_retried_as_an_incomplete_observation(self):
        read = mock.Mock(side_effect=[json.JSONDecodeError('invalid', '', 0), dpus()])
        with mock.patch.object(module.time, 'sleep'):
            self.assertEqual(module.wait_ready(read, report=lambda value: None), dpus())
        self.assertEqual(read.call_count, 2)

    def test_success_is_not_read_after_the_deadline(self):
        read = mock.Mock(side_effect=[[], dpus()])
        with mock.patch.object(module.time, 'monotonic', side_effect=[0, 2699, 2700]), \
                mock.patch.object(module.time, 'sleep'):
            with self.assertRaisesRegex(TimeoutError, 'deadline'):
                module.wait_ready(read, report=lambda value: None)
        read.assert_called_once()

    def test_unknown_or_non_read_errors_are_not_transient(self):
        self.assertFalse(retryable_read(ValueError('connection refused')))
        self.assertFalse(retryable_read(subprocess.CalledProcessError(255, ['vm'], stderr='bad credentials')))


if __name__ == '__main__':
    unittest.main()
