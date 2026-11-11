# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
import re
import runpy
import unittest
from pathlib import Path

authenticate = runpy.run_path(str(Path(__file__).with_name('bootstrap-installed-dpu.py')))['authenticate_console']

class ConsoleTest(unittest.TestCase):
    def test_authenticates_when_menu_title_was_drawn_before_attach(self):
        events = iter([None, b'Enter username:', b'Enter password:', b'grub>'])
        sent = []
        def until(pattern, timeout):
            event = next(events)
            if event is None:
                raise TimeoutError('no new output from already drawn menu')
            match = re.search(pattern, event)
            self.assertIsNotNone(match, (pattern, event))
            return match
        authenticate(sent.append, until)
        self.assertEqual(sent[:2], [b'c', b'c'])
        self.assertEqual(len(sent), 4)

    def test_rejected_public_factory_login_is_not_success(self):
        events = iter([b'Enter username:', b'Enter password:', b'error: access denied'])
        def until(pattern, timeout):
            match = re.search(pattern, next(events))
            self.assertIsNotNone(match)
            return match
        with self.assertRaisesRegex(RuntimeError, 'authentication rejected'):
            authenticate(lambda data: None, until)

if __name__ == '__main__':
    unittest.main()
