#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Run only mocked local helpers; never invoke a real vm client or guest."""
import os
import pathlib
import shutil
import signal
import subprocess
import tempfile
import time
import unittest


HERE = pathlib.Path(__file__).resolve().parent


class ProvisionLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        shutil.copy2(HERE / 'provision.sh', self.root / 'provision.sh')
        (self.root / 'dpuset.yaml').write_text('fixture\n')
        (self.root / 'scripts').mkdir()
        self.script('scripts/check-host.sh', '#!/bin/sh\nexit 0\n')
        self.script('validate-installed.sh', '#!/bin/sh\n: >"$FIXTURE/validated"\n')
        (self.root / 'bin').mkdir()
        self.script('bin/vm', '''#!/usr/bin/env python3
import os, pathlib, sys
if sys.argv[1] == 'shell':
    pathlib.Path(os.environ['FIXTURE'], 'guest-input').write_text(sys.stdin.read())
elif sys.argv[1] != 'cp':
    sys.exit('unexpected fixture command')
''')
        helper = '''import os, pathlib, signal, sys, time
root = pathlib.Path(os.environ['FIXTURE'])
name = NAME
def stop(signum, frame):
    (root / (name + '.stopped')).write_text('stopped')
    sys.exit(128 + signum)
signal.signal(signal.SIGTERM, stop)
(root / (name + '.pid')).write_text(str(os.getpid()))
deadline = time.monotonic() + 5
while not (root / OTHER).exists():
    if time.monotonic() >= deadline:
        sys.exit('other fixture helper never started')
    time.sleep(.01)
if os.environ['MODE'] == MODE:
    sys.exit(STATUS)
while True:
    time.sleep(.1)
'''
        (self.root / 'external-reboot.py').write_text(
            helper.replace('NAME', repr('watcher')).replace('OTHER', repr('ready.pid'))
            .replace('MODE:', repr('watcher-fails') + ':').replace('STATUS', '17'))
        (self.root / 'wait-ready.py').write_text(
            helper.replace('NAME', repr('ready')).replace('OTHER', repr('watcher.pid'))
            .replace('MODE:', repr('success') + ':').replace('STATUS', '0'))

    def script(self, name, text):
        path = self.root / name
        path.write_text(text)
        path.chmod(0o755)

    def launch(self, mode):
        process = subprocess.Popen(['bash', str(self.root / 'provision.sh'), str(self.root / 'artifacts')],
                                   env={**os.environ, 'MODE': mode, 'FIXTURE': str(self.root),
                                        'PATH': str(self.root / 'bin') + os.pathsep + os.environ['PATH']},
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   start_new_session=True)

        def cleanup():
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.communicate(timeout=5)

        self.addCleanup(cleanup)
        return process

    def assert_reaped(self, helper):
        pid = int((self.root / (helper + '.pid')).read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_watcher_failure_stops_the_host_poll(self):
        process = self.launch('watcher-fails')
        _, diagnostic = process.communicate(timeout=8)
        self.assertEqual(process.returncode, 1, diagnostic)
        self.assertIn('External reboot handler ended', diagnostic)
        self.assertTrue((self.root / 'ready.stopped').exists())
        self.assert_reaped('ready')
        self.assertFalse((self.root / 'validated').exists())
        guest = (self.root / 'guest-input').read_text()
        self.assertNotIn('while ', guest)
        self.assertNotIn('python3', guest)

    def test_local_termination_stops_both_host_helpers(self):
        process = self.launch('wait')
        deadline = time.monotonic() + 5
        while not (self.root / 'ready.pid').exists():
            if time.monotonic() >= deadline:
                self.fail('host poll did not start')
            time.sleep(.01)
        process.terminate()
        _, diagnostic = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 143, diagnostic)
        for helper in ('watcher', 'ready'):
            self.assertTrue((self.root / (helper + '.stopped')).exists())
            self.assert_reaped(helper)
        self.assertFalse((self.root / 'validated').exists())

    def test_success_runs_installed_validation_and_stops_watcher(self):
        process = self.launch('success')
        _, diagnostic = process.communicate(timeout=8)
        self.assertEqual(process.returncode, 0, diagnostic)
        self.assertTrue((self.root / 'validated').exists())
        self.assertTrue((self.root / 'watcher.stopped').exists())
        self.assert_reaped('watcher')


if __name__ == '__main__':
    unittest.main()
