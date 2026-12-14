#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import importlib.util
import os
import struct
import unittest
from unittest import mock
from pathlib import Path
import zlib

EXAMPLE = Path(__file__).resolve().parents[2]


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, EXAMPLE / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StockBMCTest(unittest.TestCase):
    def test_unique_inventory_and_usb_bindings(self):
        stack = load('renderer', 'render-stack.py').render(3, native_arm=True, stock_bfb=True)
        load('stock_topology', 'stock-bmc-topology.py').apply(
            stack, 3, EXAMPLE.parents[1], {'uefi': 'uefi-test', 'bsp': 'bsp-test'})
        identifiers = set()
        for index in range(1, 4):
            bmc = stack['vms'][f'nico-local-dpf-dpu-bmc-{index}']
            dpu = stack['vms'][f'nico-local-dpf-dpu-{index}']
            inventory = stack['devices'][f'bluefield-fru-{index}']['parameters']
            self.assertEqual(bmc['board']['type'], 'bluefield3-bmc')
            self.assertEqual(inventory['serial_number'], dpu['smbios']['serial'])
            self.assertEqual(inventory['management_mac'], bmc['nics'][0]['mac'])
            self.assertEqual(inventory['pf0_mac'], stack['devices'][f'mlx5nic-{index}']['parameters']['mac'])
            self.assertEqual(bmc['devices']['fru']['source'], bmc['devices']['ipmb']['source'])
            self.assertEqual(stack['devices'][f'rshim-{index}']['parameters']['usb_only'], 'true')
            self.assertEqual(stack['devices'][f'rshim-{index}']['parameters']['usb_boot_fifo_kib'], '128')
            mctp = stack['devices'][f'nico-mctp-{index}']['parameters']
            identifiers.add(mctp['uuid'])
            self.assertEqual(mctp['uefi_version'], 'uefi-test')
            self.assertEqual(bmc['devices']['mctp'], {'source': f'nico-mctp-{index}', 'port': 'ncsi'})
            self.assertEqual(dpu['devices']['mctp-boot'], {'source': f'nico-mctp-{index}', 'port': 'boot'})
            self.assertNotIn('power_target', bmc)
        self.assertEqual(len(identifiers), 3)

    def test_boot_environment_crc_and_mac(self):
        data = load('flash', 'prepare-stock-bmc.py').environment('02:00:00:01:00:01')
        self.assertEqual(len(data), 0x40000)
        self.assertEqual(struct.unpack('<I', data[:4])[0], zlib.crc32(data[4:]))
        self.assertIn(b'eth2addr=02:00:00:01:00:01\0', data)

    def test_reject_unknown_firmware(self):
        with self.assertRaises(ValueError):
            load('flash', 'prepare-stock-bmc.py').firmware_bytes(__file__)

    def test_renderer_requires_stock_bfb(self):
        with mock.patch.dict(os.environ, {'NICO_LOCAL_DPU_BMC': 'stock'}):
            with self.assertRaisesRegex(ValueError, 'requires NICO_LOCAL_BFB_MODE'):
                load('renderer', 'render-stack.py').render(1, native_arm=True, stock_bfb=False)

    def test_renderer_selects_stock_bmc(self):
        with mock.patch.dict(os.environ, {'NICO_LOCAL_DPU_BMC': 'stock'}):
            stack = load('renderer', 'render-stack.py').render(1, native_arm=True, stock_bfb=True)
        self.assertEqual(stack['vms']['nico-local-dpf-dpu-bmc-1']['board']['type'], 'bluefield3-bmc')
        self.assertIn('bluefield-fru-1', stack['devices'])


if __name__ == '__main__':
    unittest.main()
