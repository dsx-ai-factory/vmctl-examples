#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""The examples' direct core pin must win over the library's older core pin."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]


class WorkspacePinTest(unittest.TestCase):
    def test_direct_core_with_library_and_example_ownership(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            library = root / 'deps/vmctl-library'
            core = root / 'deps/vmctl'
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
            put(core / 'devices/rshim/main.go', 'direct core RShim')
            put(core / 'devices/mlx5/main.go', 'stale core mlx5')
            put(library / 'devices/mlx5/main.go', 'library mlx5')
            put(library / 'deps/vmctl/devices/rshim/main.go', 'wrong transitive core')
            put(root / 'examples/profile/vm.yaml', 'example topology')
            result = subprocess.run([sys.executable, str(root / 'source-workspace'), '--',
                                     sys.executable, '-c',
                                     "from pathlib import Path; print(Path('devices/rshim/main.go').read_text())"],
                                    env={k: v for k, v in os.environ.items() if k != 'VMCTL_LIBRARY_SOURCE'},
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), 'direct core RShim')
            workspace = root / '.source-workspace'
            self.assertEqual((workspace / 'devices/mlx5/main.go').read_text(), 'library mlx5')
            self.assertEqual((workspace / 'examples/profile/vm.yaml').read_text(), 'example topology')
            self.assertIn('devices/rshim/main.go', json.loads((workspace / '.vmctl-source-workspace.json').read_text())['files'])


if __name__ == '__main__':
    unittest.main()
