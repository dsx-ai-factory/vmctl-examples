# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


EXAMPLE = Path(__file__).resolve().parents[2]
REPO = EXAMPLE.parents[1]


class BuildWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.example = self.root / 'examples/dpf'
        for relative in ('build.sh', 'versions.env', 'images/node/Image.pkr.hcl',
                         'images/node/install.sh', 'images/target/Image.pkr.hcl'):
            target = self.example / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(EXAMPLE / relative, target)
        shared = self.root / 'examples/rshim'
        shared.mkdir(parents=True)
        shutil.copy2(REPO / 'examples/rshim/prepare-root.py', shared / 'prepare-root.py')
        source = self.root / 'library/roots/ubuntu-26.04-arm64'
        (source / 'build').mkdir(parents=True)
        (source / 'build/Image.pkr.hcl').write_text('''source "qemu" "root" {
  cpu_model = var.qemu_cpu_model
  accelerator = var.qemu_accelerator
  qemuargs = [["-serial", "file:/tmp/vm-library-arm64-serial.log"]]
}
build {
  provisioner "shell" { script = "../provision.sh" }
  provisioner "file" { source = "../first-boot.sh" }
}
''')
        for name in ('first-boot.sh', 'provision.sh'):
            (source / name).write_text('#!/bin/sh\n# root input: ' + name + '\n')
        for relative, step in (
                ('examples/dpf/scripts/check-host.sh', 'preflight'),
                ('devices/rshim/bootmedia/loader/build.sh', 'loader'),
                ('devices/mlx5/cmd/mlx5-device-uefi/build-rom.sh', 'rom')):
            script = self.root / relative
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_text('#!/bin/sh\n'
                              + "printf '%s\\n' '" + step + "' >>\"$STEP_LOG\"\n"
                              + ('exit "${PREFLIGHT_EXIT:-0}"\n' if step == 'preflight' else ''))
            script.chmod(0o755)
        (self.root / 'devices/mlx5/cmd/mlx5-direct').mkdir()
        binary = self.root / 'bin/vm'
        binary.parent.mkdir()
        binary.write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
if args[:2] not in (['image', 'build'], ['devices', 'build']):
    sys.exit('unexpected vm command: ' + repr(args))
context = pathlib.Path(args[-1])
if not context.is_dir():
    sys.exit('missing build context: ' + str(context))
call = {'args': args}
if args[:2] == ['image', 'build']:
    # Capture inputs when the build is requested, before later staging can hide
    # a missing or stale input. No image builder or hypervisor is invoked.
    call['files'] = {
        str(path.relative_to(context)): path.read_text()
        for path in context.rglob('*')
        if path.is_file() and 'output' not in path.relative_to(context).parts
    }
with open(os.environ['CALL_LOG'], 'a') as log:
    log.write(json.dumps(call) + '\\n')
with open(os.environ['STEP_LOG'], 'a') as log:
    log.write('vm ' + ' '.join(args[:2]) + '\\n')
