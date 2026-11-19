#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Verify key selection and cloud-init's metadata-key recipient."""
import base64
import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

EXAMPLE = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


KEYS = load('management_key', EXAMPLE / 'management-key.py')
BLOB = b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes(range(32))
PUBLIC = 'ssh-ed25519 ' + base64.b64encode(BLOB).decode()


class PublicKeySelection(unittest.TestCase):
    def test_only_reads_public_key_from_all_hosts(self):
        rows = [json.dumps({'env': {'VM_SSH_AUTHORIZED_KEY': PUBLIC + ' build-comment'}}),
                json.dumps({'env': {'VM_SSH_AUTHORIZED_KEY': PUBLIC + ' other-comment'}})]
        with patch.object(KEYS.subprocess, 'check_output', side_effect=rows) as inspect:
            self.assertEqual(KEYS.management_key(2, 'vm'), PUBLIC)
        self.assertEqual([call.args[0] for call in inspect.call_args_list],
            [['vm', 'inspect', 'nico-local-dpf-host-1'], ['vm', 'inspect', 'nico-local-dpf-host-2']])

    def test_mismatched_stack_keys_fail(self):
        other = 'ssh-ed25519 ' + base64.b64encode(BLOB[:-1] + b'!').decode()
        rows = [json.dumps({'env': {'VM_SSH_AUTHORIZED_KEY': key}}) for key in (PUBLIC, other)]
        with patch.object(KEYS.subprocess, 'check_output', side_effect=rows), self.assertRaisesRegex(ValueError, 'share one'):
            KEYS.management_key(2, 'vm')

    def test_missing_malformed_or_multiple_keys_fail(self):
        for key in ('', 'ssh-ed25519 invalid', PUBLIC + '\n' + PUBLIC,
                    'ssh-ed25519 ' + base64.b64encode(b'not-an-ssh-key').decode()):
            with self.subTest(key=key), patch.object(KEYS.subprocess, 'check_output',
                    return_value=json.dumps({'env': {'VM_SSH_AUTHORIZED_KEY': key}})), self.assertRaises(ValueError):
                KEYS.management_key(2, 'vm')

    def test_inspect_failure_is_terminal(self):
        with patch.object(KEYS.subprocess, 'check_output', side_effect=subprocess.CalledProcessError(1, 'vm')):
            with self.assertRaises(subprocess.CalledProcessError):
                KEYS.management_key(2, 'vm')


if __name__ == '__main__':
    unittest.main()
