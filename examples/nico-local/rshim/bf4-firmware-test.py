#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: MIT
import hashlib
import unittest
from unittest.mock import call, patch

import bf4_firmware as fw


def snapshot(phase, active=None, pending=None):
    return dict(schema=1, psid=fw.PSID, phase=phase, active=active, pending=pending)


IDLE = snapshot('idle')
PENDING = snapshot('pending', pending=fw.MANIFEST)
ACTIVE = snapshot('active', active=fw.MANIFEST)


class FirmwareTest(unittest.TestCase):
    def test_extract_checks_both_digests(self):
        with patch.multiple(fw, OFFSET=2, SIZE=3, BUNDLE_SHA=hashlib.sha256(b'xxnicy').hexdigest(),
                            DIGEST=hashlib.sha256(b'nic').hexdigest()):
            self.assertEqual(fw.extract(b'xxnicy'), b'nic')
            with self.assertRaisesRegex(ValueError, 'bundle'):
                fw.extract(b'xxnicz')
            with patch.object(fw, 'OFFSET', 1), self.assertRaisesRegex(ValueError, 'component'):
                fw.extract(b'xxnicy')

    def test_initialize_resume_and_reuse(self):
        for initial in [IDLE, PENDING, ACTIVE]:
            with self.subTest(initial=initial['phase']), patch.object(fw, 'stage', return_value=PENDING) as stage, \
                    patch.object(fw, 'bridge', side_effect=[initial, ACTIVE, ACTIVE]) as bridge:
                fw.prepare()
                self.assertEqual(stage.call_count, int(initial == IDLE))
                calls = [] if initial == ACTIVE else [call('activate', fw.DIGEST)]
                self.assertEqual(bridge.call_args_list, [call('state'), *calls, call('state')])

    def test_refuse_unexpected_state(self):
        for state in [dict(IDLE, psid='other'), dict(IDLE, phase='failed'),
                      dict(ACTIVE, active=dict(fw.MANIFEST, sha256='0' * 64)),
                      dict(PENDING, pending=dict(fw.MANIFEST, version='1.0.0')),
                      dict(PENDING, active=fw.MANIFEST)]:
            with patch.object(fw, 'stage') as stage, patch.object(fw, 'bridge', return_value=state) as bridge:
                with self.assertRaises(ValueError):
                    fw.prepare()
                stage.assert_not_called()
                bridge.assert_called_once_with('state')

    def test_require_durable_selection(self):
        with patch.object(fw, 'bridge', side_effect=[PENDING, ACTIVE, IDLE]):
            with self.assertRaisesRegex(ValueError, 'persist'):
                fw.prepare()


if __name__ == '__main__':
    unittest.main()
