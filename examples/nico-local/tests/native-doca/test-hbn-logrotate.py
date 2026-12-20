#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

hook = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'hbn-logrotate.py'))


class RotationTest(unittest.TestCase):
    def test_reload_only_the_daemon(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / '42').mkdir()
            for pid, name, valid in [('42', 'rsyslogd', True), ('42', 'other', False),
                                     ('1', 'rsyslogd', False), ('-2', '', False),
                                     ('0', '', False), ('', '', False), ('42 43', '', False)]:
                with self.subTest(pid=pid, name=name):
                    (root / 'pid').write_text(pid)
                    (root / '42/comm').write_text(name + '\n')
                    command = hook['RELOAD'].replace('/run/rsyslogd.pid', 'pid').replace('/proc/', '')
                    result = subprocess.run(['sh', '-c', 'kill() { echo "$@"; }\n' + command],
                                            cwd=root, text=True, capture_output=True)
                    self.assertEqual(result.returncode == 0, valid)
                    self.assertEqual(result.stdout.strip(), '-HUP 42' if valid else '')

    def test_atomic_idempotent_update(self):
        with tempfile.TemporaryDirectory() as tmp, patch('subprocess.run') as validate:
            path = Path(tmp) / 'nvued'
            original = (hook['OLD'] + '\n') * 3
            path.write_text(original)
            validate.side_effect = subprocess.CalledProcessError(1, 'logrotate')
            with self.assertRaises(subprocess.CalledProcessError):
                hook['patch'](path)
            self.assertEqual(path.read_text(), original)
            validate.side_effect = None
            hook['patch'](path)
            hook['patch'](path)
            self.assertEqual(validate.call_count, 2)
            self.assertEqual(path.read_text().count(hook['RELOAD']), 3)
            path.write_text(hook['OLD'])
            with self.assertRaises(ValueError):
                hook['patch'](path)

    def test_retry_and_replacement(self):
        spec = dict(id='a' * 64, labels={'io.kubernetes.pod.namespace': 'dpf-operator-system'},
                    image={'userSpecifiedImage': hook['IMAGE']})
        with tempfile.TemporaryDirectory() as tmp, patch('subprocess.check_output') as ps, patch('subprocess.run') as run:
            state = Path(tmp)
            ps.return_value = json.dumps(dict(containers=[spec, dict(spec, labels={}), dict(spec, image={})]))
            run.side_effect = subprocess.CalledProcessError(1, 'crictl')
            with self.assertRaises(subprocess.CalledProcessError):
                hook['reconcile'](state)
            run.side_effect = None
            hook['reconcile'](state)
            hook['reconcile'](state)
            self.assertEqual(run.call_count, 2)
            ps.return_value = json.dumps(dict(containers=[dict(spec, id='b' * 64)]))
            hook['reconcile'](state)
            self.assertEqual(run.call_count, 3)
            self.assertEqual(run.call_args.args[0][2], 'b' * 64)


if __name__ == '__main__':
    unittest.main()
