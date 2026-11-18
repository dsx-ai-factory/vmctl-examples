#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

class ReviewRegressionTests(unittest.TestCase):
    def test_stages_nics_and_their_dependencies(self):
        module = load('stage', ROOT / 'stage-devices.py')
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / 'workspace'
            workspace.mkdir()
            for name in ('go.mod', 'go.sum', 'devicesdk.go', 'LICENSE'):
                (workspace / name).write_text('module github.com/NVIDIA/vmctl\n')
            for name in ('pkg', 'internal', 'devices/mlx5/shared', 'devices/mlx5/docaflow'):
                (workspace / name).mkdir(parents=True)
            for name in ('power_reset_controller', 'nvidia_gpu', 'bf4', 'connectx9'):
                source = workspace / 'devices' / name
                source.mkdir(parents=True)
                (source / 'go.mod').write_text('replace github.com/NVIDIA/vmctl => ../../deps/vmctl\n'
                    'replace github.com/NVIDIA/vmctl/devices/mlx5/shared => ../mlx5/shared\n'
                    'replace github.com/NVIDIA/vmctl/devices/docaflow => ../mlx5/docaflow\n')
            output = Path(directory) / 'output'
            with patch('subprocess.run') as run:
                module.stage(workspace, output)
            self.assertEqual(run.call_count, 2)
            for name in ('bf4', 'connectx9'):
                staged = output / name
                self.assertTrue((staged / 'deps/mlx5').is_dir())
                self.assertTrue((staged / 'docaflow/LICENSE').is_file())
                text = (staged / 'go.mod').read_text()
                self.assertIn('=> ./deps/core', text)
                self.assertIn('=> ./deps/mlx5', text)
                self.assertIn('=> ./docaflow', text)

    def test_rejects_foreign_or_wrong_instance(self):
        api = load('api', ROOT / 'demo/nico-traffic-api.py')
        api.validate_instance({'id': 'host', 'siteId': 'site'}, 'site', 'host')
        for obj in ({'id': 'other', 'siteId': 'site'}, {'id': 'host', 'siteId': 'other'}):
            with self.assertRaises(RuntimeError):
                api.validate_instance(obj, 'site', 'host')

    def test_demo_requires_explicit_lab_and_authentication(self):
        result = subprocess.run([sys.executable, str(ROOT / 'demo/nico-traffic-api.py'), 'create'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        for option in ('--site-id', '--instance-1', '--instance-2', '--token-helper'):
            self.assertIn(option, result.stderr)

if __name__ == '__main__':
    unittest.main()
