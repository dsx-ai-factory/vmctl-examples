# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import runpy
import tempfile
import unittest
import yaml

write = runpy.run_path(str(Path(__file__).with_name('configure-dpu-oob.py')))['write_configuration']

class OOBTest(unittest.TestCase):
    def test_each_node_gets_mac_bound_dhcp_and_survives_rename(self):
        for node in (1, 2):
            with self.subTest(node=node), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                mac = f'02:00:00:{node:02x}:00:03'
                links = [{'ifname': 'enp0s3', 'address': mac}]
                self.assertEqual(write(root, node, links), 'enp0s3')
                path = root / 'etc/netplan/95-vmctl-oob.yaml'
                first = path.read_bytes()
                config = yaml.safe_load(first)['network']['ethernets']['oob_net0']
                self.assertEqual(config['match']['macaddress'], mac)
                self.assertEqual(config['set-name'], 'oob_net0')
                self.assertTrue(config['dhcp4'])
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                links[0]['ifname'] = 'oob_net0'
                self.assertEqual(write(root, node, links), 'oob_net0')
                self.assertEqual(path.read_bytes(), first)

    def test_missing_duplicate_and_conflicting_interfaces_do_not_write(self):
        expected = {'ifname': 'enp0s3', 'address': '02:00:00:01:00:03'}
        for links in [[], [expected, expected], [expected, {'ifname': 'oob_net0', 'address': '02:00:00:02:00:03'}]]:
            with self.subTest(links=links), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                with self.assertRaises(ValueError):
                    write(root, 1, links)
                self.assertEqual(list(root.iterdir()), [])

if __name__ == '__main__':
    unittest.main()
