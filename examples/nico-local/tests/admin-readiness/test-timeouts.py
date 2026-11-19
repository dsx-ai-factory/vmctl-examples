#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Slow vmctl control calls must fit within the explicitly configured budget."""
import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

EXAMPLE = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('service_bgp_gate', EXAMPLE / 'verify-service-bgp.py')
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class SlowControlCalls(unittest.TestCase):
    def test_extended_budget_verifies_routes_without_skipping_any_query(self):
        now = [0.0]
        calls = []
        def run(args, **kwargs):
            budget = kwargs['timeout']
            calls.append((args, budget))
            now[0] += min(40, budget)
            if budget < 40:
                raise subprocess.TimeoutExpired(args, budget)
            if 'services' in args:
                value = {'items': [{'status': {'loadBalancer': {'ingress': [{'ip': '192.168.49.200'}]}}}]}
            elif 'ipaddresspools' in args:
                value = {'items': [{'metadata': {'name': name}, 'spec': {'addresses': ['192.168.49.200/32']}} for name in ('vip-pool-internal', 'vip-pool-external')]}
            elif 'vtysh' in args:
                value = {'peers': {'10.125.0.2': {'state': 'Established'}}}
            else:
                value = [{'dst': '192.168.49.200/32', 'gateway': '10.125.0.2'}]
            return subprocess.CompletedProcess(args, 0, json.dumps(value))
        with patch.dict(gate.os.environ, {'NICO_LOCAL_VM_CALL_TIMEOUT_SECONDS': '90',
                     'NICO_LOCAL_SERVICE_BGP_WAIT_SECONDS': '600'}, clear=True), \
             patch.object(gate.subprocess, 'run', side_effect=run), \
             patch.object(gate.time, 'monotonic', side_effect=lambda: now[0]):
            self.assertEqual(gate.verify('vm', 'tor', 'cp', '10.125.0.0/30'), {'192.168.49.200'})
        self.assertEqual(len(calls), 4)
        self.assertTrue(all(budget == 90 for _, budget in calls))

    def test_bgp_configuration_reads_use_the_same_timeout_override(self):
        spec = importlib.util.spec_from_file_location('service_bgp_config', EXAMPLE / 'configure-service-bgp.py')
        config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(config)
        budgets = []
        def run(args, **kwargs):
            budgets.append(kwargs['timeout'])
            if 'nodes' in args:
                value = {'items': [{'metadata': {'labels': {'kubernetes.io/hostname': 'cp'}}}]}
            elif 'ipaddresspools' in args:
                value = {'items': []}
            else:
                value = {}
            return subprocess.CompletedProcess(args, 0, json.dumps(value))
        with patch.dict(config.os.environ, {'NICO_LOCAL_VM_CALL_TIMEOUT_SECONDS': '90'}), \
             patch.object(config.subprocess, 'run', side_effect=run):
            config.configure('vm', 'tor', 'cp', '10.125.0.0/30')
        self.assertEqual(budgets, [90, 90, 150, 150, 150])

    def test_nonpositive_budget_is_rejected_before_any_control_call(self):
        with patch.dict(gate.os.environ, {'NICO_LOCAL_VM_CALL_TIMEOUT_SECONDS': '0'}), \
             patch.object(gate.subprocess, 'run') as run, self.assertRaises(ValueError):
            gate.verify('vm', 'tor', 'cp', '10.125.0.0/30')
        run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
