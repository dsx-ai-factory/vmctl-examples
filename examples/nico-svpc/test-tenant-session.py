#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Exercise the viz launcher's session recovery without a live lab or credentials."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class TenantSessionTests(unittest.TestCase):
    def run_case(self, case):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'tmp').mkdir()
            shutil.copy2(Path(__file__).with_name('create-tenant.sh'), root / 'create-tenant.sh')
            (root / 'viz-demo.py').write_text('pass\n')
            (root / 'get-token.sh').write_text('''#!/bin/sh
set -eu
count=0
if [ -f "$NICO_TEST_DIR/issued" ]; then count=$(cat "$NICO_TEST_DIR/issued"); fi
count=$((count + 1))
printf '%s\\n' "$count" > "$NICO_TEST_DIR/issued"
printf 'fixture-token-%s\\n' "$count"
''')
            (root / 'configure-vpc.sh').write_text('''#!/bin/sh
set -eu
IFS= read -r token
count=0
if [ -f "$NICO_TEST_DIR/calls" ]; then count=$(cat "$NICO_TEST_DIR/calls"); fi
count=$((count + 1))
printf '%s\\n' "$count" > "$NICO_TEST_DIR/calls"
[ "$token" = "fixture-token-$count" ] || exit 91
case "$NICO_TEST_CASE" in
  expired) printf 'curl: (22) The requested URL returned error: 401\\n' >&2; exit 22 ;;
  once) if [ "$count" = 1 ]; then printf 'curl: (22) The requested URL returned error: 401\\n' >&2; exit 22; fi ;;
  other) printf 'fixture non-auth failure\\n' >&2; exit 23 ;;
esac
printf 'NICo tenant configured: fixture\\n'
''')
            result = subprocess.run(['bash', str(root / 'create-tenant.sh')],
                env={**os.environ, 'NICO_TEST_DIR': str(root), 'NICO_TEST_CASE': case,
                     'TMPDIR': str(root / 'tmp')}, capture_output=True, text=True, timeout=10)
            calls = int((root / 'calls').read_text())
            issued = int((root / 'issued').read_text())
            self.assertEqual(list((root / 'tmp').iterdir()), [], 'session logs must be removed')
            return result, calls, issued

    def test_renews_session_after_expiry(self):
        result, calls, issued = self.run_case('once')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((calls, issued), (2, 2))
        self.assertIn('NICo tenant configured:', result.stdout)

    def test_repeated_auth_failure_is_bounded(self):
        result, calls, issued = self.run_case('expired')
        self.assertEqual(result.returncode, 22)
        self.assertEqual((calls, issued), (3, 3))

    def test_other_errors_are_preserved_without_retry(self):
        result, calls, issued = self.run_case('other')
        self.assertEqual(result.returncode, 23)
        self.assertEqual((calls, issued), (1, 1))
        self.assertIn('fixture non-auth failure', result.stdout + result.stderr)

    def test_success_uses_one_session(self):
        result, calls, issued = self.run_case('success')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((calls, issued), (1, 1))


if __name__ == '__main__':
    unittest.main()
