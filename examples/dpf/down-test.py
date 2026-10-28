#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Teardown preserves the CLI's graceful default and explicit caller options."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class DownTest(unittest.TestCase):
    def run_down(self, arguments, status=0):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'example with spaces'
            (root / 'scripts').mkdir(parents=True)
            shutil.copy2(Path(__file__).with_name('down.sh'), root / 'down.sh')
            (root / 'scripts/check-host.sh').write_text('#!/bin/sh\nexit 0\n')
            (root / 'scripts/check-host.sh').chmod(0o755)
            vm = root / 'vm'
            vm.write_text('#!/usr/bin/env python3\nimport json, os, sys\n'
                          'print(json.dumps(sys.argv[1:]))\nsys.exit(int(os.environ["TEST_STATUS"]))\n')
            vm.chmod(0o755)
            result = subprocess.run(['bash', str(root / 'down.sh'), *arguments],
                                    env={**os.environ, 'PATH': str(root) + os.pathsep + os.environ['PATH'],
                                         'TEST_STATUS': str(status)}, text=True, capture_output=True)
            return result, json.loads(result.stdout), str(root / 'vm.yaml')

    def test_default_teardown_is_graceful(self):
        result, arguments, stack = self.run_down([])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(arguments, ['stack', 'down', '-f', stack])

    def test_caller_options_and_exit_status_are_preserved(self):
        result, arguments, stack = self.run_down(['--force', '--remove-orphans'], status=23)
        self.assertEqual(result.returncode, 23)
        self.assertEqual(arguments, ['stack', 'down', '-f', stack, '--force', '--remove-orphans'])


if __name__ == '__main__':
    unittest.main()
