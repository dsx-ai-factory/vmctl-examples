#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Send real SIGTERM while each fixture blocks in subprocess.run; launch no VM."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

FIXTURE = Path(__file__).resolve().parents[2]
HARNESS = r'''
import importlib
import json
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])
module = importlib.import_module(sys.argv[2])
root = Path(sys.argv[3])
base = module.Run if sys.argv[2] == 'acceptance' else module.ExtendedRun

class Stub:
    def record_sources(self):
        pass

    def vm_command(self, label, *args, timeout=60):
        if args[:2] == ('stack', 'up'):
            # The child marker proves the pipe-backed subprocess is running
            # before the parent test sends SIGTERM to this harness alone.
            command = ('from pathlib import Path; import sys,time; '
                       'Path(sys.argv[1]).write_text("blocked"); time.sleep(45)')
            self.command('blocked-startup', [sys.executable, '-c', command, str(root / 'blocked')], timeout=50)
            (root / 'continued').write_text('Cancellation was swallowed')
            return ''
        if args[:2] == ('stack', 'down'):
            (root / 'cleaned').write_text('Owned stack cleanup attempted')
            return ''
        if args[:1] == ('ps',):
            return json.dumps({'machines': []})
        return ''

class FakeRun(Stub, base):
    pass

if sys.argv[2] == 'acceptance':
    module.Run = FakeRun
    module.require_host = lambda: 'unused-vm'
else:
    module.ExtendedRun = FakeRun
    module.acceptance.require_host = lambda: 'unused-vm'
sys.argv = ['fixture', '--output', str(root / 'output')]
raise SystemExit(module.main())
'''


class CancellationTests(unittest.TestCase):
    def check_cancel(self, module):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with subprocess.Popen([sys.executable, '-c', HARNESS, str(FIXTURE), module, directory],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, start_new_session=True) as process:
                try:
                    deadline = time.monotonic() + 5
                    while not (root / 'blocked').exists():
                        if process.poll() is not None:
                            self.fail(f'Harness exited before its blocked command: {process.communicate()[0]}')
                        if time.monotonic() >= deadline:
                            self.fail('Harness did not enter its blocked command within five seconds')
                        time.sleep(.01)
                    started = time.monotonic()
                    process.send_signal(signal.SIGTERM)
                    try:
                        output, _ = process.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        self.fail('SIGTERM was swallowed while subprocess.run waited on its pipe')
                    self.assertLess(time.monotonic() - started, 5)
                    self.assertEqual(process.returncode, 1, output)
                    self.assertTrue((root / 'cleaned').is_file(), output)
                    self.assertFalse((root / 'continued').exists(), output)
                    report = json.loads((root / 'output/report.json').read_text())
                    self.assertEqual(report['status'], 'failed')
                    self.assertEqual(report['cleanup'], 'passed')
                    self.assertEqual(report['error'], f'Interrupted by signal {signal.SIGTERM}')
                finally:
                    # Only this test's new session contains its harness/sleeper.
                    # Always remove it, including when testing the broken handler.
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait(timeout=5)

    def test_standalone_sigterm_interrupts_command_and_cleans_owned_stack(self):
        self.check_cancel('acceptance')

    def test_extended_sigterm_interrupts_command_and_cleans_owned_stack(self):
        self.check_cancel('extended')


if __name__ == '__main__':
    unittest.main()
