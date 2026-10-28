#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
import importlib.util
from pathlib import Path
import tempfile
import unittest

import yaml

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('dms_defaults', HERE / 'test-configs/rshim-images/prepare-defaults.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class DMSImageTest(unittest.TestCase):
    def test_defaults_override_preserves_all_other_released_components(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'defaults.yaml'
            original = {'dmsImage': 'nvcr.io/nvidia/doca/dpf-hostdriver:v26.4.0',
                        'dpfSystemImage': 'nvcr.io/nvidia/doca/dpf-system:v26.4.0',
                        'futureDefault': {'image': 'unchanged:v1'}}
            path.write_text(yaml.safe_dump(original))
            replacement = '192.168.50.10:5000/rshim-tests/dpf-hostdriver:v26.4.0'
            self.assertEqual(module.prepare(path, 'v26.4.0', replacement), original['dmsImage'])
            self.assertEqual(yaml.safe_load(path.read_text()), {**original, 'dmsImage': replacement})

    def test_mismatched_or_invalid_release_fails_without_rewriting_defaults(self):
        for original in ('nvcr.io/nvidia/doca/dpf-hostdriver:v25.10.1', None, 'invalid\nimage:v26.4.0'):
            with self.subTest(image=original), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'defaults.yaml'
                path.write_text(yaml.safe_dump({'dmsImage': original, 'other': 'keep'}))
                before = path.read_bytes()
                with self.assertRaisesRegex(ValueError, 'does not match released DPF'):
                    module.prepare(path, 'v26.4.0', 'local/dms:v26.4.0')
                self.assertEqual(path.read_bytes(), before)

    def test_only_rshim_host_attachments_enable_guest_iommu(self):
        stack = yaml.safe_load((HERE / 'vm.yaml').read_text())
        for name, machine in stack['vms'].items():
            has_host = any(device['source'].startswith('rshim-') and device['port'] == 'host'
                           for device in machine.get('devices', {}).values())
            self.assertEqual(machine.get('machine_type') == 'virt,iommu=smmuv3', has_host, name)
            if has_host:
                # Keep physical-function discovery intact. DMA must fall back
                # if VFIO cannot use this group with the active mlx5 sibling.
                self.assertEqual(machine['devices']['board']['pci_address'], '0000:08:00.2')
                self.assertEqual(machine['devices']['nic']['pci_address'], '0000:08:00.0')


if __name__ == '__main__':
    unittest.main()
