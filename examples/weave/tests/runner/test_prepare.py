#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Exercise external source adaptation without requiring a VM or upstream checkout."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('weave_prepare', ROOT / 'prepare.py')
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


class PreparationTests(unittest.TestCase):
    def fixture(self, root):
        files = {
            str(prepare.domain0.TOPOLOGY): 'package fixture\nvar fixture = struct { PCIAddress string }{\nPCIAddress:           "0001:01:00.0",\n}\n',
            str(prepare.domain0.REPORTING): 'package fixture\nfunc skipProvisioning() bool {\n\treturn false\n}\n',
            prepare.TRANSFORMS['runner'][0]: 'package fixture\nvar suite = Describe("Weave Physical testcases", Ordered, func() {})\n',
            prepare.TRANSFORMS['traffic-order'][0]: 'package fixture\nfunc traffic() {\n\tforwardResult := sample(false)\n\tAnalyzeIperfResults(forwardResult, false)\n\treverseResult := sample(true)\n\tAnalyzeIperfResults(reverseResult, true)\n}\n',
            'LICENSE': 'External fixture license: preserve this file.\n',
        }
        for name, body in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
        return files

    def test_preparation_preserves_external_inputs_and_records_output_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            source, output = Path(directory) / 'source', Path(directory) / 'adapted'
            files = self.fixture(source)
            transforms = {name: (path, prepare.digest(source / path))
                          for name, (path, _) in prepare.TRANSFORMS.items()}
            with patch.object(prepare, 'TRANSFORMS', transforms), patch.object(
                    prepare.domain0, 'ORIGINAL_SHA256', prepare.digest(source / prepare.domain0.TOPOLOGY)):
                result = prepare.prepare(source, output)
            for name, body in files.items():
                self.assertEqual((source / name).read_text(), body)
            self.assertEqual((output / 'LICENSE').read_text(), files['LICENSE'])
            self.assertEqual(len(result['files']), 4)
            for record in result['files']:
                self.assertEqual(record['patchedSHA256'], prepare.digest(output / record['file']))
            self.assertIn('ContinueOnFailure', (output / transforms['runner'][0]).read_text())
            self.assertIn('WEAVE_REUSE_PROVISIONED', (output / prepare.domain0.REPORTING).read_text())
            self.assertIn('0000:02:00.0', (output / prepare.domain0.TOPOLOGY).read_text())
            traffic = (output / transforms['traffic-order'][0]).read_text()
            self.assertLess(traffic.index('reverseResult :='), traffic.index('AnalyzeIperfResults(forwardResult'))
            self.assertIn('AnalyzeIperfResults(reverseResult, true)', traffic)

    def test_unverified_source_is_rejected_before_output_is_created(self):
        with tempfile.TemporaryDirectory() as directory:
            source, output = Path(directory) / 'source', Path(directory) / 'adapted'
            self.fixture(source)
            with self.assertRaisesRegex(ValueError, 'upstream source mismatch'):
                prepare.prepare(source, output)
            self.assertFalse(output.exists())

    def test_ambiguous_and_unknown_transformations_are_rejected(self):
        for name, source in [('runner', 'Describe("Weave Physical testcases", Ordered, func() {})\nDescribe("Weave Physical testcases", Ordered, func() {})\n'),
                             ('reuse', 'no function\n'), ('traffic-order', 'no measurements\n'),
                             ('unknown', '')]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                prepare.transform(name, source)

    def test_dry_run_hooks_are_guarded_without_changing_other_files(self):
        with tempfile.TemporaryDirectory() as directory:
            source, output = Path(directory) / 'source', Path(directory) / 'adapted'
            self.fixture(source)
            reporting = source / prepare.domain0.REPORTING
            reporting.write_text(''.join(f'var _ = {hook}(func(spec SpecReport) {{\n\tobserve(spec)\n}})\n'
                                         for hook in ['ReportBeforeEach', 'ReportAfterEach']))
            with patch.object(prepare.domain0, 'ORIGINAL_SHA256', prepare.digest(source / prepare.domain0.TOPOLOGY)), patch.object(
                    prepare.domain0, 'REPORTING_SHA256', prepare.digest(reporting)):
                prepare.domain0.prepare(source, output, dry_run_reporting_fix=True)
            result = (output / prepare.domain0.REPORTING).read_text()
            self.assertEqual(result.count('if config.DryRun'), 2)
            self.assertEqual(result.count('observe(spec)'), 2)
            self.assertEqual((output / 'LICENSE').read_bytes(), (source / 'LICENSE').read_bytes())


if __name__ == '__main__':
    unittest.main()
