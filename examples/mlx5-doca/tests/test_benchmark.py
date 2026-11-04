#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import importlib.util
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('benchmark', Path(__file__).parents[1] / 'benchmark.py')
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)

class ReceiverResults(unittest.TestCase):
    def test_reports_received_throughput_instead_of_offered_rate(self):
        result = {'end': {'sum_sent': {'bits_per_second': 100e6},
                         'sum_received': {'bits_per_second': 60e6, 'bytes': 7500000, 'seconds': 1,
                                          'lost_percent': 40, 'jitter_ms': .25}}}
        metrics = benchmark.metrics(result)
        self.assertEqual(metrics['receiver_mbps'], 60)
        self.assertEqual(metrics['lost_percent'], 40)
        self.assertIsNone(metrics['retransmits'])

    def test_tcp_retransmissions_are_kept(self):
        result = {'end': {'sum_sent': {'retransmits': 17},
                         'sum_received': {'bits_per_second': 1e9, 'bytes': 125000000, 'seconds': 1}}}
        metrics = benchmark.metrics(result)
        self.assertEqual(metrics['receiver_mbps'], 1000)
        self.assertEqual(metrics['retransmits'], 17)
        self.assertIsNone(metrics['lost_percent'])

    def test_error_response_cannot_be_counted_as_a_result(self):
        with self.assertRaisesRegex(ValueError, 'unable to connect'):
            benchmark.metrics({'error': 'unable to connect'})

    def test_existing_server_is_rejected_before_spawning_or_connecting(self):
        class BusyLab:
            root = Path('/unused')
            def guest(self, *args): return list(args)
            def run(self, args): return SimpleNamespace(stdout='LISTEN 0 4096 198.18.0.1:5201')
            def spawn(self, *args): raise AssertionError('must not launch against an occupied port')
        with self.assertRaisesRegex(ValueError, 'iperf3 port 5201 is already listening'):
            benchmark.run_case(BusyLab(), 'tcp-forward', [], SimpleNamespace(duration=1, omit=0))

    def test_missing_receiver_measurement_fails(self):
        with self.assertRaises(KeyError):
            benchmark.metrics({'end': {'sum_sent': {'bits_per_second': 1e9}}})

if __name__ == '__main__':
    unittest.main()
