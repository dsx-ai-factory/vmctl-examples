# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
from pathlib import Path
import runpy
import tempfile
import unittest

verify = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'scripts/check-daemon.py'))['verify']
verify_sdk = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'scripts/check-daemon.py'))['verify_sdk']


class DaemonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.client = self.root / 'installed-vm'
        self.client.write_bytes(b'current executable')
        (self.root / 'cgroup.procs').write_text('1\n2\n3\n')
        for pid, argv, data in [('1', b'bash\0launcher\0', b'shell'),
                                ('2', b'/checkout/vm\0daemon\0', b'current executable'),
                                ('3', b'vm\0device-worker\0', b'current executable')]:
            process = self.root / pid
            process.mkdir()
            (process / 'cmdline').write_bytes(argv)
            (process / 'exe').write_bytes(data)

    def test_launcher_and_different_install_path_are_supported(self):
        self.assertEqual(verify(self.client, self.root, self.root), self.root / '2/exe')

    def test_same_path_replaced_executable_is_rejected(self):
        self.client.write_bytes(b'replacement executable')
        with self.assertRaisesRegex(ValueError, 'client and daemon differ'):
            verify(self.client, self.root, self.root)

    def test_multiple_daemons_are_rejected(self):
        (self.root / '3/cmdline').write_bytes(b'vm\0daemon\0')
        with self.assertRaisesRegex(ValueError, 'found 2'):
            verify(self.client, self.root, self.root)

    def test_missing_daemon_is_rejected(self):
        (self.root / '2/cmdline').unlink()
        with self.assertRaisesRegex(ValueError, 'found 0'):
            verify(self.client, self.root, self.root)


class SDKTests(unittest.TestCase):
    def test_public_sdk_is_supported(self):
        verify_sdk('/usr/bin/vm: go1.26.7\n\tmod\tgithub.com/NVIDIA/vmctl\t(devel)\n')

    def test_previous_organization_sdk_is_rejected_before_building(self):
        with self.assertRaisesRegex(ValueError, 'Update the client and daemon together'):
            verify_sdk('\tmod\tgithub.com/nvidia-dev/vmctl\t(devel)\n')

    def test_legacy_sdk_is_rejected_before_building(self):
        with self.assertRaisesRegex(ValueError, 'Update the client and daemon together'):
            verify_sdk('\tmod\tgithub.com/nvidia/dante/src/vm\t(devel)\n')

    def test_missing_module_metadata_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'missing module metadata'):
            verify_sdk('/usr/bin/vm: unknown\n')


if __name__ == '__main__':
    unittest.main()
