# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class BuildCacheTests(unittest.TestCase):
    def test_build_preserves_cache_and_passes_distinct_role_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            example = root / 'examples/dpf'
            example.mkdir(parents=True)
            (example / 'versions.env').write_text('KUBERNETES_VERSION=fixture\n')
            shutil.copy2(Path(__file__).resolve().parents[2] / 'build.sh', example / 'build.sh')
            for name in ('examples/dpf/scripts/check-host.sh', 'library/bmc/build-inputs.sh',
                         'library/dpu/build-inputs.sh',
                         'devices/mlx5/cmd/mlx5-device-uefi/build-rom.sh'):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('#!/bin/sh\nexit 0\n')
                path.chmod(0o755)
            (root / 'library/nico').mkdir()
            (root / 'library/nico/source.env').write_text('')
            binary = root / 'bin/vm'
            binary.parent.mkdir()
            binary.write_text('''#!/usr/bin/env python3
import json, os, sys
with open(os.environ['CALL_LOG'], 'a') as log:
    log.write(json.dumps({'args': sys.argv[1:], 'role': os.environ.get('PKR_VAR_dpf_role')}) + '\\n')
''')
            binary.chmod(0o755)
            log = root / 'calls.jsonl'
            subprocess.run(['bash', str(example / 'build.sh')], check=True, capture_output=True,
                           env=dict(os.environ, PATH=str(binary.parent) + os.pathsep + os.environ['PATH'],
                                    CALL_LOG=str(log)))
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertTrue(calls)
            self.assertTrue(all('--no-cache' not in call['args'] for call in calls))
            roles = [call['args'][call['args'].index('--arg') + 1].split('=', 1)[1]
                     for call in calls if '--arg' in call['args'] and
                     call['args'][call['args'].index('--arg') + 1].startswith('dpf_role=')]
            self.assertEqual(roles, ['infrastructure', 'management', 'control-plane', 'host', 'probe'])
            self.assertEqual((example / 'images/node/inputs/versions.env').read_text(),
                             (example / 'versions.env').read_text())
            builds = [call for call in calls if call['args'][0] == 'build']
            self.assertEqual(len(builds), 11)


if __name__ == '__main__':
    unittest.main()
