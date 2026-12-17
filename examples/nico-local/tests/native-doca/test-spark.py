#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import configparser
import fnmatch
from pathlib import Path
import runpy
import unittest
import yaml

EXAMPLE = Path(__file__).resolve().parents[2]

class Spark(unittest.TestCase):
    def test_spark_hosts_use_example_firmware(self):
        stack = runpy.run_path(str(EXAMPLE / 'render-spark.py'))['render']()
        for n in range(1, 4):
            host = stack['vms'][f'nico-local-dpf-host-{n}']
            self.assertEqual(host['firmware'], str(EXAMPLE / 'host/build/output/host-firmware.fd'))
            self.assertEqual(host['cpu_model'], 'host')
            self.assertNotIn('machine_type', host)

    def test_native_authority_starts_before_host(self):
        stack = runpy.run_path(str(EXAMPLE / 'render-spark.py'))['render']()
        for n in range(1, 4):
            host = stack['vms'][f'nico-local-dpf-host-{n}']
            self.assertIn(f'nico-local-dpf-dpu-{n}', host['depends_on'])

    def test_direct_fabric_and_retained_bootstrap(self):
        stack = runpy.run_path(str(EXAMPLE / 'render-spark.py'))['render']()
        self.assertEqual(len(stack['vms']), 14)
        for n in range(1, 4):
            self.assertTrue(stack['devices'][f'mlx5nic-{n}']['build'].endswith('/cmd/mlx5-direct'))
            dpu = stack['vms'][f'nico-local-dpf-dpu-{n}']
            self.assertEqual((dpu['cpus'], dpu['memory_mib']), (8, 16384))
            self.assertNotIn('nic-server', dpu['devices'])
            self.assertEqual(len(dpu['nics']), 5)
            self.assertEqual(dpu['devices']['rshim']['port'], 'chip')
            for key, suffix in [('nic-client', ''), ('nic-fabric-b', 'b')]:
                network = f'nico-local-dpf-uplink-{n}{suffix}'
                self.assertEqual(dpu['devices'][key]['network'], network)
                self.assertFalse(any(nic['network'] == network for nic in dpu['nics']))
        self.assertIn({'network': 'nico-local-dpf-fabric', 'mac': '52:54:00:30:00:fe'},
                      stack['vms']['nico-local-dpf-tor']['nics'])

    def test_flavor_uses_library_native_initializer(self):
        flavor = yaml.safe_load((EXAMPLE / 'flavors/doca-on-v1.yaml').read_text())
        self.assertEqual(flavor['spec']['ovs']['rawConfigScript'],
                         '#!/bin/bash\nset -euo pipefail\n/usr/local/libexec/nico-local-native-ovs\n')
        self.assertFalse(any('host-link' in f['path'] or 'backend' in f['path'] or 'proxy' in f['path']
                             for f in flavor['spec']['configFiles']))

if __name__ == '__main__':
    unittest.main()
