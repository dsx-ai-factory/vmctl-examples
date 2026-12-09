#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""The examples' direct core pin must win over the library's older core pin."""
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]


class WorkspacePinTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = root = Path(temporary.name)
        self.library = library = root / 'deps/vmctl-library'
        self.core = core = root / 'deps/vmctl'
        for repo in (root, library, core):
            repo.mkdir(parents=True, exist_ok=True)
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)

        def put(path, text):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

        shutil.copy2(REPO / 'source-workspace', root / 'source-workspace')
        helper = library / 'scripts/source-workspace.py'
        helper.parent.mkdir(parents=True)
        shutil.copy2(REPO / 'deps/vmctl-library/scripts/source-workspace.py', helper)
        put(core / 'go.mod', 'module example.invalid/vmctl\n')
        put(core / 'devices/rshim/main.go', 'stale core RShim')
        put(core / 'pkg/device/device.go', 'direct core SDK')
        put(core / 'devices/mlx5/main.go', 'stale core mlx5')
        put(library / 'library/dpu/build/Image.pkr.hcl', 'library recipe')
        put(library / 'devices/mlx5/main.go', 'library mlx5')
        put(library / 'devices/rshim/main.go', 'library RShim')
        put(library / 'deps/vmctl/pkg/device/device.go', 'wrong transitive core')
        put(root / 'examples/profile/vm.yaml', 'example topology')
        self.command = [sys.executable, str(root / 'source-workspace')]
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ('VMCTL_LIBRARY_SOURCE', 'VMCTL_CORE_SOURCE')}

    def invoke(self, *command):
        return subprocess.run(self.command + list(command), env=self.env,
                              text=True, capture_output=True, timeout=5)

    def test_direct_core_with_library_and_example_ownership(self):
        result = self.invoke('--', sys.executable, '-c',
                             "from pathlib import Path; print(Path('pkg/device/device.go').read_text())")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'direct core SDK')
        workspace = self.root / '.source-workspace'
        self.assertEqual((workspace / 'devices/mlx5/main.go').read_text(), 'library mlx5')
        self.assertEqual((workspace / 'devices/rshim/main.go').read_text(), 'library RShim')
        self.assertEqual((workspace / 'examples/profile/vm.yaml').read_text(), 'example topology')
        self.assertIn('devices/rshim/main.go', json.loads((workspace / '.vmctl-source-workspace.json').read_text())['files'])

    def test_library_rshim_works_after_core_removes_device(self):
        (self.core / 'devices/rshim/main.go').unlink()
        result = self.invoke('--', sys.executable, '-c',
                             "from pathlib import Path; print(Path('devices/rshim/main.go').read_text())")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'library RShim')

    def test_composes_library_mctp_device(self):
        device = self.library / 'devices/bluefield-mctp/boot.go'
        device.parent.mkdir(parents=True)
        device.write_text('library boot-control device')
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / '.source-workspace/devices/bluefield-mctp/boot.go').read_text(),
                         'library boot-control device')

    def test_preflight_rejects_incomplete_sources_before_running_child(self):
        for relative in ('deps/vmctl/go.mod', 'deps/vmctl-library/devices/rshim/main.go',
                         'deps/vmctl-library/library/dpu/build/Image.pkr.hcl'):
            with self.subTest(path=relative):
                path = self.root / relative
                original = path.read_text()
                path.unlink()
                try:
                    result = self.invoke(sys.executable, '-c', "print('child ran')")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn('child ran', result.stdout)
                    self.assertIn('submodule update --init --recursive', result.stderr)
                    self.assertFalse((self.root / '.source-workspace').exists())
                finally:
                    path.write_text(original)

    def test_explicit_core_checkout_replaces_pin_without_changing_it(self):
        override = self.root / 'development-core'
        shutil.copytree(self.core, override)
        (override / 'pkg/device/device.go').write_text('development SDK')
        self.env['VMCTL_CORE_SOURCE'] = str(override)
        result = self.invoke('--', sys.executable, '-c',
                             "from pathlib import Path; print(Path('pkg/device/device.go').read_text())")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'development SDK')
        self.assertEqual((self.core / 'pkg/device/device.go').read_text(), 'direct core SDK')
        (override / 'go.mod').unlink()
        result = self.invoke(sys.executable, '-c', "print('child ran')")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(override), result.stderr)
        self.assertNotIn('child ran', result.stdout)

    def test_busy_workspace_fails_promptly_without_rewriting_active_sources(self):
        child = subprocess.Popen(self.command + [sys.executable, '-c',
                                 "import sys; print('ready', flush=True); sys.stdin.readline()"],
                                 env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        try:
            self.assertTrue(select.select([child.stdout], [], [], 10)[0], 'child never started')
            self.assertEqual(child.stdout.readline().strip(), 'ready')
            source = self.root / 'examples/profile/vm.yaml'
            source.write_text('edited topology')
            result = self.invoke()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('workspace is in use', result.stderr)
            self.assertIn('existing shell', result.stderr)
            self.assertEqual((self.root / '.source-workspace/examples/profile/vm.yaml').read_text(), 'example topology')
        finally:
            try:
                child.communicate('\n', timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
        self.assertEqual(child.returncode, 0)
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / '.source-workspace/examples/profile/vm.yaml').read_text(), 'edited topology')


if __name__ == '__main__':
    unittest.main()
