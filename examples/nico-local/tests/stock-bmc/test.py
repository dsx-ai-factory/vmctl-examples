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
FLASH = EXAMPLE.parents[1] / 'library/bmc/bluefield3/prepare-stock-bmc.py'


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
            rshim = stack['devices'][f'rshim-{index}']['parameters']
            self.assertEqual(rshim['usb_only'], 'true')
            self.assertEqual(rshim.get('usb_boot_fifo_kib'), '128')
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
        for missing in ('mkfs.jffs2', 'qemu-img', 'unsquashfs'):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
                for name in ('dirname', 'awk', 'seq', 'mkfs.jffs2', 'qemu-img', 'unsquashfs'):
                    if name != missing:
                        (Path(directory) / name).symlink_to(shutil.which(name) or '/bin/true')
                result = subprocess.run(['/bin/bash', str(EXAMPLE / 'prepare.sh')],
                                        env={'PATH': directory, 'NICO_LOCAL_DPU_BMC_FIRMWARE': 'fixture'},
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn('requires ' + missing, result.stderr)

    def test_only_library_flash_recipe_is_used(self):
        script = (EXAMPLE / 'prepare.sh').read_text()
        self.assertIn('python3 "$repo_root/library/bmc/bluefield3/prepare-stock-bmc.py"', script)
        self.assertFalse((EXAMPLE / 'prepare-stock-bmc.py').exists())

    def test_each_flash_has_accelerated_writes_and_bios(self):
        flash = load('flash', FLASH)
        boards = []
        def run(args, **kwargs):
            if args[0] == 'go':
                Path(args[args.index('-o') + 1]).write_bytes(b'helper')
            elif args[0] == 'mkfs.jffs2':
                cow = Path(args[args.index('--root') + 1]) / 'cow'
                boards.append(cow.parent.parent.name)
                for name in ('usr/sbin/rshim', 'usr/bin/http-download',
                             'usr/local/libexec/nico-bfb-writer', 'usr/local/libexec/nico-pldm-bios'):
                    self.assertTrue(os.access(cow / name, os.X_OK), name)
                self.assertEqual((cow / 'usr/sbin/rshim').read_bytes(), b'large writes')
                self.assertEqual((cow / 'usr/bin/http-download').read_bytes(), b'batched')
                wants = cow / 'etc/systemd/system/multi-user.target.wants'
                self.assertTrue((wants / 'nico-pldm-bios.service').is_file())
                self.assertTrue((wants / 'rshim.service').is_symlink())
                Path(args[args.index('--output') + 1]).touch()
        patches = {'patch_daemon': lambda _: b'large writes', 'patch_download': lambda _: b'batched'}
        with tempfile.TemporaryDirectory() as work, mock.patch.object(flash, 'MIB', 1024), \
                mock.patch.object(flash, 'firmware_bytes', return_value=b'firmware'), \
                mock.patch.object(flash.runpy, 'run_path', return_value=patches), \
                mock.patch.object(subprocess, 'check_output', return_value=b'vendor'), \
                mock.patch.object(subprocess, 'run', side_effect=run):
            flash.prepare('fixture', work, 3)
        self.assertEqual(boards, ['1', '2', '3'])

    def test_boot_environment_crc_and_mac(self):
        data = load('flash', FLASH).environment('02:00:00:01:00:01')
        self.assertEqual(len(data), 0x40000)
        self.assertEqual(struct.unpack('<I', data[:4])[0], zlib.crc32(data[4:]))
        self.assertIn(b'eth2addr=02:00:00:01:00:01\0', data)

    def test_reject_unknown_firmware(self):
        with self.assertRaises(ValueError):
            load('flash', FLASH).firmware_bytes(__file__)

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
