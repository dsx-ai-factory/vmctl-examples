#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Authored result-verifier regression tests, not NICo hardware qualification."""
import copy
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('nico_discovery_check', Path(__file__).with_name('check-discovery.py'))
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)
run_spec = importlib.util.spec_from_file_location('nico_discovery_run', Path(__file__).with_name('run.py'))
runner = importlib.util.module_from_spec(run_spec)
run_spec.loader.exec_module(runner)


class DiscoveryResultTests(unittest.TestCase):
    def setUp(self):
        self.report = dict(schema_version=1, authored_caller=True,
                           upstream_revision='bec20b3d352c7f2afef2a6109f6ac24f5b36aa5a',
                           function='carbide_host_support::hardware_enumeration::discovery_ibs',
                           interfaces=[dict(pci_slot='0000:09:00.0', guid='0011223344556677', vendor='Mellanox Technologies')])

    def verify(self, report):
        checker.validate_report(report, '0000:09:00.0', '0011223344556677')

    def test_exact_fixture_identity(self):
        self.verify(self.report)

    def test_empty_duplicate_or_foreign_hca_is_failure(self):
        for interfaces in ([], self.report['interfaces'] * 2,
                           [dict(pci_slot='0000:08:00.0', guid='0011223344556677', vendor='Mellanox Technologies')]):
            with self.subTest(interfaces=interfaces), self.assertRaises(ValueError):
                self.verify(dict(self.report, interfaces=interfaces))

    def test_reused_pci_slot_with_different_guid_fails(self):
        report = copy.deepcopy(self.report)
        report['interfaces'][0]['guid'] = 'ffeeddccbbaa9988'
        with self.assertRaises(ValueError):
            self.verify(report)

    def test_forged_provenance_fails(self):
        for key, value in [('authored_caller', False), ('schema_version', 2),
                           ('upstream_revision', 'unverified'), ('function', 'replacement')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify(dict(self.report, **{key: value}))

    def test_classifier_must_run_exact_named_case(self):
        identity = 'hardware_enumeration::tests::mlnx_ib_capable_cases'
        log = f'test {identity} ... ok\n\ntest result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 65 filtered out; finished in 0.00s\n'
        runner.validate_classifier_log(log, identity)
        for bad in (log.replace(identity, 'different_case'), log.replace('1 passed', '0 passed'),
                    log.replace('0 ignored', '1 ignored'), log + log):
            with self.subTest(log=bad), self.assertRaises(ValueError):
                runner.validate_classifier_log(bad, identity)

    def test_profile_requires_both_fixture_guests(self):
        self.assertEqual([case['machine'] for case in runner.PROFILE['nico']], ['infiniband-a', 'infiniband-b'])
        self.assertTrue(all(case['id'] == 'discovery_ibs' for case in runner.PROFILE['nico']))


if __name__ == '__main__':
    unittest.main()
