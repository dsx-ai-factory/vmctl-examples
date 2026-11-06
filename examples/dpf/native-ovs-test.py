# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Exercise the native OVS initializer with isolated command providers."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class NativeOVSTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'proc/sys/vm').mkdir(parents=True)
        (self.root / 'run').mkdir()
        (self.root / 'bin').mkdir()
        (self.root / 'proc/meminfo').write_text('Hugepagesize: 524288 kB\n')
        (self.root / 'proc/sys/vm/nr_hugepages').write_text('0\n')
        self.log = self.root / 'commands.jsonl'
        provider = self.root / 'bin/provider'
        provider.write_text('''#!/usr/bin/env python3
import json, os
from pathlib import Path
import sys
root = Path(os.environ['DPF_DOCA_ROOT'])
name, args = Path(sys.argv[0]).name, sys.argv[1:]
with (root / 'commands.jsonl').open('a') as output:
    output.write(json.dumps([name, *args]) + '\\n')
if name == 'ovs-vswitchd':
    print(os.environ.get('OVS_VERSION', 'Open vSwitch 3.4 DOCA'))
elif name == 'devlink':
    print('mode switchdev' if 'eswitch' in args else 'value dmfs')
elif name == 'sysctl':
    if os.environ.get('RESERVE_FAIL') != '1':
        (root / 'proc/sys/vm/nr_hugepages').write_text(args[-1].split('=')[1])
elif name == 'systemctl' and 'is-active' in args:
    sys.exit(0 if os.environ.get('OVS_ACTIVE') == '1' else 3)
elif name == 'ovs-vsctl' and 'get' in args:
    if args[-1] == 'ofport':
        print(os.environ.get('OFPORT', '1'))
    elif args[-1] == 'error':
        print(os.environ.get('PORT_ERROR', '[]'))
    else:
        print('false')
''')
        provider.chmod(0o755)
        for name in ('ovs-vswitchd', 'devlink', 'sysctl', 'systemctl', 'ovs-vsctl', 'sleep'):
            (self.root / 'bin' / name).symlink_to(provider)
        self.env = dict(os.environ, DPF_DOCA_ROOT=str(self.root),
                        PATH=str(self.root / 'bin') + os.pathsep + os.environ['PATH'])

    def run_setup(self, **extra):
        return subprocess.run(['bash', str(HERE / 'native-ovs.sh')],
                              capture_output=True, text=True, env=dict(self.env, **extra))

    def commands(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_native_ports_and_64k_kernel_hugepages(self):
        result = self.run_setup(PORT_ERROR='""')
        self.assertEqual(result.returncode, 0, result.stderr)
        commands = self.commands()
        self.assertIn(['sysctl', '-w', 'vm.nr_hugepages=2'], commands)
        for key in ('doca-init=true', 'dpdk-init=true', 'hw-offload=true'):
            self.assertTrue(any('other_config:' + key in c for c in commands))
        for number in (0, 1):
            ports = [c for c in commands if 'add-port' in c and f'p{number}' in c]
            self.assertEqual(len(ports), 1)
            self.assertIn('type=dpdk', ports[0])
            self.assertIn(f'options:dpdk-devargs=0000:03:00.{number},dv_xmeta_en=4,dv_flow_en=2,probe_opt_en=1', ports[0])
        self.assertTrue((self.root / 'run/dpf-doca-ovs-configured').exists())

    def test_two_megabyte_hugepages(self):
        (self.root / 'proc/meminfo').write_text('Hugepagesize: 2048 kB\n')
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(['sysctl', '-w', 'vm.nr_hugepages=512'], self.commands())

    def test_insufficient_memory_stops_before_starting_ovs(self):
        result = self.run_setup(RESERVE_FAIL='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('expected at least 2 hugepages of 524288 KiB; reserved 0', result.stderr)
        self.assertFalse(any(c[0] == 'systemctl' for c in self.commands()))

    def test_running_software_ovs_is_not_silently_restarted(self):
        result = self.run_setup(OVS_ACTIVE='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('running OVS has doca-init=false; expected true', result.stderr)
        self.assertFalse(any('restart' in c for c in self.commands()))

    def test_port_probe_failure_is_terminal(self):
        result = self.run_setup(OFPORT='-1', PORT_ERROR='"probe failed"')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('native ports did not become ready: p1 ofport=-1 error="probe failed"', result.stderr)

    def test_requires_vendor_ovs(self):
        result = self.run_setup(OVS_VERSION='Open vSwitch 3.4')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('installed OVS does not report DOCA support', result.stderr)


if __name__ == '__main__':
    unittest.main()
