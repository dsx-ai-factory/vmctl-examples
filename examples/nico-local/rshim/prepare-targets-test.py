#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Exercise the seed handoff with a host reset racing a stopped DPU."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
FAKE_VM = r'''
import json, os, pathlib, sys
path = pathlib.Path(os.environ['FAKE_STATE'])
state = json.loads(path.read_text())
args = sys.argv[1:]
operation, target = args[0], args[-1]
number = target.rsplit('-', 1)[1]
host = 'nico-local-dpf-host-' + number
dpu = 'nico-local-dpf-dpu-' + number
if operation == 'kill':
    state[target] = False
    if target == dpu and state[host]:
        # A reset of the still-running host delivers EnsureOn after kill.
        state[dpu] = True
elif args[:2] == ['machine', 'detach-config-drive']:
    if state[dpu] or os.environ.get('FAIL_DETACH'):
        sys.exit('configuration drive can only be detached from a stopped machine')
    state['seed-' + number] = False
elif operation == 'start':
    if state['seed-' + number]:
        sys.exit('initial configuration drive was not detached')
    if target == host and not state[dpu]:
        sys.exit('paired DPU must start before its host')
    state[target] = True
else:
    sys.exit('unexpected vm command: ' + repr(args))
path.write_text(json.dumps(state))
'''


class PrepareTargetsTest(unittest.TestCase):
    def run_fixture(self, fail=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'state.json'
            state.write_text(json.dumps({
                key: True for n in (1, 2) for key in (
                    f'nico-local-dpf-host-{n}', f'nico-local-dpf-dpu-{n}', f'seed-{n}')
            }))
            command = root / 'vm'
            command.write_text(f'#!{sys.executable}\n' + FAKE_VM)
            command.chmod(0o700)
            env = dict(os.environ, VM_BIN=str(command), FAKE_STATE=str(state))
            if fail:
                env['FAIL_DETACH'] = '1'
            result = subprocess.run(['bash', str(HERE / 'prepare-targets.sh'), '1', '2'],
                                    env=env, capture_output=True, text=True)
            return result, json.loads(state.read_text())

    def test_host_reset_cannot_restart_dpu_during_seed_handoff(self):
        result, state = self.run_fixture()
        self.assertEqual(result.returncode, 0, result.stderr)
        for number in (1, 2):
            self.assertFalse(state[f'seed-{number}'])
            self.assertTrue(state[f'nico-local-dpf-dpu-{number}'])
            self.assertTrue(state[f'nico-local-dpf-host-{number}'])

    def test_detach_failure_does_not_boot_with_initial_seed(self):
        result, state = self.run_fixture(fail=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('configuration drive', result.stderr)
        self.assertTrue(state['seed-1'])
        self.assertFalse(state['nico-local-dpf-dpu-1'])
        self.assertFalse(state['nico-local-dpf-host-1'])
        self.assertTrue(state['seed-2'])


if __name__ == '__main__':
    unittest.main()
