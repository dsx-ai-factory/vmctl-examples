# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
import re
import runpy
import unittest
from pathlib import Path

authenticate = runpy.run_path(str(Path(__file__).with_name('bootstrap-installed-dpu.py')))['authenticate_console']

class ConsoleTest(unittest.TestCase):
    def test_opens_hidden_menu_only_after_nvme_handoff(self):
        events = iter([None, b'BdsDxe: starting Boot0001 NVMe', None, b'Enter username:', b'Enter password:', b'grub>'])
        sent = []
        def until(pattern, timeout):
            event = next(events)
            if event is None:
                raise TimeoutError('no new output from already drawn menu')
            match = re.search(pattern, event)
            self.assertIsNotNone(match, (pattern, event))
            return match
        authenticate(sent.append, until)
        self.assertEqual(sent[:4], [b'c', b'\x1b', b'c', b'c'])
        self.assertEqual(len(sent), 6)

    def test_rejected_public_factory_login_is_not_success(self):
        events = iter([None, b'BdsDxe: starting Boot0001 NVMe', b'Enter username:', b'Enter password:', b'error: access denied'])
        def until(pattern, timeout):
            event = next(events)
            if event is None:
                raise TimeoutError('initial late-attachment probe expired')
            match = re.search(pattern, event)
            self.assertIsNotNone(match)
            return match
        with self.assertRaisesRegex(RuntimeError, 'authentication rejected'):
            authenticate(lambda data: None, until)

if __name__ == '__main__':
    unittest.main()
