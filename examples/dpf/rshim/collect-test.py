#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Optional upstream reports must not hide failures collecting existing reports."""
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

HERE = Path(__file__).parent


class CollectTest(unittest.TestCase):
    def collect(self, root, failure=False):
        stub = root / 'vm'
        stub.write_text('''#!/usr/bin/env python3
import os, subprocess, sys
if sys.argv[1] == 'inspect':
    print('{}')
elif sys.argv[1] == 'shell':
    script = sys.stdin.read()
    if '/var/lib/dpf/reports' in script:
        if os.environ.get('FAIL_REPORT_TRANSFER') == '1':
            sys.exit(17)
        script = script.replace('/var/lib/dpf', os.environ['TEST_REPORT_ROOT'])
        sys.exit(subprocess.run(['bash', '-se'], input=script, text=True).returncode)
''')
        stub.chmod(0o755)
        return subprocess.run(['bash', str(HERE / 'collect.sh'), str(root / 'evidence')],
                              env={**os.environ, 'PATH': str(root) + os.pathsep + os.environ['PATH'],
                                   'TEST_REPORT_ROOT': str(root),
                                   'FAIL_REPORT_TRANSFER': '1' if failure else '0'},
                              capture_output=True, text=True, timeout=20)

    def test_dpuset_run_has_no_upstream_report_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = self.collect(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((root / 'evidence/reports.tgz').exists())
            self.assertTrue((root / 'evidence/cluster-state.log').exists())

    def test_upstream_reports_are_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'reports').mkdir()
            (root / 'reports/report.json').write_text('{"SuiteSucceeded":true}')
            result = self.collect(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            with tarfile.open(root / 'evidence/reports.tgz') as archive:
                self.assertEqual(archive.extractfile('reports/report.json').read(),
                                 b'{"SuiteSucceeded":true}')

    def test_failed_report_transfer_fails_collection(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = self.collect(Path(temporary), failure=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Could not collect upstream test reports', result.stderr)


if __name__ == '__main__':
    unittest.main()
