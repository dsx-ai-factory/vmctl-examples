#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
import copy
import hashlib
import runpy
from pathlib import Path
import tempfile
import unittest

HELPER = runpy.run_path(str(Path(__file__).with_name('initialize-firmware.py')))


class FactoryFirmwareTests(unittest.TestCase):
    def setUp(self):
        self.data = b'opaque factory bytes'
        digest = hashlib.sha256(self.data).hexdigest()
        self.manifest = {'psid': 'board', 'size': len(self.data), 'sha256': digest,
                         'components': [{'name': 'nic', 'offset': 0, 'size': len(self.data), 'sha256': digest}]}
        self.state = {'schema': 1, 'psid': 'board', 'phase': 'idle', 'active': None, 'pending': None}

    def test_only_empty_or_identical_active_state_is_accepted(self):
        need = HELPER['needs_initialization']
        self.assertTrue(need(self.state, self.manifest))
        active = dict(self.state, phase='active', active=self.manifest)
        self.assertFalse(need(active, self.manifest))
        for state in [dict(self.state, psid='other'), dict(self.state, phase='failed'),
                      dict(active, pending=self.manifest),
                      dict(active, active=dict(self.manifest, sha256='different'))]:
            with self.assertRaises(ValueError):
                need(state, self.manifest)

    def test_payload_and_components_are_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bundle'
            path.write_bytes(self.data)
            HELPER['validate_bundle'](path, self.manifest)
            for content in [self.data[:-1], self.data + b'x', b'x' * len(self.data)]:
                path.write_bytes(content)
                with self.assertRaises(ValueError):
                    HELPER['validate_bundle'](path, self.manifest)
            path.write_bytes(self.data)
            manifest = copy.deepcopy(self.manifest)
            manifest['components'][0]['sha256'] = 'wrong'
            with self.assertRaises(ValueError):
                HELPER['validate_bundle'](path, manifest)


if __name__ == '__main__':
    unittest.main()