''')
        binary.chmod(0o755)
        self.log = self.root / 'calls.jsonl'
        self.steps = self.root / 'steps.log'
        self.env = dict(os.environ,
                        PATH=str(binary.parent) + os.pathsep + os.environ['PATH'],
                        CALL_LOG=str(self.log), STEP_LOG=str(self.steps))

    def build(self, **environment):
        self.log.write_text('')
        self.steps.write_text('')
        result = subprocess.run(['bash', str(self.example / 'build.sh')],
                                cwd=self.root, capture_output=True, text=True,
                                env=dict(self.env, **environment))
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return result, calls

    @staticmethod
    def images(calls):
        return {call['args'][call['args'].index('-t') + 1]: call
                for call in calls if call['args'][:2] == ['image', 'build']}

    def test_stages_self_contained_inputs_before_building(self):
        result, calls = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.steps.read_text().splitlines()[:3],
                         ['preflight', 'loader', 'rom'])
        devices = [call['args'][-1] for call in calls
                   if call['args'][:2] == ['devices', 'build']]
        self.assertEqual(devices, [str(self.root / 'devices/rshim'),
                                   str(self.root / 'devices/mlx5/cmd/mlx5-direct')])
        images = self.images(calls)
        self.assertEqual(list(images), ['library/ubuntu-26.04-arm64:latest',
                                        'dpf/stock-node:latest',
                                        'dpf/stock-control-plane:latest',
                                        'dpf/stock-target:latest'])
        root_call = images['library/ubuntu-26.04-arm64:latest']
        args = root_call['args']
        self.assertCountEqual([args[i + 1] for i, arg in enumerate(args) if arg == '--arg'],
                              ['qemu_cpu_model=host', 'qemu_accelerator=kvm'])
        root = root_call['files']
        self.assertEqual(set(root), {'Image.pkr.hcl', 'first-boot.sh', 'provision.sh'})
        self.assertIn('cpu_model = var.qemu_cpu_model', root['Image.pkr.hcl'])
        self.assertIn('accelerator = var.qemu_accelerator', root['Image.pkr.hcl'])
        self.assertNotIn('../', root['Image.pkr.hcl'])
        for name in ('first-boot.sh', 'provision.sh'):
            self.assertEqual(root[name], (self.root / 'library/roots/ubuntu-26.04-arm64'
                                          / name).read_text())
        versions = (self.example / 'versions.env').read_text()
        for tag, role in (('dpf/stock-node:latest', 'management'),
                          ('dpf/stock-control-plane:latest', 'control-plane')):
            call = images[tag]
            self.assertEqual(call['args'][call['args'].index('--arg') + 1],
                             'dpf_role=' + role)
            files = call['files']
            self.assertEqual(set(files), {'Image.pkr.hcl', 'install.sh', 'inputs/versions.env'})
            self.assertEqual(files['Image.pkr.hcl'],
                             (self.example / 'images/node/Image.pkr.hcl').read_text())
            self.assertIn('modprobe cuse', files['install.sh'])
            self.assertIn('modprobe vfio-pci', files['install.sh'])
            self.assertIn("printf '%s\\n' cuse vfio-pci >/etc/modules-load.d/rshim.conf", files['install.sh'])
            expected_versions = versions
            if role == 'control-plane':
                expected_versions = '\n'.join(
                    'KUBERNETES_VERSION=v1.34.0' if line.startswith('KUBERNETES_VERSION=')
                    else line for line in versions.splitlines()) + '\n'
            self.assertEqual(files['inputs/versions.env'], expected_versions)
        self.assertFalse((self.example / 'images/node/inputs').exists())

    def test_preserves_cache_inputs_and_stages_version_changes(self):
        result, initial = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        result, repeated = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(repeated, initial)
        versions = self.example / 'versions.env'
        versions.write_text(versions.read_text() + 'BUILD_TEST_VERSION=changed\n')
        result, changed = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(all('--no-cache' not in call['args']
                            for call in initial + repeated + changed))
        before, after = self.images(initial), self.images(changed)
        for tag in ('dpf/stock-node:latest', 'dpf/stock-control-plane:latest'):
            self.assertNotEqual(before[tag]['files'], after[tag]['files'])
            self.assertIn('BUILD_TEST_VERSION=changed\n',
                          after[tag]['files']['inputs/versions.env'])
        for tag in ('library/ubuntu-26.04-arm64:latest', 'dpf/stock-target:latest'):
            self.assertEqual(before[tag], after[tag])

    def test_failed_host_or_daemon_preflight_stops_before_building(self):
        result, calls = self.build(PREFLIGHT_EXIT='23')
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertEqual(calls, [])
        self.assertEqual(self.steps.read_text().splitlines(), ['preflight'])
        self.assertFalse((self.example / 'output').exists())


if __name__ == '__main__':
    unittest.main()
