#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Exercise preparation when the disposable seed image ignores shutdown."""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

HERE = pathlib.Path(__file__).parent


class PrepareInstallerTargetTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = pathlib.Path(temporary.name)
        self.state = self.path / 'state.json'
        self.commands = self.path / 'commands.jsonl'
        self.state.write_text(json.dumps({
            f'dpf-stock-dpu-{number}': {'running': True, 'seed': True}
            for number in (1, 2)
        }))
        command = self.path / 'vm'
        command.write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys
state_path = pathlib.Path(os.environ['TEST_STATE'])
state = json.loads(state_path.read_text())
args = sys.argv[1:]
with pathlib.Path(os.environ['TEST_COMMANDS']).open('a') as output:
    output.write(json.dumps(args) + '\\n')
if args[0] == 'inspect':
    if args[1] == os.environ.get('TEST_INSPECT_FAILURE'):
        sys.exit('inspect failed')
    target = state[args[1]]
    machine = {'name': args[1], 'state': 'running' if target['running'] else 'stopped'}
    if target['running']:
        machine['runtime'] = {'phase': 'running'}
    if target['seed']:
        machine['config_drive_path'] = '/fixture/config-drive.img'
    machine.update(target.get('inspect_override', {}))
    print(json.dumps(machine))
elif args[0] in ('stop', 'kill', 'start'):
    name = args[1]
    assert name in ('dpf-stock-dpu-1', 'dpf-stock-dpu-2'), args
    target = state[name]
    if args[0] == 'stop':
        sys.exit('initial guest ignored the shutdown request')
    if args[0] == 'kill':
        target['running'] = False
    else:
        if name == os.environ.get('TEST_START_FAILURE'):
            sys.exit('start failed after detach')
        assert not target['running'] and not target['seed'], target
        target['running'] = True
        target['prepared'] = True
elif args[:2] == ['machine', 'detach-config-drive']:
    target = state[args[2]]
    assert not target['running'], 'cannot detach a running target seed'
    target['seed'] = False
else:
    assert all(t['running'] and not t['seed'] for t in state.values())
    if args[0] == 'cp':
        assert pathlib.Path(args[1]).is_file(), 'missing staged input: ' + args[1]
state_path.write_text(json.dumps(state))
''')
        command.chmod(0o755)

    def run_bootstrap(self, **environment):
        self.commands.write_text('')
        return subprocess.run(['bash', str(HERE / 'bootstrap.sh')],
                              env={**os.environ, 'PATH': str(self.path) + os.pathsep + os.environ['PATH'],
                                   'TEST_STATE': str(self.state), 'TEST_COMMANDS': str(self.commands),
                                   **environment}, capture_output=True, text=True, timeout=20)

    def calls(self):
        return [json.loads(line) for line in self.commands.read_text().splitlines()]

    def set_target(self, number, **changes):
        state = json.loads(self.state.read_text())
        state[f'dpf-stock-dpu-{number}'].update(changes)
        self.state.write_text(json.dumps(state))

    def test_targets_are_off_and_seeds_detached_before_restarting(self):
        result = self.run_bootstrap()
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.state.read_text())
        self.assertEqual(set(state), {'dpf-stock-dpu-1', 'dpf-stock-dpu-2'})
        for target in state.values():
            self.assertEqual(target, {'running': True, 'seed': False, 'prepared': True})
        calls = self.calls()
        self.assertEqual(calls[:2], [['inspect', 'dpf-stock-dpu-1'], ['inspect', 'dpf-stock-dpu-2']])
        staged = {call[-1] for call in calls if call[0] == 'cp'}
        for call in calls:
            if call[0] != 'shell':
                continue
            for arg in call[2:]:
                if arg.startswith('/tmp/') and arg.endswith('.sh'):
                    self.assertIn(f'{call[1]}:{arg}', staged)
        label_index = next(i for i, call in enumerate(calls) if 'node-role.kubernetes.io/worker=' in call)
        self.assertIn('provisioning.dpu.nvidia.com/reboot-method=external', calls[label_index])
        self.assertIn('provisioning.dpu.nvidia.com/dpu-reboot-after-install=', calls[label_index])
        operator_index = next(i for i, call in enumerate(calls)
                              if call[0] == 'shell' and '/tmp/dpf-install-operator.sh' in call)
        self.assertLess(label_index, operator_index)

    def test_rerun_leaves_running_targets_without_a_seed_untouched(self):
        for number in (1, 2):
            self.set_target(number, seed=False)
        result = self.run_bootstrap()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(call[0] in ('kill', 'stop', 'start', 'machine') for call in self.calls()))

    def test_mixed_seed_state_only_restarts_the_seeded_target(self):
        self.set_target(2, seed=False)
        result = self.run_bootstrap()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([call for call in self.calls() if call[0] == 'kill'],
                         [['kill', 'dpf-stock-dpu-1']])
        self.assertFalse(any(call[0] in ('start', 'machine') and call[-1] == 'dpf-stock-dpu-2'
                             for call in self.calls()))

    def test_both_inspections_finish_before_any_mutation(self):
        result = self.run_bootstrap(TEST_INSPECT_FAILURE='dpf-stock-dpu-2')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls(), [['inspect', 'dpf-stock-dpu-1'], ['inspect', 'dpf-stock-dpu-2']])

    def test_invalid_or_transitional_second_target_prevents_all_mutations(self):
        for override in ({'config_drive_path': []}, {'state': 'frozen'},
                         {'runtime': {'phase': 'cleaning'}}, {'state': 'stopped'}):
            with self.subTest(override=override):
                self.set_target(2, inspect_override=override)
                result = self.run_bootstrap()
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(all(call[0] == 'inspect' for call in self.calls()))

    def test_stopped_targets_resume_without_a_kill(self):
        self.set_target(1, running=False)
        self.set_target(2, running=False, seed=False)
        result = self.run_bootstrap()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(call[0] == 'kill' for call in self.calls()))
        self.assertEqual([call for call in self.calls() if call[0] == 'machine'],
                         [['machine', 'detach-config-drive', 'dpf-stock-dpu-1']])
        self.assertEqual([call for call in self.calls() if call[0] == 'start'],
                         [['start', 'dpf-stock-dpu-1'], ['start', 'dpf-stock-dpu-2']])

    def test_start_failure_after_detach_is_recoverable_on_rerun(self):
        result = self.run_bootstrap(TEST_START_FAILURE='dpf-stock-dpu-1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(self.state.read_text())['dpf-stock-dpu-1'],
                         {'running': False, 'seed': False})
        result = self.run_bootstrap()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(call[0] in ('kill', 'machine') and call[-1] == 'dpf-stock-dpu-1'
                             for call in self.calls()))


if __name__ == '__main__':
    unittest.main()
