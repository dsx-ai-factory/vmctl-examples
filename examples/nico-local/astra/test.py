#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Structural contracts for the static ASTRA installation fixture."""
import json
from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parent


class StaticStackTests(unittest.TestCase):
    def setUp(self):
        self.stack = yaml.safe_load((ROOT / 'vm.yaml').read_text())
        self.placement = json.loads((ROOT / 'placement-nics.json').read_text())

    def test_all_placement_functions_are_wired_to_the_correct_plane(self):
        for node in (1, 2):
            host = self.stack['vms'][f'nico-local-dpf-host-{node}']
            dpu = self.stack['vms'][f'nico-local-dpf-dpu-{node}']
            expected = self.placement[str(node)]
            self.assertEqual(32, len(expected))
            for card in range(8):
                for plane in range(4):
                    key = f'cx9-{card}-{plane}'
                    network = f'nico-astra-n{node}-g{card}-p{plane}'
                    entry = expected[card * 4 + plane]['astra_placement']
                    self.assertEqual(entry['pci_address'], host['devices'][key]['pci_address'])
                    self.assertEqual(entry['pci_address'], dpu['devices'][key]['pci_address'])
                    self.assertEqual(host['devices'][key]['source'], dpu['devices'][key]['source'])
                    self.assertEqual(network, dpu['devices'][key]['network'])
                    self.assertFalse(self.stack['networks'][network].get('external', False))
                    self.assertEqual(9216, self.stack['networks'][network]['mtu'])
                    router = self.stack['vms'][f'nico-astra-fabric-{card // 4}']
                    self.assertEqual(1, sum(n['network'] == network for n in router['nics']))
            for vm in (host, dpu):
                addresses = [d['pci_address'] for d in vm['devices'].values() if 'pci_address' in d]
                self.assertEqual(len(addresses), len(set(addresses)))

    def test_bmc_inventory_matches_primary_plane_macs(self):
        for node in (1, 2):
            bmc = self.stack['vms'][f'nico-local-dpf-host-bmc-{node}']
            self.assertEqual('nvidia_dgx_vr', bmc['env']['BMC_HARDWARE_PROFILE']['value'])
            self.assertEqual(f'nico-local-dpf-host-{node}', bmc['power_target'])
            macs = bmc['env']['BMC_ASTRA_NIC_MACS']['value'].split(',')
            self.assertEqual([n['mac_address'] for n in self.placement[str(node)] if n['astra_placement']['hw_plane'] == 0], macs)

    def test_fresh_targets_and_no_unreferenced_devices_or_workstation_paths(self):
        used = set()
        for name, vm in self.stack['vms'].items():
            for device in vm.get('devices', {}).values():
                used.add(device['source'])
            if name in [f'nico-local-dpf-{role}-{n}' for role in ('host', 'dpu') for n in (1, 2)]:
                self.assertIn('-target:', vm['image'])
        self.assertEqual(set(self.stack['devices']), used)
        raw = (ROOT / 'vm.yaml').read_text()
        self.assertNotIn('/home/', raw)
        self.assertNotIn('pre-rom', raw)
        self.assertNotIn('rdma-refill', raw)
        self.assertEqual(64, sum(name.startswith('nico-astra-n') for name in self.stack['networks']))
        self.assertEqual(14, len(self.stack['vms']))
        self.assertFalse((ROOT / 'fabric.yaml').exists())


if __name__ == '__main__':
    unittest.main()
