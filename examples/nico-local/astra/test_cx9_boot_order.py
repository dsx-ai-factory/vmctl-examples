# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import io
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('cx9', Path(__file__).with_name('configure-cx9-after-driver.py'))
cx9 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cx9)

install_spec = importlib.util.spec_from_file_location('install_cx9', Path(__file__).with_name('install-cx9-boot-order.py'))
installer = importlib.util.module_from_spec(install_spec)
install_spec.loader.exec_module(installer)


class CX9Tests(unittest.TestCase):
    def exercise(self, active_wrong_mode=False, include_bf4=False):
        addresses = [f'0000:{n:02x}:00.0' for n in range(16, 48)]
        if include_bf4:
            addresses[0] = '0000:03:00.0'
        calls = []
        modes = {a: 'smfs' if active_wrong_mode else 'hmfs' for a in addresses}
        switchdev = {a: active_wrong_mode for a in addresses}
        multiport = set()
        def run(*args):
            calls.append(args)
            if args[0] == 'modprobe':
                return ''
            address = next((x[4:] for x in args if x.startswith('pci/')), '')
            if args[:4] == ('devlink', '-j', 'dev', 'param'):
                name = args[-1]
                value = modes[address] if name == 'flow_steering_mode' else address in multiport
                return json.dumps({'param': {'pci/' + address: [{'values': [{'cmode': 'runtime', 'value': value}]}]}})
            if args[1:4] == ('dev', 'eswitch', 'show'):
                return 'mode switchdev' if switchdev[address] else 'mode legacy'
            if args[1:4] == ('dev', 'eswitch', 'set'):
                switchdev[address] = True
            if 'esw_multiport' in args:
                self.assertTrue(all(switchdev.values()), 'every function must be in switchdev first')
                multiport.add(address)
            return ''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            p = root / 'etc/vmctl-lab/cx9-addresses.json'
            p.parent.mkdir(parents=True)
            p.write_text(json.dumps(addresses))
            for address in addresses:
                p = root / 'sys/bus/pci/devices' / address
                p.mkdir(parents=True)
                (p / 'vendor').write_text('0x15b3')
                (p / 'driver').symlink_to(root / 'mlx5_core')
            def relocate(path):
                return root / str(path).lstrip('/')
            with patch.object(cx9, 'Path', side_effect=relocate), patch.object(cx9, 'run', side_effect=run), patch('sys.stdout', new=io.StringIO()):
                if active_wrong_mode:
                    with self.assertRaisesRegex(RuntimeError, 'preserve active offloads'):
                        cx9.apply()
                    self.assertFalse(any('set' in c for c in calls))
                elif include_bf4:
                    with self.assertRaises(ValueError):
                        cx9.apply()
                    self.assertFalse(calls)
                else:
                    cx9.apply()
                    self.assertEqual(len(multiport), 32)
                    calls.clear()
                    cx9.apply()
                    self.assertFalse(any('set' in c for c in calls), 'second application must not change configuration')

    def test_all_functions_before_multiport_and_idempotency(self):
        self.exercise()

    def test_active_offloads_are_preserved(self):
        self.exercise(active_wrong_mode=True)

    def test_placement_rejects_missing_duplicate_or_bf4_functions(self):
        good = [{'nic_type': 'CX9', 'astra_placement': {'pci_address': f'0000:{i:02x}:00.0'}} for i in range(16, 48)]
        self.assertEqual(len(installer.addresses(good)), 32)
        bf4 = {'nic_type': 'CX9', 'astra_placement': {'pci_address': '0000:03:00.0'}}
        for bad in [good[:-1], good[:-1] + [good[0]], good[:-1] + [bf4]]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                installer.addresses(bad)

    def test_bf4_is_never_configured(self):
        self.exercise(include_bf4=True)


if __name__ == '__main__':
    unittest.main()
