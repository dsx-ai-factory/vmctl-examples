# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import copy
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('gate', Path(__file__).with_name('wait-installed-host.py'))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class InstalledHostTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = {'root': {'source': '/dev/vda1', 'fstype': 'ext4', 'label': 'cloudimg-rootfs'},
                         'cloud_init': {'status': 'done', 'errors': []},
                         'boot_id': 'installed-boot', 'perftest': True}

    def test_disk_boot_after_image_compare(self):
        gate.verify(self.snapshot, 'Images are identical.\nRebooting')

    def test_api_ready_and_installer_cloud_init_do_not_prove_disk_boot(self):
        for root in [{'source': 'rootfs', 'fstype': 'rootfs'},
                     {'source': 'tmpfs', 'fstype': 'tmpfs'},
                     {'source': '/dev/vda1', 'fstype': 'ext4', 'label': 'installer'}]:
            snapshot = dict(self.snapshot, root=root, api_status='Ready')
            with self.subTest(root=root), self.assertRaises(ValueError):
                gate.verify(snapshot, 'Images are identical.')

    def test_image_and_guest_completion_are_independent_gates(self):
        for log in ['downloading', 'image comparison failed', 'cloud-init done']:
            with self.subTest(log=log), self.assertRaises(ValueError):
                gate.verify(self.snapshot, log)
        for cloud in [{'status': 'running'}, {'status': 'done', 'errors': ['failed']}]:
            with self.subTest(cloud=cloud), self.assertRaises(ValueError):
                gate.verify(dict(self.snapshot, cloud_init=cloud), 'Images are identical.')


if __name__ == '__main__':
    unittest.main()
