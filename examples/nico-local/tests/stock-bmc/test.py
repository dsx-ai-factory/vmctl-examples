#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import importlib.util
import os
import struct
import subprocess
import tempfile
import shutil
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
        stack = load('renderer', 'render-stack.py').render(3)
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
            mctp = stack['devices'][f'nico-mctp-{index}']['parameters']
            identifiers.add(mctp['uuid'])
            self.assertEqual(mctp['uefi_version'], inventory['uefi_version'])
            self.assertEqual(bmc['devices']['bios-settings'], {'source': f'nico-mctp-{index}', 'port': 'bios'})
            self.assertEqual(bmc['devices']['mctp'], {'source': f'nico-mctp-{index}', 'port': 'ncsi'})
            self.assertEqual(dpu['devices']['mctp-boot'], {'source': f'nico-mctp-{index}', 'port': 'boot'})
            self.assertNotIn('power_target', bmc)
        self.assertEqual(len(identifiers), 3)

    def test_legacy_restart_only_on_host_bmcs(self):
        machines = load('renderer', 'render-stack.py').render(3)['vms']
        flag = 'BMC_HPE_ILO5_LEGACY_GRACEFUL_RESTART'
        enabled = {name: vm['env'][flag] for name, vm in machines.items()
                   if flag in vm.get('env', {})}
        self.assertEqual(enabled, {f'nico-local-dpf-host-bmc-{i}': {'value': 'true'}
                                   for i in range(1, 4)})

    def test_missing_flash_tools_fail_before_image_builds(self):
        for missing in ('mkfs.jffs2', 'qemu-img'):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
                for name in ('dirname', 'awk', 'seq', 'mkfs.jffs2', 'qemu-img'):
                    if name != missing:
                        (Path(directory) / name).symlink_to(shutil.which(name) or '/bin/true')
                result = subprocess.run(['/bin/bash', str(EXAMPLE / 'prepare.sh')],
                                        env={'PATH': directory, 'NICO_LOCAL_DPU_BMC_FIRMWARE': 'fixture'},
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn('requires ' + missing, result.stderr)

    def test_bios_service_is_enabled_without_replacing_vendor_tools(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            helper = base / 'helper'
            helper.write_bytes(b'fixture')
            unit = base / 'nico-pldm-bios.service'
            unit.write_text('fixture')
            load('flash', 'prepare-stock-bmc.py').stage_overlay(base / 'root', helper, unit)
            overlay = base / 'root/cow'
            service = overlay / 'etc/systemd/system/multi-user.target.wants' / unit.name
            self.assertEqual(service.read_text(), 'fixture')
            installed = overlay / 'usr/local/libexec/nico-pldm-bios'
            self.assertEqual(installed.read_bytes(), b'fixture')
            self.assertTrue(os.access(installed, os.X_OK))
            self.assertFalse((overlay / 'usr/sbin/rshim').exists())
            self.assertFalse((overlay / 'usr/bin/http-download').exists())

    def test_boot_environment_crc_and_mac(self):
        data = load('flash', 'prepare-stock-bmc.py').environment('02:00:00:01:00:01')
        self.assertEqual(len(data), 0x40000)
        self.assertEqual(struct.unpack('<I', data[:4])[0], zlib.crc32(data[4:]))
        self.assertIn(b'eth2addr=02:00:00:01:00:01\0', data)

    def test_reject_unknown_firmware(self):
        with self.assertRaises(ValueError):
            load('flash', 'prepare-stock-bmc.py').firmware_bytes(__file__)

    def test_renderer_requires_stock_bfb(self):
        with mock.patch.dict(os.environ, {'NICO_LOCAL_BFB_MODE': 'repository'}):
            with self.assertRaisesRegex(ValueError, 'stock RShim'):
                load('renderer', 'render-stack.py').render(1)

    def test_renderer_rejects_simulated_bmc(self):
        with mock.patch.dict(os.environ, {'NICO_LOCAL_DPU_BMC': 'simulated'}):
            with self.assertRaisesRegex(ValueError, 'Only the stock DPU BMC'):
                load('renderer', 'render-stack.py').render(1)

    def test_renderer_selects_stock_bmc(self):
        with mock.patch.dict(os.environ, {'NICO_LOCAL_DPU_BMC': 'stock'}):
            stack = load('renderer', 'render-stack.py').render(1)
        self.assertEqual(stack['vms']['nico-local-dpf-dpu-bmc-1']['board']['type'], 'bluefield3-bmc')
        self.assertIn('bluefield-fru-1', stack['devices'])


if __name__ == '__main__':
    unittest.main()
