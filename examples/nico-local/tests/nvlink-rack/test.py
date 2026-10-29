# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import importlib.util
import json
import os
from pathlib import Path
import unittest
import unittest.mock

EXAMPLE = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('renderer', EXAMPLE / 'render-stack.py')
RENDERER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RENDERER)


def render(count, **environment):
    with unittest.mock.patch.dict(os.environ, environment):
        return RENDERER.render(count)


class NVLinkRackTest(unittest.TestCase):
    def test_fabric_guids_match_the_gpu_device(self):
        # devices/nvidia_gpu/tests/fabric: its tray's GPUs as the device and
        # nvidia-gpu-tray inventory report them.
        tray = {'chassis_serial': 'NVFABTEST0001', 'slot_number': 1, 'tray_index': 0, 'host_id': 1}
        self.assertEqual([f'0x{RENDERER.gpu_fabric_guid(tray, index):016x}' for index in range(4)],
                         ['0x75982e725779aa60', '0x2f1a61f78ddf8199',
                          '0x4a73dfdb067a370d', '0x5c1901d3e2d4b136'])

    def test_every_gpu_has_its_own_link_to_the_switch(self):
        stack = render(2, NICO_LOCAL_GPU_HOSTS='1,2', NICO_LOCAL_NVLINK='true')
        switch = stack['vms']['nico-local-dpf-nvswitch']
        switch_nics = {nic['network']: nic['mac'] for nic in switch['nics']}
        inventory = json.loads(switch['env']['NVSWITCH_INVENTORY_JSON']['value'])
        self.assertLessEqual(len(switch['nics']), switch['max_nic_slots'])
        self.assertEqual(switch_nics['nico-local-dpf-oob-underlay'], RENDERER.NVOS_MGMT_MAC)
        for number in (1, 2):
            node = inventory['compute_nodes'][number - 1]
            parameters = stack['devices'][f'gpu-tray-{number}']['parameters']
            self.assertEqual(node['chassis_serial'], parameters['chassis_serial'])
            self.assertEqual((node['slot_number'], node['tray_index'], node['host_id']),
                             (number, number - 1, 1))
            for gpu in range(4):
                with self.subTest(host=number, gpu=gpu):
                    binding = stack['vms'][f'nico-local-dpf-host-{number}']['devices'][f'tray_gpu{gpu}']
                    network = binding['network']
                    self.assertIn(network, stack['networks'])
                    entry = node['gpus'][gpu]
                    self.assertEqual(entry['module_id'], gpu + 1)
                    self.assertEqual(switch_nics[network], entry['link_mac'])
                    tray = {key: int(value) if key != 'chassis_serial' else value
                            for key, value in parameters.items()}
                    self.assertEqual(int(entry['uid'], 16), RENDERER.gpu_fabric_guid(tray, gpu))
        networks = [binding['network'] for number in (1, 2)
                    for binding in stack['vms'][f'nico-local-dpf-host-{number}']['devices'].values()
                    if 'network' in binding and binding.get('source', '').startswith('gpu-tray')]
        self.assertEqual(len(set(networks)), 8)

    def test_switch_shares_the_rack_and_its_bmc_controls_it(self):
        stack = render(2, NICO_LOCAL_GPU_HOSTS='1,2', NICO_LOCAL_NVLINK='true')
        switch = stack['vms']['nico-local-dpf-nvswitch']
        bmc = stack['vms']['nico-local-dpf-nvswitch-bmc']
        self.assertEqual(switch['env']['NVSWITCH_CHASSIS_SERIAL']['value'], RENDERER.CHASSIS_SERIAL)
        self.assertLessEqual(len(RENDERER.CHASSIS_SERIAL), 13)
        self.assertEqual(bmc['power_target'], 'nico-local-dpf-nvswitch')
        self.assertEqual(bmc['nics'], [{'network': 'nico-local-dpf-oob-underlay',
                                        'mac': RENDERER.NVSWITCH_BMC_MAC}])
        self.assertEqual(stack['vms']['nico-local-dpf-nico']['image'],
                         'nico-local-dpf/control-plane-nvlink:latest')

    def test_without_nvlink_the_gpus_are_not_cabled(self):
        stack = render(2, NICO_LOCAL_GPU_HOSTS='1,2', NICO_LOCAL_NVLINK='false')
        self.assertNotIn('nico-local-dpf-nvswitch', stack['vms'])
        self.assertNotIn('network', stack['vms']['nico-local-dpf-host-1']['devices']['tray_gpu0'])
        self.assertEqual(stack['vms']['nico-local-dpf-nico']['image'],
                         'nico-local-dpf/control-plane:latest')

    def test_nvlink_rack_holds_every_host(self):
        with self.assertRaisesRegex(ValueError, 'set NICO_LOCAL_GPU_HOSTS to all 2 hosts'):
            render(2, NICO_LOCAL_GPU_HOSTS='1', NICO_LOCAL_NVLINK='true')

    def test_nvlink_setting_is_boolean(self):
        with self.assertRaisesRegex(ValueError, "NICO_LOCAL_NVLINK must be true or false; got 'yes'"):
            render(2, NICO_LOCAL_GPU_HOSTS='1,2', NICO_LOCAL_NVLINK='yes')


if __name__ == '__main__':
    unittest.main()
