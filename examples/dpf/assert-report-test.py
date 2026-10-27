#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import json
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest


class ReportTest(unittest.TestCase):
    def check_report(self, states, success=True):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / 'report.json'
            path.write_text(json.dumps([{
                'SuiteSucceeded': success,
                'SpecReports': [
                    {'LeafNodeText': 'get DPUCluster client', 'State': state}
                    for state in states
                ],
            }]))
            return subprocess.run(
                [sys.executable, str(pathlib.Path(__file__).with_name('assert-report.py')),
                 str(path), 'get DPUCluster client'],
                capture_output=True, text=True)

    def test_skipped_same_name_in_another_context_is_not_a_duplicate(self):
        for states in (['skipped', 'passed'], ['passed', 'skipped']):
            with self.subTest(states=states):
                result = self.check_report(states)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('Confirmed 1 upstream cases passed', result.stdout)

    def test_only_skipped_matches_do_not_count_as_a_pass(self):
        result = self.check_report(['skipped', 'skipped'])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('observed {}', result.stderr)

    def test_duplicate_executed_tests_are_rejected(self):
        result = self.check_report(['passed', 'passed'])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('duplicate selected test', result.stderr)

    def test_missing_selected_test_is_rejected(self):
        result = self.check_report([])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('observed {}', result.stderr)

    def test_failed_selected_test_is_rejected(self):
        result = self.check_report(['failed'])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("'get DPUCluster client': 'failed'", result.stderr)

    def test_failed_suite_is_rejected_even_if_selected_test_passed(self):
        result = self.check_report(['passed'], success=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('upstream suite failed', result.stderr)


class RunnerReportTest(unittest.TestCase):
    def run_runner(self, states):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            profile = root / 'profile'
            profile.mkdir()
            for name in ('run-core.sh', 'assert-report.py'):
                shutil.copy2(pathlib.Path(__file__).with_name(name), profile / name)
            # Only the local process lifecycle is exercised; no VM is started.
            (profile / 'external-reboot.py').write_text('import time\ntime.sleep(30)\n')
            runner = root / 'runner'
            runner.mkdir()
            (runner / 'version').write_text('v26.4.0\n')
            binary = runner / 'e2e.test'
            binary.write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys
args = dict(arg.split('=', 1) for arg in sys.argv[1:] if '=' in arg)
report = {'SuiteSucceeded': True, 'SpecReports': [
    {'LeafNodeText': name, 'State': state}
    for name in args['-ginkgo.focus'].split('|') for state in json.loads(os.environ['TEST_STATES'])
]}
pathlib.Path(args['-ginkgo.json-report']).write_text(json.dumps([report]))
''')
            (runner / 'SHA256SUMS').write_text(hashlib.sha256(binary.read_bytes()).hexdigest() + '  e2e.test\n')
            guest = root / 'guest'
            (guest / 'usr/share/dpf/source/doca-platform-26.4.0/test/e2e').mkdir(parents=True)
            (guest / 'usr/share/dpf/versions.env').write_text('DPF_VERSION=v26.4.0\n')
            (guest / 'tmp').mkdir()
            commands = root / 'commands.jsonl'
            vm = root / 'vm'
            vm.write_text('''#!/usr/bin/env python3
import json, os, pathlib, shutil, subprocess, sys
guest = pathlib.Path(os.environ['TEST_GUEST'])
args = sys.argv[1:]
with pathlib.Path(os.environ['TEST_COMMANDS']).open('a') as output:
    output.write(json.dumps(args) + '\\n')
if args[0] == 'cp':
    destination = args[2].split(':', 1)[1]
    shutil.copy2(args[1], guest / destination.lstrip('/'))
elif args[0] == 'shell':
    script = sys.stdin.read()
    for prefix in ('/usr/share/dpf', '/var/lib/dpf', '/tmp/dpf-e2e.test', '/tmp/dpf-assert-report.py'):
        script = script.replace(prefix, str(guest / prefix.lstrip('/')))
    result = subprocess.run(['bash', '-se', '--', args[-1]], input=script, text=True)
    sys.exit(result.returncode)
else:
    sys.exit('unexpected VM operation')
''')
            vm.chmod(0o755)
            result = subprocess.run(['bash', str(profile / 'run-core.sh'), str(runner), 'core',
                                     str(root / 'artifacts')],
                                    env={**os.environ, 'PATH': str(root) + os.pathsep + os.environ['PATH'],
                                         'TEST_GUEST': str(guest), 'TEST_COMMANDS': str(commands),
                                         'TEST_STATES': json.dumps(states)},
                                    text=True, capture_output=True, timeout=15)
            calls = [json.loads(line) for line in commands.read_text().splitlines()]
            return result, calls

    def test_runner_accepts_a_pass_with_skipped_same_name_specs(self):
        result, calls = self.run_runner(['skipped', 'passed'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Confirmed 2 upstream cases passed', result.stdout)
        self.assertTrue(any(call[0] == 'cp' and call[1].endswith('/assert-report.py') for call in calls))

    def test_runner_rejects_only_skipped_selected_specs(self):
        result, _ = self.run_runner(['skipped'])
        self.assertNotEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
