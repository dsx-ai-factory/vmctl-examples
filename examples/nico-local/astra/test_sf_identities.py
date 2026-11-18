# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import runpy
from pathlib import Path
import unittest

expected = runpy.run_path(str(Path(__file__).with_name('repair-sf-identities.py')))['expected_mac']

class SFIdentities(unittest.TestCase):
    def test_factory_slots_are_unique_across_nodes_and_pfs(self):
        addresses = set()
        for node in (1, 2):
            for pf in (0, 1):
                for sf in range(63):
                    value = expected({'device': f'0000:03:00.{pf}', 'pfnum': pf, 'sfnum': sf}, f'02:00:00:{node:02x}:80:98')
                    self.assertEqual(len(bytes.fromhex(value.replace(':', ''))), 6)
                    self.assertNotIn(value, addresses)
                    addresses.add(value)
        self.assertEqual(expected({'device': '0000:03:00.0', 'pfnum': 0, 'sfnum': 43}, '02:00:00:01:80:98'), '02:00:00:01:80:ad')

    def test_unrelated_devices_and_addresses_are_rejected(self):
        good = {'device': '0000:03:00.0', 'pfnum': 0, 'sfnum': 43}
        for port, mac in [(dict(good, device='0000:01:00.0'), '02:00:00:01:80:98'),
                          (dict(good, sfnum=63), '02:00:00:01:80:98'),
                          (good, '02:60:01:00:80:98'), (good, '02:00:00:03:80:98')]:
            with self.subTest(port=port, mac=mac), self.assertRaises(ValueError):
                expected(port, mac)

if __name__ == '__main__':
    unittest.main()
