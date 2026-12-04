# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import tempfile
import unittest
from pathlib import Path
from rdma_gids import discover_gids, select_gid


class GIDTests(unittest.TestCase):
    def test_selects_ipv4_v2_at_endpoint_specific_index(self):
        for index in (3, 7):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                port = root / 'class/infiniband/mlx5_4/ports/1'
                for i, kind, address in [(1, 'RoCE v2', 'fe80::1'),
                        (2, 'IB/RoCE v1', '::ffff:10.128.0.212'),
                        (index, 'RoCE v2', '::ffff:10.128.0.212')]:
                    for suffix, value in [(f'gids/{i}', address),
                            (f'gid_attrs/types/{i}', kind), (f'gid_attrs/ndevs/{i}', 'rail0')]:
                        p = port / suffix
                        p.parent.mkdir(parents=True, exist_ok=True)
                        p.write_text(value)
                p = root / 'class/net/rail0/address'
                p.parent.mkdir(parents=True)
                p.write_text('02:60:01:00:00:10')
                choice = select_gid(discover_gids(root), '02:60:01:00:00:10', '10.128.0.212')
                self.assertEqual(choice['gid_index'], index)
                self.assertEqual(choice['device'], 'mlx5_4')

    def test_missing_wrong_address_and_ambiguous_are_errors(self):
        gid = dict(address='10.128.0.212', device='mlx5_0', gid_index=3)
        for mapping in ({}, {'mac': [dict(gid, address='10.128.0.214')]}, {'mac': [gid, gid]}):
            with self.subTest(mapping=mapping), self.assertRaises(ValueError):
                select_gid(mapping, 'mac', '10.128.0.212')


if __name__ == '__main__':
    unittest.main()
