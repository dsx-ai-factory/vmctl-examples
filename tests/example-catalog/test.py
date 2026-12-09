#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
"""Generated contexts must not change the example source test catalog."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]


class ExampleCatalogTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / 'examples'
        self.root.mkdir()
        shutil.copy2(REPO / 'examples/run-test.sh', self.root / 'run-test.sh')
        self.put('good/build/Image.pkr.hcl', 'iso_checksum = var.vm_parent_checksum\n')
        self.put('good/tests/one/test.sh', '#!/usr/bin/env bash\nexit 0\n')
        for directory in ('good/output/imported', 'good/build/inputs/imported'):
            self.put(directory + '/Image.pkr.hcl', 'iso_checksum = "external-checksum"\n')
            self.put(directory + '/tests/hidden/test.sh', '# "$repo_root/.state"\n')

    def put(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def catalog(self):
        return subprocess.run([os.environ.get('BASH_BIN', 'bash'),
                               str(self.root / 'run-test.sh'), '--list'],
                              capture_output=True, text=True, timeout=20)

    def test_generated_recipes_and_tests_do_not_enter_the_catalog(self):
        result = self.catalog()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'good/one')

    def test_running_one_test_cannot_consume_the_remaining_catalog(self):
        self.put('good/tests/one/test.sh', '#!/usr/bin/env bash\ncat >/dev/null\n')
        self.put('good/tests/two/test.sh', '#!/usr/bin/env bash\necho SECOND_TEST_RAN\n')
        result = subprocess.run(['bash', str(self.root / 'run-test.sh'), '--test', 'all'],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('SECOND_TEST_RAN', result.stdout)

    def test_source_recipes_still_require_managed_checksums(self):
        self.put('bad/build/Image.pkr.hcl', 'iso_checksum = "external-checksum"\n')
        result = self.catalog()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('bad/build/Image.pkr.hcl', result.stderr)
        self.assertIn('fixed external checksum', result.stderr)

    def test_source_state_directory_checks_still_apply(self):
        self.put('bad/setup.sh', '# "$repo_root/.state"\n')
        result = self.catalog()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('bad/setup.sh', result.stderr)
        self.assertIn('checkout-local VM state', result.stderr)


if __name__ == '__main__':
    unittest.main()
