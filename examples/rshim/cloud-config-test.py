#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
import importlib.util
from pathlib import Path
import unittest
import yaml

spec = importlib.util.spec_from_file_location('cloud_config', Path(__file__).with_name('cloud-config.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CloudConfigTest(unittest.TestCase):
    def test_normalization_preserves_bootstrap_inputs_and_file_contents(self):
        seed = '''#cloud-config
debug:
  verbose: true
users:
- name: ubuntu
  passwd: '!'
write_files:
- path: /opt/dpf/bootstrap.yaml
  permissions: 0600
  content: |
    token: fixture-secret
    server: https://192.168.50.10:6443
- path: /opt/dpf/start.sh
  permissions: 0755
  content: |
    #!/bin/sh
    printf '%s\\n' "$BOOTSTRAP_TOKEN"
runcmd:
- [systemctl, start, dpu-agent]
'''
        original = yaml.safe_load(seed)
        normalized = module.normalize(seed)
        config = yaml.safe_load(normalized)
        self.assertNotIn('debug', config)
        for old, new, mode in zip(original['write_files'], config['write_files'], ('0600', '0755')):
            self.assertEqual(new['permissions'], mode)
            self.assertEqual(new['content'], old['content'])
            self.assertEqual(new['path'], old['path'])
        self.assertEqual(config['users'], original['users'])
        self.assertEqual(config['runcmd'], original['runcmd'])
        self.assertTrue(normalized.startswith('#cloud-config\n'))
        self.assertEqual(module.normalize(normalized), normalized)

    def test_unknown_debug_settings_fail_without_silently_discarding_them(self):
        with self.assertRaisesRegex(ValueError, 'unexpected'):
            module.normalize('debug: {unknown: true}')


if __name__ == '__main__':
    unittest.main()
