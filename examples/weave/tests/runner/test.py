#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)

    def report(self):
        return {'SuiteConfig': {'DryRun': False}, 'PreRunStats': {'TotalSpecs': 450, 'SpecsThatWillRun': 28},
                'SuiteSucceeded': True, 'SpecReports': [
                    {'LeafNodeType': 'It', 'LeafNodeText': f'test {i}', 'State': 'passed',
                     'ContainerHierarchyTexts': ['Weave Physical testcases', 'fixture']} for i in range(28)]}

    def assess(self, report):
        path = self.path / 'report.json'
        path.write_text(json.dumps([report]))
        return subprocess.run(['python3', str(ROOT / 'assess.py'), str(path)], text=True, capture_output=True)

    def test_complete_and_throughput_only(self):
        report = self.report()
        self.assertEqual(self.assess(report).returncode, 0)
        report['SuiteSucceeded'] = False
        row = report['SpecReports'][0]
        row.update(State='failed', LeafNodeText='should run ib_write_bw on rail0-swp0')
        row['Failure'] = {'Location': {'FileName': '/source/test/utils/netshoot/netshoot.go'},
                          'Message': 'ib_write_bw average 0.39 Gbit/sec is not above threshold 300.00 Gbit/sec'}
        result = self.assess(report)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)['upstreamSuiteSucceeded'])
        self.assertEqual(json.loads(result.stdout)['acceptedThroughputFailures'], 1)

    def test_traffic_error_zero_rate_skipped_and_dry_run_fail(self):
        for message in ('Completion with error at client',
                        'ib_write_bw average 0.00 Gbit/sec is not above threshold 300.00 Gbit/sec'):
            report = self.report()
            report['SpecReports'][0].update(State='failed', LeafNodeText='ib_write_bw',
                Failure={'Location': {'FileName': '/source/test/utils/netshoot/netshoot.go'}, 'Message': message})
            self.assertNotEqual(self.assess(report).returncode, 0)
        report = self.report()
        report['SpecReports'][0]['State'] = 'skipped'
        self.assertNotEqual(self.assess(report).returncode, 0)
        report = self.report()
        report['SuiteConfig']['DryRun'] = True
        self.assertNotEqual(self.assess(report).returncode, 0)
        report = self.report()
        report['SpecReports'].pop()
        self.assertNotEqual(self.assess(report).returncode, 0)

    def test_prepared_source_and_binary_tampering(self):
        verify = load('verify-prepared').verify
        files = ['test/e2e/weave_physical_test.go', 'test/utils/remotehost/traffic.go',
                 'test/e2e/e2e_suite_test.go', 'test/utils/vpc/topology/bf4/bf4.go']
        records = []
        for name in files:
            p = self.path / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('fixture')
            records.append({'file': name, 'patchedSHA256': hashlib.sha256(p.read_bytes()).hexdigest()})
        metadata = self.path / 'vmctl-weave-runner.json'
        metadata.write_text(json.dumps({'upstreamRevision': 'e79ad3078c9a9051ec41d3512d57c66ceab585ff',
                            'assertionsChanged': False, 'thresholdsChanged': False, 'files': records}))
        binary = self.path / 'weave.test'
        binary.write_bytes(b'fixture-binary')
        Path(str(binary) + '.json').write_text(json.dumps({'binarySHA256': hashlib.sha256(binary.read_bytes()).hexdigest(),
            'runnerMetadataSHA256': hashlib.sha256(metadata.read_bytes()).hexdigest()}))
        verify(self.path, binary)
        binary.write_bytes(b'modified')
        with self.assertRaises(AssertionError): verify(self.path, binary)
        (self.path / files[0]).write_text('modified')
        with self.assertRaises(AssertionError): verify(self.path)

    def test_identity_check_ignores_status_but_rejects_recreation(self):
        check = ROOT / 'check-identities.py'
        a = {'items': [{'kind': 'DPU', 'metadata': {'name': 'dpu1', 'uid': 'original'}, 'status': {'phase': 'Ready'}}]}
        before, after = self.path / 'before.json', self.path / 'after.json'
        before.write_text(json.dumps(a))
        a['items'][0]['status']['phase'] = 'Changed'
        after.write_text(json.dumps(a))
        self.assertEqual(subprocess.run(['python3', str(check), str(before), str(after)], capture_output=True).returncode, 0)
        a['items'][0]['metadata']['uid'] = 'replacement'
        after.write_text(json.dumps(a))
        self.assertNotEqual(subprocess.run(['python3', str(check), str(before), str(after)], capture_output=True).returncode, 0)


if __name__ == '__main__':
    unittest.main()
