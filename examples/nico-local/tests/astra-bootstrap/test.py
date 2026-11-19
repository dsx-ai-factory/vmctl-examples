#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import re
import runpy
from pathlib import Path
import unittest


BOOTSTRAP = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'astra/bootstrap-installed-dpu.py'))


class InstalledBootTest(unittest.TestCase):
    def authenticate(self, boot, sent):
        output = [boot, b'Enter username:', b'Enter password:', b'grub>']
        cursor = 0

        def until(pattern, timeout):
            nonlocal cursor
            match = re.search(pattern, output[cursor])
            if match is None:
                raise TimeoutError('expected boot or GRUB prompt was not recognized')
            cursor += 1
            return match

        BOOTSTRAP['authenticate_console'](sent.append, until)

    def test_nvme_fallback_entry(self):
        sent = []
        self.authenticate(b'BdsDxe: starting Boot0001 "UEFI QEMU NVMe Ctrl vmctl-root 1" from PciRoot(0x0)', sent)
        self.assertIn(b'\x1b', sent)

    def test_installer_created_ubuntu_entry(self):
        sent = []
        self.authenticate(b'BdsDxe: starting Boot0000 "ubuntu0" from HD(1,GPT,12345678,0x800,0x19000)/\\EFI\\ubuntu\\shimaa64.efi', sent)
        self.assertIn(b'\x1b', sent)

    def test_console_attaches_after_boot_banner(self):
        output = iter((b'Enter username:', b'Enter password:', b'grub>'))
        sent = []

        def until(pattern, timeout):
            match = re.search(pattern, next(output))
            if match is None:
                raise TimeoutError('the boot banner has already passed')
            return match

        BOOTSTRAP['authenticate_console'](sent.append, until)
        self.assertEqual(sent[0], b'c')
        self.assertNotIn(b'\x1b', sent)

    def test_does_not_interrupt_other_boot_paths(self):
        for boot in (
            b'BdsDxe: starting Boot0002 "EFI Internal Shell" from Fv(1234)',
            b'BdsDxe: starting Boot0003 "UEFI PXEv4" from PciRoot(0x0)',
            b'BdsDxe: starting Boot0000 "ubuntu0" from PciRoot(0x0)',
        ):
            with self.subTest(boot=boot):
                sent = []
                with self.assertRaises(TimeoutError):
                    self.authenticate(boot, sent)
                self.assertNotIn(b'\x1b', sent)


if __name__ == '__main__':
    unittest.main()
