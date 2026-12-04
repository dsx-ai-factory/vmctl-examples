# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('identity', Path(__file__).with_name('verify-sf-identities.py'))
identity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(identity)


class IdentityTests(unittest.TestCase):
    def test_reused_cached_name_cannot_select_another_sf(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ports = {}
            for n, name in [(26, 'enP0p3s0f0S26'), (42, 'eth6')]:
                aux = f'mlx5_core.sf.{n}'
                mac = f'02:00:00:00:00:{n:02x}'
                p = root / 'bus/auxiliary/devices' / aux / 'net' / name / 'address'
                p.parent.mkdir(parents=True)
                p.write_text(mac)
                ports[str(n)] = {'aux_dev': aux, 'sf_netdev': 'eth6',
                    'function': {'state': 'active', 'hw_addr': mac}}
            result = identity.verify(ports, root)
            self.assertEqual(len({r['mac'] for r in result}), 2)
            self.assertEqual(result[0]['netdev'], 'enP0p3s0f0S26')
            # Model the explicit wrong-MAC write, not a random-address collision.
            wrong = ports['42']['function']['hw_addr']
            ports['26']['function']['hw_addr'] = wrong
            p = root / 'bus/auxiliary/devices/mlx5_core.sf.26/net/enP0p3s0f0S26/address'
            p.write_text(wrong)
            with self.assertRaisesRegex(ValueError, 'duplicate SF MACs'):
                identity.verify(ports, root)

    def test_empty_inventory_does_not_pass(self):
        with self.assertRaisesRegex(ValueError, 'no active SFs'):
            identity.verify({})


if __name__ == '__main__':
    unittest.main()
